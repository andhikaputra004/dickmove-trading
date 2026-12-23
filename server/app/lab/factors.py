"""Q6: does a deeper H1 sweep order the net result of entering at once? A secondary diagnosis, never a gate.

Features use only what was closed at the decision bar `i0`; labels are executable prices after it, with the protocol's
costs; a label that cannot be computed is missing with a reason, never zero. The rank correlation (IC) is computed
per symbol and fold on the test windows, its interval by resampling whole trading days."""
from datetime import datetime, timezone

import numpy as np

from ..backtest import rollover_nights
from ..instruments import quote_to_account_rate
from . import kernels
from .data import DAY_HOUR, DAY_TZ

HORIZONS = (4, 8, 24)
FEATURES = ("sweep_depth", "atr_relative")
ATR_BARS = 20
MIN_SYMBOLS = 10  # a cross section of ranks needs at least this many markets at one moment
MIN_BUCKET = 5


def session(time_ms: int) -> str:
    hour = datetime.fromtimestamp(time_ms / 1000, timezone.utc).hour
    return "asia" if hour < 7 else "london" if hour < 13 else "new_york" if hour < 21 else "late"


def atr(market, h1_index: int):
    """Mean true range of the ATR_BARS closed H1 candles before the sweep candle; None when there are too few."""
    first = h1_index - ATR_BARS
    if first < 1:
        return None
    # the warmup (and the close before it) must lie in the same unbroken stretch as the sweep candle
    bars = np.searchsorted(market.m15["time"], market.h1["time"][[first - 1, h1_index]])
    if market.segment[bars[0]] != market.segment[min(bars[1], len(market) - 1)]:
        return None
    high, low, close = (market.h1[k] for k in ("high", "low", "close"))
    previous = close[first - 1:h1_index - 1]
    top = np.maximum(high[first:h1_index], previous)
    bottom = np.minimum(low[first:h1_index], previous)
    value = float(np.mean(top - bottom))
    return value if value > 0 else None


def features(market, opp: dict) -> dict:
    k, i0 = opp["h1_index"], opp["i0"]
    size = atr(market, k)
    depth = None if size is None or opp["level"] is None else opp["direction"] * (opp["level"] - opp["wick"]) / size
    return {"sweep_depth": None if depth is None else float(depth),
            "atr_relative": None if size is None else float(size / market.m15["close"][i0]),
            "session": session(int(market.m15["end"][i0])), "h4_direction": opp["direction"],
            # an H4 candle that closed with this very decision would be missing with one minute of delay
            "latency_sensitive": opp["htf_end"] == int(market.m15["end"][i0])}


def label(market, opp: dict, horizon: int, fold_end: int, config: dict, symbol: str, nights, start=None) -> dict:
    """Net result, in bp of the capital, of entering after bar `start` (default: the decision bar) and leaving
    `horizon` M15 bars later at the next open; no stop, no target."""
    base, m15 = market.base, market.m15
    at = opp["i0"] if start is None else start
    exit_bar = at + horizon + 1
    missing = None
    if exit_bar >= fold_end:
        missing = "fold_end"
    elif exit_bar >= len(market):
        missing = "data_end"
    elif market.segment[exit_bar] != market.segment[opp["i0"]]:
        missing = "gap"
    if missing:
        return {"net_bp": None, "missing": missing, "entry_at": None, "exit_at": None}
    entry_at, exit_at = int(m15["first"][at + 1]), int(m15["first"][exit_bar])
    direction, spread, slip = opp["direction"], config["spread"], config["slippage"]
    bid_in, bid_out = float(base["open"][entry_at]), float(base["open"][exit_at])
    entry = bid_in + spread + slip if direction == 1 else bid_in - slip
    leave = bid_out - slip if direction == 1 else bid_out + spread + slip
    lots = config["lots"]
    rate = quote_to_account_rate(symbol, config["account_currency"], leave, int(base["time"][exit_at]),
                                 config["fx_rate"])
    swap = 0.0
    if nights is not None:
        swap = lots * config["swap_long" if direction == 1 else "swap_short"] * float(nights[entry_at + 1:exit_at + 1].sum())
    money = direction * (leave - entry) * lots * config["contract_size"] * rate - config["commission"] * lots + swap
    return {"net_bp": float(10_000 * money / config["capital"]), "missing": None,
            "entry_at": int(base["time"][entry_at]), "exit_at": int(base["time"][exit_at])}


def bos_known_at(market, opp: dict, rule: dict) -> int:
    """When the BOS status is settled (audit F): the close of the breaking bar, else the close of the last bar of the
    waiting window. "no_bos" is only known then; an invalidation or gap is reported no earlier than that either."""
    at = opp["bos_index"] if opp["bos"] == "bos" else min(opp["i0"] + rule["wait_bars"], len(market) - 1)
    return int(market.m15["end"][at])


