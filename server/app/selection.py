"""DIAGNOSIS 06: honest candidate selection. Pure functions (no I/O): grid, chronological folds, criteria, ranking,
overfitting report and the overlap check behind the sealed final period.

Everything here works on window metrics the caller got from the normal engine; nothing here runs a backtest.
"""
import itertools
import math
import os

import numpy as np

from . import validation

ENV = "DICKMOVE_DIAG_SELECTION"
VERSION = 1
MAX_CANDIDATES = 25
MAX_FOLDS = 6
MIN_SELECT_TRADES = 5   # a fold's pick needs this many train trades, else the fold has no pick
COMPONENTS = ("stability", "drawdown", "expectancy", "sensitivity", "cost")
DEFAULT_CRITERIA = {"weights": {name: 1.0 for name in COMPONENTS}, "cost_multiplier": 1.5, "min_test_trades": 30}
DEFINITIONS = {
    "stability": "Share of test windows with a net expectancy above zero (a window without trades does not count).",
    "drawdown": "Worst max drawdown % over the test windows (smaller is better).",
    "expectancy": "Net profit per trade pooled over all test windows.",
    "sensitivity": "How much better the candidate is than its grid neighbours: (own - mean neighbours) / (|own| + |mean neighbours|). "
                   "A spike among weaker neighbours scores badly.",
    "cost": "Pooled test expectancy when spread, slippage and commission are multiplied by cost_multiplier.",
    "score": "Weighted mean of the percentile rank of each component among the eligible candidates (1 best, 0 worst).",
    "eligible": "Pooled test trades >= min_test_trades. Candidates that are not eligible rank last.",
    "walk_forward_efficiency": "Mean test expectancy of the fold picks / mean train expectancy of the fold picks.",
}


def enabled() -> bool:
    return os.environ.get(ENV, "1") != "0"


class Rejected(ValueError):
    """A study definition that cannot be honest (bad grid, bad criteria, no room for a final period)."""


# ---- grid and criteria

def candidates(axes) -> list:
    """The grid, in a fixed order, each with its integer coordinates (for the neighbour relation)."""
    if not 1 <= len(axes) <= 2:
        raise Rejected("Grid seleksi memakai 1 atau 2 sumbu parameter.")
    names = [axis["param"] for axis in axes]
    if len(set(names)) != len(names):
        raise Rejected("Parameter yang sama dipakai di dua sumbu.")
    values = [list(dict.fromkeys(axis["values"])) for axis in axes]
    if any(not v for v in values):
        raise Rejected("Setiap sumbu butuh minimal satu nilai.")
    if math.prod(len(v) for v in values) > MAX_CANDIDATES:
        raise Rejected("Grid terlalu besar: batas %d kandidat." % MAX_CANDIDATES)
    return [{"index": i, "params": dict(zip(names, combo)), "coords": list(coords)}
            for i, (coords, combo) in enumerate(zip(itertools.product(*(range(len(v)) for v in values)),
                                                    itertools.product(*values)))]


def normalize_criteria(raw) -> dict:
    """Criteria are mandatory and complete before any trial; unknown components or a zero total weight are refused."""
    if not isinstance(raw, dict):
        raise Rejected("Kriteria wajib diisi sebelum percobaan.")
    weights = dict(DEFAULT_CRITERIA["weights"], **(raw.get("weights") or {}))
    if set(weights) - set(COMPONENTS):
        raise Rejected("Komponen kriteria tidak dikenal: %s" % ", ".join(sorted(set(weights) - set(COMPONENTS))))
    if any(isinstance(w, bool) or not isinstance(w, (int, float)) or w < 0 or not math.isfinite(w) for w in weights.values()):
        raise Rejected("Bobot kriteria harus angka tak negatif.")
    if sum(weights.values()) <= 0:
        raise Rejected("Minimal satu bobot kriteria harus lebih dari nol.")
    multiplier = raw.get("cost_multiplier", DEFAULT_CRITERIA["cost_multiplier"])
    minimum = raw.get("min_test_trades", DEFAULT_CRITERIA["min_test_trades"])
    if isinstance(multiplier, bool) or not isinstance(multiplier, (int, float)) or not 1 <= multiplier <= 10:
        raise Rejected("cost_multiplier harus antara 1 dan 10.")
    if isinstance(minimum, bool) or not isinstance(minimum, int) or minimum < 1:
        raise Rejected("min_test_trades harus bilangan bulat minimal 1.")
    return {"weights": {name: float(weights[name]) for name in COMPONENTS},
            "cost_multiplier": float(multiplier), "min_test_trades": minimum}


