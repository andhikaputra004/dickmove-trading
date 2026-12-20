"""HTTP API of the local trading research app."""
import json
import re
from pathlib import Path
from typing import Any, List, Literal, Optional
from urllib.parse import urlsplit

import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import importer, scripts
from .aggregate import BadRequest, to_candles, truncated
from .backtest import DEFAULT_CONFIG, TEXT_CONFIG
from .storage import NotFound, Store

LOOPBACK = ["127.0.0.1", "localhost", "testserver"]
DAY_TZ = "America/New_York"
DAY_HOUR = 17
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
    app = FastAPI(title="Trading research")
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

    @app.post("/api/backtests")
    def backtest(request: BacktestRequest):
        path = scripts.find(folders["strategies"], request.strategy)
        bad = [key for key, value in request.config.items() if invalid_setting(key, value)]
        if bad:
            raise HTTPException(400, "Pengaturan tidak valid: %s" % ", ".join(bad))
        result = scripts.execute(job("backtest", path, request), script_timeout)
        symbol = store.dataset(request.dataset_id)["symbol"]
        summary = {"strategy": request.strategy, "symbol": symbol, "dataset_id": request.dataset_id,
                   "timeframe": request.timeframe, "day_tz": request.day_tz, "day_hour": request.day_hour,
                   "part": request.part, "split": request.split}
        for key in ("params", "config", "start", "end", "metrics"):
            summary[key] = result[key]
        run_id = store.add_run(summary, result)
        return store.run(run_id)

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