def as_of(rows: list, moment: int) -> list:
    """The factor rows as known at `moment`: undecided rows are left out, later facts are unknown (None)."""
    out = []
    for row in rows:
        if row["decision_at"] > moment:
            continue
        labels = {h: v if row["label_at"][h] is not None and row["label_at"][h] <= moment else None
                  for h, v in row["net_bp"].items()}
        known = row["bos_at"] <= moment
        out.append(dict(row, bos=row["bos"] if known else "unknown", bos_at=row["bos_at"] if known else None,
                        net_bp=labels, label_at={h: row["label_at"][h] if labels[h] is not None else None
                                                 for h in labels},
                        missing={}, available_at=moment))
    return out


def non_overlapping(rows, feature, horizon) -> list:
    """Of the usable rows of one fold, those whose label window starts after the previous kept one ended."""
    kept, free = [], -1
    for row in usable(rows, feature, horizon):
        if row["i0"] > free:
            kept.append(row)
            free = row["i0"] + horizon
    return kept


def shown_row(row: dict, horizons, source: str) -> dict:
    """One accepted opportunity as the study publishes it, with when each column could be known."""
    exits = {str(h): row["labels"][h]["exit_at"] for h in horizons}
    return {"fold": row["fold"], "decision_at": row["decision_at"], "session": row["session"],
            "direction": row["h4_direction"], "sweep_depth": row["sweep_depth"], "atr_relative": row["atr_relative"],
            "bos": row["bos"], "bos_at": row["bos_at"], "net_bp": {str(h): row["labels"][h]["net_bp"] for h in horizons},
            "label_at": exits,
            "missing": {str(h): row["labels"][h]["missing"] for h in horizons if row["labels"][h]["missing"]},
            # when every column of the row was known; per column: decision_at, bos_at, label_at
            "available_at": max([row["bos_at"]] + [v for v in exits.values() if v]), "source": source}


def rows_of(market, item: dict, fold: dict, first: int, last: int, horizons, nights) -> list:
    """One row per accepted opportunity of [first, last), with its features and labels."""
    rule = item["spec"]["rule"]
    config = dict(item["spec"]["costs"], **item["spec"]["account"])
    out = []
    for opp in market.detect(rule, first, last):
        if opp["status"] != "accepted":
            out.append({"fold": fold["fold"], "status": opp["status"]})
            continue
        row = dict(features(market, opp), fold=fold["fold"], status="accepted", i0=opp["i0"], opp=opp,
                   decision_at=int(market.m15["end"][opp["i0"]]), day=int(market.day[opp["i0"]]),
                   bos=opp["bos"], bos_at=bos_known_at(market, opp, rule))
        row["labels"] = {h: label(market, opp, h, last, config, item["symbol"], nights) for h in horizons}
        out.append(row)
    return out


def _design(rows, control_names):
    """Intercept, session and direction dummies and relative volatility (when it is not the feature itself)."""
    columns = [np.ones(len(rows))]
    for name in ("london", "new_york", "late"):
        columns.append(np.array([r["session"] == name for r in rows], dtype=float))
    columns.append(np.array([r["h4_direction"] == 1 for r in rows], dtype=float))
    for name in control_names:
        columns.append(np.array([r[name] for r in rows], dtype=float))
    return np.column_stack(columns)


def train_rank(train, values) -> np.ndarray:
    """Where each value falls in the train distribution, 0..1 (ties take the middle)."""
    ordered = np.sort(np.asarray(train, dtype=float))
    values = np.asarray(values, dtype=float)
    return (np.searchsorted(ordered, values, side="left") + np.searchsorted(ordered, values, side="right")) / (2 * len(ordered))


def day_domains(day, segment, low: int, high: int) -> list:
    """Lengths (in trading days) of the stretches of bars [low, high) that no block may cross: a day holding a data
    gap starts a new one."""
    day, segment = day[low:high], segment[low:high]
    starts = np.flatnonzero(np.r_[True, day[1:] != day[:-1]])
    broken = [bool(np.any(segment[a:b] != segment[max(a - 1, 0)]))
              for a, b in zip(starts, np.r_[starts[1:], len(day)])]
    out = [1]
    for flag in broken[1:]:
        if flag:
            out.append(1)
        else:
            out[-1] += 1
    return out


def usable(rows, feature, horizon):
    return [r for r in rows if r["status"] == "accepted" and r[feature] is not None
            and r["labels"][horizon]["net_bp"] is not None]


