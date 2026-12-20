//! PyO3 bindings for RUST-DIAGNOSIS Wave 2: `entry_exit.py`
//! (native entry variants over `Broker`, O(T+O) entry timing, SL/TP efficiency, cost bridge).

use dickmove_core::aggregate::BaseBars;
use dickmove_core::broker::{BrokerConfig, Side};
use dickmove_core::entry_exit::{
    cost_bridge as core_cost_bridge, efficiency as core_efficiency,
    entry_timing as core_entry_timing, simulate_variants_chunk as core_simulate_chunk,
    variant_summary as core_variant_summary, BridgeTradeInput, EfficiencyTradeInput,
    FilledOrderInput, MetricStats, TimingTradeInput, VariantCaseOutcome, VariantTradeWork,
};
use numpy::PyReadonlyArray1;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};

const METRIC_NAMES: [&str; 4] = ["exit_efficiency", "sl_usage", "tp_reach", "unrealized_r"];

fn metric_stats_to_pydict(py: Python<'_>, st: &MetricStats) -> PyResult<Py<PyDict>> {
    let d = PyDict::new(py);
    d.set_item("n", st.n)?;
    d.set_item("mean", st.mean)?;
    d.set_item("median", st.median)?;
    Ok(d.unbind())
}

fn outcome_to_pydict(py: Python<'_>, o: &VariantCaseOutcome) -> PyResult<Py<PyDict>> {
    let d = PyDict::new(py);
    d.set_item("trade_id", o.trade_id)?;
    d.set_item("original_pnl", o.original_pnl)?;
    d.set_item("pnl", o.pnl)?;
    d.set_item("entry_price", o.entry_price)?;
    d.set_item("status", o.status)?;
    if o.status == "filled" {
        d.set_item("entry_time", o.entry_time)?;
        d.set_item("exit_time", o.exit_time)?;
        d.set_item("exit_price", o.exit_price)?;
        d.set_item("exit_reason", o.exit_reason.as_deref())?;
        d.set_item("unresolved", o.unresolved.unwrap_or(false))?;
        d.set_item("matches_original", o.matches_original.unwrap_or(false))?;
    } else if let Some(ref r) = o.reason {
        d.set_item("reason", r)?;
    }
    Ok(d.unbind())
}

fn extract_broker_config(config_dict: &Bound<'_, PyDict>) -> PyResult<BrokerConfig> {
    let mut cfg = BrokerConfig::default();
    let get_opt_f = |k: &str| -> PyResult<Option<f64>> {
        match config_dict.get_item(k)? {
            Some(v) if !v.is_none() => Ok(Some(v.extract()?)),
            _ => Ok(None),
        }
    };
    if let Some(v) = get_opt_f("spread")? {
        cfg.spread = v;
    }
    if let Some(v) = get_opt_f("slippage")? {
        cfg.slippage = v;
    }
    if let Some(v) = get_opt_f("commission")? {
        cfg.commission = v;
    }
    if let Some(v) = get_opt_f("contract_size")? {
        cfg.contract_size = v;
    }
    if let Some(v) = get_opt_f("capital")? {
        cfg.capital = v;
    }
    if let Some(v) = get_opt_f("lots")? {
        cfg.lots = v;
    }
    if let Some(v) = get_opt_f("risk_percent")? {
        cfg.risk_percent = v;
    }
    if let Some(v) = get_opt_f("leverage")? {
        cfg.leverage = v;
    }
    if let Some(v) = get_opt_f("stop_out_level")? {
        cfg.stop_out_level = v;
    }
    if let Some(v) = config_dict.get_item("account_currency")? {
        if !v.is_none() {
            cfg.account_currency = v.extract()?;
        }
    }
    if let Some(v) = get_opt_f("fx_rate")? {
        cfg.fx_rate = v;
    }
    if let Some(v) = get_opt_f("swap_long")? {
        cfg.swap_long = v;
    }
    if let Some(v) = get_opt_f("swap_short")? {
        cfg.swap_short = v;
    }
    if let Some(v) = config_dict.get_item("swap_triple_day")? {
        if !v.is_none() {
            cfg.swap_triple_day = v.extract()?;
        }
    }
    cfg.capture_enabled = false;
    Ok(cfg)
}

