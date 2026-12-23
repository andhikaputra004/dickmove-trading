"""Q7: how much of the BOS minus control difference survives resampling, and what paths the daily results allow.

One row per trading day holds both arms of every cost case, so a resampled day moves all of them together. The
drawdowns are of daily closes: a stop-out inside a day can be missed, and resampled days make no new crisis."""
import hashlib
import math

import numpy as np

from . import kernels, stats

ARMS = ("control", "bos")
COST_CASES = ("base", "x1.5", "x2")
EXTRA_LENGTHS = (2, 10)
VOL_SESSIONS = 20
HIGH_QUANTILE = 0.75
FAN_REPLICATES = 1000
Z = 1.959964


def table(daily: list, case: str) -> dict:
    """Paired days of one cost case; raises `stats.Unpaired` (a ValueError) when the arms do not match."""
    mine = {arm: [r for r in daily if r["arm"] == arm and r["cost_case"] == case] for arm in ARMS}
    capital_free = stats.daily_pairs(mine["control"], mine["bos"], 1.0)  # validates the pairing, gives the domains
    folds = [d["fold"] for d in capital_free["dates"]]
    return {"values": np.array([[c["net_delta"], b["net_delta"]] for c, b in zip(mine["control"], mine["bos"])]),
            "domains": capital_free["domains"], "dates": capital_free["dates"],
            "fold_ids": sorted(set(folds)), "fold_days": [folds.count(f) for f in sorted(set(folds))],
            "gaps": sum(r.get("quality") == "gap" for r in mine["control"])}


def observed(data: dict, capital: float) -> dict:
    out, start = {}, 0
    for fold, length in zip(data["fold_ids"], data["fold_days"]):
        out[fold] = {}
        for column, arm in enumerate(ARMS):
            equity = capital + np.cumsum(data["values"][start:start + length, column])
            peak = np.maximum.accumulate(np.maximum(equity, capital))
            run, longest = 0, 0
            for below in (equity < peak).tolist():
                run = run + 1 if below else 0
                longest = max(longest, run)
            out[fold][arm] = {"max_drawdown_percent": float(100 * (1 - equity / peak).max()),
                              "underwater_days": longest, "censored": bool(equity[-1] < peak[-1])}
        start += length
    return out


def binomial(hits: int, total: int) -> dict:
    """Share, its Wilson 95% interval and the Monte Carlo standard error."""
    p = hits / total
    centre = (p + Z * Z / (2 * total)) / (1 + Z * Z / total)
    half = Z * math.sqrt(p * (1 - p) / total + Z * Z / (4 * total * total)) / (1 + Z * Z / total)
    return {"probability": p, "ci": [max(0.0, min(p, centre - half)), min(1.0, max(p, centre + half))],
            "mcse": math.sqrt(p * (1 - p) / total)}


def quantile_with_range(values, q: float) -> dict:
    """A quantile and the order statistics that bracket it with about 95% Monte Carlo confidence."""
    ordered = np.sort(values)
    n = len(ordered)
    half = Z * math.sqrt(n * q * (1 - q))
    low, high = max(0, int(math.floor(n * q - half))), min(n - 1, int(math.ceil(n * q + half)))
    return {"value": float(np.percentile(ordered, 100 * q)), "range": [float(ordered[low]), float(ordered[high])]}


def left_out(people: dict) -> str:
    if people["fallback"]:
        return "Tidak ada rentang cukup panjang: Δ adalah rerata semua %d hari (fallback), tanpa CI." % people["days_total"]
    return ("%d dari %d hari tidak masuk Δ, CI dan p (rerata semua hari %.4g bp, hari dipakai %.4g bp)."
            % (people["days_excluded"], people["days_total"], people["mean_all_bp"], people["mean_used_bp"]))


def resample(data: dict, capital: float, delta: float, block, replicates: int, seed: int, limit: float = 20.0,
             backend=None) -> dict:
    values = data["values"]
    out = kernels.path_stats(values, data["domains"], data["fold_days"], block, replicates, seed, capital, backend)
    daily = 10_000.0 * (values[:, 1] - values[:, 0]) / capital
    # the attempt's own estimator: interval and p do not depend on the resampling length (that only moves the paths)
    found = stats.estimate(daily, data["domains"], delta, block, replicates, seed, backend, data["fold_days"])
    folds = []
    for i, (fold, length) in enumerate(zip(data["fold_ids"], data["fold_days"])):
        arms = {}
        for column, arm in enumerate(ARMS):
            drawdown, under = out["drawdown"][:, i, column], out["underwater"][:, i, column]
            arms[arm] = {"drawdown_percent": {"q50": float(np.percentile(drawdown, 50)),
                                              "q95": float(np.percentile(drawdown, 95))},
                         "q95_range": quantile_with_range(drawdown, 0.95)["range"],
                         "over_limit": binomial(int(np.sum(drawdown > limit)), replicates),
                         "underwater_days": {"q50": float(np.percentile(under, 50)),
                                             "q95": float(np.percentile(under, 95))}}
        folds.append({"fold": fold, "days": length, "arms": arms})
    return {"delta_bp": {"estimate": found["estimate"], "ci": [found["ci_low"], found["ci_high"]],
                         "population": found["population"]},
            "p": found["p"], "degenerate": found["degenerate"], "folds": folds}


