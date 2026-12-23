"""H1 sweep opportunities with their M15 pivot and BOS, as one pure function of closed candles.

`detect` sees arrays only, so it can be tested by changing everything after a time t: whatever was known at t must
stay the same. Both lab arms read the same list, which is what makes them one population. The Python code here is the
reference; `dickmove_core::lab::detect` is the same algorithm (compared in the tests).
"""
import os
from dataclasses import astuple, dataclass

import numpy as np

from .. import rust_bridge

VERSION = 1  # part of every opportunity id and of the engine hash of an attempt
STATUSES = ("accepted", "two_sided", "h4_unknown", "h4_neutral", "against_h4", "no_pivot", "locked_out", "unavailable")
BOS = ("none", "bos", "no_bos", "invalidated", "censored", "gap")
KEYS = ("h1_index", "i0", "direction", "status", "level", "wick", "htf_end", "htf_high", "htf_low", "pivot_index",
        "pivot_price", "bos", "bos_index")


@dataclass(frozen=True)
class Params:
    lookback_h1: int = 20   # H1 candles that define the swept level
    pivot_wing: int = 2     # strictly higher / lower than this many M15 bars on each side
    pivot_window: int = 40  # M15 bars before the sweep hour that may hold the pivot
    wait_bars: int = 8      # BOS must close within M15 bars 1..wait_bars after the sweep
    lockout_bars: int = 24  # no new setup this long after an accepted one


def native():
    """The Rust kernel, or None (built without it, or switched off like the rest of the native engine)."""
    module = rust_bridge.get_native()
    return module if module is not None and hasattr(module, "lab_detect") else None


def detect(m15, h1, h4, segment, params=Params(), first=0, last=None, backend=None):
    """Every H1 sweep whose decision bar `i0` lies in [first, last), oldest first.

    `segment[i]` is the unbroken stretch of data M15 bar i belongs to: nothing (level, context, pivot, wait) crosses a
    break. `i0` is the M15 bar that closes together with the H1 sweep; the lockout starts over at `first`."""
    count = len(m15["time"])
    last = count if last is None else min(last, count)
    if backend is None:
        backend = "rust" if native() is not None else "python"
    if not count or not len(h1["time"]) or not len(h4["time"]):
        return []
    if backend == "rust":
        return _detect_rust(m15, h1, h4, segment, params, first, last)
    return _detect_python(m15, h1, h4, segment, params, first, last)


def _record(*values):
    return {key: None if value != value else value for key, value in zip(KEYS, values)}  # NaN (no price) -> None


def _detect_rust(m15, h1, h4, segment, params, first, last):
    def ints(a):
        return np.ascontiguousarray(a, dtype=np.int64)

    def floats(a):
        return np.ascontiguousarray(a, dtype=np.float64)

    columns = native().lab_detect(
        ints(m15["time"]), ints(m15["end"]), floats(m15["high"]), floats(m15["low"]), floats(m15["close"]),
        ints(h1["time"]), ints(h1["end"]), floats(h1["high"]), floats(h1["low"]), floats(h1["close"]),
        ints(h4["time"]), ints(h4["end"]), floats(h4["high"]), floats(h4["low"]),
        ints(segment), list(astuple(params)), int(first), int(last))
    out = []
    for row in zip(*(columns[key].tolist() for key in KEYS)):
        record = _record(*row)
        record["status"], record["bos"] = STATUSES[record["status"]], BOS[record["bos"]]
        out.append(record)
    return out


def _detect_python(m15, h1, h4, segment, params, first, last):
    time, end = np.asarray(m15["time"]), np.asarray(m15["end"])
    high, low, close = (np.asarray(m15[k]).tolist() for k in ("high", "low", "close"))
    seg = np.asarray(segment).tolist()
    h1_high, h1_low, h1_close = (np.asarray(h1[k]).tolist() for k in ("high", "low", "close"))
    h4_high, h4_low = (np.asarray(h4[k]).tolist() for k in ("high", "low"))
    count = len(time)
    # segment of a higher candle = segment of its first M15 bar
    h1_seg = [seg[min(i, count - 1)] for i in np.searchsorted(time, h1["time"]).tolist()]
    h4_seg = [seg[min(i, count - 1)] for i in np.searchsorted(time, h4["time"]).tolist()]
    h1_first = np.searchsorted(time, h1["time"]).tolist()
    decisions = (np.searchsorted(end, h1["end"], side="right") - 1).tolist()
    contexts = (np.searchsorted(h4["end"], h1["end"], side="right") - 1).tolist()
    look, wing = params.lookback_h1, params.pivot_wing
    out, accepted = [], None
    for k in range(look, len(h1_high)):
        i0 = decisions[k]
        if i0 < first or i0 >= last or h1_seg[k - look] != h1_seg[k]:
            continue
        floor, ceiling = min(h1_low[k - look:k]), max(h1_high[k - look:k])
        long = h1_low[k] < floor and h1_close[k] > floor
        short = h1_high[k] > ceiling and h1_close[k] < ceiling
        if not long and not short:
            continue
        direction = 0 if long and short else 1 if long else -1
        level = floor if direction == 1 else ceiling if direction == -1 else np.nan
        wick = h1_low[k] if direction == 1 else h1_high[k] if direction == -1 else np.nan
        j = contexts[k]
        htf_end = int(h4["end"][j]) if j >= 0 else -1
        htf_high = h4_high[j] if j >= 0 else np.nan
        htf_low = h4_low[j] if j >= 0 else np.nan
        pivot_index, pivot_price, bos, bos_index = -1, np.nan, "none", -1
        if direction == 0:
            status = "two_sided"
        elif int(end[i0]) != int(h1["end"][k]) or seg[i0] != h1_seg[k]:
            status = "unavailable"
        elif j < 1 or h4_seg[j - 1] != h1_seg[k] or h4_seg[j] != h1_seg[k]:
            status = "h4_unknown"
        else:
            up = h4_high[j] > h4_high[j - 1] and h4_low[j] > h4_low[j - 1]
            down = h4_high[j] < h4_high[j - 1] and h4_low[j] < h4_low[j - 1]
            if not up and not down:
                status = "h4_neutral"
            elif (1 if up else -1) != direction:
                status = "against_h4"
            elif accepted is not None and i0 - accepted <= params.lockout_bars:
                status = "locked_out"
            else:
                status = "no_pivot"
                start = h1_first[k]
                series = high if direction == 1 else low
                # the newest pivot whose right-hand bars all closed before the sweep hour began
                for p in range(start - wing - 1, max(start - params.pivot_window, wing) - 1, -1):
                    if seg[p - wing] != h1_seg[k]:
                        break
                    value = series[p] * direction
                    if all(value > series[p + d] * direction for d in range(-wing, wing + 1) if d):
                        status, pivot_index, pivot_price = "accepted", p, series[p]
                        break
        if status == "accepted":
            accepted = i0
            bos = "no_bos"
            for i in range(i0 + 1, i0 + params.wait_bars + 1):
                if i >= count:
                    bos = "censored"
                elif seg[i] != seg[i0]:
                    bos = "gap"
                elif (close[i] - wick) * direction < 0:
                    bos = "invalidated"
                elif (close[i] - pivot_price) * direction > 0:
                    bos, bos_index = "bos", i
                else:
                    continue
                break
        out.append(_record(k, i0, direction, status, level, wick, htf_end, htf_high, htf_low, pivot_index,
                           pivot_price, bos, bos_index))
    return out
