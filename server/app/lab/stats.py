"""Q3: what the two arms are compared with.

d_t = 10,000 x (change of equity B - change of equity C) / starting capital, in bp per trading day, flat days
included. The interval and the one sided p come from studentized batch means (`batch_t`). The stationary bootstrap
of Politis and Romano stays for the descriptive studies (paths, drawdowns);
`dickmove_core::lab::stationary_means` draws the very same samples as the numpy code here.
"""
import math

import numpy as np

from .. import rust_bridge

GOLDEN, MIX_A, MIX_B = np.uint64(0x9E3779B97F4A7C15), np.uint64(0xBF58476D1CE4E5B9), np.uint64(0x94D049BB133111EB)
MASK = (1 << 64) - 1
ALPHA = 0.05
BLOCK_DAYS_PER_FOLD = 20  # a fold needs this many primary block lengths of days
# fixed before the data is seen (docs/quant-lab/kalibrasi-praregistrasi.md); never tuned from a series
METHOD = "batch-t-v2"  # batches per domain (kalibrasi-praregistrasi-v2.md)
BATCH_DAYS = 20
MIN_BATCHES_PER_FOLD = 4
MIN_SHUFFLED_SHARE = 0.5
MIN_BATCHED_SHARE = 0.5
MAX_AUTOCORRELATION = 0.6
# No candidate met the pre-registered null calibration (docs/quant-lab/kalibrasi.md), so intervals and p values are
# descriptive and no result is ever promoted to "review". Only a new calibration may turn this on.
CALIBRATED = False


def inference() -> str:
    """What every interval and p value may be used for."""
    return "calibrated" if CALIBRATED else "descriptive"


class Unpaired(ValueError):
    """The two arms do not cover the same days: nothing is filled in with zero."""


def native():
    module = rust_bridge.get_native()
    return module if module is not None and hasattr(module, "lab_bootstrap_means") else None


def daily_pairs(control, treatment, capital) -> dict:
    """Rows of one cost case per arm, oldest first -> {"values", "domains", "folds", "dates"}."""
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
    days = [d["fold"] for d in dates]
    return {"values": values, "domains": domains, "folds": [days.count(f) for f in dict.fromkeys(days)],
            "dates": dates}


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


def _beta_fraction(a, b, x) -> float:
    """Lentz continued fraction of the incomplete beta function (no scipy in this project)."""
    tiny, c = 1e-300, 1.0
    d = 1.0 - (a + b) * x / (a + 1.0)
    d = 1.0 / (d if abs(d) > tiny else tiny)
    out = d
    for m in range(1, 300):
        for top in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)),
                    -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d = 1.0 + top * d
            c = 1.0 + top / c
            d = 1.0 / (d if abs(d) > tiny else tiny)
            c = c if abs(c) > tiny else tiny
            out *= d * c
        if abs(d * c - 1.0) < 1e-15:
            break
    return out


FAR = 1e100  # beyond this |t| the square is near or past the end of the floats


def t_tail(t: float, df: int) -> float:
    """P(T >= t) of Student's t with `df` degrees of freedom."""
    if math.isnan(t):
        return t
    if abs(t) > FAR:  # t * t would overflow: take the logarithm of x = df / t^2 without forming the square
        x = df / abs(t) / abs(t)
        log_x = math.log(df) - 2 * math.log(abs(t))
        front = math.exp(math.lgamma((df + 1) / 2.0) - math.lgamma(df / 2.0) - math.lgamma(0.5) + df / 2.0 * log_x)
        half = front * _beta_fraction(df / 2.0, 0.5, x) / (df / 2.0) / 2
        return half if t > 0 else 1 - half
    square = t * t
    x = df / (df + square)
    # 1 - x, computed directly: near t = 0 the subtraction rounds to 0 and its logarithm does not exist
    y = square / (df + square)
    if y == 0:
        return 0.5
    a, b = df / 2.0, 0.5
    # each logarithm from whichever of x and y is small: the other one may have rounded to 1
    log_x, log_y = (math.log(x), math.log1p(-x)) if x < 0.5 else (math.log1p(-y), math.log(y))
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * log_x + b * log_y)
    if x < (a + 1) / (a + b + 2):
        both = front * _beta_fraction(a, b, x) / a
    else:
        both = 1.0 - front * _beta_fraction(b, a, y) / b
    return both / 2 if t > 0 else 1 - both / 2


