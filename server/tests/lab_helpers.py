"""Hand built M15 / H1 / H4 arrays for the lab detector: 4 M15 per H1, 16 per H4, no gaps unless asked for."""
import numpy as np

M15 = 900_000
H1 = 4 * M15
H4 = 16 * M15


def series(rows, step, start=0):
    """rows of (high, low, close) -> arrays with time/end."""
    time = start + step * np.arange(len(rows), dtype="int64")
    high, low, close = (np.array([r[i] for r in rows], dtype="float64") for i in range(3))
    return {"time": time, "end": time + step, "high": high, "low": low, "close": close}


def flat_m15(n, high=101.0, low=99.0, close=100.0):
    return [(high, low, close) for _ in range(n)]


def market(n_m15=160, sweep_h1=24, side=1, pivot_back=6):
    """A quiet market with one H1 sweep at H1 candle `sweep_h1`, a rising H4 context (side=1) or falling (side=-1),
    and one pivot `pivot_back` M15 bars before the sweep candle starts."""
    bars = flat_m15(n_m15)
    pivot = sweep_h1 * 4 - pivot_back
    if side > 0:
        bars[pivot] = (103.0, 99.0, 100.0)
        bars[sweep_h1 * 4 + 1] = (101.0, 97.0, 100.0)
    else:
        bars[pivot] = (101.0, 97.0, 100.0)
        bars[sweep_h1 * 4 + 1] = (103.0, 99.0, 100.0)
    m15 = series(bars, M15)
    h1 = series([(max(b[0] for b in bars[i:i + 4]), min(b[1] for b in bars[i:i + 4]), bars[i + 3][2])
                 for i in range(0, n_m15, 4)], H1)
    n4 = n_m15 // 16
    h4 = series([(110 + side * i, 90 + side * i, 100.0) for i in range(n4)], H4)
    return m15, h1, h4


def segments(n):
    return np.zeros(n, dtype="int64")