# ---- time: the sealed final period and the chronological folds

def final_boundary(start: int, end: int, day_starts, fraction: float) -> int:
    """First trading day start at or after the point where the last `fraction` of [start, end] begins."""
    if not 0 < fraction < 1:
        raise Rejected("final_fraction harus di antara 0 dan 1.")
    raw = start + (1 - fraction) * (end - start)
    day_starts = np.asarray(day_starts)
    index = int(np.searchsorted(day_starts, raw, side="left"))
    if index >= len(day_starts) or int(day_starts[index]) <= start or int(day_starts[index]) > end:
        raise Rejected("Data terlalu pendek untuk menyisihkan periode final.")
    return int(day_starts[index])


def intersects(start, end, seal_start: int, seal_end: int) -> bool:
    """Does [start, end] touch the sealed period? An open end means 'to the end of the data'."""
    return (end is None or end >= seal_start) and (start is None or start <= seal_end)


def assert_chronological(folds, n_dev_bars: int):
    """Guard: train strictly before test, nothing beyond the development bars, folds in order."""
    previous_end = 0
    for fold in folds:
        if not fold["train_start"] < fold["train_end"] <= fold["test_start"] < fold["test_end"] <= n_dev_bars:
            raise AssertionError("Fold %s tidak kronologis atau menyentuh periode final." % fold["fold"])
        if fold["train_start"] < previous_end:
            raise AssertionError("Fold %s tumpang tindih dengan fold sebelumnya." % fold["fold"])
        previous_end = fold["test_end"]


def fold_windows(n_dev_bars: int, n_folds: int, train_ratio: float, embargo_bars: int) -> list:
    try:
        folds = validation.purged_walk_forward_splits(n_dev_bars, n_folds, train_ratio, embargo_bars)
    except ValueError as error:
        raise Rejected(str(error))
    assert_chronological(folds, n_dev_bars)
    return folds


# ---- metrics and ranking

def expectancy(metrics):
    trades = (metrics or {}).get("trades") or 0
    return (metrics.get("net_profit") or 0.0) / trades if trades else None


def pooled(windows):
    """Net profit per trade and trade count over several windows."""
    trades = sum((w or {}).get("trades") or 0 for w in windows)
    net = sum((w or {}).get("net_profit") or 0.0 for w in windows)
    return (net / trades if trades else None), trades


def percentile_ranks(values) -> list:
    """Percentile of each value among the others, higher is better; ties share the middle: [0, 1], 1 = best."""
    n = len(values)
    if n == 1:
        return [1.0]
    out = []
    for v in values:
        below = sum(1 for w in values if w < v)
        equal = sum(1 for w in values if w == v) - 1
        out.append((below + equal / 2.0) / (n - 1))
    return out


def neighbours(coords, index) -> list:
    """Grid neighbours: one step along exactly one axis."""
    mine = coords[index]
    return [j for j, other in enumerate(coords)
            if j != index and sum(abs(a - b) for a, b in zip(mine, other)) == 1]


def pick(matrix, fold: int):
    """Best candidate of a fold by TRAIN expectancy (ties: lowest index); None if nobody has enough train trades."""
    best, best_value = None, None
    for index, cell in enumerate(matrix[fold]):
        value = expectancy(cell["train"])
        if value is None or (cell["train"].get("trades") or 0) < MIN_SELECT_TRADES:
            continue
        if best_value is None or value > best_value:
            best, best_value = index, value
    return best


