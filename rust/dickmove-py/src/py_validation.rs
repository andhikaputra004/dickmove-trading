//! PyO3 bindings for Wave 2: risk metrics, statistical validation (MC/Bootstrap/PSR/DSR),
//! purged walk-forward splits, and Portfolio X-Ray + FUSED correlation regime.

use dickmove_core::portfolio_xray::{
    hysteresis as core_hysteresis, xray as core_xray, EDGE_CORRELATION,
};
use dickmove_core::validation::{
    bootstrap_sharpe_ci as core_bootstrap, daily_mtm_metrics as core_daily_mtm,
    deflated_sharpe_ratio as core_dsr, drawdown_episodes as core_drawdown_episodes,
    monte_carlo_permutation as core_mc, probabilistic_sharpe_ratio as core_psr,
    purged_walk_forward_splits as core_splits, sharpe_moments as core_sharpe_moments,
    DailyMtmMetrics, DrawdownEpisode,
};
use numpy::PyReadonlyArray1;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};

fn episodes_to_py<'py>(py: Python<'py>, episodes: &[DrawdownEpisode]) -> PyResult<Bound<'py, PyList>> {
    let list = PyList::empty(py);
    for ep in episodes {
        let d = PyDict::new(py);
        d.set_item("start", ep.start)?;
        d.set_item("trough", ep.trough)?;
        d.set_item("recovery", ep.recovery)?;
        d.set_item("depth_pct", ep.depth_pct)?;
        d.set_item("duration_bars", ep.duration_bars)?;
        list.append(d)?;
    }
    Ok(list)
}

pub(crate) fn daily_mtm_to_pydict<'py>(
    py: Python<'py>,
    m: &DailyMtmMetrics,
) -> PyResult<Bound<'py, PyDict>> {
    let d = PyDict::new(py);
    d.set_item("daily_observations", m.daily_observations)?;
    d.set_item("sharpe", m.sharpe)?;
    d.set_item("sortino", m.sortino)?;
    d.set_item("calmar", m.calmar)?;
    d.set_item("var_95", m.var_95)?;
    d.set_item("cvar_95", m.cvar_95)?;
    d.set_item("var_99", m.var_99)?;
    d.set_item("cvar_99", m.cvar_99)?;
    d.set_item("max_drawdown_daily_percent", m.max_drawdown_daily_percent)?;
    d.set_item("drawdown_episodes", episodes_to_py(py, &m.drawdown_episodes)?)?;
    Ok(d)
}

#[pyfunction]
pub fn drawdown_episodes(
    py: Python<'_>,
    times: PyReadonlyArray1<'_, i64>,
    series: PyReadonlyArray1<'_, f64>,
    top: usize,
) -> PyResult<Py<PyList>> {
    let ts = times.as_slice()?;
    let ss = series.as_slice()?;
    let eps = py.detach(|| core_drawdown_episodes(ts, ss, top));
    Ok(episodes_to_py(py, &eps)?.unbind())
}

#[pyfunction]
pub fn daily_mtm_metrics(
    py: Python<'_>,
    times: PyReadonlyArray1<'_, i64>,
    equity: PyReadonlyArray1<'_, f64>,
    capital: f64,
) -> PyResult<Py<PyDict>> {
    let ts = times.as_slice()?;
    let eq = equity.as_slice()?;
    let m = py.detach(|| core_daily_mtm(ts, eq, capital));
    Ok(daily_mtm_to_pydict(py, &m)?.unbind())
}

#[pyfunction]
pub fn sharpe_moments(
    py: Python<'_>,
    returns: PyReadonlyArray1<'_, f64>,
) -> PyResult<Option<Py<PyDict>>> {
    let rs = returns.as_slice()?;
    let Some(m) = core_sharpe_moments(rs) else {
        return Ok(None);
    };
    let d = PyDict::new(py);
    d.set_item("sharpe", m.sharpe)?;
    d.set_item("skew", m.skew)?;
    d.set_item("kurtosis", m.kurtosis)?;
    d.set_item("n", m.n)?;
    Ok(Some(d.unbind()))
}

#[pyfunction]
#[pyo3(signature = (returns, sr_benchmark=0.0))]
pub fn probabilistic_sharpe_ratio(
    returns: PyReadonlyArray1<'_, f64>,
    sr_benchmark: f64,
) -> PyResult<Option<f64>> {
    Ok(core_psr(returns.as_slice()?, sr_benchmark))
}

