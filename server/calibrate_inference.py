"""Null calibration of the daily-difference inference (audit D, E). Protocol: docs/quant-lab/kalibrasi-praregistrasi.md.

    python calibrate_inference.py select      # every candidate, seed 192
    python calibrate_inference.py confirm C   # candidate C once more, seed 20261223

The results of docs/quant-lab/kalibrasi.md (batch-t-v1) come from commit 2e87d14: since batch-t-v2 the batch-t
candidates here batch per domain. The v2 calibration is calibrate_inference_v2.py.
"""
import math
import sys
import time

import numpy as np

from app.lab import stats

FAMILIES, M, B = 5000, 5, 999
REQUIRED = ("iid", "ar", "hetero", "gap", "short")
EXTRA = ("ar08", "sparse")
CANDIDATES = ("percentile", "student-5", "student-10", "student-20", "batch-t-20", "batch-t-25")


def series(name, rng, count):
    """(count, days) null series, the fold lengths and the domain lengths of each series."""
    folds = [100] if name == "short" else [100] * 5
    n = sum(folds)
    if name == "hetero":
        e = rng.standard_normal((count, n + 500))
        x, v = np.empty_like(e), np.full(count, 1.0)
        for t in range(n + 500):
            x[:, t] = np.sqrt(v) * e[:, t]
            v = 0.05 + 0.10 * x[:, t] ** 2 + 0.85 * v
        x = x[:, 500:]
    elif name == "sparse":
        x = rng.standard_t(3, (count, n)) * (rng.random((count, n)) < 0.1)
    else:
        rho = {"iid": 0.0, "ar": 0.5, "gap": 0.3, "short": 0.5, "ar08": 0.8}[name]
        x = rng.standard_normal((count, n))
        for first in range(0, n, 100):  # every fold starts from the stationary distribution
            x[:, first] /= math.sqrt(1 - rho ** 2)
            for t in range(first + 1, first + 100):
                x[:, t] += rho * x[:, t - 1]
    if name != "gap":
        return x, folds, [folds] * count
    domains = []
    for _ in range(count):
        out = []
        for days in folds:
            cuts = np.sort(rng.choice(np.arange(1, days), 4, replace=False))
            out += np.diff(np.r_[0, cuts, days]).tolist()
        domains.append([int(v) for v in out])
    return x, folds, domains


def student(x, domains, block, rng):
    """Block bootstrap t: blocks of `block` days inside one domain, studentized by the spread of the block sums."""
    starts, lengths, start = [], [], 0
    for days in domains:
        size = min(block, days)
        starts += range(start, start + days - size + 1)
        lengths += [size] * (days - size + 1)
        start += days
    own = stats.batches(domains, block)
    q, total = len(own), np.r_[0.0, np.cumsum(x)]
    starts, lengths = np.array(starts), np.array(lengths)

    def t_of(sums, sizes, centre):
        mean = sums.sum(-1) / sizes.sum(-1)
        spread = sums - sizes * mean[..., None]
        se = np.sqrt(q / (q - 1) * (spread ** 2).sum(-1)) / sizes.sum(-1)
        return (mean - centre) / se, mean, se

    edges = np.r_[0, np.cumsum(own)]
    t, mean, se = t_of(total[edges[1:]] - total[edges[:-1]], np.array(own), 0.0)
    drawn = rng.integers(0, len(starts), (B, q))
    sizes = lengths[drawn]
    replicas = t_of(total[starts[drawn] + sizes] - total[starts[drawn]], sizes, x.mean())[0]
    low, high = np.percentile(replicas, [2.5, 97.5])
    return (1 + np.sum(replicas >= t)) / (B + 1), mean - high * se, mean - low * se


def one(candidate, x, folds, domains, seed, rng):
    """(p, ci_low, ci_high); (1, None, None) when the gate holds the series back."""
    if candidate == "percentile":
        means = stats.bootstrap_means(x, domains, 5, B, seed)
        mean = x.mean()
        low, high = np.percentile(means, [2.5, 97.5])
        return (1 + np.sum(means - mean >= mean)) / (B + 1), low, high
    kind, _, length = candidate.rpartition("-")
    if kind == "student":
        return student(x, domains, int(length), rng)
    stats.BATCH_DAYS = int(length)
    found = stats.estimate(x, domains, 0.0, 5, B, seed, folds=folds)
    return found["p"], found["ci_low"], found["ci_high"]


def run(candidate, name, seed):
    rng, draws = np.random.default_rng([seed, (REQUIRED + EXTRA).index(name)]), np.random.default_rng(seed + 1)
    x, folds, domains = series(name, rng, FAMILIES * M)
    rows, held = np.empty((FAMILIES, 3)), 0
    for f in range(FAMILIES):
        p, covered = [], []
        for k in range(M):
            i = f * M + k
            value, low, high = one(candidate, x[i], folds, domains[i], seed + i, draws)
            p.append(float(value))
            if low is None:
                held += 1
            else:
                covered.append(low <= 0 <= high)
        rows[f] = (np.mean([v <= 0.05 for v in p]), np.mean(covered) if covered else np.nan,
                   min(stats.holm(p)) <= 0.05)
    mean = np.nanmean(rows, axis=0)
    se = np.nanstd(rows, axis=0) / np.sqrt(np.isfinite(rows).sum(axis=0))
    passed = bool(mean[2] + 1.96 * se[2] <= 0.06 and mean[1] - 1.96 * se[1] >= 0.935)
    return mean, se, held / (FAMILIES * M), passed


def table(candidate, seed, names):
    good = True
    for name in names:
        began = time.time()
        mean, se, held, passed = run(candidate, name, seed)
        if name in REQUIRED:
            good &= passed
        print("| %s | %s | %.2f%% | %.2f%% ± %.2f | %.2f%% ± %.2f | %.2f%% | %s |" % (
            candidate, name, 100 * mean[0], 100 * mean[1], 196 * se[1], 100 * mean[2], 196 * se[2], 100 * held,
            ("lolos" if passed else "GAGAL") if name in REQUIRED else "info"), flush=True)
        print("  %.0f s" % (time.time() - began), file=sys.stderr)
        if not good and name in REQUIRED and "--all" not in sys.argv:
            break
    return good


HEADER = ("| kandidat | skenario | galat marginal | cakupan CI ± 1,96 SE | FWER ± 1,96 SE | ditahan | hasil |\n"
          "|---|---|---|---|---|---|---|")

if __name__ == "__main__":
    print(HEADER, flush=True)
    if sys.argv[1] == "confirm":
        print("LOLOS" if table(sys.argv[2], 20261223, REQUIRED + EXTRA) else "GAGAL")
    else:
        wanted = [c for c in sys.argv[2:] if c != "--all"] or CANDIDATES
        for c in wanted:
            print("%s: %s" % (c, "LOLOS" if table(c, 192, REQUIRED) else "GAGAL"), flush=True)
