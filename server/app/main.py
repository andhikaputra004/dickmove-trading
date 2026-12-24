"""HTTP API of the local trading research app."""
import csv
import io
import itertools
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
import json
import math
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, List, Literal, Optional
from urllib.parse import urlsplit

import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import capture, decisions, diagnosis, entry_exit, experiments, export, findings, importer, portfolio_xray, projects, replay_sl, scripts, selection, snapshot, validation
from .jobs import JobManager
from .sealing import Gate
from .lab import api as lab_api
from .paper import api as paper_api
from .aggregate import TIMEFRAMES, BadRequest, check_day, to_candles, truncated
from .backtest import DEFAULT_CONFIG, TEXT_CONFIG
from .control import NO_CONTROL
from .storage import ANSWER, NotFound, SealBusy, Store, body_is_final, canonical_symbol
from .worker import since

LOOPBACK = ["127.0.0.1", "localhost", "testserver"]
DAY_TZ = "America/New_York"
DAY_HOUR = 17
COST_KEYS = ("spread", "slippage", "commission")


def break_even(points):
    """Cost multiplier where net profit crosses zero: linear between replayed points, extrapolated past the last."""
    points = sorted(points)
    if len(points) < 2 or points[0][1] <= 0:
        return 0.0 if points and points[0][1] <= 0 else None
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if y1 <= 0 < y0:
            return float(x0 + (x1 - x0) * y0 / (y0 - y1))
    (x0, y0), (x1, y1) = points[-2:]
    return float(x1 + y1 * (x1 - x0) / (y0 - y1)) if y1 > 0 and y0 > y1 else None


SIGNED_CONFIG = ("swap_long", "swap_short")  # a swap can be a credit or a cost


def invalid_setting(key, value) -> bool:
    if key not in DEFAULT_CONFIG:
        return True
    if key in TEXT_CONFIG:
        return not isinstance(value, str) or len(value.strip()) != 3 or not value.strip().isalpha()
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return True
    if key == "swap_triple_day":
        return value not in range(7)
    return (value < 0 and key not in SIGNED_CONFIG) or (value == 0 and key in ("capital", "contract_size"))


class Point(BaseModel):
    timestamp: Optional[int] = None
    value: Optional[float] = None


class IndicatorRequest(BaseModel):
    dataset_id: str
    timeframe: str
    params: dict = {}
    start: Optional[int] = None
    end: Optional[int] = None
    until: Optional[int] = None
    day_tz: str = DAY_TZ
    day_hour: int = DAY_HOUR


