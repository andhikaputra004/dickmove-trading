"""Standard risk metrics and statistical validation. Pure functions: no I/O, seeded, strict-JSON safe.

Adapted from the ideas in HKUDS/Vibe-Trading (backtest/metrics.py, validation.py, quantlib/*) without its code.
Conventions: Sharpe/Sortino use daily mark-to-market returns, ddof=1, sqrt(252), risk free = 0; losses are positive
in VaR/CVaR; PSR/DSR work on the per-observation Sharpe and non-excess kurtosis (Gaussian = 3.0).
"""
import math
from statistics import NormalDist

import numpy as np

from . import rust_bridge

DAY_MS = 86400_000
TRADING_DAYS = 252
DEGENERATE_DISPERSION = 1e-12  # below this the standard deviation is noise, not risk
MAX_PATH_POINTS = 400
EULER_GAMMA = 0.5772156649015329
_NORMAL = NormalDist()


def finite_safe(value):
    """Plain Python objects with every non-finite number replaced by None, so json.dumps(allow_nan=False) holds."""
    if isinstance(value, dict):
        return {str(k): finite_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)):
        return [finite_safe(v) for v in value]
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(value) else None
    return value


def _sharpe(returns, periods=TRADING_DAYS):
    if len(returns) < 2:
        return None
    std = float(np.std(returns, ddof=1))
    if not math.isfinite(std) or std <= DEGENERATE_DISPERSION:
        return None
    return float(np.mean(returns)) / std * math.sqrt(periods)


def _daily(times, equity, capital):
    """Last equity of every UTC day: (day start ms, equity), with the starting capital as the first prior value."""
    times = np.asarray(times, dtype="int64")
    equity = np.asarray(equity, dtype="float64")
    if not len(times) or len(times) != len(equity):
        return np.array([], dtype="int64"), np.array([], dtype="float64")
    days = times // DAY_MS
    last = np.r_[np.flatnonzero(days[1:] != days[:-1]), len(days) - 1]
    return days[last] * DAY_MS, equity[last]


def _step_returns(values, capital):
    """Return of each step from the value before it; steps that start from a value <= 0 are undefined and dropped."""
    prior = np.r_[capital, values[:-1]]
    ok = (prior > 0) & np.isfinite(values) & np.isfinite(prior)
    return (values[ok] / prior[ok]) - 1.0


def daily_returns(times, equity, capital):
    """Daily mark-to-market returns (UTC days), from the starting capital."""
    _, day_equity = _daily(times, equity, capital)
    return _step_returns(day_equity, capital) if len(day_equity) else np.array([])


def daily_equity(times, equity, capital):
    """Equity at the end of every UTC day, starting with the capital."""
    _, day_equity = _daily(times, equity, capital)
    return np.r_[float(capital), day_equity]


def drawdown_episodes(times, series, top=5) -> list:
    """Worst drawdowns of `series` (times[i] belongs to series[i]), deepest first."""
    native = rust_bridge.get_native("validation")
    if native is not None:
        return native.drawdown_episodes(
            np.ascontiguousarray(times, dtype=np.int64),
            np.ascontiguousarray(series, dtype=np.float64),
            int(top),
        )
    series = np.maximum(np.asarray(series, dtype="float64"), 0.0)
    episodes, peak_index, trough_index, active = [], 0, 0, False
    for i in range(1, len(series)):
        if series[i] >= series[peak_index]:
            if active:
                episodes.append((peak_index, trough_index, i))
                active = False
            peak_index = i
        elif series[peak_index] > 0:
            if not active:
                active, trough_index = True, i
            elif series[i] < series[trough_index]:
                trough_index = i
    if active:
        episodes.append((peak_index, trough_index, None))
    result = []
    for peak, trough, recovery in episodes:
        depth = (series[peak] - series[trough]) / series[peak] * 100
        result.append({"start": int(times[peak]), "trough": int(times[trough]),
                       "recovery": None if recovery is None else int(times[recovery]),
                       "depth_pct": float(depth),
                       "duration_bars": int((len(series) - 1 if recovery is None else recovery) - peak)})
    result.sort(key=lambda e: -e["depth_pct"])
    return result[:top]


def _var_cvar(returns, level):
    """Historical, non-interpolating: the k-th worst return with k = ceil(n * (1 - level)); losses are positive."""
    ordered = np.sort(returns)
    k = max(1, math.ceil(len(ordered) * (1 - level) - 1e-9))
    return max(0.0, -float(ordered[k - 1])), max(0.0, -float(np.mean(ordered[:k])))