def t_quantile(q: float, df: int) -> float:
    """The t with P(T >= t) = q, for q < 0.5."""
    low, high = 0.0, 1.0
    while t_tail(high, df) > q:
        high *= 2
    for _ in range(100):
        middle = (low + high) / 2
        low, high = (middle, high) if t_tail(middle, df) > q else (low, middle)
    return (low + high) / 2


def batches(folds, batch: int) -> list:
    """Lengths of the consecutive batches of the retired method batch-t-v1 (one stretch per fold, at least one batch).
    Only `calibrate_inference.py` still uses it, for its block bootstrap candidates."""
    out = []
    for days in folds:
        count = max(1, days // batch)
        out += [days // count + (i < days % count) for i in range(count)]
    return out


def stretches(domains, folds, batch: int) -> list:
    """(first day, days) of what one domain and one fold share and is long enough for a batch: the days an inference
    reads. Nothing is joined across a gap or a fold."""
    edges = sorted({0, *np.cumsum(domains).tolist(), *np.cumsum(folds).tolist()})
    return [(first, last - first) for first, last in zip(edges, edges[1:]) if last - first >= batch]


def batch_spans(domains, folds, batch: int) -> list:
    """(first day, days) of every batch: a stretch of n days gives floor(n / batch) nearly equal parts, each at least
    `batch` long; a shorter stretch gives none."""
    out = []
    for first, days in stretches(domains, folds, batch):
        count = days // batch
        for i in range(count):
            size = days // count + (i < days % count)
            out.append((first, size))
            first += size
    return out


def read_days(domains, folds, batch=None) -> np.ndarray:
    """Which days an inference reads: those inside a stretch long enough for a batch, or every day when there is no
    such stretch (the estimate is then the plain mean)."""
    out = np.zeros(sum(folds), dtype=bool)
    for first, days in stretches(domains, folds, batch or BATCH_DAYS):
        out[first:first + days] = True
    return out if out.any() else ~out


def degeneracy(values, domains, folds, block, spans, read) -> list:
    """Why these days cannot carry an inference, or []. Audit finding E: many one-day stretches, or a series whose
    batches all agree, look certain only because nothing in them can vary."""
    reasons, start = [], 0
    for days in folds:
        if sum(start <= first < start + days for first, _ in spans) < MIN_BATCHES_PER_FOLD:
            reasons.append("blok efektif per fold < %d" % MIN_BATCHES_PER_FOLD)
            break
        start += days
    if sum(size for _, size in spans) < MIN_BATCHED_SHARE * len(values):
        reasons.append("kurang dari %d%% hari berada di rentang yang cukup panjang untuk batch" % (100 * MIN_BATCHED_SHARE))
    if sum(n for n in domains if n >= block) < MIN_SHUFFLED_SHARE * len(values):
        reasons.append("kurang dari %d%% hari berada di rentang yang bisa diacak" % (100 * MIN_SHUFFLED_SHARE))
    if read and autocorrelation(np.concatenate([values[first:first + days] for first, days in read]),
                                [days for _, days in read]) > MAX_AUTOCORRELATION:
        reasons.append("autokorelasi harian > %.1f, di luar rentang kalibrasi" % MAX_AUTOCORRELATION)
    return reasons


def batch_t(values, spans) -> dict:
    """Studentized batch means (audit finding D): the variance of the mean comes from the sums of the batches, tested
    against Student's t with batches - 1 df. Estimate and spread use the same days, those inside a batch, each day
    with the same weight; with no batch at all the estimate is the plain mean of every day."""
    values = np.asarray(values, dtype=np.float64)
    if not spans:
        return {"estimate": float(values.sum() / len(values)), "se": 0.0, "df": 0, "excluded_days": len(values)}
    sizes = np.array([size for _, size in spans])
    kept = np.concatenate([values[first:first + size] for first, size in spans])
    n, q = len(kept), len(sizes)
    mean = float(kept.sum() / n)
    out = {"estimate": mean, "se": 0.0, "df": q - 1, "excluded_days": len(values) - n}
    if q < 2:
        return out
    sums = np.add.reduceat(kept, np.r_[0, np.cumsum(sizes)[:-1]])
    spread = sums - sizes * mean
    se = math.sqrt(q / (q - 1) * float(spread @ spread)) / n
    out["se"] = se if se > 1e-12 * max(1.0, float(np.abs(kept).max())) else 0.0
    return out


def population(values, excluded: int) -> dict:
    """What the estimate is about and what it left out. `fallback`: no stretch was long enough for a batch, so the
    estimate is the mean of every day (and carries no interval)."""
    total = len(values)
    return {"days_total": total, "days_used": total - excluded, "days_excluded": excluded,
            "mean_all_bp": float(np.sum(values) / total), "mean_used_bp": None, "fallback": excluded == total}


def estimate(values, domains, delta, block, replicates, seed, backend=None, folds=None, batch=None) -> dict:
    """Mean, 95% interval and the one sided p of H0: mean <= delta. `folds` are the days of each test fold (the
    whole series when not given). A degenerate series gets no interval and p = 1: it can never be significant.

    `replicates` and `seed` only identify the request; the method needs no resampling."""
    values = np.ascontiguousarray(values, dtype=np.float64)
    folds = [int(f) for f in folds] if folds is not None else [len(values)]
    if not len(values) or min(domains, default=0) < 1 or sum(domains) != len(values) or sum(folds) != len(values):
        raise ValueError("Argumen inferensi tidak valid.")
    spans = batch_spans(domains, folds, batch or BATCH_DAYS)
    found = batch_t(values, spans)
    reasons = degeneracy(values, domains, folds, block, spans, stretches(domains, folds, batch or BATCH_DAYS))
    if not found["se"]:
        reasons.append("tidak ada variasi antar blok")
    out = {"n": len(values), "estimate": found["estimate"], "ci_low": None, "ci_high": None, "p": 1.0,
           "method": METHOD, "batch_days": batch or BATCH_DAYS, "df": found["df"],
           "excluded_days": found["excluded_days"], "degenerate": reasons, "block": block,
           "replicates": replicates, "seed": seed}
    out["population"] = population(values, found["excluded_days"])
    if not out["population"]["fallback"]:
        out["population"]["mean_used_bp"] = found["estimate"]
    if not reasons:
        half = t_quantile(0.025, found["df"]) * found["se"]
        out.update(ci_low=found["estimate"] - half, ci_high=found["estimate"] + half,
                   p=float(t_tail((found["estimate"] - delta) / found["se"], found["df"])))
    return out


def holm(p_values) -> list:
    """Holm 1979 step-down adjusted p values, in the order given."""
    order = sorted(range(len(p_values)), key=lambda i: p_values[i])
    adjusted, running = [0.0] * len(p_values), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(p_values) - rank) * p_values[i]))
        adjusted[i] = running
    return adjusted


