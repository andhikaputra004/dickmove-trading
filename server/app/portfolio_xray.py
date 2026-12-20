"""Portfolio Risk X-Ray and Correlation Regime over several stored runs. Pure functions: no I/O, strict-JSON safe.

Adapted from the ideas in HKUDS/Vibe-Trading (backtest/risk_xray.py, regime.py) without its code.
The runs' daily mark-to-market returns (UTC days) are aligned with an inner join and no filling: a day counts only
when every run has an equity point on it. The portfolio is rebalanced daily to fixed weights.
"""
import math

import numpy as np
import pandas as pd

from . import rust_bridge, validation
from .validation import DAY_MS, TRADING_DAYS, finite_safe

MIN_RUNS = 2
MIN_DAYS = 3
REGIME_WINDOW = 20
REGIME_ENTER = 0.65
REGIME_EXIT = 0.45
EDGE_CORRELATION = 0.5  # a pair is an edge when its rolling correlation is at least this
PORTFOLIO_BASE = 100.0


def _label(run):
    return str(run.get("symbol") or run.get("strategy") or run.get("id"))


def _day_returns(run):
    """Return of each UTC day (marked at the last equity point of the day) from the day before, or the capital."""
    points = run.get("equity") or []
    times = np.asarray([p["timestamp"] for p in points], dtype="int64")
    equity = np.asarray([p["equity"] for p in points], dtype="float64")
    capital = float((run.get("config") or {}).get("capital", 0) or 0)
    days, closes = validation._daily(times, equity, capital)
    if not len(days):
        return pd.Series(dtype="float64")
    prior = np.r_[capital, closes[:-1]]
    with np.errstate(divide="ignore", invalid="ignore"):
        returns = np.where((prior > 0) & np.isfinite(closes) & np.isfinite(prior), closes / prior - 1.0, np.nan)
    return pd.Series(returns, index=days)


def aligned_returns(runs):
    """(DataFrame of daily returns with one column per run, the labels). Inner join, no fill, no NaN rows."""
    labels, series = [], []
    for run in runs:
        labels.append(_label(run))
        series.append(_day_returns(run))
    frame = pd.concat(series, axis=1, join="inner", keys=range(len(series))).dropna()
    return frame, labels


def _weights(weights, count):
    if weights is None:
        return np.full(count, 1.0 / count)
    values = np.asarray(weights, dtype="float64")
    if values.shape != (count,) or not np.isfinite(values).all() or (values < 0).any() or values.sum() <= 0:
        raise ValueError("Bobot harus satu angka >= 0 per run, dengan jumlah > 0.")
    return values / values.sum()


def hysteresis(scores, enter=REGIME_ENTER, exit=REGIME_EXIT):
    """Schmitt trigger over time: on at score >= enter, off at score < exit, otherwise keep the state.

    Causal by construction: state[t] depends only on scores[:t + 1]. A NaN score keeps the state.
    """
    native = rust_bridge.get_native("validation")
    if native is not None:
        cleaned = [None if s is None else float(s) for s in scores]
        return native.hysteresis(cleaned, float(enter), float(exit))
    state, out = False, []
    for score in scores:
        if score is not None and not (isinstance(score, float) and math.isnan(score)):
            if not state and score >= enter:
                state = True
            elif state and score < exit:
                state = False
        out.append(state)
    return out


def _fused_scores(values, window):
    """FUSED detector: the mean of two views of the same trailing window, edge density and average correlation.

    Edge density: share of pairs whose correlation is >= EDGE_CORRELATION. Average correlation: mean pairwise
    correlation clipped to [0, 1]. Both use only the last `window` days up to and including each day.
    Returns (score, density, mean_correlation) lists, None before the window is full or when undefined.
    """
    n, k = values.shape
    rows, cols = np.triu_indices(k, 1)
    score, density, mean_corr = [None] * n, [None] * n, [None] * n
    for t in range(window - 1, n):
        block = values[t - window + 1: t + 1]
        std = block.std(axis=0)
        ok = std > validation.DEGENERATE_DISPERSION
        if not ok.all():
            continue  # a constant run has no correlation: no reading rather than an invented one
        corr = np.corrcoef(block, rowvar=False)[rows, cols]
        density[t] = float(np.mean(corr >= EDGE_CORRELATION))
        mean_corr[t] = float(np.mean(corr))
        score[t] = 0.5 * density[t] + 0.5 * float(np.clip(mean_corr[t], 0.0, 1.0))
    return score, density, mean_corr