class BacktestRequest(BaseModel):
    dataset_id: str
    strategy: str
    timeframe: str
    params: dict = {}
    config: dict = {}
    start: Optional[int] = None
    end: Optional[int] = None
    day_tz: str = DAY_TZ
    day_hour: int = DAY_HOUR
    part: Optional[Literal["train", "test"]] = None  # first or last part of the range, for out of sample checks
    split: float = Field(0.7, ge=0.1, le=0.9)
    research_mode: Literal["explore", "strict", "locked"] = "explore"  # strict: study_id needed; locked: run once
    study_id: Optional[str] = Field(None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    overlay: Optional[dict] = None  # experiments only: {"dimension", "values"} entries to block (see overlay.py)
    decision_log: bool = False
    project_id: Optional[str] = Field(None, min_length=1, max_length=64)


class CostSensitivityRequest(BaseModel):
    run_id: str
    multipliers: List[float] = Field([0, 1, 1.5, 2], min_length=1, max_length=12)
    swap_toggle: bool = True  # also replay every multiplier with swap switched off

    @field_validator("multipliers")
    @classmethod
    def non_negative(cls, values):
        if any(v < 0 or v > 100 for v in values):
            raise ValueError("Pengali biaya harus antara 0 dan 100.")
        return values


class CheckRequest(BaseModel):
    source: Optional[str] = None
    name: Optional[str] = None


class ValidateRequest(BaseModel):
    # strategies/parameter sets tried before this one (for the DSR); omitted = the run's study trial count, else 1
    n_trials: Optional[int] = Field(None, ge=1, le=1_000_000)
    n_simulations: int = Field(1000, ge=1, le=5000)
    n_bootstrap: int = Field(1000, ge=1, le=5000)
    seed: int = 42


class XRayRequest(BaseModel):
    run_ids: List[str] = Field(min_length=1, max_length=8)  # fewer than 2 is refused with a clear message
    weights: Optional[List[float]] = None  # one per run, normalised; omitted = equal weights
    regime_window: int = Field(20, ge=3, le=250)


class WalkForwardRequest(BaseModel):
    dataset_id: str
    strategy: str
    timeframe: str
    params: dict = {}
    config: dict = {}
    start: Optional[int] = None
    end: Optional[int] = None
    day_tz: str = DAY_TZ
    day_hour: int = DAY_HOUR
    n_folds: int = Field(3, ge=1, le=50)
    train_ratio: float = Field(0.7, gt=0, lt=1)
    embargo_bars: int = Field(0, ge=0)
    project_id: Optional[str] = Field(None, min_length=1, max_length=64)


MAX_SWEEP_COMBINATIONS = 25  # every cell is one full backtest in one HTTP request; a bigger grid is refused up front
MAX_MTF_TIMEFRAMES = 10  # upper bound on timeframes in one multi-timeframe batch request
SWEEP_METRICS = ("trades", "net_profit", "win_rate", "profit_factor", "max_drawdown_percent", "total_return_percent",
                 "sharpe", "sortino", "calmar")


class SweepAxis(BaseModel):
    param: str = Field(min_length=1, max_length=64)
    values: List[float] = Field(min_length=1, max_length=MAX_SWEEP_COMBINATIONS * 4)

    @field_validator("values")
    @classmethod
    def finite(cls, values):
        if any(not math.isfinite(v) for v in values):
            raise ValueError("Nilai parameter harus berupa angka terbatas.")
        return values


class SweepRequest(BaseModel):
    dataset_id: str
    strategy: str
    timeframe: str
    params: dict = {}  # fixed parameters; the axes override them
    config: dict = {}
    start: Optional[int] = None
    end: Optional[int] = None
    day_tz: str = DAY_TZ
    day_hour: int = DAY_HOUR
    research_mode: Literal["explore", "strict", "locked"] = "explore"
    study_id: Optional[str] = Field(None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    axes: List[SweepAxis] = Field(min_length=1, max_length=2)
    project_id: Optional[str] = Field(None, min_length=1, max_length=64)


class MultiTimeframeRequest(BaseModel):
    dataset_id: str
    strategy: str
    timeframes: List[str] = Field(min_length=1, max_length=MAX_MTF_TIMEFRAMES)
    params: dict = {}
    config: dict = {}
    start: Optional[int] = None
    end: Optional[int] = None
    day_tz: str = DAY_TZ
    day_hour: int = DAY_HOUR
    research_mode: Literal["explore", "strict", "locked"] = "explore"
    study_id: Optional[str] = Field(None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    project_id: Optional[str] = Field(None, min_length=1, max_length=64)

    @field_validator("timeframes")
    @classmethod
    def valid_timeframes(cls, values):
        cleaned = []
        for raw in values:
            if not isinstance(raw, str) or raw not in TIMEFRAMES:
                raise ValueError("Timeframe tidak dikenal: %r. Pilihan: %s." % (raw, ", ".join(TIMEFRAMES)))
            if raw not in cleaned:
                cleaned.append(raw)
        if not cleaned:
            raise ValueError("Pilih minimal satu timeframe.")
        if len(cleaned) > MAX_MTF_TIMEFRAMES:
            raise ValueError("Maksimal %d timeframe per uji multi-timeframe." % MAX_MTF_TIMEFRAMES)
        return cleaned


WALK_FORWARD_FIELDS = ("trades", "net_profit", "win_rate", "profit_factor", "max_drawdown_percent",
                       "total_return_percent", "sharpe")
WALK_FORWARD_COLUMNS = (["fold", "train_start", "train_end", "test_start", "test_end"]
                        + ["%s_%s" % (part, name) for part in ("train", "test") for name in WALK_FORWARD_FIELDS])


class EntryVariantsRequest(BaseModel):
    run_id: str
    max_trades: int = Field(entry_exit.MAX_TRADES, ge=1, le=2000)


class ExperimentRequest(BaseModel):
    run_id: str
    change: Any  # exactly one change; validated (and refused with a reason) by experiments.validate_change
    seed: int = Field(42, ge=0, le=2 ** 32 - 1)
    finding_id: Optional[str] = Field(None, max_length=200)
    hypothesis: Optional[str] = Field(None, max_length=1000)
    project_id: Optional[str] = Field(None, min_length=1, max_length=64)


class StudyRequest(BaseModel):
    dataset_id: str
    strategy: str
    timeframe: str
    params: dict = {}
    config: dict = {}
    axes: List[SweepAxis] = Field(min_length=1, max_length=2)
    start: Optional[int] = None
    end: Optional[int] = None
    day_tz: str = DAY_TZ
    day_hour: int = DAY_HOUR
    n_folds: int = Field(3, ge=1, le=selection.MAX_FOLDS)
    train_ratio: float = Field(0.7, gt=0, lt=1)
    embargo_bars: int = Field(0, ge=0)
    final_fraction: float = Field(0.2, gt=0, lt=1)
    name: Optional[str] = Field(None, max_length=120)
    criteria: dict  # mandatory: fixed here, before any trial (selection.normalize_criteria fills the defaults)
    project_id: Optional[str] = Field(None, min_length=1, max_length=64)


class ProjectCreateRequest(BaseModel):
    name: str
    thesis: Optional[str] = ""
    goal: Optional[str] = ""
    status: str = "active"


class ProjectUpdateRequest(BaseModel):
    name: Optional[str] = None
    thesis: Optional[str] = None
    goal: Optional[str] = None
    status: Optional[str] = None


class ProjectAttachRequest(BaseModel):
    kind: str
    item_id: str = Field(min_length=1, max_length=128)


class HypothesisCreateRequest(BaseModel):
    title: str
    body: str
    change_note: Optional[str] = ""
    linked_run_id: Optional[str] = None
    linked_experiment_id: Optional[str] = None


class HypothesisRevisionRequest(BaseModel):
    body: str
    change_note: Optional[str] = ""
    linked_run_id: Optional[str] = None
    linked_experiment_id: Optional[str] = None


class StudyRunRequest(BaseModel):
    study_id: str


class LockRequest(BaseModel):
    candidate: int = Field(ge=0)


class JobRequest(BaseModel):
    kind: Literal["backtest", "walk-forward", "sweep", "cost-sensitivity", "multi-timeframe", "entry-variants", "experiment",
                  "selection", "lab", "lab-plan", "lab-study"]
    request: dict

    @model_validator(mode="after")
    def valid_body(self):
        models = {"backtest": BacktestRequest, "walk-forward": WalkForwardRequest, "sweep": SweepRequest,
                  "cost-sensitivity": CostSensitivityRequest, "multi-timeframe": MultiTimeframeRequest,
                  "entry-variants": EntryVariantsRequest, "experiment": ExperimentRequest,
                  "selection": StudyRunRequest, "lab": lab_api.RunRequest,
                  "lab-plan": lab_api.PlanRunRequest,
                  "lab-study": lab_api.StudyJobRequest}
        models[self.kind].model_validate(self.request)  # a malformed body is refused at once, not as a failed job
        return self


class Drawing(BaseModel):
    id: str
    name: str
    points: List[Point] = Field(min_length=1)
    lock: bool = False
    visible: bool = True
    styles: Optional[dict] = None
    extendData: Any = None


def create_app(data_dir, strategies_dir, indicators_dir, script_timeout: float = 300, web_dir=None) -> FastAPI:
    store = Store(Path(data_dir))
    runners = {}
    jobs = JobManager(store, runners, run_backed=("backtest", "walk-forward"))

    @asynccontextmanager
    async def lifespan(_app):
        yield
        jobs.shutdown()  # cancel what still runs: no orphaned child processes

    app = FastAPI(title="Trading research", lifespan=lifespan)
    # Only answer to loopback names, so a web page cannot reach this server through DNS rebinding.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOOPBACK)

    @app.middleware("http")
    async def same_machine_origin(request, call_next):
        # Browsers send Origin on cross-site form posts, which need no preflight.
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).hostname not in LOOPBACK:
            return JSONResponse({"detail": "Permintaan dari situs lain ditolak."}, status_code=403)
        return await call_next(request)

    def carries_results(request) -> bool:
        """Every read, and every write except those whose answer only describes what the person sent or made (an
        upload, a job ticket, drawings, project notes, a new study's criteria). Lab writes with numbers build their
        body under the seal lock."""
        path = request.url.path
        if request.method in ("GET", "HEAD"):
            return True
        return not (path == "/api/selection" or path == "/api/preview" or path.startswith(
            ("/api/datasets", "/api/jobs", "/api/drawings", "/api/projects", "/api/lab/")))

    def overtaken(method: str, body: bytes) -> dict:
        if method in ("GET", "HEAD"):
            return {"detail": "Periode baru disegel saat jawaban dibuat; ulangi permintaan."}
        out = {"detail": "Periode baru disegel saat jawaban dibuat. Permintaan mungkin sudah tersimpan: periksa "
                         "daftarnya sebelum mengulang."}
        try:  # which record it was, never what is in it
            made = json.loads(body)["id"]
            if isinstance(made, str):
                out["stored_id"] = made
        except (ValueError, KeyError, TypeError):
            pass
        return out

    @app.middleware("http")
    async def not_overtaken_by_a_seal(request, call_next):
        """A route reads the seals when it takes its data; the body is written later (cutting candles into rows, CSV,
        JSON). A body that was not built under the seal lock is checked again once it is complete: if a seal appeared
        meanwhile it is thrown away, and asking again gives what may be seen now. An error answer of any write is
        checked too: its free text may come from a computation on data that was sealed while it ran."""
        if not request.url.path.startswith("/api/"):
            return await call_next(request)
        answer = {"own": set(), "final": False}
        ANSWER.set(answer)
        before = await run_in_threadpool(store.seal_ids)  # SQLite may wait; not on the event loop
        response = await call_next(request)
        chunks = [chunk async for chunk in response.body_iterator]
        # a 403 is already a refusal by the gate itself
        if not answer["final"] and response.status_code != 403 \
                and (response.status_code >= 400 or carries_results(request)) \
                and await run_in_threadpool(store.seal_ids) - before - answer["own"]:
            return JSONResponse(overtaken(request.method, b"".join(chunks)), status_code=409)

        async def complete():
            for chunk in chunks:
                yield chunk

        response.body_iterator = complete()
        return response

    for error, status in ((NotFound, 404), (BadRequest, 400), (importer.ImportFailed, 400),
                          (SealBusy, 503)):
        def handler(_request, exc, status=status):
            return JSONResponse({"detail": str(exc)}, status_code=status)

        app.add_exception_handler(error, handler)

    @app.post("/api/preview")
    def preview(file: UploadFile = File(...)):
        return importer.preview(file.file.read(65536).decode("utf-8-sig", errors="replace"))

    @app.post("/api/datasets")
    def add_dataset(file: UploadFile = File(...), symbol: str = Form(...), timezone: str = Form("UTC"),
                    mapping: Optional[str] = Form(None)):
        symbol = re.sub(r"[^A-Z0-9._-]", "", symbol.upper()).strip(".")
        if not symbol:
            raise HTTPException(400, "Simbol wajib diisi.")
        try:
            parsed = json.loads(mapping) if mapping else None
        except ValueError:
            raise HTTPException(400, "Pemetaan kolom bukan JSON yang valid.")
        bars, report = importer.read(file.file, parsed, timezone)
        return shown_dataset(store.add_dataset(symbol, bars, report))

    def shown_dataset(info):
        """The import report gives a bad tick with its prices: none from a sealed period, and none judged beside one
        (the detector looks ten bars to either side). A list that was cut off cannot be counted, so no count."""
        symbol = info["symbol"]
        if not store.seals(symbol) or not gate.sealed(symbol, info["start"], info["end"] + 59_999):
            return info
        report = dict(info["report"], anomalies_sealed=True)
        ticks = [a for a in report["anomalies"] if a["kind"] == "bad_tick"]
        complete = report.get("bad_ticks", len(ticks)) == len(ticks)
        times = store.base(info["id"])["time"] if ticks and complete else None
        kept = []
        for tick in ticks if complete else []:
            at = int(np.searchsorted(times, tick["time"]))
            if not gate.sealed(symbol, int(times[max(at - 10, 0)]), int(times[min(at + 10, len(times) - 1)]) + 59_999):
                kept.append(tick)
        report["anomalies"] = [a for a in report["anomalies"] if a["kind"] != "bad_tick"] + kept
        if "bad_ticks" in report:
            report["bad_ticks"] = len(kept) if complete else None
        return dict(info, report=report)

    @app.get("/api/datasets")
    def datasets():
        return [shown_dataset(info) for info in store.datasets()]

    @app.delete("/api/datasets/{dataset_id}")
    def delete_dataset(dataset_id: str):
        store.delete_dataset(dataset_id)
        return {"deleted": dataset_id}

    def clipped(dataset_id, bars):
        """Candles that reach into a sealed final period are not shown (the candle that crosses the boundary included)."""
        seals = store.seals(store.dataset(dataset_id)["symbol"])
        if not seals:
            return bars
        cut = min(seal["final_start"] for seal in seals)
        keep = int(np.searchsorted(bars["end"], cut, side="right"))  # a DST candle is longer than its name says
        return {key: value[:keep] for key, value in bars.items()}

    @app.get("/api/datasets/{dataset_id}/candles")
    def candles(dataset_id: str, timeframe: str, limit: int = 1000, before: Optional[int] = None,
                until: Optional[int] = None, after: Optional[int] = None, since: Optional[int] = None,
                day_tz: str = DAY_TZ, day_hour: int = DAY_HOUR):
        full = store.candles(dataset_id, timeframe, day_tz, day_hour)
        bars = truncated(store.base(dataset_id), full, until, timeframe, day_tz, day_hour)
        bars = clipped(dataset_id, bars)
        total, size = len(bars["time"]), max(1, min(limit, 50_000))
        if after is not None:
            start = int(np.searchsorted(bars["time"], after, side="right"))
            stop = min(total, start + size)
        else:
            stop = total if before is None else int(np.searchsorted(bars["time"], before, side="left"))
            start = max(0, stop - size)
            if since is not None:  # reach further back (bounded), e.g. to show old drawings in the right place
                wanted = max(0, int(np.searchsorted(bars["time"], since, side="right")) - 1)
                start = max(min(start, wanted), stop - 50_000, 0)
        return {"candles": to_candles(bars, start, stop), "has_older": start > 0, "has_newer": stop < total}

    @app.get("/api/datasets/{dataset_id}/replay/step")
    def replay_step(dataset_id: str, cursor: int, timeframe: str, interval: str,
                    day_tz: str = DAY_TZ, day_hour: int = DAY_HOUR):
        """Advance the replay cursor to the end of the next (or still open) `interval` candle."""
        full = store.candles(dataset_id, timeframe, day_tz, day_hour)
        steps = store.candles(dataset_id, interval, day_tz, day_hour)
        base = store.base(dataset_id)
        total = len(base["time"])
        seen = int(np.searchsorted(base["time"], cursor, side="right"))
        if seen < total:
            current = int(np.searchsorted(steps["first"], seen, side="right")) - 1
            following = current + 1
            now = int(steps["first"][following]) if following < len(steps["first"]) else total
        else:
            now = seen
        new_cursor = int(base["time"][now - 1]) if now else cursor
        guard(store.dataset(dataset_id)["symbol"], None, gate.request_end(dataset_id, new_cursor), "replay chart")
        bars = truncated(base, full, new_cursor, timeframe, day_tz, day_hour)
        start = max(0, int(np.searchsorted(bars["first"], max(seen - 1, 0), side="right")) - 1)
        return {"cursor": new_cursor, "candles": to_candles(bars, start, len(bars["time"])), "at_end": now >= total}

    @app.get("/api/drawings/{symbol}")
    def drawings(symbol: str):
        return store.drawings(symbol.upper())

    @app.put("/api/drawings/{symbol}")
    def save_drawings(symbol: str, items: List[Drawing]):
        store.save_drawings(symbol.upper(), [item.model_dump() for item in items])
        return {"saved": len(items)}

    folders = {"strategies": Path(strategies_dir), "indicators": Path(indicators_dir)}

    @app.get("/api/scripts/{kind}")
    def script_list(kind: str):
        if kind not in folders:
            raise HTTPException(404, "Jenis script tidak dikenal.")
        return scripts.listing(folders[kind])

    gate = Gate(store)
    guard, guard_run = gate.guard, gate.guard_run

    def job(kind, path, request, unseal=None):
        store.candles(request.dataset_id, request.timeframe, request.day_tz, request.day_hour)  # validates
        symbol = store.dataset(request.dataset_id)["symbol"]
        body = request.model_dump()
        body.pop("project_id", None)  # organization metadata never enters worker or snapshot
        start, end = getattr(request, "start", None), getattr(request, "end", None)
        if kind == "indicator":  # an open range is clipped before the sealed period; an explicit one touching it is refused
            until = getattr(request, "until", None)
            ends = [e for e in (end, until) if e is not None]
            end = min(ends) if ends else None
            if end is None:
                span = gate._bar_span({"dataset_id": request.dataset_id}) or 0
                for seal in store.seals(symbol):
                    if start is None or seal["final_end"] >= start:  # a seal behind the range only limits the history
                        cut = seal["final_start"] - 1 - span
                        body["end"] = cut if body["end"] is None else min(cut, body["end"])
                end = body["end"]
        guard(symbol, start, gate.request_end(request.dataset_id, end), kind, unseal)
        return dict(body, kind=kind, script=str(path.resolve()), symbol=symbol,
                    history_from=gate.history_floor(symbol, start, unseal),
                    candles=str(store.candle_path(request.dataset_id).resolve()))

    def guard_request(request, what):
        guard(store.dataset(request.dataset_id)["symbol"], request.start,
              gate.request_end(request.dataset_id, request.end), what)

    @app.post("/api/indicators/{name}")
    def indicator(name: str, request: IndicatorRequest):
        path = scripts.find(folders["indicators"], name)
        return scripts.execute(job("indicator", path, request), script_timeout)

    @app.post("/api/strategies/check")
    def check_strategy(request: CheckRequest):
        """Syntax check plus light look-ahead warnings (private ctx access, negative shift)."""
        if request.source is not None:
            return scripts.check_source(request.source)
        if request.name is None:
            raise HTTPException(400, "Isi source atau name.")
        path = scripts.find(folders["strategies"], request.name)
        return scripts.check_source(path.read_text(encoding="utf-8"))

    def check_settings(request, path):
        if getattr(request, "decision_log", False):
            check_decision_log(request)
        bad = [key for key, value in request.config.items() if invalid_setting(key, value)]
        if bad:
            raise HTTPException(400, "Pengaturan tidak valid: %s" % ", ".join(bad))
        if request.research_mode == "strict" and not request.study_id:
            raise HTTPException(400, "Mode strict wajib memakai study_id.")

    def do_backtest(request, ctl):
        path = scripts.find(folders["strategies"], request.strategy)
        check_settings(request, path)
        ctl.progress(0, 1, "Backtest")
        result = run_backtest(request, path, ctl)
        ctl.progress(1, 1, "Backtest")
        return result

    @app.post("/api/backtests")
    def backtest(request: BacktestRequest):
        return do_backtest(request, NO_CONTROL)

    def check_decision_log(request):
        if not decisions.enabled():
            raise HTTPException(422, "Catatan keputusan dimatikan (DICKMOVE_DECISION_LOG=0).")
        if request.strategy != decisions.STRATEGY:
            raise HTTPException(422, "Catatan keputusan hanya tersedia untuk strategi %s." % decisions.STRATEGY)
        if request.research_mode != "explore" or request.study_id or request.part or request.overlay:
            raise HTTPException(422, "Catatan keputusan hanya untuk backtest tunggal mode explore, "
                                     "tanpa study, pembagian train/test, atau overlay.")

    def projects_on():
        if not projects.enabled():
            raise NotFound("Fitur Research Projects dimatikan (DICKMOVE_RESEARCH_PROJECTS=0).")

    def maybe_validate_project(project_id: Optional[str]):
        if project_id and projects.enabled():
            store.project(project_id)

    def maybe_attach(project_id: Optional[str], kind: str, item_id: str):
        if project_id and projects.enabled():
            store.attach_project_item(project_id, kind, item_id)

    def filter_by_project(items: list, kind: str, project_id: Optional[str], unassigned: bool) -> list:
        if not project_id and not unassigned:
            return items
        if not projects.enabled():
            return items
        if project_id and unassigned:
            raise BadRequest("Pilih salah satu: project_id atau unassigned.")
        if project_id:
            store.project(project_id)
            allowed = store.attached_item_ids(kind, project_id)
            return [item for item in items if item["id"] in allowed]
        taken = store.attached_item_ids(kind, None)
        return [item for item in items if item["id"] not in taken]

    def run_backtest(request, path, ctl=NO_CONTROL, unseal=None):
        store.candles(request.dataset_id, request.timeframe, request.day_tz, request.day_hour)  # validates
        maybe_validate_project(request.project_id)
        shot = snapshot.build(request, path, store.candle_path(request.dataset_id))
        if request.research_mode == "locked" and store.is_locked(snapshot.lock_key(shot)):
            raise HTTPException(409, "Mode locked: kombinasi strategi, dataset dan rentang ini sudah pernah dijalankan.")
        ctl.check()
        task = job("backtest", path, request, unseal)
        if request.decision_log:
            task["max_rows"] = decisions.MAX_ROWS
        result = scripts.execute(task, script_timeout, ctl.event)
        ctl.check()  # a cancelled run is never stored
        symbol = store.dataset(request.dataset_id)["symbol"]
        looked_from = gate.data_start(dict(result, start=request.start))
        guard(symbol, looked_from, gate.request_end(request.dataset_id, request.end),
              "backtest (dicek ulang sebelum disimpan)", unseal)  # a study may have appeared meanwhile
        summary = {"strategy": request.strategy, "symbol": symbol, "dataset_id": request.dataset_id,
                   "timeframe": request.timeframe, "day_tz": request.day_tz, "day_hour": request.day_hour,
                   "part": request.part, "split": request.split}
        for key in ("params", "config", "start", "end", "last", "metrics"):
            summary[key] = result[key]
        summary["higher_timeframes"] = result.get("higher_timeframes") or []
        summary["history_from"] = result.get("history_from")
        log = result.pop("decision_log", None)
        if log:
            guard(symbol, log["evidence_from"], log["evidence_to"], "catatan keputusan")
            summary["decision_log"] = {"rows": log["rows"]}
        run_id = store.add_run(dict(summary, snapshot=shot), result, log)
        if request.research_mode == "locked" and not store.claim_lock(snapshot.lock_key(shot), run_id):
            store.delete_run(run_id)  # lost a race with an identical locked run
            raise HTTPException(409, "Mode locked: kombinasi strategi, dataset dan rentang ini sudah pernah dijalankan.")
        if request.study_id:
            shot["trial_count"] = store.add_trial(request.study_id, snapshot.trial_key(shot), run_id)
            store.set_snapshot(run_id, shot)
        maybe_attach(request.project_id, "run", run_id)
        return store.run(run_id)

    @app.post("/api/backtests/sweep")
    def sweep(request: SweepRequest):
        return do_sweep(request, NO_CONTROL)

    def do_sweep(request, ctl):
        """Grid over one or two numeric parameters. Every cell is a normal backtest recorded as a trial of the study,
        so the study's trial count (and the DSR) grows by itself. Fails closed before running anything."""
        path = scripts.find(folders["strategies"], request.strategy)
        guard_request(request, "sweep")
        if request.study_id is None:
            raise HTTPException(400, "Sweep wajib memakai study_id: setiap kombinasi dicatat sebagai percobaan study.")
        if request.research_mode == "locked":
            raise HTTPException(409, "Mode locked hanya mengizinkan satu kali jalan; sweep tidak diizinkan.")
        names = [axis.param for axis in request.axes]
        if len(set(names)) != len(names):
            raise BadRequest("Parameter yang sama dipakai di dua sumbu.")
        declared = scripts.describe(path)["params"]
        axes = []
        for axis in request.axes:
            default = declared.get(axis.param)
            if isinstance(default, bool) or not isinstance(default, (int, float)):
                raise BadRequest("%s bukan parameter numerik strategi %s." % (axis.param, request.strategy))
            values = []
            for value in dict.fromkeys(axis.values):  # drop repeats, keep the order
                if isinstance(default, int):
                    if value != int(value):
                        raise BadRequest("%s adalah parameter bilangan bulat; %g tidak valid." % (axis.param, value))
                    value = int(value)
                values.append(value)
            axes.append({"param": axis.param, "values": values})
        grid_size = math.prod(len(axis["values"]) for axis in axes)
        if grid_size > MAX_SWEEP_COMBINATIONS:
            raise BadRequest("Grid terlalu besar: %d kombinasi, batas %d. Kecilkan jumlah nilai per sumbu."
                             % (grid_size, MAX_SWEEP_COMBINATIONS))
        shared = dict(dataset_id=request.dataset_id, strategy=request.strategy, timeframe=request.timeframe,
                      config=request.config, start=request.start, end=request.end, day_tz=request.day_tz,
                      day_hour=request.day_hour, research_mode=request.research_mode, study_id=request.study_id,
                      project_id=request.project_id)
        maybe_validate_project(request.project_id)
        check_settings(BacktestRequest(params=request.params, **shared), path)
        trials_before = store.trial_count(request.study_id)
        cells = []
        ctl.progress(0, grid_size, "Sweep")
        with scripts.batch_session():
            for combo in itertools.product(*(axis["values"] for axis in axes)):
                ctl.check()
                cell_params = {axis["param"]: value for axis, value in zip(axes, combo)}
                try:
                    result = run_backtest(BacktestRequest(params=dict(request.params, **cell_params), **shared),
                                          path, ctl)
                except (BadRequest, HTTPException) as error:
                    cells.append({"params": cell_params, "run_id": None, "metrics": None, "dsr": None, "psr": None,
                                  "error": str(getattr(error, "detail", error))})
                    ctl.progress(len(cells), grid_size, "Sweep")
                    continue
                times = [point["timestamp"] for point in result["equity"]]
                equity = [point["equity"] for point in result["equity"]]
                returns = validation.daily_returns(times, equity, float(result["config"]["capital"]))
                cells.append({"params": cell_params, "run_id": result["id"], "error": None, "returns": returns,
                              "metrics": {key: result["metrics"].get(key) for key in SWEEP_METRICS}})
                ctl.progress(len(cells), grid_size, "Sweep")
        n_trials = store.trial_count(request.study_id)
        for cell in cells:  # the DSR of every cell is judged against the whole study, not the trials so far
            returns = cell.pop("returns", None)
            if returns is not None:
                cell["psr"] = validation.probabilistic_sharpe_ratio(returns)
                cell["dsr"] = validation.deflated_sharpe_ratio(returns, max(1, n_trials))
        guard_request(request, "sweep (dicek ulang)")  # a seal may have appeared while the cells ran
        return validation.finite_safe({
            "study_id": request.study_id, "strategy": request.strategy, "research_mode": request.research_mode,
            "axes": axes, "grid_size": grid_size, "max_combinations": MAX_SWEEP_COMBINATIONS, "cells": cells,
            "failed": sum(1 for cell in cells if cell["error"]), "trials_before": trials_before, "n_trials": n_trials})

    @app.post("/api/backtests/multi-timeframe")
    def multi_timeframe(request: MultiTimeframeRequest):
        return do_multi_timeframe(request, NO_CONTROL)

    def _short_error(error) -> str:
        text = str(getattr(error, "detail", error)).strip()
        if "Traceback (most recent call last):" in text:
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            if lines:
                last = lines[-1]
                for prefix in ("ValueError: ", "RuntimeError: ", "KeyError: ", "TypeError: "):
                    if last.startswith(prefix):
                        return last[len(prefix):]
                return last
        return text

    def do_multi_timeframe(request, ctl):
        """Run one strategy across multiple timeframes sequentially; each valid timeframe is saved as a normal run."""
        path = scripts.find(folders["strategies"], request.strategy)
        symbol = store.dataset(request.dataset_id)["symbol"]
        guard_request(request, "multi-timeframe")
        check_day(request.day_tz, request.day_hour)
        if request.research_mode == "locked":
            raise HTTPException(409, "Mode locked hanya mengizinkan satu kali jalan; uji multi-timeframe tidak diizinkan.")
        check_settings(request, path)
        maybe_validate_project(request.project_id)
        trials_before = store.trial_count(request.study_id) if request.study_id else None
        rows = []
        total = len(request.timeframes)
        ctl.progress(0, total, "Multi-timeframe")
        with scripts.batch_session():
            for index, tf in enumerate(request.timeframes):
                ctl.check()
                ctl.progress(index, total, "Multi-timeframe (%s)" % tf)
                body = BacktestRequest(
                    dataset_id=request.dataset_id, strategy=request.strategy, timeframe=tf, params=request.params,
                    config=request.config, start=request.start, end=request.end, day_tz=request.day_tz,
                    day_hour=request.day_hour, research_mode=request.research_mode, study_id=request.study_id,
                    project_id=request.project_id,
                )
                try:
                    result = run_backtest(body, path, ctl)
                except (BadRequest, HTTPException) as error:
                    rows.append({
                        "timeframe": tf, "status": "error", "run_id": None, "higher_timeframes": [],
                        "return_pct": None, "sharpe": None, "max_drawdown": None, "max_drawdown_abs": None,
                        "profit_factor": None, "trades": None, "net_profit": None, "win_rate": None,
                        "error": _short_error(error),
                    })
                else:
                    m = result["metrics"]
                    rows.append({
                        "timeframe": tf, "status": "ok", "run_id": result["id"],
                        "higher_timeframes": result.get("higher_timeframes") or [],
                        "return_pct": m.get("total_return_percent"),
                        "sharpe": m.get("sharpe"),
                        "max_drawdown": m.get("max_drawdown_percent"),
                        "max_drawdown_abs": m.get("max_drawdown"),
                        "profit_factor": m.get("profit_factor"),
                        "trades": m.get("trades"),
                        "net_profit": m.get("net_profit"),
                        "win_rate": m.get("win_rate"),
                        "error": None,
                    })
                ctl.progress(index + 1, total, "Multi-timeframe (%s)" % tf)
        n_trials = store.trial_count(request.study_id) if request.study_id else None
        succeeded = sum(1 for row in rows if row["status"] == "ok")
        guard_request(request, "multi-timeframe (dicek ulang)")
        return validation.finite_safe({
            "strategy": request.strategy, "symbol": symbol, "dataset_id": request.dataset_id,
            "study_id": request.study_id, "research_mode": request.research_mode,
            "timeframes": list(request.timeframes), "trials_before": trials_before, "n_trials": n_trials,
            "succeeded": succeeded, "failed": len(rows) - succeeded, "rows": rows,
        })

    @app.post("/api/research/cost-sensitivity")
    def cost_sensitivity(request: CostSensitivityRequest):
        return do_cost_sensitivity(request, NO_CONTROL)

    def do_cost_sensitivity(request, ctl):
        """Replay a stored run with its costs scaled (and swap on/off). Refuses if strategy or dataset changed."""
        run = store.run(request.run_id)
        shot = run.get("snapshot")
        if not shot or run.get("kind") == "walk-forward":
            raise BadRequest("Run ini tidak punya snapshot yang bisa di-replay (jalankan ulang backtest biasa).")
        path = scripts.find(folders["strategies"], shot["strategy"]["name"])
        try:
            snapshot.verify(shot, path, store.candle_path(shot["dataset"]["id"]))
        except snapshot.SnapshotMismatch as error:
            raise HTTPException(409, str(error))
        base_config = dict(run["config"])
        has_swap = bool(base_config.get("swap_long") or base_config.get("swap_short"))
        scenarios = []
        swaps = [True, False] if request.swap_toggle and has_swap else [True]
        total = len(swaps) * len(request.multipliers)
        ctl.progress(0, total, "Sensitivitas biaya")
        with scripts.batch_session():
            for swap in swaps:
                for multiplier in request.multipliers:
                    ctl.check()
                    config = dict(base_config)
                    for key in COST_KEYS:
                        config[key] = base_config[key] * multiplier
                    if not swap:
                        config.update(swap_long=0.0, swap_short=0.0)
                    replay = BacktestRequest(dataset_id=shot["dataset"]["id"], strategy=shot["strategy"]["name"],
                                             config=config, **shot["request"])
                    result = scripts.execute(job("backtest", path, replay), script_timeout, ctl.event)
                    scenarios.append({"multiplier": multiplier, "swap": swap, "metrics": result["metrics"],
                                      "stop_outs": len(result.get("stop_outs", []))})
                    ctl.progress(len(scenarios), total, "Sensitivitas biaya")
        costs = {key: base_config[key] for key in COST_KEYS}
        main_line = [(s["multiplier"], s["metrics"]["net_profit"]) for s in scenarios if s["swap"]]
        guard_run(run, "sensitivitas biaya (dicek ulang)")
        return validation.finite_safe({
            "run_id": request.run_id, "costs": costs, "scenarios": scenarios,
            "break_even_multiplier": break_even(main_line) if any(costs.values()) else None})

    @app.post("/api/runs/{run_id}/validate")
    def validate_run(run_id: str, request: ValidateRequest = ValidateRequest()):
        """Monte Carlo permutation, bootstrap Sharpe CI, PSR and DSR for a stored run; kept in the run's metadata."""
        run = store.run(run_id)
        if "equity" not in run or run.get("kind") == "walk-forward":
            raise BadRequest("Hanya run backtest biasa yang bisa divalidasi.")
        guard_run(run, "validasi run")
        capital = float(run["config"]["capital"])
        times = [point["timestamp"] for point in run["equity"]]
        equity = [point["equity"] for point in run["equity"]]
        returns = validation.daily_returns(times, equity, capital)

        def section(compute):
            try:
                return compute()
            except ValueError as error:
                return {"error": str(error)}

        study = (run.get("snapshot") or {}).get("study_id")
        if request.n_trials is not None:
            n_trials, source = request.n_trials, "request"
        elif study and store.trial_count(study):
            n_trials, source = store.trial_count(study), "study"
        else:
            n_trials, source = 1, "default"
        result = validation.finite_safe({
            "n_trials": n_trials, "n_trials_source": source, "seed": request.seed, "daily_observations": len(returns),
            "monte_carlo": section(lambda: validation.monte_carlo_permutation(
                [t["pnl"] for t in run["trades"]], capital, request.n_simulations, request.seed)),
            "bootstrap": section(lambda: validation.bootstrap_sharpe_ci(
                validation.daily_equity(times, equity, capital), request.n_bootstrap, seed=request.seed)),
            "psr": validation.probabilistic_sharpe_ratio(returns),
            "dsr": validation.deflated_sharpe_ratio(returns, n_trials),
        })
        guard_run(run, "validasi run (dicek ulang sebelum disimpan)")  # a seal may have appeared meanwhile
        store.set_validation(run_id, result)
        return result

    @app.post("/api/portfolio/xray")
    def portfolio_xray_endpoint(request: XRayRequest):
        """Risk X-Ray and correlation regime of 2+ stored runs held together (daily MTM returns, inner join)."""
        if len(request.run_ids) < 2:
            raise BadRequest("Portfolio X-Ray butuh minimal 2 run.")
        if len(set(request.run_ids)) != len(request.run_ids):
            raise BadRequest("Run yang sama dipilih lebih dari sekali.")
        runs = [store.run(run_id) for run_id in request.run_ids]
        if any("equity" not in r or r.get("kind") == "walk-forward" for r in runs):
            raise BadRequest("Hanya run backtest biasa yang bisa dimasukkan ke portfolio.")
        for run in runs:
            guard_run(run, "Portfolio X-Ray")
        try:
            found = portfolio_xray.xray(runs, request.weights, request.regime_window)
        except ValueError as error:
            raise BadRequest(str(error))
        for run in runs:
            guard_run(run, "Portfolio X-Ray (dicek ulang)")
        return found

    @app.post("/api/backtests/walk-forward")
    def walk_forward(request: WalkForwardRequest):
        return do_walk_forward(request, NO_CONTROL)

    def do_walk_forward(request, ctl):
        """Purged walk-forward: every fold runs its train and its test window; one stored run holds all folds."""
        path = scripts.find(folders["strategies"], request.strategy)
        guard_request(request, "walk-forward")
        maybe_validate_project(request.project_id)
        bad = [key for key, value in request.config.items() if invalid_setting(key, value)]
        if bad:
            raise HTTPException(400, "Pengaturan tidak valid: %s" % ", ".join(bad))
        full = store.candles(request.dataset_id, request.timeframe, request.day_tz, request.day_hour)
        base_time = store.base(request.dataset_id)["time"]
        times = full["time"]
        low = 0 if request.start is None else int(np.searchsorted(times, request.start, side="left"))
        high = len(times) if request.end is None else int(np.searchsorted(times, request.end, side="right"))
        try:
            splits = validation.purged_walk_forward_splits(high - low, request.n_folds, request.train_ratio,
                                                           request.embargo_bars)
        except ValueError as error:
            raise BadRequest(str(error))

        folds, pnl, used, looked, floors = [], [], [], set(), []
        total = 2 * len(splits)
        ctl.progress(0, total, "Walk-forward")
        with scripts.batch_session():
            def window(first, last):
                """Run bars [first, last) of the range; the cutoff is the last base minute of the last bar."""
                first, last = low + first, low + last
                end = int(base_time[int(full["first"][last]) - 1]) if last < len(times) else int(base_time[-1])
                body = BacktestRequest(dataset_id=request.dataset_id, strategy=request.strategy, timeframe=request.timeframe,
                                       params=request.params, config=request.config, start=int(times[first]), end=end,
                                       day_tz=request.day_tz, day_hour=request.day_hour)
                ctl.check()
                return scripts.execute(job("backtest", path, body), script_timeout, ctl.event)

            for split in splits:
                fold = dict(split)
                for part in ("train", "test"):
                    result = window(split[part + "_start"], split[part + "_end"])
                    used.append(result["last"])
                    looked.update(result.get("higher_timeframes") or [])
                    floors.append(result.get("history_from"))
                    fold[part] = {name: result["metrics"].get(name) for name in WALK_FORWARD_FIELDS}
                    fold[part + "_start_time"] = int(times[low + split[part + "_start"]])
                    fold[part + "_end_time"] = int(times[low + split[part + "_end"] - 1])
                    if part == "test":
                        pnl.extend(t["pnl"] for t in result["trades"])
                    ctl.progress(2 * len(folds) + (1 if part == "train" else 2), total, "Walk-forward")
                folds.append(fold)
        wins, gains, losses = sum(p > 0 for p in pnl), sum(p for p in pnl if p > 0), -sum(p for p in pnl if p < 0)
        metrics = {"trades": len(pnl), "net_profit": float(sum(pnl)),
                   "win_rate": 100.0 * wins / len(pnl) if pnl else None,
                   "profit_factor": float(gains / losses) if losses else None,
                   "expectancy": float(sum(pnl) / len(pnl)) if pnl else None, "yearly": []}
        symbol = store.dataset(request.dataset_id)["symbol"]
        summary = {"kind": "walk-forward", "strategy": request.strategy, "symbol": symbol,
                   "dataset_id": request.dataset_id, "timeframe": request.timeframe, "day_tz": request.day_tz,
                   "day_hour": request.day_hour, "params": request.params, "config": request.config,
                   "start": int(times[low]), "end": int(times[high - 1]), "last": max(used), "metrics": metrics,
                   "higher_timeframes": sorted(looked), "history_from": None if None in floors else min(floors),
                   "n_folds": request.n_folds, "train_ratio": request.train_ratio,
                   "embargo_bars": request.embargo_bars}
        guard_request(request, "walk-forward (dicek ulang sebelum disimpan)")
        run_id = store.add_run(summary, {"folds": folds, "trades": [], "equity": [], "skipped_orders": 0})
        maybe_attach(request.project_id, "run", run_id)
        return store.run(run_id)

    @app.get("/api/runs/{run_id}/walk-forward.csv")
    def walk_forward_csv(run_id: str):
        run = store.run(run_id)
        if run.get("kind") != "walk-forward":
            raise NotFound("Run ini bukan walk-forward.")
        guard_run(run, "CSV walk-forward")
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(WALK_FORWARD_COLUMNS)
        for fold in run["folds"]:
            writer.writerow([fold[name] for name in WALK_FORWARD_COLUMNS[:5]]
                            + ["" if fold[part][name] is None else fold[part][name]
                               for part in ("train", "test") for name in WALK_FORWARD_FIELDS])
        return Response(out.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="walk-forward-%s.csv"' % run_id})

    def exportable(run_id: str) -> dict:
        run = store.run(run_id)
        if "equity" not in run or run.get("kind") == "walk-forward":
            raise BadRequest("Hanya run backtest biasa yang bisa diekspor; walk-forward punya CSV sendiri.")
        return guard_run(run, "data run")

    def download(body: str, media_type: str, name: str, ext: str, run_id: str, **headers):
        return Response(body, media_type=media_type, headers={
            "Content-Disposition": 'attachment; filename="%s-%s.%s"' % (name, run_id, ext), **headers})

    def history(run: dict) -> dict:
        """The base bars the run itself had: its trade positions count from the first of them."""
        return since(store.base(run["dataset_id"]), run.get("history_from"))

    def bounded(run: dict) -> dict:
        """What looks past a trade stops where the run's own data did."""
        return run if run.get("last") is not None else dict(run, last=gate.data_end(run))

    def diagnosable(run_id: str, htf: Optional[str], min_sample: int):
        if not diagnosis.tab_enabled():
            raise NotFound("Fitur Diagnosis dimatikan (DICKMOVE_DIAG_TAB=0).")
        run = gate.guard_look_back(exportable(run_id), "diagnosis")
        if capture.summary(run)["legacy"]:
            raise HTTPException(409, "Run ini dibuat sebelum data capture ada (tanpa ID, risiko awal, MFE/MAE): "
                                     "jalankan ulang backtest untuk memakai Diagnosis.")
        if htf is not None and htf not in TIMEFRAMES:
            raise BadRequest("Timeframe HTF tidak dikenal: %s" % htf)
        try:
            report = diagnosis.diagnose(run, history(run), htf, min_sample)
        except diagnosis.DatasetChanged as error:
            raise HTTPException(409, str(error))
        gate.guard_look_back(run, "diagnosis (dicek ulang)")
        return report

    @app.get("/api/runs/{run_id}/diagnosis")
    def run_diagnosis(run_id: str, htf: Optional[str] = None, min_sample: int = diagnosis.MIN_SAMPLE):
        """Trades of one run grouped by session, weekday, hour, direction, regime, volatility and HTF trend at entry."""
        return diagnosable(run_id, htf, min_sample)

    @app.get("/api/runs/{run_id}/diagnosis.csv")
    def run_diagnosis_csv(run_id: str, htf: Optional[str] = None, min_sample: int = diagnosis.MIN_SAMPLE):
        report = diagnosable(run_id, htf, min_sample)
        return download(export._csv(diagnosis.CSV_COLUMNS, diagnosis.csv_rows(report)), "text/csv", "diagnosis", "csv", run_id)

    def replayed(run_id: str, n: int, include_trail: bool):
        if not replay_sl.enabled():
            raise NotFound("Replay setelah SL dimatikan (DICKMOVE_DIAG_REPLAY=0).")
        run = exportable(run_id)
        if capture.summary(run)["legacy"]:
            raise HTTPException(409, "Run ini dibuat sebelum data capture ada: jalankan ulang backtest.")
        try:
            report = replay_sl.replay(bounded(run), history(run), n, include_trail)
        except ValueError as error:
            raise BadRequest(str(error))
        guard_run(run, "replay SL (dicek ulang)")
        return report

    @app.get("/api/runs/{run_id}/replay-sl")
    def run_replay_sl(run_id: str, n: int = replay_sl.DEFAULT_N, include_trail: bool = False):
        """Did price reach the original target within N candles after each stop-loss? Read-only."""
        return replayed(run_id, n, include_trail)

    @app.get("/api/runs/{run_id}/replay-sl.csv")
    def run_replay_sl_csv(run_id: str, n: int = replay_sl.DEFAULT_N, include_trail: bool = False):
        report = replayed(run_id, n, include_trail)
        return download(export._csv(replay_sl.CSV_COLUMNS, replay_sl.csv_rows(report)), "text/csv", "replay-sl", "csv", run_id)

    def entry_exit_run(run_id: str) -> dict:
        if not entry_exit.enabled():
            raise NotFound("Analisis entry/exit dimatikan (DICKMOVE_DIAG_ENTRYEXIT=0).")
        run = gate.guard_look_back(exportable(run_id), "entry/exit")
        if capture.summary(run)["legacy"]:
            raise HTTPException(409, "Run ini dibuat sebelum data capture ada: jalankan ulang backtest.")
        return run

    @app.get("/api/runs/{run_id}/entry-exit")
    def run_entry_exit(run_id: str, stress: bool = False):
        """Entry timing, SL/TP efficiency and the gross-to-net cost bridge; `stress` also replays the costs (cost-sensitivity)."""
        run = entry_exit_run(run_id)
        bridge = entry_exit.cost_bridge(run)
        report = {"version": entry_exit.VERSION, "run_id": run_id, "definitions": entry_exit.DEFINITIONS,
                  "timing": entry_exit.entry_timing(run, history(run)),
                  "efficiency": entry_exit.efficiency(run["trades"]), "cost_bridge": bridge}
        if stress:
            replay = do_cost_sensitivity(CostSensitivityRequest(run_id=run_id, multipliers=[0, 1]), NO_CONTROL)
            report["stress"] = entry_exit.stress_vs_bridge(bridge, replay)
        gate.guard_look_back(run, "entry/exit (dicek ulang)")
        return validation.finite_safe(report)

    def do_entry_variants(request, ctl):
        run = entry_exit_run(request.run_id)
        try:
            found = entry_exit.entry_variants(bounded(run), history(run), request.max_trades, ctl)
        except entry_exit.MissingCapture as error:
            raise HTTPException(409, str(error))
        gate.guard_look_back(run, "variasi entry (dicek ulang)")
        return found

    class VariantsBody(BaseModel):
        max_trades: int = Field(entry_exit.MAX_TRADES, ge=1, le=2000)

    @app.post("/api/runs/{run_id}/entry-variants")
    def run_entry_variants(run_id: str, body: VariantsBody = VariantsBody()):
        """What a later or better-priced entry would have done, simulated by the engine; the run is not changed."""
        return do_entry_variants(EntryVariantsRequest(run_id=run_id, max_trades=body.max_trades), NO_CONTROL)

    def experimental(run_id: str) -> dict:
        if not experiments.enabled():
            raise NotFound("Temuan dan eksperimen dimatikan (DICKMOVE_DIAG_EXPERIMENTS=0).")
        run = exportable(run_id)
        if capture.summary(run)["legacy"]:
            raise HTTPException(409, "Run ini dibuat sebelum data capture ada: jalankan ulang backtest.")
        return run

    @app.get("/api/runs/{run_id}/findings")
    def run_findings(run_id: str, seed: int = 42):
        """Rule based findings with evidence, sample size, uncertainty and a hypothesis; weak evidence gets no recommendation."""
        run = gate.guard_look_back(experimental(run_id), "temuan")
        base = history(run)
        try:
            report = diagnosis.diagnose(run, base)
        except diagnosis.DatasetChanged as error:
            raise HTTPException(409, str(error))
        found = validation.finite_safe(findings.build(
            run, report, replay_sl.replay(bounded(run), base), entry_exit.efficiency(run["trades"]), entry_exit.cost_bridge(run), seed))
        gate.guard_look_back(run, "temuan (dicek ulang)")
        return found

    def do_experiment(request, ctl):
        """One change against the baseline run, same data, range and costs. Every attempt is logged, failed ones included."""
        base_run = experimental(request.run_id)
        maybe_validate_project(request.project_id)
        shot = base_run.get("snapshot")
        record = {"run_id": request.run_id, "finding_id": request.finding_id, "hypothesis": request.hypothesis,
                  "seed": request.seed, "change": request.change, "status": None, "error": None, "comparison": None,
                  "baseline_run_id": request.run_id, "variant_run_id": None, "strategy": None, "dataset": None,
                  "config": None, "params": None, "request": None, "engine_version": base_run.get("engine_version")}
        if not shot:
            raise BadRequest("Run ini tidak punya snapshot yang bisa dipakai sebagai baseline.")
        record.update(strategy=shot["strategy"], dataset=shot["dataset"], config=shot["config"], request=shot["request"])
        try:
            change = experiments.validate_change(request.change, base_run.get("params") or {})
        except experiments.ChangeRejected as error:
            saved = store.add_experiment(dict(record, status="rejected", error=str(error)))
            maybe_attach(request.project_id, "experiment", saved["id"])
            raise HTTPException(400, str(error))
        path = scripts.find(folders["strategies"], shot["strategy"]["name"])
        try:
            snapshot.verify(shot, path, store.candle_path(shot["dataset"]["id"]))
        except snapshot.SnapshotMismatch as error:
            raise HTTPException(409, str(error))
        ctl.check()
        asked = dict(shot["request"])
        asked.pop("overlay", None)
        params = dict(asked["params"])
        overlay_spec = None
        if change["type"] == "param":
            params[change["name"]] = change["value"]
        else:
            overlay_spec = {"dimension": change["dimension"], "values": change["values"]}
        asked["params"] = params
        record.update(params=params, change=change)
        try:
            variant_request = BacktestRequest(dataset_id=shot["dataset"]["id"], strategy=shot["strategy"]["name"],
                                              config=shot["config"], overlay=overlay_spec, **asked)
            variant = run_backtest(variant_request, path, ctl)
        except (BadRequest, HTTPException) as error:
            if isinstance(error, HTTPException) and error.status_code in (403, 409):
                raise
            message = str(getattr(error, "detail", error))
            saved = store.add_experiment(dict(record, status="failed", error=message))
            maybe_attach(request.project_id, "experiment", saved["id"])
            return validation.finite_safe(saved)
        record.update(variant_run_id=variant["id"])
        comparison = experiments.compare(base_run, variant, request.seed)
        guard_run(base_run, "eksperimen (dicek ulang sebelum disimpan)")
        status = "no_signals" if comparison["no_signals"] else "succeeded"
        saved = store.add_experiment(dict(record, status=status, comparison=comparison))
        maybe_attach(request.project_id, "experiment", saved["id"])
        return validation.finite_safe(saved)

    @app.post("/api/experiments")
    def create_experiment(request: ExperimentRequest):
        return do_experiment(request, NO_CONTROL)

    @app.get("/api/experiments")
    def list_experiments(project_id: Optional[str] = None, unassigned: bool = False):
        if not experiments.enabled():
            raise NotFound("Temuan dan eksperimen dimatikan (DICKMOVE_DIAG_EXPERIMENTS=0).")
        items = filter_by_project(store.experiments(), "experiment", project_id, unassigned)
        return [gate.censor_experiment(item) for item in items]

    @app.get("/api/experiments/{experiment_id}")
    def get_experiment(experiment_id: str):
        if not experiments.enabled():
            raise NotFound("Temuan dan eksperimen dimatikan (DICKMOVE_DIAG_EXPERIMENTS=0).")
        record = store.experiment(experiment_id)
        if gate.experiment_sealed(record):
            raise HTTPException(403, "Periode final disegel: eksperimen ini ditolak.")
        return record

    @app.get("/api/runs/{run_id}/trades.csv")
    def trades_csv(run_id: str):
        """Every trade of the run (no row cap), with swap, commission and the close reason."""
        return download(export.trades_csv(exportable(run_id)), "text/csv", "trades", "csv", run_id)

    @app.get("/api/runs/{run_id}/equity.csv")
    def equity_csv(run_id: str):
        return download(export.equity_csv(exportable(run_id)), "text/csv", "equity", "csv", run_id)

    @app.get("/api/runs/{run_id}/export.json")
    def export_json(run_id: str):
        """The whole stored run as strict JSON (non-finite numbers become null)."""
        return download(export.run_json(exportable(run_id)), "application/json", "run", "json", run_id)

    @app.get("/api/runs/{run_id}/report.html")
    def report_html(run_id: str):
        """One self-contained HTML file: metrics, curves, drawdown episodes, validation and snapshot hashes."""
        return download(export.report_html(exportable(run_id)), "text/html; charset=utf-8", "report", "html", run_id,
                        **{"Content-Security-Policy": export.CSP, "X-Content-Type-Options": "nosniff"})


    # ---- selection studies (DIAGNOSIS 06): walk-forward selection, locked candidate, one sealed final evaluation

    def study_on():
        if not selection.enabled():
            raise NotFound("Seleksi kandidat dimatikan (DICKMOVE_DIAG_SELECTION=0).")

    def study_view(study: dict) -> dict:
        """The development ranking and the final result are kept apart: `final` exists only once it was evaluated."""
        view = {key: value for key, value in study.items() if key != "final"}
        if study["status"] == "final_evaluated":
            view["final"] = study.get("final")
        return gate.censor_study(view)

    def guard_development(study, what):
        guard(study["symbol"], gate.development_start(study), gate.development_end(study), what, unseal=study["id"])

    def study_dev_range(info, request, tf_ms):
        start = info["start"] if request.start is None else request.start
        end = info["end"] if request.end is None else request.end
        if start >= end:
            raise BadRequest("Rentang study kosong.")
        days = store.candles(request.dataset_id, "D1", request.day_tz, request.day_hour)["time"]
        try:
            final_start = selection.final_boundary(start, end, days, request.final_fraction)
        except selection.Rejected as error:
            raise BadRequest(str(error))
        times = store.candles(request.dataset_id, request.timeframe, request.day_tz, request.day_hour)["time"]
        low = int(np.searchsorted(times, start, side="left"))
        high = int(np.searchsorted(times + tf_ms, final_start, side="right"))
        return start, end, final_start, low, high

    @app.post("/api/selection")
    def create_study(request: StudyRequest):
        """Fix the criteria, seal the final period of the symbol, and record the study. Nothing runs yet."""
        study_on()
        maybe_validate_project(request.project_id)
        path = scripts.find(folders["strategies"], request.strategy)
        bad = [key for key, value in request.config.items() if invalid_setting(key, value)]
        if bad:
            raise HTTPException(400, "Pengaturan tidak valid: %s" % ", ".join(bad))
        declared = scripts.describe(path)["params"]
        for axis in request.axes:
            if axis.param not in declared:
                raise BadRequest("%s bukan parameter strategi %s." % (axis.param, request.strategy))
        info = store.dataset(request.dataset_id)
        try:
            axes = [{"param": a.param, "values": list(a.values)} for a in request.axes]
            grid = selection.candidates(axes)
            saved_at = int(time.time() * 1000)
            criteria = dict(selection.normalize_criteria(request.criteria), saved_at=saved_at)
        except selection.Rejected as error:
            raise BadRequest(str(error))
        tf_ms = TIMEFRAMES[request.timeframe] * 1000
        store.candles(request.dataset_id, request.timeframe, request.day_tz, request.day_hour)
        start, end, final_start, low, high = study_dev_range(info, request, tf_ms)
        try:
            folds = selection.fold_windows(high - low, request.n_folds, request.train_ratio, request.embargo_bars)
        except selection.Rejected as error:
            raise BadRequest(str(error))
        times = store.candles(request.dataset_id, request.timeframe, request.day_tz, request.day_hour)["time"]
        for fold in folds:
            for part in ("train", "test"):
                fold[part + "_start_time"] = int(times[low + fold[part + "_start"]])
                fold[part + "_end_time"] = int(times[low + fold[part + "_end"] - 1])
        symbol = info["symbol"]
        market = canonical_symbol(symbol)
        touched = [run["id"] for run in store.runs() if canonical_symbol(gate.symbol_or_none(run)) == market
                   and selection.intersects(gate.data_start(run), gate.data_end(run), final_start, end)]
        study = {"id": uuid.uuid4().hex[:12], "created": saved_at, "status": "created", "name": request.name,
                 "version": selection.VERSION, "symbol": symbol, "dataset_id": request.dataset_id,
                 "strategy": request.strategy, "timeframe": request.timeframe, "day_tz": request.day_tz,
                 "day_hour": request.day_hour, "params": request.params, "config": request.config, "axes": axes,
                 "candidates": grid, "criteria": criteria, "definitions": selection.DEFINITIONS,
                 "range": {"start": start, "end": end}, "development": {"start": start, "end": int(times[low + high - low - 1])},
                 "final_period": {"start": final_start, "end": end, "sealed": True, "fraction": request.final_fraction},
                 "dev_bars": {"low": low, "high": high}, "n_folds": request.n_folds, "train_ratio": request.train_ratio,
                 "embargo_bars": request.embargo_bars, "folds": folds,
                 "strategy_sha256": snapshot.file_sha256(path),
                 "dataset_sha256": snapshot.file_sha256(store.candle_path(request.dataset_id)),
                 "contamination": touched, "ranking": None, "overfitting": None, "locked": None, "final": None}
        def clear_of_the_lab():
            if any(seal["study_id"].startswith("lab:")
                   and selection.intersects(start, end, seal["final_start"], seal["final_end"])
                   for seal in store.seals(symbol)):
                raise HTTPException(409, "Rentang study menyentuh holdout Quant Lab pada %s; batasi end sebelum holdout."
                                    % symbol)

        if not store.add_study(study, {"symbol": symbol, "final_start": final_start, "final_end": end}, clear_of_the_lab):
            raise HTTPException(409, "Simbol %s sudah punya study dengan periode final yang masih disegel." % symbol)
        store.audit_add(study["id"], "created", {"symbol": symbol, "final_start": final_start, "final_end": end,
                                                 "candidates": len(grid), "contamination": touched})
        store.audit_add(study["id"], "criteria_saved", criteria)
        maybe_attach(request.project_id, "selection_study", study["id"])
        return study_view(study)

    def do_selection_run(request, ctl):
        """Every candidate on every train and test window of the development period (plus a stressed-cost test run)."""
        study_on()
        study = store.study(request.study_id)
        path = scripts.find(folders["strategies"], study["strategy"])
        if snapshot.file_sha256(path) != study["strategy_sha256"] or \
                snapshot.file_sha256(store.candle_path(study["dataset_id"])) != study["dataset_sha256"]:
            raise HTTPException(409, "Strategi atau dataset berubah sejak study dibuat; buat study baru.")
        if not store.transition(study["id"], ("created",), status="running"):
            raise HTTPException(409, "Study ini sudah dijalankan (status %s)." % store.study(study["id"])["status"])
        try:
            full = store.candles(study["dataset_id"], study["timeframe"], study["day_tz"], study["day_hour"])
            base_time = store.base(study["dataset_id"])["time"]
            times, low = full["time"], study["dev_bars"]["low"]
            final_start = study["final_period"]["start"]
            config = dict(DEFAULT_CONFIG, **study["config"])
            stressed = dict(config, **{key: config[key] * study["criteria"]["cost_multiplier"] for key in COST_KEYS})
            grid, folds = study["candidates"], study["folds"]
            total = 3 * len(grid) * len(folds)
            done = [0]
            ctl.progress(0, total, "Seleksi")

            matrix = [[{} for _ in grid] for _ in folds]
            looked, floors = set(), []
            # a coarse bar that reaches into the final period is left out, not asked for and refused
            last_minute = final_start - 1 - (gate._bar_span({"dataset_id": study["dataset_id"]}) or 0)
            with scripts.batch_session():
                def window(first, last, params, cfg):
                    first, last = low + first, low + last
                    end = int(base_time[int(full["first"][last]) - 1]) if last < len(times) else int(base_time[-1])
                    body = BacktestRequest(dataset_id=study["dataset_id"], strategy=study["strategy"],
                                           timeframe=study["timeframe"], params=params, config=cfg, start=int(times[first]),
                                           end=min(end, last_minute), day_tz=study["day_tz"], day_hour=study["day_hour"])
                    ctl.check()
                    result = scripts.execute(job("backtest", path, body), script_timeout, ctl.event)
                    looked.update(result.get("higher_timeframes") or [])
                    floors.append(result.get("history_from"))
                    done[0] += 1
                    ctl.progress(done[0], total, "Seleksi")
                    return {key: result["metrics"].get(key) for key in ("trades", "net_profit", "max_drawdown_percent")}

                for f, fold in enumerate(folds):
                    for part, span, cfg in (("train", "train", config), ("test", "test", config), ("test_cost", "test", stressed)):
                        for c, cand in enumerate(grid):
                            matrix[f][c][part] = window(
                                fold[span + "_start"], fold[span + "_end"],
                                dict(study["params"], **cand["params"]), cfg)
                        store.audit_add(study["id"], "window_run", {
                            "fold": f + 1, "part": part, "candidates": len(grid),
                            "start": fold[span + "_start_time"], "end": fold[span + "_end_time"]})
            outcome = validation.finite_safe(selection.evaluate(grid, matrix, study["criteria"]))
            outcome["overfitting"]["history"] = {"looked": bool(looked),
                                                 "from": None if None in floors else min(floors, default=None)}
        except BaseException as error:
            store.transition(study["id"], ("running",), status="created")
            store.audit_add(study["id"], "run_failed", {"error": str(getattr(error, "detail", error))})
            raise
        store.transition(study["id"], ("running",), status="ranked", ranking=outcome["ranking"],
                         overfitting=outcome["overfitting"], ranked_at=int(time.time() * 1000))
        store.audit_add(study["id"], "ranked", {"n_backtests": total, "best": outcome["ranking"][0]["index"]})
        return study_view(store.study(study["id"]))

    @app.post("/api/selection/{study_id}/run")
    def run_study(study_id: str):
        return do_selection_run(StudyRunRequest(study_id=study_id), NO_CONTROL)

    @app.get("/api/selection")
    def list_studies(project_id: Optional[str] = None, unassigned: bool = False):
        study_on()
        return [study_view(study) for study in filter_by_project(store.studies(), "selection_study", project_id, unassigned)]

    @app.get("/api/selection/{study_id}")
    def get_study(study_id: str):
        study_on()
        return study_view(store.study(study_id))

    @app.get("/api/selection/{study_id}/audit")
    def study_audit(study_id: str):
        study_on()
        return gate.censor_audit(store.study(study_id), store.audit(study_id))

    @app.post("/api/selection/{study_id}/lock")
    def lock_study(study_id: str, body: LockRequest):
        """Fix one candidate for the final evaluation. Only from `ranked`; it can never be changed afterwards."""
        study_on()
        study = store.study(study_id)
        rows = {row["index"]: row for row in study["ranking"] or []}
        if study["status"] != "ranked":
            raise HTTPException(409, "Kandidat hanya bisa dikunci dari status ranked (sekarang %s)." % study["status"])
        guard_development(study, "kunci kandidat")  # even a refusal here would speak of the ranking
        if body.candidate not in rows:
            raise BadRequest("Kandidat %d tidak ada." % body.candidate)
        if not rows[body.candidate]["eligible"]:
            raise BadRequest("Kandidat %d tidak memenuhi syarat (%s)." % (body.candidate, rows[body.candidate]["reason"]))
        path = scripts.find(folders["strategies"], study["strategy"])
        if snapshot.file_sha256(path) != study["strategy_sha256"] or \
                snapshot.file_sha256(store.candle_path(study["dataset_id"])) != study["dataset_sha256"]:
            raise HTTPException(409, "Strategi atau dataset berubah sejak study dibuat.")
        locked = {"candidate": body.candidate, "params": dict(study["params"], **study["candidates"][body.candidate]["params"]),
                  "at": int(time.time() * 1000), "strategy_sha256": study["strategy_sha256"],
                  "dataset_sha256": study["dataset_sha256"], "final_period": study["final_period"]}
        if not store.transition(study_id, ("ranked",), status="locked", locked=locked):
            raise HTTPException(409, "Study ini sudah dikunci.")
        store.audit_add(study_id, "locked", {"candidate": body.candidate, "params": locked["params"]})
        return study_view(store.study(study_id))

    @app.post("/api/selection/{study_id}/evaluate-final")
    def evaluate_final(study_id: str):
        """The single evaluation of the locked candidate on the sealed final period. The claim is used even if the run fails."""
        study_on()
        study = store.study(study_id)
        if study["status"] != "locked":
            raise HTTPException(409, "Evaluasi final hanya dari status locked (sekarang %s)." % study["status"])
        locked = study["locked"]
        path = scripts.find(folders["strategies"], study["strategy"])
        if snapshot.file_sha256(path) != locked["strategy_sha256"] or \
                snapshot.file_sha256(store.candle_path(study["dataset_id"])) != locked["dataset_sha256"]:
            raise HTTPException(409, "Strategi atau dataset berubah sejak dikunci; klaim evaluasi tidak dipakai.")
        period = study["final_period"]
        # another seal (a lab holdout) may cover the period: refuse before the one-time claim is spent
        guard(study["symbol"], period["start"], period["end"], "evaluasi final", unseal=study_id)
        guard_development(study, "evaluasi final")  # its answer compares with the development figures
        if not store.claim_final(study_id):
            raise HTTPException(409, "Evaluasi final study ini sudah diklaim; hanya boleh sekali.")
        store.audit_add(study_id, "final_claimed", {"candidate": locked["candidate"]})
        final = {"candidate": locked["candidate"], "params": locked["params"], "start": period["start"], "end": period["end"]}
        try:
            request = BacktestRequest(dataset_id=study["dataset_id"], strategy=study["strategy"], timeframe=study["timeframe"],
                                      params=locked["params"], config=study["config"], start=period["start"], end=period["end"],
                                      day_tz=study["day_tz"], day_hour=study["day_hour"], research_mode="locked")
            result = run_backtest(request, path, NO_CONTROL, unseal=study_id)
            row = next(r for r in study["ranking"] if r["index"] == locked["candidate"])
            exp = selection.expectancy(result["metrics"])
            final.update(status="ok", run_id=result["id"], metrics=result["metrics"], expectancy=exp,
                         development_expectancy=row["expectancy"],
                         gap=None if exp is None or row["expectancy"] is None else exp - row["expectancy"])
        except (BadRequest, HTTPException) as error:
            final.update(status="failed", error=str(getattr(error, "detail", error)))
        store.transition(study_id, ("locked",), status="final_evaluated", final=validation.finite_safe(final))
        store.release_seal(study_id)  # the period is read now: the seal has done its job
        store.audit_add(study_id, "final_evaluated", {"status": final["status"], "run_id": final.get("run_id")})
        return study_view(store.study(study_id))

    runners.update({"backtest": do_backtest, "walk-forward": do_walk_forward, "sweep": do_sweep,
                    "cost-sensitivity": do_cost_sensitivity, "multi-timeframe": do_multi_timeframe,
                    "entry-variants": do_entry_variants, "experiment": do_experiment,
                    "selection": do_selection_run, **lab_api.register(app, store, guard)})
    job_models = {"backtest": BacktestRequest, "walk-forward": WalkForwardRequest, "sweep": SweepRequest,
                  "cost-sensitivity": CostSensitivityRequest, "multi-timeframe": MultiTimeframeRequest,
                  "entry-variants": EntryVariantsRequest, "experiment": ExperimentRequest,
                  "selection": StudyRunRequest, "lab": lab_api.RunRequest,
                  "lab-plan": lab_api.PlanRunRequest,
                  "lab-study": lab_api.StudyJobRequest}

    def look_back(dataset_id, symbol, start, unseal=None):
        """How far back a run that begins at `start` would look, asked before it is made."""
        return gate.look_back_start({"dataset_id": dataset_id,
                                     "history_from": gate.history_floor(symbol, start, unseal)})

    def job_scope(kind, body):
        """[symbol, start, end] a job computes from, for the kinds whose result is kept inline. None: the result is a
        stored run (checked through it) or only names what was made (lab kinds, read again through the seals)."""
        try:
            if kind in ("sweep", "multi-timeframe"):
                symbol = store.dataset(body.dataset_id)["symbol"]
                return [symbol, look_back(body.dataset_id, symbol, body.start), gate.request_end(body.dataset_id, body.end)]
            if kind in ("cost-sensitivity", "entry-variants", "experiment"):
                run = store.run(body.run_id)
                symbol = gate.symbol_of(run)
                first = gate.look_back_start(run) if kind == "entry-variants" else gate.data_start(run)
                if kind == "experiment":  # the variant may look back where the baseline did not
                    behind = look_back(run["dataset_id"], symbol, run.get("start"))
                    first = None if None in (first, behind) else min(first, behind)
                return [symbol, first, gate.data_end(run)]
            if kind == "selection":
                study = store.study(body.study_id)
                behind = look_back(study["dataset_id"], study["symbol"], study["development"]["start"], study["id"])
                return [study["symbol"], behind, gate.development_end(study)]
        except NotFound:
            return None  # the job will fail for the same reason
        return None

    def release(job, value):
        """Refuse a finished job's result when what it was computed from is sealed now."""
        if job["kind"] in jobs.run_backed:
            guard_run(value, "hasil job %s" % job["kind"])
        elif job.get("scope"):
            unseal = value.get("id") if job["kind"] == "selection" else None
            guard(*job["scope"], "hasil job %s" % job["kind"], unseal)
            if isinstance(value, dict) and value.get("run_id"):  # computed from a run that may be closed by itself
                gate.guard_choice({"id": value["run_id"]}, "hasil job %s" % job["kind"])
        return value

    @app.post("/api/jobs", status_code=202)
    def create_job(request: JobRequest):
        """Run one of the heavy endpoints in the background; poll /api/jobs/{id}, fetch /result, or cancel."""
        body = job_models[request.kind].model_validate(request.request)
        if getattr(body, "decision_log", False):
            check_decision_log(body)
        sources = app.state.lab_jobs[0](request.kind, body)
        return shown_job(jobs.submit(request.kind, body, job_scope(request.kind, body), sources))

    def shown_job(view):
        return app.state.lab_jobs[1](view, jobs.get(view["id"]).get("sources"))

    @app.get("/api/jobs")
    def list_jobs():
        return [shown_job(view) for view in jobs.list()]

    @app.get("/api/jobs/{job_id}")
    def job_status(job_id: str):
        return shown_job(jobs.view(jobs.get(job_id)))

    @app.get("/api/jobs/{job_id}/result")
    def job_result(job_id: str):
        return release(jobs.get(job_id), jobs.result(job_id))

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        jobs.cancel(job_id)
        with store.seal_lock():  # the answer may repeat an error message: judged and written before any later seal
            out = JSONResponse(jsonable_encoder(shown_job(jobs.view(jobs.get(job_id)))))
            body_is_final()
        return out

    @app.get("/api/backtests")
    def backtests(project_id: Optional[str] = None, unassigned: bool = False):
        return [gate.censor_run(run) for run in filter_by_project(store.runs(), "run", project_id, unassigned)]

    def decision_rows(run_id, as_of_ms):
        if not decisions.enabled():
            raise NotFound("Catatan keputusan dimatikan (DICKMOVE_DECISION_LOG=0).")
        run = guard_run(store.run(run_id), "catatan keputusan")
        stored = store.decision_log(run_id)
        if not stored or stored[0]["version"] != decisions.VERSION:
            raise HTTPException(409, "Catatan keputusan tidak tersedia untuk run ini.")
        meta, data = stored
        symbol = run.get("symbol") or store.dataset(run["dataset_id"])["symbol"]
        guard(symbol, meta["evidence_from"], meta["evidence_to"], "catatan keputusan")
        return run, decisions.view(decisions.decode(data), as_of_ms)

    @app.get("/api/runs/{run_id}/decisions")
    def decision_list(run_id: str, after: int = -1, limit: int = Query(200, ge=1, le=500),
                      code: Optional[Literal[decisions.CODES[1:]]] = None,
                      side: Optional[Literal["long", "short"]] = None, as_of_ms: Optional[int] = None):
        run, rows = decision_rows(run_id, as_of_ms)
        return decisions.page(rows, run["trades"], after, limit, code, side)

    @app.get("/api/runs/{run_id}/decisions/summary")
    def decision_summary(run_id: str, as_of_ms: Optional[int] = None):
        return decisions.summary(decision_rows(run_id, as_of_ms)[1])

    @app.get("/api/backtests/{run_id}")
    def backtest_run(run_id: str):
        return guard_run(store.run(run_id), "data run")

    @app.delete("/api/backtests/{run_id}")
    def delete_backtest(run_id: str):
        store.delete_run(run_id)
        return {"deleted": run_id}

    # ---- research projects (RESEARCH-PROJECTS 01)

    @app.post("/api/projects")
    def create_project(request: ProjectCreateRequest):
        projects_on()
        project = projects.new_project(request.name, request.thesis, request.goal, request.status)
        store.add_project(project)
        return dict(project, counts=projects.compact_counts(store, project["id"]))

    @app.get("/api/projects")
    def list_projects(status: Optional[str] = None, q: Optional[str] = None):
        projects_on()
        if status is not None and status != "":
            projects.validate_status(status)
        else:
            status = None
        return [dict(p, counts=projects.compact_counts(store, p["id"])) for p in store.projects(status=status, q=q)]

    @app.get("/api/projects/{project_id}")
    def get_project(project_id: str):
        projects_on()
        project = store.project(project_id)
        summary = projects.summarize_project(project, store)
        return dict(project, counts=summary["counts"], summary=summary)

    @app.get("/api/projects/{project_id}/summary")
    def get_project_summary(project_id: str):
        projects_on()
        project = store.project(project_id)
        return projects.summarize_project(project, store)

    @app.patch("/api/projects/{project_id}")
    def patch_project(project_id: str, request: ProjectUpdateRequest):
        projects_on()
        current = store.project(project_id)
        changes = {key: getattr(request, key) for key in request.model_fields_set}
        updated = projects.apply_patch(current, changes)
        store.update_project(project_id, updated)
        return dict(updated, counts=projects.compact_counts(store, project_id))

    @app.delete("/api/projects/{project_id}")
    def delete_project(project_id: str):
        projects_on()
        store.delete_project(project_id)
        return {"deleted": project_id}

    @app.post("/api/projects/{project_id}/items")
    def attach_project_item(project_id: str, request: ProjectAttachRequest):
        projects_on()
        store.project(project_id)
        kind = projects.validate_kind(request.kind)
        if kind == "run":
            if store.run_meta(request.item_id) is None:
                raise NotFound("Run tidak ditemukan.")
        elif kind == "experiment":
            if store.experiment_optional(request.item_id) is None:
                raise NotFound("Eksperimen tidak ditemukan.")
        elif kind == "selection_study":
            if store.study_optional(request.item_id) is None:
                raise NotFound("Study seleksi tidak ditemukan.")
        return store.attach_project_item(project_id, kind, request.item_id)

    @app.delete("/api/projects/{project_id}/items/{kind}/{item_id}")
    def detach_project_item(project_id: str, kind: str, item_id: str):
        projects_on()
        clean_kind = projects.validate_kind(kind)
        detached = store.detach_project_item(project_id, clean_kind, item_id)
        return {"detached": detached, "project_id": project_id, "item_kind": clean_kind, "item_id": item_id}

    # ---- dated hypothesis notes, immutable revisions, diff & project exports (RESEARCH-PROJECTS 02)

    @app.get("/api/projects/{project_id}/hypotheses")
    def list_hypotheses(project_id: str):
        projects_on()
        return store.hypotheses(project_id)

    @app.post("/api/projects/{project_id}/hypotheses")
    def create_hypothesis(project_id: str, request: HypothesisCreateRequest):
        projects_on()
        store.project(project_id)
        note, rev1 = projects.new_hypothesis(
            project_id, request.title, request.body, request.change_note,
            request.linked_run_id, request.linked_experiment_id,
        )
        return store.add_hypothesis(project_id, note, rev1)

    @app.get("/api/projects/{project_id}/hypotheses/{note_id}/revisions")
    def list_hypothesis_revisions(project_id: str, note_id: str):
        projects_on()
        note = store.hypothesis(project_id, note_id)
        return {"hypothesis": note, "revisions": store.hypothesis_revisions(project_id, note_id)}

    @app.get("/api/projects/{project_id}/hypotheses/{note_id}/revisions/{rev}")
    def get_hypothesis_revision(project_id: str, note_id: str, rev: int):
        projects_on()
        if rev < 1:
            raise BadRequest("Nomor revisi minimal 1.")
        return store.hypothesis_revision(project_id, note_id, rev)

    @app.post("/api/projects/{project_id}/hypotheses/{note_id}/revisions")
    def create_hypothesis_revision(project_id: str, note_id: str, request: HypothesisRevisionRequest):
        projects_on()
        body = projects.clean_hypothesis_body(request.body)
        change_note = projects.clean_change_note(request.change_note)
        linked_run = projects.clean_optional_ref(request.linked_run_id, "linked_run_id")
        linked_exp = projects.clean_optional_ref(request.linked_experiment_id, "linked_experiment_id")
        return store.add_hypothesis_revision(project_id, note_id, body, change_note, linked_run, linked_exp)

    @app.get("/api/projects/{project_id}/hypotheses/{note_id}/diff")
    def diff_hypothesis_revisions(project_id: str, note_id: str, from_rev: int, to_rev: int):
        projects_on()
        if from_rev < 1 or to_rev < 1:
            raise BadRequest("Nomor revisi minimal 1.")
        note = store.hypothesis(project_id, note_id)
        rev_a = store.hypothesis_revision(project_id, note_id, from_rev)
        rev_b = store.hypothesis_revision(project_id, note_id, to_rev)
        return projects.diff_revisions(note, rev_a, rev_b)

    @app.get("/api/projects/{project_id}/export.md")
    def export_project_markdown(project_id: str, include_diff: bool = False):
        projects_on()
        project = store.project(project_id)
        payload = projects.build_export_payload(project, store)
        body = export.project_markdown(payload, include_diff=include_diff)
        return Response(body, media_type="text/markdown; charset=utf-8", headers={
            "Content-Disposition": 'attachment; filename="project-%s.md"' % project_id,
            "X-Content-Type-Options": "nosniff",
        })

    @app.get("/api/projects/{project_id}/export.json")
    def export_project_json(project_id: str):
        projects_on()
        project = store.project(project_id)
        payload = projects.build_export_payload(project, store)
        return Response(export.project_json(payload), media_type="application/json", headers={
            "Content-Disposition": 'attachment; filename="project-%s.json"' % project_id,
            "X-Content-Type-Options": "nosniff",
        })

    paper_api.register(app, Path(data_dir) / "paper", gate.sealed, store.seal_lock, body_is_final)

    if web_dir and Path(web_dir).is_dir():
        app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="web")
    return app