def verdict(ci_low, p_adj, delta, stress_mean, drawdown_percent, max_drawdown_percent, fills, days, block,
            min_fills, degenerate=()) -> dict:
    """"insufficient" (too little data to say), "not_passed", or "descriptive" (every criterion is met, but the
    inference is not calibrated: read it, do not promote it). "review" (a person looks at it next) needs
    `CALIBRATED`. There is no "passed": these are development data. `degenerate` are the reasons of `estimate`;
    `ci_low` is None then."""
    short = list(degenerate)
    if min(min(fills["control"], default=0), min(fills["bos"], default=0)) < min_fills:
        short.append("fill per lengan per fold < %d" % min_fills)
    if min(days, default=0) < BLOCK_DAYS_PER_FOLD * block:
        short.append("hari per fold < %d" % (BLOCK_DAYS_PER_FOLD * block))
    failed = []
    if ci_low is None or not ci_low > delta:
        failed.append("batas bawah CI tidak di atas delta")
    if not p_adj <= ALPHA:
        failed.append("tidak lolos Holm")
    if not stress_mean > 0:
        failed.append("efek tidak positif pada biaya stres 1,5x")
    if drawdown_percent > max_drawdown_percent:
        failed.append("drawdown melebihi anggaran")
    outcome = "insufficient" if short else "not_passed" if failed else "review" if CALIBRATED else "descriptive"
    note = ["inferensi belum lolos kalibrasi null: deskriptif saja"] if outcome == "descriptive" else []
    return {"outcome": outcome, "reasons": short + failed + note}
