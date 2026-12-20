"""Market-structure checks on clean M1 bars: scheduled gaps vs feed outages, session close offset, bad ticks."""
import numpy as np
import pandas as pd

from . import rust_bridge

MINUTE = 60_000
HOUR = 3_600_000
NY = "America/New_York"
OUTAGE_MINUTES = 60          # a gap this long outside a session break is a feed outage
BAD_TICK_RANGE = 0.03        # (high - low) / open
BAD_TICK_BODY = 0.003        # |close - open| / open: the bar returned fully
LIMIT = 50                   # anomalies listed in a report


def _step(times) -> int:
    diffs = np.diff(times)
    if not len(diffs):
        return MINUTE
    values, counts = np.unique(diffs, return_counts=True)
    return int(values[counts.argmax()])


def _ny_17(day_utc_ms: np.ndarray) -> np.ndarray:
    """17:00 New York of the New York calendar day of each timestamp, as UTC epoch ms."""
    local = pd.DatetimeIndex(day_utc_ms.astype("datetime64[ms]")).tz_localize("UTC").tz_convert(NY)
    five = local.normalize() + pd.Timedelta(hours=17)
    return five.tz_convert("UTC").tz_localize(None).to_numpy().astype("datetime64[ms]").astype("int64")


def _offset_hours(actual: np.ndarray, expected: np.ndarray) -> int:
    return int(round(float(np.median(actual - expected)) / HOUR))


def friday_close(times, step=None):
    """Median end of the last bar before each weekend vs 17:00 New York (UTC). None without a full weekend."""
    native = rust_bridge.get_native("importer")
    if native is not None:
        return native.market_friday_close(
            np.ascontiguousarray(times, dtype=np.int64), None if step is None else int(step)
        )
    times = np.asarray(times, dtype="int64")
    step = step or _step(times)
    if len(times) < 2:
        return None
    breaks = np.flatnonzero(np.diff(times) >= 24 * HOUR)
    last = times[breaks] + step
    friday = pd.DatetimeIndex(times[breaks].astype("datetime64[ms]")).dayofweek == 4
    last = last[friday]
    if not len(last):
        return None
    expected = _ny_17(last - 1)
    hours = (last % (24 * HOUR)) / HOUR
    exp_hours = (expected % (24 * HOUR)) / HOUR
    return {"weeks": int(len(last)), "hour_utc": round(float(np.median(hours)), 2),
            "expected_utc": round(float(np.median(exp_hours)), 2),
            "offset_hours": _offset_hours(last, expected)}