def fold_ic(train, test, feature, horizon) -> dict:
    """Raw and residualized IC of one fold; the control coefficients come from the train rows only."""
    mine = usable(test, feature, horizon)
    x = [r[feature] for r in mine]
    y = [r["labels"][horizon]["net_bp"] for r in mine]
    out = {"n": len(mine), "missing": sum(r["status"] == "accepted" for r in test) - len(mine),
           "ties": len(x) - len(set(x)), "ic": kernels.spearman(x, y), "ic_controlled": None}
    controls = [name for name in ("atr_relative",) if name != feature]
    fit = [r for r in usable(train, feature, horizon) if all(r[c] is not None for c in controls)]
    if len(mine) >= kernels.MIN_POINTS and len(fit) >= 10 and all(r[c] is not None for r in mine for c in controls):
        design, seen = _design(fit, controls), _design(mine, controls)
        residual = []
        for values, observed in (([r[feature] for r in fit], x), ([r["labels"][horizon]["net_bp"] for r in fit], y)):
            coefficients = np.linalg.lstsq(design, train_rank(values, values), rcond=None)[0]
            residual.append(np.round(train_rank(values, observed) - seen @ coefficients, 10))
        out["ic_controlled"] = kernels.spearman(residual[0], residual[1])
    return out


def buckets(train, test, feature, horizon) -> dict:
    """Test means in the terciles of the train feature; held back when train has too few per bucket."""
    fit = [r[feature] for r in usable(train, feature, horizon)]
    if len(fit) < 3 * MIN_BUCKET:
        return {"held": "train hanya %d peluang (minimal %d)" % (len(fit), 3 * MIN_BUCKET), "edges": [], "cells": []}
    edges = np.unique(np.quantile(fit, [1 / 3, 2 / 3]))
    if np.bincount(np.searchsorted(edges, fit, side="right"), minlength=len(edges) + 1).min() < MIN_BUCKET:
        edges = np.array([np.median(fit)])
        if np.bincount(np.searchsorted(edges, fit, side="right"), minlength=2).min() < MIN_BUCKET:
            return {"held": "nilai faktor terlalu banyak yang sama", "edges": [], "cells": []}
    cells = [[] for _ in range(len(edges) + 1)]
    for row in usable(test, feature, horizon):
        cells[int(np.searchsorted(edges, row[feature], side="right"))].append(row)
    return {"held": None, "edges": [float(e) for e in edges],
            "cells": [{"bucket": i, "n": len(c), "decisions": [r["decision_at"] for r in c],
                       "mean_bp": float(np.mean([r["labels"][horizon]["net_bp"] for r in c])) if c else None}
                      for i, c in enumerate(cells)]}


def landmark(market, rows, item, folds_end, horizon, nights) -> dict:
    """BOS yes / no, asked at the same bar for everyone (`wait_bars` after the sweep) with returns from there on."""
    wait = item["spec"]["rule"]["wait_bars"]
    config = dict(item["spec"]["costs"], **item["spec"]["account"])
    groups = {name: [] for name in ("bos", "no_bos", "invalidated", "other")}
    for row in rows:
        if row["status"] != "accepted":
            continue
        opp, at = row["opp"], row["i0"] + wait
        found = label(market, opp, horizon, folds_end[row["fold"]], config, item["symbol"], nights, start=at)
        if found["net_bp"] is not None:
            groups[row["bos"] if row["bos"] in groups else "other"].append(found["net_bp"])
    summary = {name: {"n": len(v), "mean_bp": float(np.mean(v)) if v else None} for name, v in groups.items()}
    yes, no = summary["bos"]["mean_bp"], summary["no_bos"]["mean_bp"]
    return {"bar": wait, "horizon": horizon, "groups": summary,
            "difference_bp": None if yes is None or no is None else yes - no,
            "note": "Return dihitung sejak sesudah bar landmark untuk semua kelompok."}


