"""The single source of timeframe candles, shared by chart, replay and backtest."""
from typing import Dict, Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from . import rust_bridge

TIMEFRAMES = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400, "W1": 604800}
FIELDS = ("time", "open", "high", "low", "close", "volume")
HOUR = 3_600_000
DAY = 24 * HOUR
# W1 opens on Sunday at the day boundary (17:00 New York): the Friday close and the Sunday reopen bracket the trading
# week. 1970-01-01 was a Thursday, so the first Sunday is day 3 of the epoch.
WEEK_ANCHOR = 3 * DAY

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


def _opens(keys, size: int, anchor: int, day_tz: str, day_hour: int):
    """UTC open (ms) of the local-time candle number `keys`, with the offset in force at the boundary itself."""
    opens = pd.DatetimeIndex((keys * size + anchor + day_hour * HOUR).astype("datetime64[ms]"))
    opens = opens.tz_localize(day_tz, ambiguous=np.ones(len(opens), dtype=bool), nonexistent="shift_forward")
    return opens.tz_convert("UTC").tz_localize(None).to_numpy().astype("datetime64[ms]").astype("int64")


def aggregate(base: Bars, timeframe: str, day_tz: str = "America/New_York", day_hour: int = 17) -> Bars:
    """Aggregate base bars. Adds `first` (index of the first base bar of every candle) and `end` (the moment the
    candle's period is over, exclusive; it does not depend on the data). Gaps stay gaps."""
    native = rust_bridge.get_native("aggregate")
    if native is not None:
        if timeframe not in TIMEFRAMES:
            raise KeyError(timeframe)
        if not len(base["time"]):
            empty = {field: base[field][:0] for field in FIELDS}
            empty["first"] = np.array([], dtype="int64")
            empty["end"] = np.array([], dtype="int64")
            return empty
        try:
            return native.aggregate_bars(
                np.ascontiguousarray(base["time"], dtype=np.int64),
                np.ascontiguousarray(base["open"], dtype=np.float64),
                np.ascontiguousarray(base["high"], dtype=np.float64),
                np.ascontiguousarray(base["low"], dtype=np.float64),
                np.ascontiguousarray(base["close"], dtype=np.float64),
                np.ascontiguousarray(base["volume"], dtype=np.float64),
                timeframe, day_tz, int(day_hour),
            )
        except ValueError as error:
            raise BadRequest(str(error)) from error
    return _py_aggregate(base, timeframe, day_tz, day_hour)


def _py_aggregate(base: Bars, timeframe: str, day_tz: str = "America/New_York", day_hour: int = 17) -> Bars:
    """Python reference implementation of `aggregate`."""
    seconds = TIMEFRAMES[timeframe]
    times = base["time"]
    if not len(times):
        empty = {field: base[field][:0] for field in FIELDS}
        empty["first"] = np.array([], dtype="int64")
        empty["end"] = np.array([], dtype="int64")
        return empty
    size = seconds * 1000
    if seconds <= 3600:
        keys = times // size
        first = np.flatnonzero(np.r_[True, keys[1:] != keys[:-1]])
        starts = keys[first] * size
        ends = starts + size
    else:
        # H4, D1 and W1 are anchored to the trading day boundary in local time (follows DST).
        local = pd.DatetimeIndex(times.astype("datetime64[ms]")).tz_localize("UTC").tz_convert(day_tz)
        local = local.tz_localize(None).to_numpy().astype("datetime64[ms]").astype("int64")
        anchor = WEEK_ANCHOR if seconds >= TIMEFRAMES["W1"] else 0
        keys = (local - day_hour * HOUR - anchor) // size
        first = np.flatnonzero(np.r_[True, keys[1:] != keys[:-1]])
        # The offset in force at the boundary itself, which may differ from the one at the first bar.
        starts = _opens(keys[first], size, anchor, day_tz, day_hour)
        ends = _opens(keys[first] + 1, size, anchor, day_tz, day_hour)
    last = np.r_[first[1:], len(times)] - 1
    return {
        "time": starts,
        "open": base["open"][first],
        "high": np.maximum.reduceat(base["high"], first),
        "low": np.minimum.reduceat(base["low"], first),
        "close": base["close"][last],
        "volume": np.add.reduceat(base["volume"], first),
        "first": first,
        "end": ends,
    }


def truncated(base: Bars, full: Bars, until: Optional[int], timeframe: str, day_tz: str, day_hour: int) -> Bars:
    """Candles as they looked when the base bar at `until` was the newest one (replay)."""
    if until is None:
        return full
    native = rust_bridge.get_native("aggregate")
    if native is not None:
        base_time = np.ascontiguousarray(base["time"], dtype=np.int64)
        count = int(np.searchsorted(base_time, until, side="right"))
        if count == len(base_time):
            return full
        if count == 0:
            return {key: value[:0] for key, value in full.items()}
        try:
            return native.truncated_bars(
                base_time,
                np.ascontiguousarray(base["open"], dtype=np.float64),
                np.ascontiguousarray(base["high"], dtype=np.float64),
                np.ascontiguousarray(base["low"], dtype=np.float64),
                np.ascontiguousarray(base["close"], dtype=np.float64),
                np.ascontiguousarray(base["volume"], dtype=np.float64),
                np.ascontiguousarray(full["time"], dtype=np.int64),
                np.ascontiguousarray(full["open"], dtype=np.float64),
                np.ascontiguousarray(full["high"], dtype=np.float64),
                np.ascontiguousarray(full["low"], dtype=np.float64),
                np.ascontiguousarray(full["close"], dtype=np.float64),
                np.ascontiguousarray(full["volume"], dtype=np.float64),
                np.ascontiguousarray(full["first"], dtype=np.int64),
                np.ascontiguousarray(full["end"], dtype=np.int64),
                int(until), timeframe, day_tz, int(day_hour),
            )
        except ValueError as error:
            raise BadRequest(str(error)) from error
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