def daily_mtm_metrics(times, equity, capital) -> dict:
    """Risk metrics from the equity curve marked to market once a day (UTC)."""
    native = rust_bridge.get_native("validation")
    if native is not None:
        return native.daily_mtm_metrics(
            np.ascontiguousarray(times, dtype=np.int64),
            np.ascontiguousarray(equity, dtype=np.float64),
            float(capital),
        )
    day_times, day_equity = _daily(times, equity, capital)
    returns = _step_returns(day_equity, capital) if len(day_equity) else np.array([])
    out = {"daily_observations": int(len(returns)), "sharpe": None, "sortino": None, "calmar": None,
           "var_95": None, "cvar_95": None, "var_99": None, "cvar_99": None,
           "max_drawdown_daily_percent": 0.0, "drawdown_episodes": []}
    if len(day_equity):
        series = np.maximum(np.r_[capital, day_equity], 0.0)
        stamps = np.r_[day_times[0] - DAY_MS, day_times]
        peaks = np.maximum.accumulate(series)
        with np.errstate(divide="ignore", invalid="ignore"):
            fraction = np.where(peaks > 0, (peaks - series) / peaks, 0.0)
        out["max_drawdown_daily_percent"] = float(fraction.max() * 100)
        out["drawdown_episodes"] = drawdown_episodes(stamps, series)
    if len(returns) < 2:
        return finite_safe(out)
    out["sharpe"] = _sharpe(returns)
    downside = math.sqrt(float(np.mean(np.minimum(returns, 0.0) ** 2)))
    if downside > DEGENERATE_DISPERSION:
        out["sortino"] = float(np.mean(returns)) / downside * math.sqrt(TRADING_DAYS)
    depth = out["max_drawdown_daily_percent"] / 100
    if depth > DEGENERATE_DISPERSION:
        out["calmar"] = float(np.mean(returns)) * TRADING_DAYS / depth
    for level, name in ((0.95, "95"), (0.99, "99")):
        out["var_" + name], out["cvar_" + name] = _var_cvar(returns, level)
    return finite_safe(out)


def _pnl_array(trades):
    values = [t["pnl"] if isinstance(t, dict) else t for t in trades]
    array = np.asarray(values, dtype="float64")
    if array.ndim != 1 or not np.isfinite(array).all():
        raise ValueError("PnL trade harus berupa angka berhingga.")
    return array