def study(markets, job, progress) -> dict:
    market, item, params = markets[0], job["protocols"][0], job["params"]
    horizons = [int(h) for h in params["horizons"]]
    features_wanted = list(params["features"])
    if params["axis"] == "cross_section":
        return {"axis": "cross_section", "horizons": horizons,
                "disabled": "Cross section butuh minimal %d simbol pada waktu keputusan yang sama; hanya ada %d."
                            % (MIN_SYMBOLS, len(markets)), "evidence": []}
    spec = item["spec"]
    costs = spec["costs"]
    nights = None
    if costs["swap_long"] or costs["swap_short"]:
        nights = rollover_nights(market.base["time"], DAY_TZ, DAY_HOUR, int(costs["swap_triple_day"]))
    folds = market.folds(spec["folds"])
    train, test, offsets, domains = {}, {}, {}, {}
    for number, fold in enumerate(folds):
        progress(number, len(folds))
        train[fold["fold"]] = rows_of(market, item, fold, fold["train_start"], fold["train_end"], horizons, nights)
        test[fold["fold"]] = rows_of(market, item, fold, fold["test_start"], fold["test_end"], horizons, nights)
        window = np.unique(market.day[fold["test_start"]:fold["test_end"]])
        offsets[fold["fold"]] = window
        domains[fold["fold"]] = day_domains(market.day, market.segment, fold["test_start"], fold["test_end"])
    every = [r for f in folds for r in test[f["fold"]]]
    ic, evidence = {}, []
    for feature in features_wanted:
        ic[feature] = {}
        for horizon in horizons:
            cells = [dict(fold_ic(train[f["fold"]], test[f["fold"]], feature, horizon), fold=f["fold"]) for f in folds]
            scored = [c["ic"] for c in cells if c["ic"] is not None]
            x, y, draws = [], [], []
            for f in folds:
                mine = usable(test[f["fold"]], feature, horizon)
                xs = [r[feature] for r in mine]
                ys = [r["labels"][horizon]["net_bp"] for r in mine]
                day = [int(np.searchsorted(offsets[f["fold"]], r["day"])) for r in mine]
                x, y = x + xs, y + ys
                draws.append(kernels.block_ic(xs, ys, day, domains[f["fold"]], params["block_days"],
                                              params["replicates"], params["seed"] + f["fold"]))
            # the interval of the median of the fold ICs: the same statistic that is reported
            stacked = np.array(draws)[[c["ic"] is not None for c in cells]]
            medians = np.array([np.median(column[np.isfinite(column)]) for column in stacked.T
                                if np.isfinite(column).any()]) if len(stacked) else np.array([])
            interval = [float(v) for v in np.percentile(medians, [2.5, 97.5])] if len(medians) else None
            apart = [r for f in folds for r in non_overlapping(test[f["fold"]], feature, horizon)]
            cell = {"non_overlapping": {"n": len(apart), "pooled": kernels.spearman(
                        [r[feature] for r in apart], [r["labels"][horizon]["net_bp"] for r in apart])},
                    "folds": cells, "n": sum(c["n"] for c in cells), "missing": sum(c["missing"] for c in cells),
                    "median": float(np.median(scored)) if scored else None, "pooled": kernels.spearman(x, y),
                    "median_ci": interval,
                    "buckets": [dict(buckets(train[f["fold"]], test[f["fold"]], feature, horizon), fold=f["fold"])
                                for f in folds]}
            ic[feature][str(horizon)] = cell
            evidence.append({"name": "ic.%s.%d" % (feature, horizon), "kind": "ic", "arm": "control",
                             "slice": "test", "n": cell["n"], "value": cell["median"], "unit": "rank_ic",
                             "ci": interval, "inference": "descriptive",
                             "quality": "ok" if cell["median"] is not None else "insufficient"})
    dropped = {}
    for row in every:
        if row["status"] != "accepted":
            dropped[row["status"]] = dropped.get(row["status"], 0) + 1
    for horizon in horizons:
        for row in every:
            if row["status"] == "accepted" and row["labels"][horizon]["missing"]:
                key = "label_%d_%s" % (horizon, row["labels"][horizon]["missing"])
                dropped[key] = dropped.get(key, 0) + 1
    accepted = [r for r in every if r["status"] == "accepted"]
    ends = {f["fold"]: f["test_end"] for f in folds}
    shown = [shown_row(r, horizons, item["partition_sha256"][:12]) for r in accepted]
    progress(len(folds), len(folds))
    return {"axis": "time_series", "horizons": horizons, "features": features_wanted, "disabled": None,
            "symbol": item["symbol"], "ic": ic, "rows": shown, "dropped_by_reason": dropped,
            "not_estimable": {"h4_direction": "Filter H4 membuatnya konstan di setiap arah; arah hanya dipakai sebagai kontrol.",
                              "spread": "Data hanya punya harga bid; spread adalah asumsi tetap."},
            "coverage": {"accepted": len(accepted), "swept": len(every), "test_days": int(sum(len(w) for w in offsets.values())),
                         "latency_sensitive": sum(r["latency_sensitive"] for r in accepted),
                         # neighbours whose label windows share bars, per horizon (and the same fold)
                         "overlapping_labels": {str(h): sum(a["fold"] == b["fold"] and b["i0"] - a["i0"] <= h
                                                            for a, b in zip(accepted, accepted[1:]))
                                                for h in horizons}},
            "landmark": landmark(market, every, item, ends, max(horizons), nights),
            "warnings": ["IC adalah diagnosis sekunder pada data pengembangan, bukan syarat promosi.",
                         "CI IC belum dikalibrasi pada label yang tumpang tindih; bandingkan dengan subset tidak bertumpuk."],
            "evidence": evidence}
