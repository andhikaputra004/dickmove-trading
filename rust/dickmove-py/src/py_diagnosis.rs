//! PyO3 bindings for RUST-DIAGNOSIS Wave 1: `diagnosis.py` and `replay_sl.py`.

use dickmove_core::aggregate::BaseBars;
use dickmove_core::diag_bootstrap::{
    bootstrap_difference_ci as core_bootstrap_difference_ci,
    bootstrap_mean_ci as core_bootstrap_mean_ci,
};
use dickmove_core::diagnosis::{
    day_and_hour as core_day_and_hour, diagnose as core_diagnose,
    entry_features as core_entry_features, group_stats as core_group_stats,
    session_labels as core_session_labels, GroupStats, TradeInput,
};
use dickmove_core::replay_sl::{replay as core_replay, ReplayTradeInput, STATUSES};
use numpy::PyReadonlyArray1;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};

fn extract_i64_slice_or_vec(obj: &Bound<'_, PyAny>) -> PyResult<Vec<i64>> {
    if let Ok(arr) = obj.extract::<PyReadonlyArray1<'_, i64>>() {
        if let Ok(s) = arr.as_slice() {
            return Ok(s.to_vec());
        }
    }
    obj.extract::<Vec<i64>>()
}

fn extract_f64_slice_or_vec(obj: &Bound<'_, PyAny>) -> PyResult<Vec<f64>> {
    if let Ok(arr) = obj.extract::<PyReadonlyArray1<'_, f64>>() {
        if let Ok(s) = arr.as_slice() {
            return Ok(s.to_vec());
        }
    }
    obj.extract::<Vec<f64>>()
}

fn extract_diag_trades(trades_list: &Bound<'_, PyList>) -> PyResult<Vec<TradeInput>> {
    let mut out = Vec::with_capacity(trades_list.len());
    for item in trades_list.iter() {
        let d = item.cast::<PyDict>()?;
        let id: i64 = d
            .get_item("id")?
            .ok_or_else(|| PyValueError::new_err("Trade tanpa field 'id'"))?
            .extract()?;
        let entry_index: i64 = match d.get_item("entry_index")? {
            Some(v) => v.extract()?,
            None => 0,
        };
        let entry_time: i64 = match d.get_item("entry_time")? {
            Some(v) => v.extract()?,
            None => 0,
        };
        let direction: i32 = match d.get_item("direction")? {
            Some(v) if !v.is_none() => {
                let raw: i32 = v.extract()?;
                if raw != 0 {
                    raw
                } else {
                    match d.get_item("side")? {
                        Some(s) if s.extract::<String>()? == "long" => 1,
                        _ => -1,
                    }
                }
            }
            _ => match d.get_item("side")? {
                Some(s) if s.extract::<String>()? == "long" => 1,
                _ => -1,
            },
        };
        let pnl: f64 = d
            .get_item("pnl")?
            .ok_or_else(|| PyValueError::new_err("Trade tanpa field 'pnl'"))?
            .extract()?;
        let risk_money: Option<f64> = match d.get_item("risk_money")? {
            Some(v) if !v.is_none() => Some(v.extract()?),
            _ => None,
        };
        out.push(TradeInput {
            id,
            entry_index,
            entry_time,
            direction,
            pnl,
            risk_money,
        });
    }
    Ok(out)
}

fn group_stats_to_pydict(py: Python<'_>, g: &GroupStats, with_key: bool) -> PyResult<Py<PyDict>> {
    let d = PyDict::new(py);
    d.set_item("n", g.n)?;
    d.set_item("wins", g.wins)?;
    d.set_item("win_rate", g.win_rate)?;
    d.set_item("avg_r", g.avg_r)?;
    d.set_item("n_r", g.n_r)?;
    d.set_item("n_without_r", g.n_without_r)?;
    d.set_item("profit_factor", g.profit_factor)?;
    d.set_item("net_pnl", g.net_pnl)?;
    d.set_item("small_sample", g.small_sample)?;
    d.set_item("trade_ids", PyList::new(py, &g.trade_ids)?)?;
    if with_key {
        if let Some(ref ks) = g.key_str {
            d.set_item("key", ks)?;
        } else if let Some(ki) = g.key_int {
            d.set_item("key", ki)?;
        }
        if let Some(ov) = g.overlap {
            d.set_item("overlap", ov)?;
        }
    }
    Ok(d.unbind())
}