def _path_stats(paths, pnl):
    """Per-trade Sharpe (not annualised) and max drawdown fraction of each equity path (rows)."""
    prior = paths[:, :-1]
    returns = pnl / prior
    std = returns.std(axis=1, ddof=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        sharpe = np.where(std > DEGENERATE_DISPERSION, returns.mean(axis=1) / std, np.nan)
    peaks = np.maximum.accumulate(paths, axis=1)
    return sharpe, ((peaks - paths) / peaks).max(axis=1)


def monte_carlo_permutation(trades, capital, n_simulations=1000, seed=42) -> dict:
    """Shuffle the order of trade PnLs. Raises ValueError if any equity path reaches <= 0."""
    pnl = _pnl_array(trades)
    native = rust_bridge.get_native("validation")
    if native is not None and isinstance(seed, int):
        return native.monte_carlo_permutation(
            np.ascontiguousarray(pnl, dtype=np.float64), float(capital), int(n_simulations), int(seed)
        )
    if len(pnl) < 2:
        raise ValueError("Monte Carlo butuh minimal 2 trade.")
    if n_simulations < 1:
        raise ValueError("n_simulations harus >= 1.")
    rng = np.random.default_rng(seed)
    shuffled = rng.permuted(np.tile(pnl, (int(n_simulations), 1)), axis=1)
    paths = capital + np.cumsum(shuffled, axis=1)
    observed = capital + np.cumsum(pnl)
    if observed.min() <= 0 or paths.min() <= 0:
        raise ValueError("Jalur ekuitas <= 0: urutan trade tertentu membuat akun bangkrut, validasi ditolak.")
    paths = np.c_[np.full(len(paths), float(capital)), paths]
    observed = np.r_[float(capital), observed]
    sharpe, drawdown = _path_stats(paths, shuffled)
    obs_sharpe, obs_drawdown = (v[0] for v in _path_stats(observed[None, :], pnl[None, :]))
    p_sharpe = p_drawdown = None
    valid = np.isfinite(sharpe)
    if np.isfinite(obs_sharpe) and valid.any():
        p_sharpe = (1 + int(np.sum(sharpe[valid] >= obs_sharpe - 1e-12))) / (int(valid.sum()) + 1)
    p_drawdown = (1 + int(np.sum(drawdown <= obs_drawdown + 1e-12))) / (len(drawdown) + 1)
    keep = np.unique(np.linspace(0, paths.shape[1] - 1, min(paths.shape[1], MAX_PATH_POINTS)).astype(int))
    bands = np.percentile(paths[:, keep], [5, 25, 50, 75, 95], axis=0)
    spread = sharpe[valid]
    return finite_safe({
        "n_simulations": int(n_simulations), "n_trades": int(len(pnl)), "seed": seed,
        "observed_sharpe": obs_sharpe, "p_value_sharpe": p_sharpe,
        "observed_max_dd_percent": obs_drawdown * 100, "p_value_max_dd": p_drawdown,
        "sharpe_p5": float(np.percentile(spread, 5)) if len(spread) else None,
        "sharpe_p95": float(np.percentile(spread, 95)) if len(spread) else None,
        "max_dd_percent_p95": float(np.percentile(drawdown, 95) * 100),
        "equity_paths": dict(zip(("p5", "p25", "p50", "p75", "p95"), bands.tolist())),
        "equity_path_index": keep.tolist(),
    })


def bootstrap_sharpe_ci(equity_curve, n_bootstrap=1000, confidence=0.95, seed=42, periods=TRADING_DAYS) -> dict:
    """Resample the step returns of an equity curve with replacement; Sharpe is annualised with `periods`."""
    equity = np.asarray(equity_curve, dtype="float64")
    if equity.ndim != 1 or not np.isfinite(equity).all() or (equity <= 0).any():
        raise ValueError("Kurva ekuitas harus berhingga dan > 0.")
    native = rust_bridge.get_native("validation")
    if native is not None and isinstance(seed, int):
        return native.bootstrap_sharpe_ci(
            np.ascontiguousarray(equity, dtype=np.float64), int(n_bootstrap), float(confidence), int(seed), float(periods)
        )
    empty = {"ci_lower": None, "ci_upper": None, "median_sharpe": None, "prob_positive": None,
             "confidence": confidence, "n_bootstrap": int(n_bootstrap), "n_returns": 0, "seed": seed}
    if len(equity) < 3:
        return empty
    returns = equity[1:] / equity[:-1] - 1.0
    rng = np.random.default_rng(seed)
    sample = returns[rng.integers(0, len(returns), (int(n_bootstrap), len(returns)))]
    std = sample.std(axis=1, ddof=1)
    ok = std > DEGENERATE_DISPERSION
    if not ok.any():
        return dict(empty, n_returns=int(len(returns)))
    sharpe = sample[ok].mean(axis=1) / std[ok] * math.sqrt(periods)
    alpha = (1 - confidence) / 2 * 100
    return finite_safe(dict(empty, ci_lower=np.percentile(sharpe, alpha), ci_upper=np.percentile(sharpe, 100 - alpha),
                            median_sharpe=np.median(sharpe), prob_positive=np.mean(sharpe > 0),
                            n_returns=len(returns)))


def sharpe_moments(returns):
    """Per-observation Sharpe (NOT annualised), skew and NON-excess kurtosis (fisher=False; Gaussian = 3.0)."""
    native = rust_bridge.get_native("validation")
    if native is not None:
        return native.sharpe_moments(np.ascontiguousarray(returns, dtype=np.float64))
    r = np.asarray(returns, dtype="float64")
    r = r[np.isfinite(r)]
    if len(r) < 4:
        return None
    std = float(r.std(ddof=1))
    if std <= DEGENERATE_DISPERSION:
        return None
    centred = r - r.mean()
    m2 = float(np.mean(centred ** 2))
    return {"sharpe": float(r.mean()) / std, "skew": float(np.mean(centred ** 3)) / m2 ** 1.5,
            "kurtosis": float(np.mean(centred ** 4)) / m2 ** 2, "n": int(len(r))}


def _variance_term(m):
    sr = m["sharpe"]
    return 1 - m["skew"] * sr + (m["kurtosis"] - 1) / 4 * sr ** 2


def probabilistic_sharpe_ratio(returns, sr_benchmark=0.0):
    """P(true Sharpe > benchmark) (Bailey & Lopez de Prado). The benchmark is per observation too."""
    native = rust_bridge.get_native("validation")
    if native is not None:
        return native.probabilistic_sharpe_ratio(np.ascontiguousarray(returns, dtype=np.float64), float(sr_benchmark))
    m = sharpe_moments(returns)
    if m is None:
        return None
    term = _variance_term(m)
    if term <= 0:
        return None
    return _NORMAL.cdf((m["sharpe"] - sr_benchmark) * math.sqrt(m["n"] - 1) / math.sqrt(term))


def deflated_sharpe_ratio(returns, n_trials, trials_sr_variance=None):
    """PSR against the best Sharpe expected from `n_trials` unskilled trials. One trial = plain PSR.

    `trials_sr_variance` is the variance of the per-observation Sharpe across trials; without it the sampling
    variance of this strategy's own Sharpe estimate is used.
    """
    native = rust_bridge.get_native("validation")
    if native is not None:
        return native.deflated_sharpe_ratio(
            np.ascontiguousarray(returns, dtype=np.float64),
            int(n_trials),
            None if trials_sr_variance is None else float(trials_sr_variance),
        )
    if n_trials < 1:
        raise ValueError("n_trials harus >= 1.")
    m = sharpe_moments(returns)
    if m is None:
        return None
    benchmark = 0.0
    if n_trials > 1:
        variance = trials_sr_variance if trials_sr_variance is not None else _variance_term(m) / (m["n"] - 1)
        if variance < 0 or not math.isfinite(variance):
            return None
        benchmark = math.sqrt(variance) * ((1 - EULER_GAMMA) * _NORMAL.inv_cdf(1 - 1 / n_trials)
                                           + EULER_GAMMA * _NORMAL.inv_cdf(1 - 1 / (n_trials * math.e)))
    return probabilistic_sharpe_ratio(returns, benchmark)


def detect_boundary_leakage(splits, embargo_bars) -> list:
    """Problems found in `splits` (ends are exclusive); an empty list means no leakage across any boundary."""
    problems = []
    for s in splits:
        if s["train_start"] >= s["train_end"] or s["test_start"] >= s["test_end"]:
            problems.append("fold %s: rentang kosong" % s.get("fold"))
        if s["test_start"] - s["train_end"] < embargo_bars:
            problems.append("fold %s: jarak train->test %d < embargo %d"
                            % (s.get("fold"), s["test_start"] - s["train_end"], embargo_bars))
    for a, b in zip(splits, splits[1:]):
        if b["train_start"] - a["test_end"] < embargo_bars:
            problems.append("fold %s->%s: tumpang tindih atau jarak %d < embargo %d"
                            % (a.get("fold"), b.get("fold"), b["train_start"] - a["test_end"], embargo_bars))
    return problems


def purged_walk_forward_splits(n_bars, n_folds, train_ratio, embargo_bars) -> list:
    """Consecutive folds, each train then test; `embargo_bars` are skipped between train and test and between folds.

    Ranges are [start, end) bar indices. The embargo comes out of the test side so train_ratio is the train share
    of each fold window.
    """
    native = rust_bridge.get_native("validation")
    if native is not None:
        return native.purged_walk_forward_splits(int(n_bars), int(n_folds), float(train_ratio), int(embargo_bars))
    if n_folds < 1 or not 0 < train_ratio < 1 or embargo_bars < 0 or n_bars < 1:
        raise ValueError("Argumen walk-forward tidak valid.")
    window = (n_bars - (n_folds - 1) * embargo_bars) // n_folds
    train_len = int(window * train_ratio)
    test_len = window - train_len - embargo_bars
    if train_len < 1 or test_len < 1:
        raise ValueError("Data terlalu pendek untuk %d fold dengan embargo %d bar." % (n_folds, embargo_bars))
    splits = []
    for fold in range(n_folds):
        start = fold * (window + embargo_bars)
        splits.append({"fold": fold + 1, "train_start": start, "train_end": start + train_len,
                       "test_start": start + train_len + embargo_bars, "test_end": start + window})
    problems = detect_boundary_leakage(splits, embargo_bars)
    if problems or splits[-1]["test_end"] > n_bars:
        raise AssertionError("Kebocoran batas split: %s" % "; ".join(problems))
    return splits
