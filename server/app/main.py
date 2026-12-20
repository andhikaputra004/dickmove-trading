"""HTTP API of the local trading research app."""
import csv
import io
import itertools
import json
import math
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, List, Literal, Optional
from urllib.parse import urlsplit

import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import capture, diagnosis, entry_exit, experiments, export, findings, importer, portfolio_xray, replay_sl, scripts, snapshot, validation
from .jobs import JobManager
from .aggregate import TIMEFRAMES, BadRequest, check_day, to_candles, truncated
from .backtest import DEFAULT_CONFIG, TEXT_CONFIG
from .control import NO_CONTROL
from .storage import NotFound, Store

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


class JobRequest(BaseModel):
    kind: Literal["backtest", "walk-forward", "sweep", "cost-sensitivity", "multi-timeframe", "entry-variants", "experiment"]
    request: dict

    @model_validator(mode="after")
    def valid_body(self):
        models = {"backtest": BacktestRequest, "walk-forward": WalkForwardRequest, "sweep": SweepRequest,
                  "cost-sensitivity": CostSensitivityRequest, "multi-timeframe": MultiTimeframeRequest,
                  "entry-variants": EntryVariantsRequest, "experiment": ExperimentRequest}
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

    for error, status in ((NotFound, 404), (BadRequest, 400), (importer.ImportFailed, 400)):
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
        return store.add_dataset(symbol, bars, report)

    @app.get("/api/datasets")
    def datasets():
        return store.datasets()

    @app.delete("/api/datasets/{dataset_id}")
    def delete_dataset(dataset_id: str):
        store.delete_dataset(dataset_id)
        return {"deleted": dataset_id}

    @app.get("/api/datasets/{dataset_id}/candles")
    def candles(dataset_id: str, timeframe: str, limit: int = 1000, before: Optional[int] = None,
                until: Optional[int] = None, after: Optional[int] = None, since: Optional[int] = None,
                day_tz: str = DAY_TZ, day_hour: int = DAY_HOUR):
        full = store.candles(dataset_id, timeframe, day_tz, day_hour)
        bars = truncated(store.base(dataset_id), full, until, timeframe, day_tz, day_hour)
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

    def job(kind, path, request):
        store.candles(request.dataset_id, request.timeframe, request.day_tz, request.day_hour)  # validates
        return dict(request.model_dump(), kind=kind, script=str(path.resolve()),
                    symbol=store.dataset(request.dataset_id)["symbol"],
                    candles=str(store.candle_path(request.dataset_id).resolve()))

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

    def run_backtest(request, path, ctl=NO_CONTROL):
        store.candles(request.dataset_id, request.timeframe, request.day_tz, request.day_hour)  # validates
        shot = snapshot.build(request, path, store.candle_path(request.dataset_id))
        if request.research_mode == "locked" and store.is_locked(snapshot.lock_key(shot)):
            raise HTTPException(409, "Mode locked: kombinasi strategi, dataset dan rentang ini sudah pernah dijalankan.")
        ctl.check()
        result = scripts.execute(job("backtest", path, request), script_timeout, ctl.event)
        ctl.check()  # a cancelled run is never stored
        symbol = store.dataset(request.dataset_id)["symbol"]
        summary = {"strategy": request.strategy, "symbol": symbol, "dataset_id": request.dataset_id,
                   "timeframe": request.timeframe, "day_tz": request.day_tz, "day_hour": request.day_hour,
                   "part": request.part, "split": request.split}
        for key in ("params", "config", "start", "end", "metrics"):
            summary[key] = result[key]
        summary["higher_timeframes"] = result.get("higher_timeframes") or []
        run_id = store.add_run(dict(summary, snapshot=shot), result)
        if request.research_mode == "locked" and not store.claim_lock(snapshot.lock_key(shot), run_id):
            store.delete_run(run_id)  # lost a race with an identical locked run
            raise HTTPException(409, "Mode locked: kombinasi strategi, dataset dan rentang ini sudah pernah dijalankan.")
        if request.study_id:
            shot["trial_count"] = store.add_trial(request.study_id, snapshot.trial_key(shot), run_id)
            store.set_snapshot(run_id, shot)
        return store.run(run_id)

    @app.post("/api/backtests/sweep")
    def sweep(request: SweepRequest):
        return do_sweep(request, NO_CONTROL)

    def do_sweep(request, ctl):
        """Grid over one or two numeric parameters. Every cell is a normal backtest recorded as a trial of the study,
        so the study's trial count (and the DSR) grows by itself. Fails closed before running anything."""
        path = scripts.find(folders["strategies"], request.strategy)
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
                      day_hour=request.day_hour, research_mode=request.research_mode, study_id=request.study_id)
        check_settings(BacktestRequest(params=request.params, **shared), path)
        trials_before = store.trial_count(request.study_id)
        cells = []
        ctl.progress(0, grid_size, "Sweep")
        for combo in itertools.product(*(axis["values"] for axis in axes)):
            ctl.check()
            cell_params = {axis["param"]: value for axis, value in zip(axes, combo)}
            try:
                result = run_backtest(BacktestRequest(params=dict(request.params, **cell_params), **shared), path, ctl)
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
        check_day(request.day_tz, request.day_hour)
        if request.research_mode == "locked":
            raise HTTPException(409, "Mode locked hanya mengizinkan satu kali jalan; uji multi-timeframe tidak diizinkan.")
        check_settings(request, path)
        trials_before = store.trial_count(request.study_id) if request.study_id else None
        rows = []
        total = len(request.timeframes)
        ctl.progress(0, total, "Multi-timeframe")
        for index, tf in enumerate(request.timeframes):
            ctl.check()
            ctl.progress(index, total, "Multi-timeframe (%s)" % tf)
            body = BacktestRequest(
                dataset_id=request.dataset_id, strategy=request.strategy, timeframe=tf, params=request.params,
                config=request.config, start=request.start, end=request.end, day_tz=request.day_tz,
                day_hour=request.day_hour, research_mode=request.research_mode, study_id=request.study_id,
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
        return validation.finite_safe({
            "run_id": request.run_id, "costs": costs, "scenarios": scenarios,
            "break_even_multiplier": break_even(main_line) if any(costs.values()) else None})

    @app.post("/api/runs/{run_id}/validate")
    def validate_run(run_id: str, request: ValidateRequest = ValidateRequest()):
        """Monte Carlo permutation, bootstrap Sharpe CI, PSR and DSR for a stored run; kept in the run's metadata."""
        run = store.run(run_id)
        if "equity" not in run or run.get("kind") == "walk-forward":
            raise BadRequest("Hanya run backtest biasa yang bisa divalidasi.")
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
        try:
            return portfolio_xray.xray(runs, request.weights, request.regime_window)
        except ValueError as error:
            raise BadRequest(str(error))

    @app.post("/api/backtests/walk-forward")
    def walk_forward(request: WalkForwardRequest):
        return do_walk_forward(request, NO_CONTROL)

    def do_walk_forward(request, ctl):
        """Purged walk-forward: every fold runs its train and its test window; one stored run holds all folds."""
        path = scripts.find(folders["strategies"], request.strategy)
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

        def window(first, last):
            """Run bars [first, last) of the range; the cutoff is the last base minute of the last bar."""
            first, last = low + first, low + last
            end = int(base_time[int(full["first"][last]) - 1]) if last < len(times) else int(base_time[-1])
            body = BacktestRequest(dataset_id=request.dataset_id, strategy=request.strategy, timeframe=request.timeframe,
                                   params=request.params, config=request.config, start=int(times[first]), end=end,
                                   day_tz=request.day_tz, day_hour=request.day_hour)
            ctl.check()
            return scripts.execute(job("backtest", path, body), script_timeout, ctl.event)

        folds, pnl = [], []
        total = 2 * len(splits)
        ctl.progress(0, total, "Walk-forward")
        for split in splits:
            fold = dict(split)
            for part in ("train", "test"):
                result = window(split[part + "_start"], split[part + "_end"])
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
                   "start": int(times[low]), "end": int(times[high - 1]), "metrics": metrics,
                   "n_folds": request.n_folds, "train_ratio": request.train_ratio,
                   "embargo_bars": request.embargo_bars}
        run_id = store.add_run(summary, {"folds": folds, "trades": [], "equity": [], "skipped_orders": 0})
        return store.run(run_id)

    @app.get("/api/runs/{run_id}/walk-forward.csv")
    def walk_forward_csv(run_id: str):
        run = store.run(run_id)
        if run.get("kind") != "walk-forward":
            raise NotFound("Run ini bukan walk-forward.")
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
        return run

    def download(body: str, media_type: str, name: str, ext: str, run_id: str, **headers):
        return Response(body, media_type=media_type, headers={
            "Content-Disposition": 'attachment; filename="%s-%s.%s"' % (name, run_id, ext), **headers})

    def diagnosable(run_id: str, htf: Optional[str], min_sample: int):
        if not diagnosis.tab_enabled():
            raise NotFound("Fitur Diagnosis dimatikan (DICKMOVE_DIAG_TAB=0).")
        run = exportable(run_id)
        if capture.summary(run)["legacy"]:
            raise HTTPException(409, "Run ini dibuat sebelum data capture ada (tanpa ID, risiko awal, MFE/MAE): "
                                     "jalankan ulang backtest untuk memakai Diagnosis.")
        if htf is not None and htf not in TIMEFRAMES:
            raise BadRequest("Timeframe HTF tidak dikenal: %s" % htf)
        try:
            return diagnosis.diagnose(run, store.base(run["dataset_id"]), htf, min_sample)
        except diagnosis.DatasetChanged as error:
            raise HTTPException(409, str(error))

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
            return replay_sl.replay(run, store.base(run["dataset_id"]), n, include_trail)
        except ValueError as error:
            raise BadRequest(str(error))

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
        run = exportable(run_id)
        if capture.summary(run)["legacy"]:
            raise HTTPException(409, "Run ini dibuat sebelum data capture ada: jalankan ulang backtest.")
        return run

    @app.get("/api/runs/{run_id}/entry-exit")
    def run_entry_exit(run_id: str, stress: bool = False):
        """Entry timing, SL/TP efficiency and the gross-to-net cost bridge; `stress` also replays the costs (cost-sensitivity)."""
        run = entry_exit_run(run_id)
        bridge = entry_exit.cost_bridge(run)
        report = {"version": entry_exit.VERSION, "run_id": run_id, "definitions": entry_exit.DEFINITIONS,
                  "timing": entry_exit.entry_timing(run, store.base(run["dataset_id"])),
                  "efficiency": entry_exit.efficiency(run["trades"]), "cost_bridge": bridge}
        if stress:
            replay = do_cost_sensitivity(CostSensitivityRequest(run_id=run_id, multipliers=[0, 1]), NO_CONTROL)
            report["stress"] = entry_exit.stress_vs_bridge(bridge, replay)
        return validation.finite_safe(report)

    def do_entry_variants(request, ctl):
        run = entry_exit_run(request.run_id)
        try:
            return entry_exit.entry_variants(run, store.base(run["dataset_id"]), request.max_trades, ctl)
        except entry_exit.MissingCapture as error:
            raise HTTPException(409, str(error))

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
        run = experimental(run_id)
        base = store.base(run["dataset_id"])
        try:
            report = diagnosis.diagnose(run, base)
        except diagnosis.DatasetChanged as error:
            raise HTTPException(409, str(error))
        return validation.finite_safe(findings.build(
            run, report, replay_sl.replay(run, base), entry_exit.efficiency(run["trades"]), entry_exit.cost_bridge(run), seed))

    def do_experiment(request, ctl):
        """One change against the baseline run, same data, range and costs. Every attempt is logged, failed ones included."""
        base_run = experimental(request.run_id)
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
            store.add_experiment(dict(record, status="rejected", error=str(error)))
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
            if isinstance(error, HTTPException) and error.status_code == 409:
                raise
            message = str(getattr(error, "detail", error))
            return validation.finite_safe(store.add_experiment(dict(record, status="failed", error=message)))
        record.update(variant_run_id=variant["id"])
        comparison = experiments.compare(base_run, variant, request.seed)
        status = "no_signals" if comparison["no_signals"] else "succeeded"
        return validation.finite_safe(store.add_experiment(dict(record, status=status, comparison=comparison)))

    @app.post("/api/experiments")
    def create_experiment(request: ExperimentRequest):
        return do_experiment(request, NO_CONTROL)

    @app.get("/api/experiments")
    def list_experiments():
        if not experiments.enabled():
            raise NotFound("Temuan dan eksperimen dimatikan (DICKMOVE_DIAG_EXPERIMENTS=0).")
        return store.experiments()

    @app.get("/api/experiments/{experiment_id}")
    def get_experiment(experiment_id: str):
        if not experiments.enabled():
            raise NotFound("Temuan dan eksperimen dimatikan (DICKMOVE_DIAG_EXPERIMENTS=0).")
        return store.experiment(experiment_id)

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

    runners.update({"backtest": do_backtest, "walk-forward": do_walk_forward, "sweep": do_sweep,
                    "cost-sensitivity": do_cost_sensitivity, "multi-timeframe": do_multi_timeframe,
                    "entry-variants": do_entry_variants, "experiment": do_experiment})
    job_models = {"backtest": BacktestRequest, "walk-forward": WalkForwardRequest, "sweep": SweepRequest,
                  "cost-sensitivity": CostSensitivityRequest, "multi-timeframe": MultiTimeframeRequest,
                  "entry-variants": EntryVariantsRequest, "experiment": ExperimentRequest}

    @app.post("/api/jobs", status_code=202)
    def create_job(request: JobRequest):
        """Run one of the heavy endpoints in the background; poll /api/jobs/{id}, fetch /result, or cancel."""
        model = job_models[request.kind]
        return jobs.submit(request.kind, model.model_validate(request.request))

    @app.get("/api/jobs")
    def list_jobs():
        return jobs.list()

    @app.get("/api/jobs/{job_id}")
    def job_status(job_id: str):
        return jobs.view(jobs.get(job_id))

    @app.get("/api/jobs/{job_id}/result")
    def job_result(job_id: str):
        return jobs.result(job_id)

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        return jobs.cancel(job_id)

    @app.get("/api/backtests")
    def backtests():
        return store.runs()

    @app.get("/api/backtests/{run_id}")
    def backtest_run(run_id: str):
        return store.run(run_id)

    @app.delete("/api/backtests/{run_id}")
    def delete_backtest(run_id: str):
        store.delete_run(run_id)
        return {"deleted": run_id}

    if web_dir and Path(web_dir).is_dir():
        app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="web")
    return app