def correlation_regime(days, values, window=REGIME_WINDOW, enter=REGIME_ENTER, exit=REGIME_EXIT):
    window = max(3, min(int(window), len(values)))
    score, density, mean_corr = _fused_scores(values, window)
    crowded = hysteresis(score, enter, exit)
    timeline = [{"time": int(days[i]), "score": score[i], "edge_density": density[i], "mean_correlation": mean_corr[i],
                 "crowded": crowded[i]} for i in range(len(days))]
    segments, begin = [], None
    for i, flag in enumerate(crowded):
        if flag and begin is None:
            begin = i
        if begin is not None and (not flag or i == len(crowded) - 1):
            last = i if flag else i - 1
            segments.append({"start": int(days[begin]), "end": int(days[last]), "days": last - begin + 1})
            begin = None
    return {"detector": "FUSED", "window": window, "enter": enter, "exit": exit, "edge_correlation": EDGE_CORRELATION,
            "timeline": timeline, "segments": segments,
            "crowded_share": float(np.mean(crowded)) if crowded else 0.0,
            "crowded_now": bool(crowded[-1]) if crowded else False}


def xray(runs, weights=None, regime_window=REGIME_WINDOW) -> dict:
    """Risk X-Ray of the runs held together, plus their correlation regime. Raises ValueError on bad input."""
    if len(runs) < MIN_RUNS:
        raise ValueError("Portfolio X-Ray butuh minimal 2 run.")
    native = rust_bridge.get_native("validation")
    if native is not None:
        w_list = None
        if weights is not None:
            w_arr = np.asarray(weights, dtype="float64")
            if w_arr.shape != (len(runs),):
                raise ValueError("Bobot harus satu angka >= 0 per run, dengan jumlah > 0.")
            w_list = w_arr.tolist()
        run_ids = [None if r.get("id") is None else str(r.get("id")) for r in runs]
        labels = [_label(r) for r in runs]
        runs_times = [np.ascontiguousarray([p["timestamp"] for p in (r.get("equity") or [])], dtype=np.int64) for r in runs]
        runs_equity = [np.ascontiguousarray([p["equity"] for p in (r.get("equity") or [])], dtype=np.float64) for r in runs]
        capitals = [float((r.get("config") or {}).get("capital", 0) or 0) for r in runs]
        return native.portfolio_xray(run_ids, labels, runs_times, runs_equity, capitals, w_list, int(regime_window))
    w = _weights(weights, len(runs))
    frame, labels = aligned_returns(runs)
    if len(frame) < MIN_DAYS:
        raise ValueError("Hari yang tumpang tindih antar run hanya %d (butuh minimal %d): rentang run tidak cukup "
                         "tumpang tindih." % (len(frame), MIN_DAYS))
    days, values = frame.index.to_numpy(dtype="int64"), frame.to_numpy(dtype="float64")
    portfolio = values @ w
    base = PORTFOLIO_BASE * np.cumprod(1.0 + portfolio)
    metrics = validation.daily_mtm_metrics(days + DAY_MS // 2, base, PORTFOLIO_BASE)

    covariance = np.cov(values, rowvar=False, ddof=1) if len(values) > 1 else np.zeros((len(w), len(w)))
    covariance = np.atleast_2d(covariance)
    variance = float(w @ covariance @ w)
    vols = np.sqrt(np.maximum(np.diag(covariance), 0.0))
    risk = None
    diversification = None
    if variance > validation.DEGENERATE_DISPERSION ** 2:
        risk = (w * (covariance @ w) / variance).tolist()
        if float(w @ vols) > 0:
            diversification = float(w @ vols) / math.sqrt(variance)
    hhi = float(np.sum(w ** 2))

    std = values.std(axis=0, ddof=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        matrix = np.corrcoef(values, rowvar=False) if len(values) > 1 else np.eye(len(w))
    matrix = [[None if (std[i] <= validation.DEGENERATE_DISPERSION or std[j] <= validation.DEGENERATE_DISPERSION)
               else float(np.clip(matrix[i, j], -1.0, 1.0)) for j in range(len(w))] for i in range(len(w))]
    for i in range(len(w)):  # the diagonal of a defined series is exactly 1
        if matrix[i][i] is not None:
            matrix[i][i] = 1.0

    equity = [{"time": int(days[0] - DAY_MS), "equity": PORTFOLIO_BASE}]
    equity += [{"time": int(d), "equity": float(e)} for d, e in zip(days, base)]
    return finite_safe({
        "run_ids": [r.get("id") for r in runs], "labels": labels, "weights": w.tolist(),
        "alignment": {"days": int(len(frame)), "start": int(days[0]), "end": int(days[-1]), "join": "inner",
                      "dropped_days": int(max(len(_day_returns(r)) for r in runs) - len(frame))},
        "concentration": {"hhi": hhi, "effective_n": 1.0 / hhi, "risk_contribution": risk,
                          "diversification_ratio": diversification, "top_weight": float(w.max())},
        "volatility": {"portfolio_annual": math.sqrt(max(variance, 0.0)) * math.sqrt(TRADING_DAYS),
                       "runs_annual": (vols * math.sqrt(TRADING_DAYS)).tolist()},
        "metrics": metrics,
        "drawdown_episodes": metrics["drawdown_episodes"],
        "correlation": {"labels": labels, "matrix": matrix},
        "equity": equity,
        "regime": correlation_regime(days, values, regime_window),
    })