def draws_digest(domains, block, replicates, seed) -> str:
    """Identifies which days every replicate took (the first FAN_REPLICATES of them)."""
    drawn = kernels.stationary_indices(domains, block, min(replicates, FAN_REPLICATES), seed)
    return hashlib.sha256(np.ascontiguousarray(drawn, dtype="<i8").tobytes()).hexdigest()


def fan(data: dict, capital: float, block, replicates: int, seed: int) -> dict:
    """Quantiles of the running sum of the paired difference (bp), one horizon per test day."""
    daily = 10_000.0 * (data["values"][:, 1] - data["values"][:, 0]) / capital
    paths = np.cumsum(daily[kernels.stationary_indices(data["domains"], block, min(replicates, FAN_REPLICATES), seed)],
                      axis=1)
    levels = np.percentile(paths, [2.5, 25, 50, 75, 97.5], axis=0).T
    return {"horizon_days": len(daily), "replicates": len(paths),
            "points": [{"day": i + 1, "q": [float(v) for v in row]} for i, row in enumerate(levels)],
            "observed": [float(v) for v in np.cumsum(daily)]}


def moving_block(daily, domains, block: int, replicates: int, seed: int) -> list:
    """Diagnosis only: blocks that do not wrap around the end of a stretch."""
    rng, total, start = np.random.default_rng(seed), np.zeros(replicates), 0
    for length in domains:
        size = min(block, length)
        count = -(-length // size)
        firsts = rng.integers(0, length - size + 1, (replicates, count))
        index = (firsts[:, :, None] + np.arange(size)).reshape(replicates, -1)[:, :length]
        total += daily[start + index].sum(axis=1)
        start += length
    return [float(v) for v in np.percentile(total / len(daily), [2.5, 97.5])]


def acf_length(daily, cap: int = 20) -> int:
    """First lag at which neither the series nor its size is still autocorrelated."""
    bound, longest = 2 / math.sqrt(len(daily)), 1
    for series in (np.asarray(daily), np.abs(daily)):
        centred = series - series.mean()
        total = float(centred @ centred)
        if not total:
            continue
        lag = 1
        while lag < min(cap, len(daily) // 2) and abs(float(centred[lag:] @ centred[:-lag])) / total > bound:
            lag += 1
        longest = max(longest, lag)
    return longest


def regimes(closes: list, train: list) -> dict:
    """State of every session from the VOL_SESSIONS log returns that closed before it; the threshold is the
    HIGH_QUANTILE of that volatility over the train sessions only."""
    returns = [None] + [math.log(b / a) for a, b in zip(closes, closes[1:])]
    vols = [None] * len(closes)
    for i in range(VOL_SESSIONS + 1, len(closes)):
        vols[i] = float(np.std(returns[i - VOL_SESSIONS:i], ddof=1))
    known = [v for v, inside in zip(vols, train) if inside and v is not None]
    threshold = float(np.quantile(known, HIGH_QUANTILE)) if len(known) >= VOL_SESSIONS else None
    states = ["unknown" if v is None or threshold is None else "high" if v > threshold else "normal" for v in vols]
    return {"states": states, "threshold": threshold}


def sessions(market) -> tuple:
    """(day number, name, close) of every complete session: at least 80% of the usual number of M15 bars."""
    counts = np.bincount(market.day)
    full = 0.8 * np.median(counts[counts > 0])
    ends = np.flatnonzero(np.r_[market.day[1:] != market.day[:-1], True])
    return [(int(market.day[i]), market.day_names[int(market.day[i])], float(market.m15["close"][i]))
            for i in ends.tolist() if counts[market.day[i]] >= full]


def regime_report(market, spec: dict, data: dict, capital: float, decisions: list) -> dict:
    days = sessions(market)
    daily = 10_000.0 * (data["values"][:, 1] - data["values"][:, 0]) / capital
    by_date = {(d["fold"], d["session_date"]): value for d, value in zip(data["dates"], daily)}
    out = []
    for fold in market.folds(spec["folds"]):
        low, high = int(market.day[fold["train_start"]]), int(market.day[fold["train_end"] - 1])
        found = regimes([c for _, _, c in days], [low <= number <= high for number, _, _ in days])
        state = {name: s for (_, name, _), s in zip(days, found["states"])}
        inside = [(name, state.get(name, "unknown")) for f, name in by_date if f == fold["fold"]]
        states = {}
        for wanted in ("high", "normal", "unknown"):
            values = [by_date[(fold["fold"], name)] for name, s in inside if s == wanted]
            flags = [s == wanted for _, s in inside]
            states[wanted] = {"days": len(values), "share": len(values) / len(inside) if inside else 0.0,
                              "episodes": sum(a and not b for a, b in zip(flags, [False] + flags)),
                              "mean_delta_bp": float(np.mean(values)) if values else None,
                              "opportunities": sum(f == fold["fold"] and state.get(name, "unknown") == wanted
                                                   for f, name in decisions)}
        out.append({"fold": fold["fold"], "threshold": found["threshold"], "states": states,
                    "transitions": sum(a[1] != b[1] for a, b in zip(inside, inside[1:]))})
    return {"rule": "std %d return log sesi lengkap sebelumnya > kuantil %d%% train" % (VOL_SESSIONS, HIGH_QUANTILE * 100),
            "folds": out, "note": "Deskriptif. Menjadikan keadaan sebagai filter entry perlu kandidat baru dan replay."}


def study(markets, job, progress) -> dict:
    market, item, params, extra = markets[0], job["protocols"][0], job["params"], job["extra"]
    spec = item["spec"]
    capital, criteria = spec["account"]["capital"], spec["criteria"]
    replicates, seed, block = params["replicates"], params["seed"], criteria["block_days"]
    tables = {case: table(extra["daily"], case) for case in COST_CASES}
    base = tables["base"]
    daily = 10_000.0 * (base["values"][:, 1] - base["values"][:, 0]) / capital
    lengths = sorted({block, acf_length(daily), *EXTRA_LENGTHS, *params["lengths"]})
    others = extra["other_p"]
    results, done, total = {}, 0, len(lengths) * len(COST_CASES)
    for length in lengths:
        results[str(length)] = {}
        for case in COST_CASES:
            progress(done, total)
            found = resample(tables[case], capital, criteria["delta_bp"], length, replicates, seed,
                             criteria["max_drawdown_percent"])
            found["p_adj"] = stats.holm([found["p"]] + others)[0]
            results[str(length)][case] = found
            done += 1
    primary = results[str(block)]["base"]
    again = resample(base, capital, criteria["delta_bp"], block, replicates, seed + 1,
                     criteria["max_drawdown_percent"])
    warnings = []  # none about 1/(R+1): the p is the analytic batch t, not a count of resamples
    if base["gaps"]:
        warnings.append("%d hari memuat gap data; blok tidak menyeberanginya." % base["gaps"])
    if len(daily) / block < 20:
        warnings.append("Blok efektif n/L = %.0f < 20: inferensi ditahan, baca tiap fold terpisah." % (len(daily) / block))
    people = primary["delta_bp"]["population"]
    if people["days_excluded"]:
        warnings.append(left_out(people) + " Lintasan, fan chart, drawdown dan rezim tetap memakai semua hari.")
    used = people["days_used"] or people["days_total"]
    warnings += primary["degenerate"]
    progress(total, total)
    evidence = [{"name": "robust.delta_bp", "kind": "delta_bp", "arm": "bos-control", "slice": "test",
                 "n": used, "population": people, "value": primary["delta_bp"]["estimate"], "unit": "bp_per_day",
                 "ci": primary["delta_bp"]["ci"], "p_raw": primary["p"], "p_adj": primary["p_adj"],
                 "inference": "descriptive",
                 "quality": "insufficient" if used / block < 20 or primary["degenerate"] else "ok"}]
    return {"lengths": results, "method": stats.METHOD, "primary_length": block, "replicates": replicates, "seed": seed,
            "state_as_of": "awal sesi", "state_label": "filtered",
            "draws_digest": draws_digest(base["domains"], block, replicates, seed),
            "observed": observed(base, capital), "fan": fan(base, capital, block, replicates, seed),
            "seed_check": {"seed": seed + 1, "ci": again["delta_bp"]["ci"]},
            "diagnostics": {"iid": resample(base, capital, criteria["delta_bp"], 1, replicates, seed)["delta_bp"],
                            "moving_block": {"ci": moving_block(daily, base["domains"], block, replicates, seed)}},
            "regimes": regime_report(market, spec, base, capital, [tuple(d) for d in extra["decisions"]]),
            "warnings": warnings + ["Drawdown dihitung dari penutupan harian: stop-out intraday bisa terlewat."],
            "evidence": evidence}