#[pyfunction]
pub fn entry_exit_efficiency(
    py: Python<'_>,
    trades: &Bound<'_, PyList>,
    definitions: &Bound<'_, PyDict>,
) -> PyResult<Py<PyDict>> {
    let mut inputs = Vec::with_capacity(trades.len());
    for item in trades.iter() {
        let d = item.cast::<PyDict>()?;
        let direction: i32 = d.get_item("direction")?.unwrap().extract()?;
        let entry_price: f64 = d.get_item("entry_price")?.unwrap().extract()?;
        let exit_price: f64 = d.get_item("exit_price")?.unwrap().extract()?;
        let pnl: f64 = d.get_item("pnl")?.unwrap().extract()?;
        let mfe_price: Option<f64> = match d.get_item("mfe_price")? {
            Some(v) if !v.is_none() => Some(v.extract()?),
            _ => None,
        };
        let mae_price: Option<f64> = match d.get_item("mae_price")? {
            Some(v) if !v.is_none() => Some(v.extract()?),
            _ => None,
        };
        let risk_price: Option<f64> = match d.get_item("risk_price")? {
            Some(v) if !v.is_none() => Some(v.extract()?),
            _ => None,
        };
        let tp: Option<f64> = match d.get_item("tp")? {
            Some(v) if !v.is_none() => Some(v.extract()?),
            _ => None,
        };
        let mut intrabar_ambiguous = false;
        if let Some(fl) = d.get_item("flags")? {
            if !fl.is_none() {
                let flags_list: Vec<String> = fl.extract()?;
                intrabar_ambiguous = flags_list.iter().any(|s| s == "intrabar_ambiguous");
            }
        }
        inputs.push(EfficiencyTradeInput {
            direction,
            entry_price,
            exit_price,
            mfe_price,
            mae_price,
            risk_price,
            tp,
            pnl,
            intrabar_ambiguous,
        });
    }

    let rep = py.detach(|| core_efficiency(&inputs));

    let metrics_d = PyDict::new(py);
    let win_d = PyDict::new(py);
    let loss_d = PyDict::new(py);
    for (idx, name) in METRIC_NAMES.iter().enumerate() {
        let md = metric_stats_to_pydict(py, &rep.metrics[idx])?;
        if let Some(denom) = definitions.get_item(*name)? {
            md.bind(py).set_item("denominator", denom)?;
        }
        metrics_d.set_item(*name, md)?;
        win_d.set_item(*name, metric_stats_to_pydict(py, &rep.win[idx])?)?;
        loss_d.set_item(*name, metric_stats_to_pydict(py, &rep.loss[idx])?)?;
    }

    let by_outcome = PyDict::new(py);
    by_outcome.set_item("win", win_d)?;
    by_outcome.set_item("loss", loss_d)?;

    let out = PyDict::new(py);
    out.set_item("trades", rep.trades)?;
    out.set_item("n_ambiguous", rep.n_ambiguous)?;
    out.set_item("metrics", metrics_d)?;
    out.set_item("by_outcome", by_outcome)?;
    out.set_item("small_sample", rep.small_sample)?;
    Ok(out.unbind())
}

