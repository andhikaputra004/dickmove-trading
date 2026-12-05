"""The single source of timeframe candles, shared by chart, replay and backtest."""
from typing import Dict, Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

TIMEFRAMES = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}
FIELDS = ("time", "open", "high", "low", "close", "volume")
HOUR = 3_600_000

Bars = Dict[str, np.ndarray]


class BadRequest(ValueError):
    pass


def check_day(day_tz: str, day_hour: int):
    try:
        ZoneInfo(day_tz)
    except Exception:
        raise BadRequest("Zona waktu batas hari tidak dikenal: %s" % day_tz)
    if not 0 <= day_hour <= 23:
        raise BadRequest("Jam batas hari harus 0-23.")


def aggregate(base: Bars, timeframe: str, day_tz: str = "America/New_York", day_hour: int = 17) -> Bars:
    """Aggregate base bars. Adds `first`: index of the first base bar of every candle. Gaps stay gaps."""
    seconds = TIMEFRAMES[timeframe]
    times = base["time"]
    if not len(times):
        empty = {field: base[field][:0] for field in FIELDS}
        empty["first"] = np.array([], dtype="int64")
        return empty
    size = seconds * 1000
    if seconds <= 3600:
        keys = times // size
        first = np.flatnonzero(np.r_[True, keys[1:] != keys[:-1]])
        starts = keys[first] * size
    else:
        # H4 and D1 are anchored to the trading day boundary in local time (follows DST).
        local = pd.DatetimeIndex(times.astype("datetime64[ms]")).tz_localize("UTC").tz_convert(day_tz)
        local = local.tz_localize(None).to_numpy().astype("datetime64[ms]").astype("int64")
        keys = (local - day_hour * HOUR) // size
        first = np.flatnonzero(np.r_[True, keys[1:] != keys[:-1]])
        # The offset in force at the boundary itself, which may differ from the one at the first bar.
        opens = pd.DatetimeIndex((keys[first] * size + day_hour * HOUR).astype("datetime64[ms]"))
        opens = opens.tz_localize(day_tz, ambiguous=np.ones(len(opens), dtype=bool), nonexistent="shift_forward")
        starts = opens.tz_convert("UTC").tz_localize(None).to_numpy().astype("datetime64[ms]").astype("int64")
    last = np.r_[first[1:], len(times)] - 1
    return {
        "time": starts,
        "open": base["open"][first],
        "high": np.maximum.reduceat(base["high"], first),
        "low": np.minimum.reduceat(base["low"], first),
        "close": base["close"][last],
        "volume": np.add.reduceat(base["volume"], first),
        "first": first,
    }


def truncated(base: Bars, full: Bars, until: Optional[int], timeframe: str, day_tz: str, day_hour: int) -> Bars:
    """Candles as they looked when the base bar at `until` was the newest one (replay)."""
    if until is None:
        return full
    count = int(np.searchsorted(base["time"], until, side="right"))
    if count == len(base["time"]):
        return full
    if count == 0:
        return {key: value[:0] for key, value in full.items()}
    current = int(np.searchsorted(full["first"], count - 1, side="right")) - 1
    start = int(full["first"][current])
    partial = aggregate({field: base[field][start:count] for field in FIELDS}, timeframe, day_tz, day_hour)
    partial["first"] = partial["first"] + start
    return {key: np.concatenate([full[key][:current], partial[key]]) for key in full}


def to_candles(bars: Bars, start: int, stop: int) -> list:
    columns = [bars[field][start:stop].tolist() for field in FIELDS]
    names = ("timestamp",) + FIELDS[1:]
    return [dict(zip(names, row)) for row in zip(*columns)]