#[pyfunction]
pub fn diag_session_labels(
    py: Python<'_>,
    times: &Bound<'_, PyAny>,
) -> PyResult<(Py<PyList>, Py<PyList>)> {
    let ts = extract_i64_slice_or_vec(times)?;
    let (labels, overlaps) = py.detach(|| core_session_labels(&ts));
    Ok((
        PyList::new(py, labels)?.unbind(),
        PyList::new(py, overlaps)?.unbind(),
    ))
}

#[pyfunction]
pub fn diag_day_and_hour(
    py: Python<'_>,
    times: &Bound<'_, PyAny>,
    day_tz: &str,
    day_hour: i32,
) -> PyResult<(Py<PyList>, Py<PyList>)> {
    let ts = extract_i64_slice_or_vec(times)?;
    let (days, hours) = py
        .detach(|| core_day_and_hour(&ts, day_tz, day_hour))
        .map_err(PyValueError::new_err)?;
    Ok((
        PyList::new(py, days)?.unbind(),
        PyList::new(py, hours)?.unbind(),
    ))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
#[pyo3(signature = (trades, base_time, base_open, base_high, base_low, base_close, base_volume, timeframe, day_tz, day_hour, htf=None))]
pub fn diag_entry_features(
    py: Python<'_>,
    trades: &Bound<'_, PyList>,
    base_time: PyReadonlyArray1<'_, i64>,
    base_open: PyReadonlyArray1<'_, f64>,
    base_high: PyReadonlyArray1<'_, f64>,
    base_low: PyReadonlyArray1<'_, f64>,
    base_close: PyReadonlyArray1<'_, f64>,
    base_volume: PyReadonlyArray1<'_, f64>,
    timeframe: &str,
    day_tz: &str,
    day_hour: i32,
    htf: Option<&str>,
) -> PyResult<Py<PyList>> {
    let trade_inputs = extract_diag_trades(trades)?;
    let base = BaseBars {
        time: base_time.as_slice()?,
        open: base_open.as_slice()?,
        high: base_high.as_slice()?,
        low: base_low.as_slice()?,
        close: base_close.as_slice()?,
        volume: base_volume.as_slice()?,
    };
    let features = py
        .detach(|| core_entry_features(&trade_inputs, &base, timeframe, day_tz, day_hour, htf))
        .map_err(PyValueError::new_err)?;

    let out = PyList::empty(py);
    for f in features {
        let d = PyDict::new(py);
        d.set_item("session", f.session)?;
        d.set_item("overlap", f.overlap)?;
        d.set_item("weekday", f.weekday)?;
        d.set_item("hour", f.hour)?;
        d.set_item("direction", f.direction)?;
        d.set_item("regime", f.regime)?;
        d.set_item("volatility", f.volatility)?;
        d.set_item("htf_trend", f.htf_trend)?;
        out.append(d)?;
    }
    Ok(out.unbind())
}

#[pyfunction]
#[pyo3(signature = (trades, min_sample=10))]
pub fn diag_group_stats(
    py: Python<'_>,
    trades: &Bound<'_, PyList>,
    min_sample: usize,
) -> PyResult<Py<PyDict>> {
    let trade_inputs = extract_diag_trades(trades)?;
    let refs: Vec<&TradeInput> = trade_inputs.iter().collect();
    let st = py.detach(|| core_group_stats(&refs, min_sample));
    group_stats_to_pydict(py, &st, false)
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
#[pyo3(signature = (trades, base_time, base_open, base_high, base_low, base_close, base_volume, timeframe, day_tz, day_hour, htf=None, min_sample=10))]
pub fn diag_diagnose(
    py: Python<'_>,
    trades: &Bound<'_, PyList>,
    base_time: PyReadonlyArray1<'_, i64>,
    base_open: PyReadonlyArray1<'_, f64>,
    base_high: PyReadonlyArray1<'_, f64>,
    base_low: PyReadonlyArray1<'_, f64>,
    base_close: PyReadonlyArray1<'_, f64>,
    base_volume: PyReadonlyArray1<'_, f64>,
    timeframe: &str,
    day_tz: &str,
    day_hour: i32,
    htf: Option<&str>,
    min_sample: usize,
) -> PyResult<Py<PyDict>> {
    let trade_inputs = extract_diag_trades(trades)?;
    let base = BaseBars {
        time: base_time.as_slice()?,
        open: base_open.as_slice()?,
        high: base_high.as_slice()?,
        low: base_low.as_slice()?,
        close: base_close.as_slice()?,
        volume: base_volume.as_slice()?,
    };
    let report = py
        .detach(|| {
            core_diagnose(
                &trade_inputs,
                &base,
                timeframe,
                day_tz,
                day_hour,
                htf,
                min_sample,
            )
        })
        .map_err(PyValueError::new_err)?;

    let dims_dict = PyDict::new(py);
    for dim in &report.dimensions {
        let groups_list = PyList::empty(py);
        for g in &dim.groups {
            groups_list.append(group_stats_to_pydict(py, g, true)?)?;
        }
        let rec = PyDict::new(py);
        rec.set_item("n_diff", dim.n_diff)?;
        rec.set_item("pnl_diff", dim.pnl_diff)?;

        let dim_body = PyDict::new(py);
        dim_body.set_item("exclusive", true)?;
        dim_body.set_item("groups", groups_list)?;
        dim_body.set_item("reconciliation", rec)?;
        dims_dict.set_item(dim.name, dim_body)?;
    }

    let out = PyDict::new(py);
    out.set_item("htf", report.htf)?;
    out.set_item("trades", report.trades)?;
    out.set_item("total_pnl", report.total_pnl)?;
    out.set_item("ok", report.ok)?;
    out.set_item("has_session_overlap", report.has_session_overlap)?;
    out.set_item("dimensions", dims_dict)?;
    Ok(out.unbind())
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
#[pyo3(signature = (trades, base_time, base_high, base_low, base_close, timeframe, spread, last_time, n=20, include_trail=false))]
pub fn replay_sl_rust(
    py: Python<'_>,
    trades: &Bound<'_, PyList>,
    base_time: PyReadonlyArray1<'_, i64>,
    base_high: PyReadonlyArray1<'_, f64>,
    base_low: PyReadonlyArray1<'_, f64>,
    base_close: PyReadonlyArray1<'_, f64>,
    timeframe: &str,
    spread: f64,
    last_time: Option<i64>,
    n: usize,
    include_trail: bool,
) -> PyResult<Py<PyDict>> {
    let mut inputs = Vec::with_capacity(trades.len());
    for item in trades.iter() {
        let d = item.cast::<PyDict>()?;
        let reason: String = match d.get_item("reason")? {
            Some(v) if !v.is_none() => v.extract()?,
            _ => continue,
        };
        if reason != "sl" && !(include_trail && reason == "trail") {
            continue;
        }
        let id: i64 = d.get_item("id")?.unwrap().extract()?;
        let side: String = d.get_item("side")?.unwrap().extract()?;
        let direction: i32 = d.get_item("direction")?.unwrap().extract()?;
        let entry_price: f64 = d.get_item("entry_price")?.unwrap().extract()?;
        let exit_price: f64 = d.get_item("exit_price")?.unwrap().extract()?;
        let exit_time: i64 = d.get_item("exit_time")?.unwrap().extract()?;
        let exit_index: usize = d.get_item("exit_index")?.unwrap().extract()?;
        let risk_price: Option<f64> = match d.get_item("risk_price")? {
            Some(v) if !v.is_none() => Some(v.extract()?),
            _ => None,
        };
        let tp: Option<f64> = match d.get_item("tp")? {
            Some(v) if !v.is_none() => Some(v.extract()?),
            _ => None,
        };
        inputs.push(ReplayTradeInput {
            id,
            side,
            direction,
            entry_price,
            exit_price,
            exit_time,
            exit_index,
            risk_price,
            tp,
            reason,
        });
    }

    let times_s = base_time.as_slice()?;
    let high_s = base_high.as_slice()?;
    let low_s = base_low.as_slice()?;
    let close_s = base_close.as_slice()?;

    let report = py
        .detach(|| {
            core_replay(
                &inputs,
                times_s,
                high_s,
                low_s,
                close_s,
                timeframe,
                spread,
                last_time,
                n,
                include_trail,
            )
        })
        .map_err(PyValueError::new_err)?;

    let cases_list = PyList::empty(py);
    for c in &report.cases {
        let cd = PyDict::new(py);
        cd.set_item("trade_id", c.trade_id)?;
        cd.set_item("side", &c.side)?;
        cd.set_item("exit_time", c.exit_time)?;
        cd.set_item("status", c.status)?;
        cd.set_item("truncated", c.truncated)?;
        cd.set_item("window_minutes", c.window_minutes)?;
        cd.set_item("target_r", c.target_r)?;
        cd.set_item("minutes_to_target", c.minutes_to_target)?;
        cd.set_item("max_favorable_r", c.max_favorable_r)?;
        cd.set_item("max_adverse_r", c.max_adverse_r)?;
        cd.set_item("final_move_r", c.final_move_r)?;
        cases_list.append(cd)?;
    }

    let by_status = PyDict::new(py);
    for (idx, name) in STATUSES.iter().enumerate() {
        by_status.set_item(*name, report.summary.by_status[idx])?;
    }
    let summary = PyDict::new(py);
    summary.set_item("cases", report.summary.cases)?;
    summary.set_item("by_status", by_status)?;
    summary.set_item("evaluable", report.summary.evaluable)?;
    summary.set_item("hit_rate", report.summary.hit_rate)?;
    summary.set_item(
        "median_minutes_to_target",
        report.summary.median_minutes_to_target,
    )?;
    summary.set_item(
        "p25_minutes_to_target",
        report.summary.p25_minutes_to_target,
    )?;
    summary.set_item(
        "p75_minutes_to_target",
        report.summary.p75_minutes_to_target,
    )?;
    summary.set_item("avg_max_favorable_r", report.summary.avg_max_favorable_r)?;
    summary.set_item("small_sample", report.summary.small_sample)?;

    let out = PyDict::new(py);
    out.set_item("cases", cases_list)?;
    out.set_item("summary", summary)?;
    Ok(out.unbind())
}

#[pyfunction]
#[pyo3(signature = (values, seed, level=0.95, resamples=1000))]
pub fn diag_bootstrap_mean_ci(
    py: Python<'_>,
    values: &Bound<'_, PyAny>,
    seed: u64,
    level: f64,
    resamples: usize,
) -> PyResult<Option<(f64, f64)>> {
    let vals = extract_f64_slice_or_vec(values)?;
    Ok(py.detach(|| core_bootstrap_mean_ci(&vals, seed, level, resamples)))
}

#[pyfunction]
#[pyo3(signature = (a, b, seed, level=0.95, resamples=1000))]
pub fn diag_bootstrap_difference_ci(
    py: Python<'_>,
    a: &Bound<'_, PyAny>,
    b: &Bound<'_, PyAny>,
    seed: u64,
    level: f64,
    resamples: usize,
) -> PyResult<Option<(f64, f64)>> {
    let va = extract_f64_slice_or_vec(a)?;
    let vb = extract_f64_slice_or_vec(b)?;
    Ok(py.detach(|| core_bootstrap_difference_ci(&va, &vb, seed, level, resamples)))
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(diag_session_labels, m)?)?;
    m.add_function(wrap_pyfunction!(diag_day_and_hour, m)?)?;
    m.add_function(wrap_pyfunction!(diag_entry_features, m)?)?;
    m.add_function(wrap_pyfunction!(diag_group_stats, m)?)?;
    m.add_function(wrap_pyfunction!(diag_diagnose, m)?)?;
    m.add_function(wrap_pyfunction!(replay_sl_rust, m)?)?;
    m.add_function(wrap_pyfunction!(diag_bootstrap_mean_ci, m)?)?;
    m.add_function(wrap_pyfunction!(diag_bootstrap_difference_ci, m)?)?;
    Ok(())
}
