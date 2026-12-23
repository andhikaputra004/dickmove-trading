"""Q3: what the two arms are compared with.

d_t = 10,000 x (change of equity B - change of equity C) / starting capital, in bp per trading day, flat days
included. The interval and the one sided p come from the stationary bootstrap of Politis and Romano on those
pairs; `dickmove_core::lab::stationary_means` draws the very same samples as the numpy code here.
"""
import math

import numpy as np

from .. import rust_bridge

GOLDEN, MIX_A, MIX_B = np.uint64(0x9E3779B97F4A7C15), np.uint64(0xBF58476D1CE4E5B9), np.uint64(0x94D049BB133111EB)
MASK = (1 << 64) - 1
ALPHA = 0.05
BLOCK_DAYS_PER_FOLD = 20  # a fold needs this many primary block lengths of days


class Unpaired(ValueError):
    """The two arms do not cover the same days: nothing is filled in with zero."""


def native():
    module = rust_bridge.get_native()
    return module if module is not None and hasattr(module, "lab_bootstrap_means") else None


def daily_pairs(control, treatment, capital) -> dict:
    """Rows of one cost case per arm, oldest first -> {"values", "domains", "dates"}."""
    def index(rows):
        out = {}
        for row in rows:
            key = (row["fold"], row["session_date"])
            equity = row.get("equity_close")
            if key in out or equity is None or not math.isfinite(equity):
                raise Unpaired("Hari %s fold %s ganda atau kosong." % (key[1], key[0]))
            out[key] = row
        return out

    c, b = index(control), index(treatment)
    if list(c) != list(b) or not c:
        raise Unpaired("Kalender kedua lengan tidak sama.")
    values, domains, dates, previous = [], [], [], None
    for key, row in c.items():
        fold = key[0]
        new_fold = previous is None or previous[0] != fold
        before_c = capital if new_fold else previous[1]
        before_b = capital if new_fold else previous[2]
        values.append(10_000.0 * ((b[key]["equity_close"] - before_b) - (row["equity_close"] - before_c)) / capital)
        dates.append({"fold": fold, "session_date": key[1]})
        if new_fold or row.get("quality") == "gap":
            domains.append(1)
        else:
            domains[-1] += 1
        previous = (fold, row["equity_close"], b[key]["equity_close"])
    return {"values": values, "domains": domains, "dates": dates}


def _mix(z):
    z = z + GOLDEN
    z = (z ^ (z >> np.uint64(30))) * MIX_A
    z = (z ^ (z >> np.uint64(27))) * MIX_B
    return z ^ (z >> np.uint64(31))


def autocorrelation(values, domains) -> float:
    """Lag-1 autocorrelation of the daily differences, pairs counted only inside an unbroken domain."""
    values = np.asarray(values, dtype=np.float64)
    centred = values - values.mean()
    total = float(centred @ centred)
    if not total:
        return 0.0
    start, lagged = 0, 0.0
    for length in domains:
        part = centred[start:start + length]
        lagged += float(part[1:] @ part[:-1])
        start += length
    return lagged / total


def bootstrap_means(values, domains, block, replicates, seed, backend=None) -> np.ndarray:
    values = np.ascontiguousarray(values, dtype=np.float64)
    if not len(values) or min(domains) < 1 or sum(domains) != len(values) or not block >= 1 or replicates < 1:
        raise ValueError("Argumen bootstrap tidak valid.")
    if backend is None:
        backend = "rust" if native() is not None else "python"
    if backend == "rust":
        return native().lab_bootstrap_means(values, [int(n) for n in domains], float(block), int(replicates),
                                            int(seed) & MASK)
    with np.errstate(over="ignore"):
        root = _mix(np.array([int(seed) & MASK], dtype=np.uint64))
        key = _mix(root ^ np.arange(replicates, dtype=np.uint64))
        total, position, start = np.zeros(replicates), 0, 0
        for length in domains:
            span, index = np.uint64(length), None
            for t in range(length):
                fresh = (_mix(key ^ np.uint64(2 * position + 1)) % span).astype(np.int64)
                if t == 0:
                    index = fresh
                else:
                    restart = (_mix(key ^ np.uint64(2 * position)) >> np.uint64(11)) * (1.0 / (1 << 53)) < 1.0 / block
                    index = np.where(restart, fresh, (index + 1) % length)
                total += values[start + index]
                position += 1
            start += length
    return total / len(values)


def estimate(values, domains, delta, block, replicates, seed, backend=None) -> dict:
    """Mean, 95% percentile interval and the one sided p of H0: mean <= delta (centred bootstrap)."""
    values = np.ascontiguousarray(values, dtype=np.float64)
    mean = float(values.sum() / len(values))
    means = bootstrap_means(values, domains, block, replicates, seed, backend)
    low, high = np.percentile(means, [2.5, 97.5])
    extreme = int(np.sum(means - mean >= mean - delta))
    p = (1 + extreme) / (replicates + 1)
    return {"n": len(values), "estimate": mean, "ci_low": float(low), "ci_high": float(high), "p": float(p),
            "block": block, "replicates": replicates, "seed": seed}


def holm(p_values) -> list:
    """Holm 1979 step-down adjusted p values, in the order given."""
    order = sorted(range(len(p_values)), key=lambda i: p_values[i])
    adjusted, running = [0.0] * len(p_values), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(p_values) - rank) * p_values[i]))
        adjusted[i] = running
    return adjusted


def verdict(ci_low, p_adj, delta, stress_mean, drawdown_percent, max_drawdown_percent, fills, days, block,
            min_fills) -> dict:
    """"insufficient" (too little data to say), "not_passed", or "review" (a person looks at it next).
    There is no "passed": these are development data."""
    short = []
    if min(min(fills["control"], default=0), min(fills["bos"], default=0)) < min_fills:
        short.append("fill per lengan per fold < %d" % min_fills)
    if min(days, default=0) < BLOCK_DAYS_PER_FOLD * block:
        short.append("hari per fold < %d" % (BLOCK_DAYS_PER_FOLD * block))
    failed = []
    if not ci_low > delta:
        failed.append("batas bawah CI tidak di atas delta")
    if not p_adj <= ALPHA:
        failed.append("tidak lolos Holm")
    if not stress_mean > 0:
        failed.append("efek tidak positif pada biaya stres 1,5x")
    if drawdown_percent > max_drawdown_percent:
        failed.append("drawdown melebihi anggaran")
    outcome = "insufficient" if short else "not_passed" if failed else "review"
    return {"outcome": outcome, "reasons": short + failed}