#[pyfunction]
#[pyo3(signature = (returns, n_trials, trials_sr_variance=None))]
pub fn deflated_sharpe_ratio(
    returns: PyReadonlyArray1<'_, f64>,
    n_trials: isize,
    trials_sr_variance: Option<f64>,
) -> PyResult<Option<f64>> {
    if n_trials < 1 {
        return Err(PyValueError::new_err("n_trials harus >= 1."));
    }
    core_dsr(returns.as_slice()?, n_trials as usize, trials_sr_variance)
        .map_err(PyValueError::new_err)
}

#[pyfunction]
pub fn purged_walk_forward_splits(
    py: Python<'_>,
    n_bars: isize,
    n_folds: isize,
    train_ratio: f64,
    embargo_bars: isize,
) -> PyResult<Py<PyList>> {
    if n_bars < 1 || n_folds < 1 {
        return Err(PyValueError::new_err("Argumen walk-forward tidak valid."));
    }
    let splits = core_splits(n_bars as usize, n_folds as usize, train_ratio, embargo_bars)
        .map_err(PyValueError::new_err)?;
    let list = PyList::empty(py);
    for s in splits {
        let d = PyDict::new(py);
        d.set_item("fold", s.fold)?;
        d.set_item("train_start", s.train_start)?;
        d.set_item("train_end", s.train_end)?;
        d.set_item("test_start", s.test_start)?;
        d.set_item("test_end", s.test_end)?;
        list.append(d)?;
    }
    Ok(list.unbind())
}

#[pyfunction]
pub fn monte_carlo_permutation(
    py: Python<'_>,
    pnl: PyReadonlyArray1<'_, f64>,
    capital: f64,
    n_simulations: isize,
    seed: i64,
) -> PyResult<Py<PyDict>> {
    if n_simulations < 1 {
        return Err(PyValueError::new_err("n_simulations harus >= 1."));
    }
    let slice = pnl.as_slice()?;
    let res = py
        .detach(|| core_mc(slice, capital, n_simulations as usize, seed as u64))
        .map_err(PyValueError::new_err)?;
    let d = PyDict::new(py);
    d.set_item("n_simulations", res.n_simulations)?;
    d.set_item("n_trades", res.n_trades)?;
    d.set_item("seed", seed)?;
    d.set_item("observed_sharpe", res.observed_sharpe)?;
    d.set_item("p_value_sharpe", res.p_value_sharpe)?;
    d.set_item("observed_max_dd_percent", res.observed_max_dd_percent)?;
    d.set_item("p_value_max_dd", res.p_value_max_dd)?;
    d.set_item("sharpe_p5", res.sharpe_p5)?;
    d.set_item("sharpe_p95", res.sharpe_p95)?;
    d.set_item("max_dd_percent_p95", res.max_dd_percent_p95)?;
    let paths = PyDict::new(py);
    for (name, vec) in ["p5", "p25", "p50", "p75", "p95"]
        .iter()
        .zip(res.equity_paths.into_iter())
    {
        paths.set_item(*name, vec)?;
    }
    d.set_item("equity_paths", paths)?;
    d.set_item("equity_path_index", res.equity_path_index)?;
    Ok(d.unbind())
}

#[pyfunction]
pub fn bootstrap_sharpe_ci(
    py: Python<'_>,
    equity: PyReadonlyArray1<'_, f64>,
    n_bootstrap: isize,
    confidence: f64,
    seed: i64,
    periods: f64,
) -> PyResult<Py<PyDict>> {
    let slice = equity.as_slice()?;
    let res = py
        .detach(|| core_bootstrap(slice, n_bootstrap.max(0) as usize, confidence, seed as u64, periods))
        .map_err(PyValueError::new_err)?;
    let d = PyDict::new(py);
    d.set_item("ci_lower", res.ci_lower)?;
    d.set_item("ci_upper", res.ci_upper)?;
    d.set_item("median_sharpe", res.median_sharpe)?;
    d.set_item("prob_positive", res.prob_positive)?;
    d.set_item("confidence", res.confidence)?;
    d.set_item("n_bootstrap", res.n_bootstrap)?;
    d.set_item("n_returns", res.n_returns)?;
    d.set_item("seed", seed)?;
    Ok(d.unbind())
}

#[pyfunction]
pub fn hysteresis(scores: Vec<Option<f64>>, enter: f64, exit: f64) -> Vec<bool> {
    core_hysteresis(&scores, enter, exit)
}

