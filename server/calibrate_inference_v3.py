"""Null calibration of prewhite-hac-v3. Protocol: docs/quant-lab/kalibrasi-praregistrasi-v3.md.

    python calibrate_inference_v3.py 31001   # and 31002 (both decide), 31003 (extra)

The method lives here only: nothing in the app uses it (changing app/lab/stats.py is the owner's decision).
"""
import math
import sys

import numpy as np

import calibrate_inference as v1
import calibrate_inference_v2 as v2
from app.lab import stats

METHOD = "prewhite-hac-v3"
MIN_FOLD_DAYS, BLOCK, MAX_RHO, MIN_DF_DAYS = 80, 5, 0.9, 20
EXTRA = ("ma5", "ar2", "gapindep")
NAMES = v2.NAMES + EXTRA


def estimate(values, domains, folds, delta=0.0) -> dict:
    x = np.asarray(values, dtype=np.float64)
    n = len(x)
    e = x - x.mean()
    edges = sorted({0, *np.cumsum(domains).tolist(), *np.cumsum(folds).tolist()})
    parts = [(a, b) for a, b in zip(edges, edges[1:]) if b - a >= 2]
    out = {"n": n, "estimate": float(x.mean()), "ci_low": None, "ci_high": None, "p": 1.0, "method": METHOD}
    if not parts:
        return out
    before = np.concatenate([e[a:b - 1] for a, b in parts])
    after = np.concatenate([e[a + 1:b] for a, b in parts])
    m = len(before)
    square = float(before @ before)
    rho = float(after @ before) / square if square else 0.0
    rho = max(-MAX_RHO, min(MAX_RHO, rho + (1 + 3 * rho) / n))
    lag = int(4 * (m / 100) ** (2 / 9))
    residuals = [e[a + 1:b] - rho * e[a:b - 1] for a, b in parts]
    omega = sum(float(u @ u) for u in residuals)
    for k in range(1, lag + 1):
        omega += 2 * (1 - k / (lag + 1)) * sum(float(u[k:] @ u[:-k]) for u in residuals if len(u) > k)
    omega /= m
    if (min(folds) < MIN_FOLD_DAYS or sum(d for d in domains if d >= BLOCK) < stats.MIN_SHUFFLED_SHARE * n
            or stats.autocorrelation(x, domains) > stats.MAX_AUTOCORRELATION or m - lag - 1 < MIN_DF_DAYS
            or not omega > 1e-24 * max(1.0, float(np.abs(x).max()) ** 2)):
        return out
    se = math.sqrt(omega / (1 - rho) ** 2 / n * m / (m - lag - 1))
    df = 2 / (4 * (lag + 1) / (3 * m) + 4 * (1 + rho) / ((1 - rho) * n))
    df = max(1, min(m - 1, int(df)))
    half = stats.t_quantile(0.025, df) * se
    out.update(ci_low=out["estimate"] - half, ci_high=out["estimate"] + half,
               p=float(stats.t_tail((out["estimate"] - delta) / se, df)))
    return out


def series(name, rng, count):
    if name not in EXTRA:
        return v2.series(name, rng, count)
    folds, burn = [100] * 5, 100
    x = rng.standard_normal((count, 500 + burn))
    if name == "ma5":
        total = np.cumsum(np.c_[np.zeros(count), x], axis=1)
        x = (total[:, 6:] - total[:, :-6]) / math.sqrt(6)
        return x[:, -500:], folds, [folds] * count
    if name == "ar2":
        for t in range(2, x.shape[1]):
            x[:, t] += 0.3 * x[:, t - 1] + 0.2 * x[:, t - 2]
        return x[:, -500:], folds, [folds] * count
    x, domains = x[:, :500], []
    for row in range(count):
        out = []
        for days in folds:
            cuts = np.sort(rng.choice(np.arange(1, days), 4, replace=False))
            out += np.diff(np.r_[0, cuts, days]).tolist()
        domains.append([int(v) for v in out])
        first = 0
        for length in domains[-1]:
            x[row, first] /= math.sqrt(1 - 0.25)
            for t in range(first + 1, first + length):
                x[row, t] += 0.5 * x[row, t - 1]
            first += length
    return x, folds, domains


def run(name, seed):
    rng = np.random.default_rng([seed, NAMES.index(name)])
    x, folds, domains = series(name, rng, v1.FAMILIES * v1.M)
    rows, held = np.full((v1.FAMILIES, 3), np.nan), 0
    for f in range(v1.FAMILIES):
        p, covered = [], []
        for k in range(v1.M):
            i = f * v1.M + k
            found = estimate(x[i], domains[i], folds)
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
