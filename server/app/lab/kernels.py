"""Numeric kernels of the research studies (Q6, Q7). Each has a Python reference here and a Rust twin in
`dickmove_core::lab_research` that draws the very same samples (the counter-based SplitMix64 of `stats`)."""
import numpy as np

from .. import rust_bridge
from .stats import MASK, _mix

MIN_POINTS = 3  # below this a rank correlation says nothing


def native():
    module = rust_bridge.get_native()
    return module if module is not None and hasattr(module, "lab_block_ic") else None


def _backend(backend):
    return backend or ("rust" if native() is not None else "python")


def midrank(values) -> np.ndarray:
    values = np.asarray(values, dtype=np.float64)
    _, inverse, counts = np.unique(values, return_inverse=True, return_counts=True)
    ends = np.cumsum(counts)
    return ((2 * ends - counts + 1) / 2.0)[inverse]


def spearman(x, y):
    """Correlation of the mid ranks, or None (fewer than MIN_POINTS, or one side constant)."""
    if len(x) < MIN_POINTS:
        return None
    a, b = midrank(x), midrank(y)
    a, b = a - a.mean(), b - b.mean()
    scale = float(a @ a) * float(b @ b)
    if scale == 0:
        return None
    return max(-1.0, min(1.0, float(a @ b) / float(np.sqrt(scale))))


def stationary_indices(domains, block, replicates, seed) -> np.ndarray:
    """(replicates, sum(domains)) positions of the stationary bootstrap of `stats.bootstrap_means`."""
    out = np.empty((replicates, int(sum(domains))), dtype=np.int64)
    with np.errstate(over="ignore"):
        root = _mix(np.array([int(seed) & MASK], dtype=np.uint64))
        key = _mix(root ^ np.arange(replicates, dtype=np.uint64))
        position = 0
        for length in domains:
            start, span, index = position, np.uint64(length), None
            for t in range(length):
                fresh = (_mix(key ^ np.uint64(2 * position + 1)) % span).astype(np.int64)
                if t == 0:
                    index = fresh
                else:
                    restart = (_mix(key ^ np.uint64(2 * position)) >> np.uint64(11)) * (1.0 / (1 << 53)) < 1.0 / block
                    index = np.where(restart, fresh, (index + 1) % length)
                out[:, position] = start + index
                position += 1
    return out


def _check(domains, days, block, replicates):
    if not days or min(domains, default=0) < 1 or sum(domains) != days or not block >= 1 or replicates < 1:
        raise ValueError("Argumen bootstrap tidak valid.")


def block_ic(x, y, day, domains, block, replicates, seed, backend=None) -> np.ndarray:
    """Rank correlation of every replicate when whole days (with all their rows) are resampled; NaN = no score.

    `day[i]` is the day number (0..sum(domains)-1, ascending) of row i; days without rows take part too."""
    x = np.ascontiguousarray(x, dtype=np.float64)
    y = np.ascontiguousarray(y, dtype=np.float64)
    day = np.ascontiguousarray(day, dtype=np.int64)
    days = int(sum(domains))
    _check(domains, days, block, replicates)
    if len(day) and (np.any(np.diff(day) < 0) or day[0] < 0 or day[-1] >= days):
        raise ValueError("Nomor hari baris tidak urut atau di luar rentang.")
    if _backend(backend) == "rust":
        return native().lab_block_ic(x, y, day, [int(n) for n in domains], float(block), int(replicates),
                                     int(seed) & MASK)
    bounds = np.searchsorted(day, np.arange(days + 1))
    out = np.full(replicates, np.nan)
    for r, drawn in enumerate(stationary_indices(domains, block, replicates, seed)):
        rows = np.concatenate([np.arange(bounds[d], bounds[d + 1]) for d in drawn])
        value = spearman(x[rows], y[rows])
        if value is not None:
            out[r] = value
    return out


def path_stats(values, domains, fold_days, block, replicates, seed, capital, backend=None) -> dict:
    """Resample whole rows of `values` (days x columns of equity changes), the same days for every column.

    -> mean (replicates, columns) over all days, and per fold (replicates, folds, columns) the maximum drawdown in
    percent and the longest stretch of days under water; each fold starts again from `capital`."""
    values = np.ascontiguousarray(values, dtype=np.float64)
    if values.ndim != 2 or not values.size or not np.isfinite(values).all():
        raise ValueError("Deret harian tidak lengkap.")
    days, columns = values.shape
    _check(domains, days, block, replicates)
    if sum(fold_days) != days or min(fold_days, default=0) < 1 or not capital > 0:
        raise ValueError("Panjang fold tidak cocok dengan deret harian.")
    if _backend(backend) == "rust":
        mean, drawdown, under = native().lab_path_stats(
            values.ravel(), columns, [int(n) for n in domains], [int(n) for n in fold_days], float(block),
            int(replicates), int(seed) & MASK, float(capital))
        shape = (replicates, len(fold_days), columns)
        return {"mean": mean.reshape(replicates, columns), "drawdown": drawdown.reshape(shape),
                "underwater": under.reshape(shape)}
    drawn = values[stationary_indices(domains, block, replicates, seed)]  # (replicates, days, columns)
    drawdown, under, start = [], [], 0
    for length in fold_days:
        equity = capital + np.cumsum(drawn[:, start:start + length], axis=1)
        peak = np.maximum.accumulate(np.maximum(equity, capital), axis=1)
        drawdown.append((100.0 * (1.0 - equity / peak)).max(axis=1))
        run, longest = np.zeros((replicates, columns)), np.zeros((replicates, columns))
        for t in range(length):
            run = np.where(equity[:, t] < peak[:, t], run + 1, 0)
            longest = np.maximum(longest, run)
        under.append(longest)
        start += length
    return {"mean": drawn.sum(axis=1) / days, "drawdown": np.stack(drawdown, axis=1),
            "underwater": np.stack(under, axis=1)}
