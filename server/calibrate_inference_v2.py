"""Null calibration of batch-t-v2. Protocol: docs/quant-lab/kalibrasi-praregistrasi-v2.md.

    python calibrate_inference_v2.py 31001   # selection
    python calibrate_inference_v2.py 31002   # confirmation
"""
import functools
import math
import sys

import numpy as np

import calibrate_inference as v1
from app.lab import stats

INFO = ("gaplong", "ar08", "sparse")
NAMES = v1.REQUIRED + INFO
stats.t_quantile = functools.lru_cache(None)(stats.t_quantile)  # same numbers, computed once per df


def series(name, rng, count):
    if name != "gaplong":
        return v1.series(name, rng, count)
    folds, rho = [100] * 5, 0.3
    x = rng.standard_normal((count, 500))
    for first in range(0, 500, 100):
        x[:, first] /= math.sqrt(1 - rho ** 2)
        for t in range(first + 1, first + 100):
            x[:, t] += rho * x[:, t - 1]
    domains = [[int(v) for cut in rng.integers(30, 71, 5) for v in (cut, 100 - cut)] for _ in range(count)]
    return x, folds, domains


def run(name, seed):
    rng = np.random.default_rng([seed, NAMES.index(name)])
    x, folds, domains = series(name, rng, v1.FAMILIES * v1.M)
    rows, held = np.full((v1.FAMILIES, 3), np.nan), 0
    for f in range(v1.FAMILIES):
        p, covered = [], []
        for k in range(v1.M):
            i = f * v1.M + k
            found = stats.estimate(x[i], domains[i], 0.0, 5, v1.B, seed, folds=folds)
            p.append(found["p"])
            if found["ci_low"] is None:
                held += 1
            else:
                covered.append(found["ci_low"] <= 0 <= found["ci_high"])
        rows[f] = (np.mean([v <= 0.05 for v in p]), np.mean(covered) if covered else np.nan,
                   min(stats.holm(p)) <= 0.05)
    finite = np.isfinite(rows).sum(axis=0)
    mean = np.array([rows[np.isfinite(rows[:, c]), c].mean() if finite[c] else np.nan for c in range(3)])
    se = np.array([rows[np.isfinite(rows[:, c]), c].std() / math.sqrt(finite[c]) if finite[c] else np.nan
                   for c in range(3)])
    passed = bool(finite[1] and mean[2] + 1.96 * se[2] <= 0.06 and mean[1] - 1.96 * se[1] >= 0.935)
    return mean, se, held / (v1.FAMILIES * v1.M), passed


if __name__ == "__main__":
    seed, good = int(sys.argv[1]), True
    print(v1.HEADER.replace("kandidat", "seed"), flush=True)
    for name in NAMES:
        mean, se, held, passed = run(name, seed)
        if name in v1.REQUIRED:
            good &= passed
        coverage = "-" if math.isnan(mean[1]) else "%.2f%% ± %.2f" % (100 * mean[1], 196 * se[1])
        print("| %d | %s | %.2f%% | %s | %.2f%% ± %.2f | %.2f%% | %s |" % (
            seed, name, 100 * mean[0], coverage, 100 * mean[2], 196 * se[2], 100 * held,
            ("lolos" if passed else "GAGAL") if name in v1.REQUIRED else "info"), flush=True)
    print("LOLOS" if good else "GAGAL")