def evaluate(grid, matrix, criteria) -> dict:
    """`matrix[fold][candidate]` = {"train", "test", "test_cost"} metric dicts (trades, net_profit, max_drawdown_percent).

    Returns the ranking (best first, ineligible last) and the overfitting report.
    """
    n_folds, n = len(matrix), len(grid)
    coords = [c["coords"] for c in grid]
    rows = []
    for index in range(n):
        tests = [matrix[f][index]["test"] for f in range(n_folds)]
        exp, trades = pooled(tests)
        cost_exp, _ = pooled([matrix[f][index]["test_cost"] for f in range(n_folds)])
        positive = sum(1 for t in tests if (expectancy(t) or 0) > 0)
        worst = max((abs((t or {}).get("max_drawdown_percent") or 0.0) for t in tests), default=0.0)
        rows.append({"index": index, "params": grid[index]["params"], "test_trades": trades, "expectancy": exp,
                     "cost_expectancy": cost_exp, "worst_drawdown_percent": worst,
                     "stability": positive / n_folds,
                     "eligible": exp is not None and trades >= criteria["min_test_trades"]})
    for row in rows:
        near = [rows[j]["expectancy"] for j in neighbours(coords, row["index"]) if rows[j]["expectancy"] is not None]
        if row["expectancy"] is None or not near:
            row["sensitivity"] = 0.0
        else:
            mean = sum(near) / len(near)
            scale = abs(row["expectancy"]) + abs(mean)
            row["sensitivity"] = (row["expectancy"] - mean) / scale if scale else 0.0
    eligible = [row for row in rows if row["eligible"]]
    scores = {name: [] for name in COMPONENTS}
    if eligible:
        scores["stability"] = [r["stability"] for r in eligible]
        scores["drawdown"] = [-r["worst_drawdown_percent"] for r in eligible]
        scores["expectancy"] = [r["expectancy"] for r in eligible]
        scores["sensitivity"] = [-r["sensitivity"] for r in eligible]
        scores["cost"] = [r["cost_expectancy"] if r["cost_expectancy"] is not None else -math.inf for r in eligible]
    weights = criteria["weights"]
    total = sum(weights.values())
    percentiles = {name: percentile_ranks(values) for name, values in scores.items() if values}
    for position, row in enumerate(eligible):
        row["percentiles"] = {name: percentiles[name][position] for name in COMPONENTS}
        row["score"] = sum(weights[name] * row["percentiles"][name] for name in COMPONENTS) / total
    for row in rows:
        if not row["eligible"]:
            row["percentiles"], row["score"] = None, None
            row["reason"] = ("tidak ada trade di jendela uji" if row["expectancy"] is None else
                             "trade uji %d < syarat %d" % (row["test_trades"], criteria["min_test_trades"]))
    ranked = sorted(eligible, key=lambda r: (-r["score"], r["index"])) + [r for r in rows if not r["eligible"]]
    for place, row in enumerate(ranked, start=1):
        row["rank"] = place
    return {"ranking": ranked, "overfitting": overfitting(grid, matrix, n)}


def overfitting(grid, matrix, n_candidates) -> dict:
    """Per fold: the train-selected candidate's train vs test, plus how that pick ranked out of sample."""
    folds, picks_train, picks_test, percentiles = [], [], [], []
    for f, row in enumerate(matrix):
        chosen = pick(matrix, f)
        if chosen is None:
            folds.append({"fold": f + 1, "candidate": None, "params": None, "train_expectancy": None,
                          "test_expectancy": None, "degradation_percent": None, "oos_percentile": None})
            continue
        train, test = expectancy(row[chosen]["train"]), expectancy(row[chosen]["test"])
        degradation = (train - test) / abs(train) * 100.0 if test is not None and train else None
        tests = [(i, expectancy(cell["test"])) for i, cell in enumerate(row)]
        valid = [(i, v) for i, v in tests if v is not None]
        percentile = None
        if test is None:
            percentile = 0.0
        elif valid:
            ranks = percentile_ranks([v for _, v in valid])
            percentile = ranks[[i for i, _ in valid].index(chosen)]
        folds.append({"fold": f + 1, "candidate": chosen, "params": grid[chosen]["params"], "train_expectancy": train,
                      "test_expectancy": test, "degradation_percent": degradation, "oos_percentile": percentile})
        picks_train.append(train)
        picks_test.append(test if test is not None else 0.0)
        percentiles.append(percentile)
    degradations = [f["degradation_percent"] for f in folds if f["degradation_percent"] is not None]
    mean_train = sum(picks_train) / len(picks_train) if picks_train else None
    mean_test = sum(picks_test) / len(picks_test) if picks_test else None
    return {"n_candidates": n_candidates, "n_folds": len(matrix), "n_backtests": 3 * n_candidates * len(matrix),
            "folds": folds,
            "mean_degradation_percent": sum(degradations) / len(degradations) if degradations else None,
            "walk_forward_efficiency": mean_test / mean_train if mean_train else None,
            "mean_oos_percentile": sum(percentiles) / len(percentiles) if percentiles else None,
            "share_below_median": sum(1 for p in percentiles if p < 0.5) / len(percentiles) if percentiles else None}