def rollover(times, step=None):
    """Most common daily break (Mon-Thu, 2-120 min) as a UTC hour, with its New York offset. None if the feed has none."""
    native = rust_bridge.get_native("importer")
    if native is not None:
        return native.market_rollover(
            np.ascontiguousarray(times, dtype=np.int64), None if step is None else int(step)
        )
    times = np.asarray(times, dtype="int64")
    step = step or _step(times)
    if len(times) < 2:
        return None
    steps = np.diff(times)
    at = np.flatnonzero((steps >= 2 * step) & (steps <= 120 * MINUTE))
    if not len(at):
        return None
    start = times[at] + step
    weekday = pd.DatetimeIndex(start.astype("datetime64[ms]")).dayofweek
    start = start[(weekday <= 3) | (weekday == 6)]
    if not len(start):
        return None
    minute = (start % (24 * HOUR)) // MINUTE
    values, counts = np.unique(minute, return_counts=True)
    top = values[counts.argmax()]
    if counts.max() < max(3, len(start) // 2):
        return None
    chosen = start[minute == top]
    return {"count": int(len(chosen)), "hour_utc": round(float(top) / 60, 2),
            "offset_hours": _offset_hours(chosen, _ny_17(chosen - 1))}


def market_gaps(times, step=None) -> dict:
    """Split gaps into scheduled (weekend, daily rollover), feed outages (>= 60 min) and minor holes."""
    native = rust_bridge.get_native("importer")
    if native is not None:
        return native.market_gaps_rs(
            np.ascontiguousarray(times, dtype=np.int64), None if step is None else int(step)
        )
    times = np.asarray(times, dtype="int64")
    step = step or _step(times)
    empty = {"count": 0, "minutes": 0}
    result = {"scheduled": dict(empty, weekend=0, rollover=0), "outages": dict(empty, largest=[]), "minor": dict(empty)}
    if len(times) < 2:
        return result
    steps = np.diff(times)
    at = np.flatnonzero(steps > step)
    if not len(at):
        return result
    begin, end = times[at] + step, times[at + 1]
    minutes = ((steps[at] // step - 1) * step) // MINUTE
    # a gap that spans a UTC Saturday midday is a weekend (epoch day 0 was a Thursday)
    day = begin // (24 * HOUR)
    saturday_noon = (day + (5 - (day + 3) % 7) % 7) * 24 * HOUR + 12 * HOUR
    weekend = (begin <= saturday_noon) & (end > saturday_noon)
    local = pd.DatetimeIndex(begin.astype("datetime64[ms]")).tz_localize("UTC").tz_convert(NY)
    near_five = np.abs((local.hour * 60 + local.minute).to_numpy() - 17 * 60) <= 5
    daily = ~weekend & near_five & (steps[at] <= 120 * MINUTE) & (local.dayofweek.to_numpy() <= 4)
    outage = ~weekend & ~daily & (minutes >= OUTAGE_MINUTES)
    minor = ~(weekend | daily | outage)
    result["scheduled"].update(count=int((weekend | daily).sum()), minutes=int(minutes[weekend | daily].sum()),
                               weekend=int(weekend.sum()), rollover=int(daily.sum()))
    order = np.flatnonzero(outage)
    order = order[np.argsort(minutes[order])[::-1][:10]]
    result["outages"].update(count=int(outage.sum()), minutes=int(minutes[outage].sum()),
                             largest=[{"from": int(begin[i] - step), "to": int(end[i]), "missing": int(minutes[i])}
                                      for i in order])
    result["minor"].update(count=int(minor.sum()), minutes=int(minutes[minor].sum()))
    return result


def bad_ticks(bars: pd.DataFrame) -> list:
    """M1 bars with a huge range that closed back at the open on thin volume, between calm neighbours."""
    native = rust_bridge.get_native("importer")
    if native is not None:
        return native.market_bad_ticks(
            np.ascontiguousarray(bars["time"].to_numpy(), dtype=np.int64),
            np.ascontiguousarray(bars["open"].to_numpy(), dtype=np.float64),
            np.ascontiguousarray(bars["high"].to_numpy(), dtype=np.float64),
            np.ascontiguousarray(bars["low"].to_numpy(), dtype=np.float64),
            np.ascontiguousarray(bars["close"].to_numpy(), dtype=np.float64),
            np.ascontiguousarray(bars["volume"].to_numpy(), dtype=np.float64),
        )
    o = bars["open"].to_numpy()
    h, l, c = bars["high"].to_numpy(), bars["low"].to_numpy(), bars["close"].to_numpy()
    volume = bars["volume"].to_numpy()
    times = bars["time"].to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        wide = (h - l) / o > BAD_TICK_RANGE
        flat = np.abs(c - o) / o < BAD_TICK_BODY
    typical = pd.Series(volume).rolling(21, center=True, min_periods=1).median().to_numpy()
    thin = volume <= 0.5 * typical
    hit = wide & flat & thin
    found = []
    for i in np.flatnonzero(hit):
        before = i == 0 or abs(c[i - 1] - o[i]) / o[i] < BAD_TICK_BODY
        after = i == len(o) - 1 or abs(o[i + 1] - c[i]) / o[i] < BAD_TICK_BODY
        if before and after:
            found.append({"kind": "bad_tick", "time": int(times[i]), "high": float(h[i]), "low": float(l[i]),
                          "open": float(o[i]), "close": float(c[i]), "volume": float(volume[i]),
                          "message": "Bar M1 melonjak %.1f%% lalu kembali penuh dengan volume tipis; kemungkinan bad tick."
                                     % (100 * (h[i] - l[i]) / o[i])})
    return found


def offset_warning(close, roll):
    """A readable warning when the session close or rollover is not at 17:00 New York."""
    for name, found in (("jam tutup Jumat", close), ("rollover harian", roll)):
        if found and found["offset_hours"] != 0:
            hour = found["hour_utc"]
            return {"kind": "offset", "offset_hours": found["offset_hours"],
                    "message": "%s sekitar %02d:%02d UTC, berbeda %+d jam dari 17:00 New York; periksa zona waktu file."
                               % (name.capitalize(), int(hour), round((hour % 1) * 60), found["offset_hours"])}
    return None