#[pyfunction]
#[pyo3(signature = (run_ids, labels, runs_times, runs_equity, capitals, weights=None, regime_window=20))]
pub fn portfolio_xray(
    py: Python<'_>,
    run_ids: Vec<Option<String>>,
    labels: Vec<String>,
    runs_times: Vec<PyReadonlyArray1<'_, i64>>,
    runs_equity: Vec<PyReadonlyArray1<'_, f64>>,
    capitals: Vec<f64>,
    weights: Option<Vec<f64>>,
    regime_window: usize,
) -> PyResult<Py<PyDict>> {
    let t_slices: Vec<&[i64]> = runs_times
        .iter()
        .map(|a| a.as_slice())
        .collect::<Result<_, _>>()?;
    let e_slices: Vec<&[f64]> = runs_equity
        .iter()
        .map(|a| a.as_slice())
        .collect::<Result<_, _>>()?;
    let res = py
        .detach(|| {
            core_xray(
                &t_slices,
                &e_slices,
                &capitals,
                weights.as_deref(),
                regime_window,
            )
        })
        .map_err(PyValueError::new_err)?;

    let out = PyDict::new(py);
    out.set_item("run_ids", run_ids)?;
    out.set_item("labels", &labels)?;
    out.set_item("weights", res.weights)?;

    let align = PyDict::new(py);
    align.set_item("days", res.aligned_days)?;
    align.set_item("start", res.start)?;
    align.set_item("end", res.end)?;
    align.set_item("join", "inner")?;
    align.set_item("dropped_days", res.dropped_days)?;
    out.set_item("alignment", align)?;

    let conc = PyDict::new(py);
    conc.set_item("hhi", res.hhi)?;
    conc.set_item("effective_n", res.effective_n)?;
    conc.set_item("risk_contribution", res.risk_contribution)?;
    conc.set_item("diversification_ratio", res.diversification_ratio)?;
    conc.set_item("top_weight", res.top_weight)?;
    out.set_item("concentration", conc)?;

    let vol = PyDict::new(py);
    vol.set_item("portfolio_annual", res.portfolio_annual_vol)?;
    vol.set_item("runs_annual", res.runs_annual_vol)?;
    out.set_item("volatility", vol)?;

    let metrics_py = daily_mtm_to_pydict(py, &res.metrics)?;
    let eps_py = episodes_to_py(py, &res.metrics.drawdown_episodes)?;
    out.set_item("metrics", metrics_py)?;
    out.set_item("drawdown_episodes", eps_py)?;

    let corr = PyDict::new(py);
    corr.set_item("labels", &labels)?;
    corr.set_item("matrix", res.correlation_matrix)?;
    out.set_item("correlation", corr)?;

    let eq_list = PyList::empty(py);
    for (t, e) in res.equity {
        let p = PyDict::new(py);
        p.set_item("time", t)?;
        p.set_item("equity", e)?;
        eq_list.append(p)?;
    }
    out.set_item("equity", eq_list)?;

    let reg = PyDict::new(py);
    reg.set_item("detector", "FUSED")?;
    reg.set_item("window", res.regime.window)?;
    reg.set_item("enter", res.regime.enter)?;
    reg.set_item("exit", res.regime.exit)?;
    reg.set_item("edge_correlation", EDGE_CORRELATION)?;
    let tl = PyList::empty(py);
    for pt in res.regime.timeline {
        let p = PyDict::new(py);
        p.set_item("time", pt.time)?;
        p.set_item("score", pt.score)?;
        p.set_item("edge_density", pt.edge_density)?;
        p.set_item("mean_correlation", pt.mean_correlation)?;
        p.set_item("crowded", pt.crowded)?;
        tl.append(p)?;
    }
    reg.set_item("timeline", tl)?;
    let segs = PyList::empty(py);
    for s in res.regime.segments {
        let p = PyDict::new(py);
        p.set_item("start", s.start)?;
        p.set_item("end", s.end)?;
        p.set_item("days", s.days)?;
        segs.append(p)?;
    }
    reg.set_item("segments", segs)?;
    reg.set_item("crowded_share", res.regime.crowded_share)?;
    reg.set_item("crowded_now", res.regime.crowded_now)?;
    out.set_item("regime", reg)?;
    Ok(out.unbind())
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(drawdown_episodes, m)?)?;
    m.add_function(wrap_pyfunction!(daily_mtm_metrics, m)?)?;
    m.add_function(wrap_pyfunction!(sharpe_moments, m)?)?;
    m.add_function(wrap_pyfunction!(probabilistic_sharpe_ratio, m)?)?;
    m.add_function(wrap_pyfunction!(deflated_sharpe_ratio, m)?)?;
    m.add_function(wrap_pyfunction!(purged_walk_forward_splits, m)?)?;
    m.add_function(wrap_pyfunction!(monte_carlo_permutation, m)?)?;
    m.add_function(wrap_pyfunction!(bootstrap_sharpe_ci, m)?)?;
    m.add_function(wrap_pyfunction!(hysteresis, m)?)?;
    m.add_function(wrap_pyfunction!(portfolio_xray, m)?)?;
    Ok(())
}