#[pyfunction]
pub fn entry_exit_cost_bridge(
    py: Python<'_>,
    trades: &Bound<'_, PyList>,
    definition: &str,
) -> PyResult<Py<PyDict>> {
    let mut inputs = Vec::with_capacity(trades.len());
    for item in trades.iter() {
        let d = item.cast::<PyDict>()?;
        let costs_total: f64 = match d.get_item("costs_total")? {
            Some(v) => v.extract()?,
            None => {
                return Err(PyValueError::new_err(
                    "MISSING_CAPTURE:Run ini dibuat sebelum data capture ada (tanpa rincian biaya): jalankan ulang backtest.",
                ));
            }
        };
        inputs.push(BridgeTradeInput {
            pnl: d.get_item("pnl")?.unwrap().extract()?,
            costs_total,
            spread_cost: d.get_item("spread_cost")?.unwrap().extract()?,
            slippage_cost: d.get_item("slippage_cost")?.unwrap().extract()?,
            commission: d.get_item("commission")?.unwrap().extract()?,
            swap: d.get_item("swap")?.unwrap().extract()?,
        });
    }

    let rep = py.detach(|| core_cost_bridge(&inputs));

    let out = PyDict::new(py);
    out.set_item("trades", rep.trades)?;
    out.set_item("gross", rep.gross)?;
    out.set_item("spread", rep.spread)?;
    out.set_item("slippage", rep.slippage)?;
    out.set_item("commission", rep.commission)?;
    out.set_item("swap_cost", rep.swap_cost)?;
    out.set_item("costs_total", rep.costs_total)?;
    out.set_item("net", rep.net)?;
    out.set_item("cost_share_pct", rep.cost_share_pct)?;
    out.set_item("reconciliation", rep.reconciliation)?;
    out.set_item("definition", definition)?;
    Ok(out.unbind())
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn entry_exit_timing(
    py: Python<'_>,
    trades: &Bound<'_, PyList>,
    orders: &Bound<'_, PyList>,
    base_time: PyReadonlyArray1<'_, i64>,
    base_open: PyReadonlyArray1<'_, f64>,
    base_high: PyReadonlyArray1<'_, f64>,
    base_low: PyReadonlyArray1<'_, f64>,
    base_close: PyReadonlyArray1<'_, f64>,
    base_volume: PyReadonlyArray1<'_, f64>,
    timeframe: &str,
    day_tz: &str,
    day_hour: i32,
) -> PyResult<Py<PyList>> {
    let mut t_inputs = Vec::with_capacity(trades.len());
    for item in trades.iter() {
        let d = item.cast::<PyDict>()?;
        let side: String = d.get_item("side")?.unwrap().extract()?;
        let risk_price: Option<f64> = match d.get_item("risk_price")? {
            Some(v) if !v.is_none() => Some(v.extract()?),
            _ => None,
        };
        t_inputs.push(TimingTradeInput {
            id: d.get_item("id")?.unwrap().extract()?,
            is_long: side == "long",
            direction: d.get_item("direction")?.unwrap().extract()?,
            entry_time: d.get_item("entry_time")?.unwrap().extract()?,
            entry_price: d.get_item("entry_price")?.unwrap().extract()?,
            risk_price,
        });
    }

    let mut o_inputs = Vec::new();
    for item in orders.iter() {
        let d = item.cast::<PyDict>()?;
        let status: Option<String> = match d.get_item("status")? {
            Some(v) if !v.is_none() => Some(v.extract()?),
            _ => None,
        };
        if status.as_deref() != Some("filled") {
            continue;
        }
        let status_time: i64 = match d.get_item("status_time")? {
            Some(v) if !v.is_none() => v.extract()?,
            _ => continue,
        };
        let fill_price: f64 = match d.get_item("fill_price")? {
            Some(v) if !v.is_none() => v.extract()?,
            _ => continue,
        };
        let side: String = d.get_item("side")?.unwrap().extract()?;
        let placed_at: i64 = d.get_item("placed_at")?.unwrap().extract()?;
        let kind: String = d.get_item("kind")?.unwrap().extract()?;
        o_inputs.push(FilledOrderInput {
            status_time,
            is_long: side == "long",
            fill_price,
            placed_at,
            kind,
        });
    }

    let base = BaseBars {
        time: base_time.as_slice()?,
        open: base_open.as_slice()?,
        high: base_high.as_slice()?,
        low: base_low.as_slice()?,
        close: base_close.as_slice()?,
        volume: base_volume.as_slice()?,
    };

    let rows = py
        .detach(|| core_entry_timing(&t_inputs, &o_inputs, &base, timeframe, day_tz, day_hour))
        .map_err(PyValueError::new_err)?;

    let out = PyList::empty(py);
    for r in rows {
        let d = PyDict::new(py);
        d.set_item("trade_id", r.trade_id)?;
        d.set_item("source", r.source)?;
        d.set_item("kind", r.kind)?;
        d.set_item("signal_time", r.signal_time)?;
        d.set_item("signal_close", r.signal_close)?;
        d.set_item("entry_time", r.entry_time)?;
        d.set_item("entry_price", r.entry_price)?;
        d.set_item("delay_minutes", r.delay_minutes)?;
        d.set_item("entry_vs_signal_r", r.entry_vs_signal_r)?;
        out.append(d)?;
    }
    Ok(out.unbind())
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn entry_exit_variants_chunk(
    py: Python<'_>,
    base_time: PyReadonlyArray1<'_, i64>,
    base_open: PyReadonlyArray1<'_, f64>,
    base_high: PyReadonlyArray1<'_, f64>,
    base_low: PyReadonlyArray1<'_, f64>,
    base_close: PyReadonlyArray1<'_, f64>,
    base_volume: PyReadonlyArray1<'_, f64>,
    first: PyReadonlyArray1<'_, i64>,
    config_dict: &Bound<'_, PyDict>,
    symbol: &str,
    timeframe: &str,
    day_tz: &str,
    day_hour: i32,
    limit_candle: usize,
    last_base: usize,
    work_items: &Bound<'_, PyList>,
) -> PyResult<Py<PyList>> {
    let base_cfg = extract_broker_config(config_dict)?;
    let mut chunk = Vec::with_capacity(work_items.len());
    for item in work_items.iter() {
        let tup = item.cast::<pyo3::types::PyTuple>()?;
        let td = tup.get_item(0)?.cast::<PyDict>()?.clone();
        let ci: usize = tup.get_item(1)?.extract()?;
        let xi: usize = tup.get_item(2)?.extract()?;
        let side_s: String = td.get_item("side")?.unwrap().extract()?;
        let side = if side_s == "long" {
            Side::Long
        } else {
            Side::Short
        };
        let tp: Option<f64> = match td.get_item("tp")? {
            Some(v) if !v.is_none() => Some(v.extract()?),
            _ => None,
        };
        chunk.push(VariantTradeWork {
            id: td.get_item("id")?.unwrap().extract()?,
            side,
            direction: td.get_item("direction")?.unwrap().extract()?,
            entry_price: td.get_item("entry_price")?.unwrap().extract()?,
            exit_price: td.get_item("exit_price")?.unwrap().extract()?,
            exit_time: td.get_item("exit_time")?.unwrap().extract()?,
            initial_sl: td.get_item("initial_sl")?.unwrap().extract()?,
            tp,
            risk_price: td.get_item("risk_price")?.unwrap().extract()?,
            lots: td.get_item("lots")?.unwrap().extract()?,
            pnl: td.get_item("pnl")?.unwrap().extract()?,
            reason: td.get_item("reason")?.unwrap().extract()?,
            ci,
            xi,
        });
    }

    let base = BaseBars {
        time: base_time.as_slice()?,
        open: base_open.as_slice()?,
        high: base_high.as_slice()?,
        low: base_low.as_slice()?,
        close: base_close.as_slice()?,
        volume: base_volume.as_slice()?,
    };
    let first_s = first.as_slice()?;

    let results = py
        .detach(|| {
            core_simulate_chunk(
                &base,
                first_s,
                &base_cfg,
                symbol,
                timeframe,
                day_tz,
                day_hour,
                limit_candle,
                last_base,
                &chunk,
            )
        })
        .map_err(PyValueError::new_err)?;

    // Return 5 lists (one per variant), each containing the chunk's outcome dicts
    let by_variant = PyList::empty(py);
    for v_idx in 0..5 {
        let v_list = PyList::empty(py);
        for row in &results {
            v_list.append(outcome_to_pydict(py, &row[v_idx])?)?;
        }
        by_variant.append(v_list)?;
    }
    Ok(by_variant.unbind())
}

#[pyfunction]
pub fn entry_exit_variant_summary(
    py: Python<'_>,
    cases: &Bound<'_, PyList>,
) -> PyResult<Py<PyDict>> {
    let mut parsed = Vec::with_capacity(cases.len());
    for item in cases.iter() {
        let d = item.cast::<PyDict>()?;
        let status_s: String = d.get_item("status")?.unwrap().extract()?;
        let status: &'static str = match status_s.as_str() {
            "filled" => "filled",
            "not_filled" => "not_filled",
            "skipped" => "skipped",
            _ => "not_filled",
        };
        let pnl: Option<f64> = match d.get_item("pnl")? {
            Some(v) if !v.is_none() => Some(v.extract()?),
            _ => None,
        };
        let unresolved: Option<bool> = match d.get_item("unresolved")? {
            Some(v) if !v.is_none() => Some(v.extract()?),
            _ => None,
        };
        let matches_original: Option<bool> = match d.get_item("matches_original")? {
            Some(v) if !v.is_none() => Some(v.extract()?),
            _ => None,
        };
        parsed.push(VariantCaseOutcome {
            trade_id: d.get_item("trade_id")?.unwrap().extract()?,
            original_pnl: d.get_item("original_pnl")?.unwrap().extract()?,
            status,
            reason: None,
            entry_time: None,
            entry_price: None,
            exit_time: None,
            exit_price: None,
            exit_reason: None,
            pnl,
            unresolved,
            matches_original,
        });
    }

    let s = py.detach(|| core_variant_summary(&parsed));
    let out = PyDict::new(py);
    out.set_item("trades", s.trades)?;
    out.set_item("filled", s.filled)?;
    out.set_item("not_filled", s.not_filled)?;
    out.set_item("skipped", s.skipped)?;
    out.set_item("unresolved", s.unresolved)?;
    out.set_item("matches_original", s.matches_original)?;
    out.set_item("variant_total", s.variant_total)?;
    out.set_item("original_total", s.original_total)?;
    out.set_item("delta_pnl", s.delta_pnl)?;
    out.set_item("filled_delta", s.filled_delta)?;
    out.set_item("missed_winners", s.missed_winners)?;
    out.set_item("missed_winners_pnl", s.missed_winners_pnl)?;
    out.set_item("avoided_losers", s.avoided_losers)?;
    out.set_item("avoided_losers_pnl", s.avoided_losers_pnl)?;
    out.set_item("small_sample", s.small_sample)?;
    Ok(out.unbind())
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(entry_exit_efficiency, m)?)?;
    m.add_function(wrap_pyfunction!(entry_exit_cost_bridge, m)?)?;
    m.add_function(wrap_pyfunction!(entry_exit_timing, m)?)?;
    m.add_function(wrap_pyfunction!(entry_exit_variants_chunk, m)?)?;
    m.add_function(wrap_pyfunction!(entry_exit_variant_summary, m)?)?;
    Ok(())
}
