//! PyO3 bindings for Wave 3: Rust-driven backtest loop (`Broker` + inner M1 loop without GIL,
//! DIAGNOSIS 01 capture, DIAGNOSIS 05 overlay compatibility, and metrics/equity_points).

use std::collections::HashMap;

use dickmove_core::aggregate::BaseBars;
use dickmove_core::broker::{
    Broker, BrokerConfig, MarketOrder, OrderSide, OwnedFxSeries, PendingKind, PendingRequest, Side,
    CAPTURE_VERSION,
};
use dickmove_core::metrics::compute_metrics_and_equity;
use dickmove_core::ENGINE_VERSION;
use numpy::{PyArray1, PyArrayMethods, PyReadonlyArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PyTuple};

use crate::py_validation::daily_mtm_to_pydict;

const ORDER_STATUSES: [&str; 5] = ["filled", "expired", "cancelled", "rejected", "open_at_end"];

fn parse_order(obj: &Bound<'_, PyAny>) -> PyResult<MarketOrder> {
    let tup = obj.cast::<PyTuple>()?;
    let side_str: String = tup.get_item(0)?.extract()?;
    let side = match side_str.as_str() {
        "long" => OrderSide::Long,
        "short" => OrderSide::Short,
        "flat" => OrderSide::Flat,
        other => return Err(PyValueError::new_err(format!("Sisi order tidak dikenal: {other}"))),
    };
    let sl: Option<f64> = tup.get_item(1)?.extract()?;
    let tp: Option<f64> = tup.get_item(2)?.extract()?;
    let risk: Option<f64> = tup.get_item(3)?.extract()?;
    let target_r: Option<f64> = tup.get_item(4)?.extract()?;
    let weight: Option<f64> = tup.get_item(5)?.extract()?;
    Ok(MarketOrder {
        side,
        sl,
        tp,
        risk,
        target_r,
        weight,
    })
}

fn parse_requests(obj: &Bound<'_, PyAny>) -> PyResult<Vec<PendingRequest>> {
    let list = obj.cast::<PyList>()?;
    let mut out = Vec::with_capacity(list.len());
    for item in list.iter() {
        let tup = item.cast::<PyTuple>()?;
        let kind_str: String = tup.get_item(0)?.extract()?;
        let payload = tup.get_item(1)?;
        if kind_str == "cancel" {
            let time: i64 = payload.extract()?;
            out.push(PendingRequest::Cancel { time });
        } else {
            let d = payload.cast::<PyDict>()?;
            let side_str: String = d.get_item("side")?.unwrap().extract()?;
            let side = if side_str == "long" {
                Side::Long
            } else {
                Side::Short
            };
            let pkind_str: String = d.get_item("kind")?.unwrap().extract()?;
            let kind = if pkind_str == "limit" {
                PendingKind::Limit
            } else {
                PendingKind::Stop
            };
            out.push(PendingRequest::Place {
                side,
                kind,
                price: d.get_item("price")?.unwrap().extract()?,
                sl: d.get_item("sl")?.unwrap().extract()?,
                tp: d.get_item("tp")?.unwrap().extract()?,
                risk: d.get_item("risk")?.unwrap().extract()?,
                target_r: d.get_item("target_r")?.unwrap().extract()?,
                weight: d.get_item("weight")?.unwrap().extract()?,
                placed_at: d.get_item("placed_at")?.unwrap().extract()?,
                expires_at: d.get_item("expires_at")?.unwrap().extract()?,
            });
        }
    }
    Ok(out)
}

fn sync_position_to_ctx(
    py: Python<'_>,
    ctx: &Bound<'_, PyAny>,
    pos_cls: &Bound<'_, PyAny>,
    broker: &mut Broker,
) -> PyResult<()> {
    if !broker.position_dirty {
        return Ok(());
    }
    broker.position_dirty = false;
    let Some(pos) = &broker.position else {
        ctx.setattr("position", py.None())?;
        return Ok(());
    };
    let py_pos = pos_cls.call1((
        pos.side.as_str(),
        pos.lots,
        pos.entry_time,
        pos.entry_price,
        pos.sl,
        pos.tp,
    ))?;
    py_pos.setattr("initial_sl", pos.initial_sl)?;
    let stops = PyList::empty(py);
    for &(t, p) in &pos.stops {
        let pair = PyList::empty(py);
        pair.append(t)?;
        pair.append(p)?;
        stops.append(pair)?;
    }
    py_pos.setattr("stops", stops)?;
    py_pos.setattr("entry_index", pos.entry_index as isize)?;
    py_pos.setattr("margin", pos.margin)?;
    py_pos.setattr("swap", pos.swap)?;
    py_pos.setattr("id", pos.id)?;
    py_pos.setattr("spread_paid", pos.spread_paid)?;
    py_pos.setattr("slip_paid", pos.slip_paid)?;
    py_pos.setattr("resized", pos.resized)?;
    py_pos.setattr("entry_mode", pos.entry_mode.as_str())?;
    ctx.setattr("position", py_pos)?;
    Ok(())
}

fn sync_pending_to_ctx(
    py: Python<'_>,
    ctx: &Bound<'_, PyAny>,
    broker: &mut Broker,
) -> PyResult<()> {
    if !broker.pending_dirty {
        return Ok(());
    }
    broker.pending_dirty = false;
    let Some(p) = &broker.active else {
        ctx.setattr("pending", py.None())?;
        return Ok(());
    };
    let d = PyDict::new(py);
    d.set_item("side", p.side.as_str())?;
    d.set_item("kind", p.kind.as_str())?;
    d.set_item("price", p.price)?;
    d.set_item("sl", p.sl)?;
    d.set_item("tp", p.tp)?;
    d.set_item("placed_at", p.placed_at)?;
    d.set_item("expires_at", p.expires_at)?;
    ctx.setattr("pending", d)?;
    Ok(())
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
#[pyo3(signature = (
    base_time, base_open, base_high, base_low, base_close, base_volume,
    bars_time, bars_open, bars_high, bars_low, bars_close, bars_volume, bars_first, bars_end,
    buf_time, buf_open, buf_high, buf_low, buf_close, buf_volume,
    ctx, pos_cls, on_bar, config_dict, symbol, timeframe, day_tz, day_hour, capture_enabled,
    fx_pair=None, fx_times=None, fx_closes=None
))]
pub fn run_backtest_rust<'py>(
    py: Python<'py>,
    base_time: PyReadonlyArray1<'py, i64>,
    base_open: PyReadonlyArray1<'py, f64>,
    base_high: PyReadonlyArray1<'py, f64>,
    base_low: PyReadonlyArray1<'py, f64>,
    base_close: PyReadonlyArray1<'py, f64>,
    base_volume: PyReadonlyArray1<'py, f64>,
    bars_time: PyReadonlyArray1<'py, i64>,
    bars_open: PyReadonlyArray1<'py, f64>,
    bars_high: PyReadonlyArray1<'py, f64>,
    bars_low: PyReadonlyArray1<'py, f64>,
    bars_close: PyReadonlyArray1<'py, f64>,
    bars_volume: PyReadonlyArray1<'py, f64>,
    bars_first: PyReadonlyArray1<'py, i64>,
    bars_end: Option<PyReadonlyArray1<'py, i64>>,
    buf_time: &Bound<'py, PyArray1<i64>>,
    buf_open: &Bound<'py, PyArray1<f64>>,
    buf_high: &Bound<'py, PyArray1<f64>>,
    buf_low: &Bound<'py, PyArray1<f64>>,
    buf_close: &Bound<'py, PyArray1<f64>>,
    buf_volume: &Bound<'py, PyArray1<f64>>,
    ctx: &Bound<'py, PyAny>,
    pos_cls: &Bound<'py, PyAny>,
    on_bar: &Bound<'py, PyAny>,
    config_dict: &Bound<'py, PyDict>,
    symbol: &str,
    timeframe: &str,
    day_tz: &str,
    day_hour: i32,
    capture_enabled: bool,
    fx_pair: Option<&str>,
    fx_times: Option<PyReadonlyArray1<'py, i64>>,
    fx_closes: Option<PyReadonlyArray1<'py, f64>>,
) -> PyResult<Py<PyDict>> {
    let get_f = |k: &str| -> PyResult<f64> { config_dict.get_item(k)?.unwrap().extract() };
    let cfg = BrokerConfig {
        spread: get_f("spread")?,
        slippage: get_f("slippage")?,
        commission: get_f("commission")?,
        contract_size: get_f("contract_size")?,
        capital: get_f("capital")?,
        lots: get_f("lots")?,
        risk_percent: get_f("risk_percent")?,
        leverage: get_f("leverage")?,
        stop_out_level: get_f("stop_out_level")?,
        account_currency: config_dict
            .get_item("account_currency")?
            .unwrap()
            .extract()?,
        fx_rate: get_f("fx_rate")?,
        swap_long: get_f("swap_long")?,
        swap_short: get_f("swap_short")?,
        swap_triple_day: get_f("swap_triple_day")? as i32,
        capture_enabled,
    };

    let owned_fx = match (fx_pair, fx_times, fx_closes) {
        (Some(p), Some(t), Some(c)) => Some(OwnedFxSeries {
            pair: p.to_string(),
            times: t.as_slice()?.to_vec(),
            closes: c.as_slice()?.to_vec(),
        }),
        _ => None,
    };

    let b_time = base_time.as_slice()?;
    let b_open = base_open.as_slice()?;
    let b_high = base_high.as_slice()?;
    let b_low = base_low.as_slice()?;
    let b_close = base_close.as_slice()?;
    let b_vol = base_volume.as_slice()?;
    let base = BaseBars {
        time: b_time,
        open: b_open,
        high: b_high,
        low: b_low,
        close: b_close,
        volume: b_vol,
    };

    let s_time = bars_time.as_slice()?;
    let s_open = bars_open.as_slice()?;
    let s_high = bars_high.as_slice()?;
    let s_low = bars_low.as_slice()?;
    let s_close = bars_close.as_slice()?;
    let s_vol = bars_volume.as_slice()?;
    let s_first = bars_first.as_slice()?;
    let s_end = match &bars_end {
        Some(a) => Some(a.as_slice()?),
        None => None,
    };

    let mut broker = Broker::new(cfg, symbol.to_string(), owned_fx, b_time, day_tz, day_hour)
        .map_err(PyValueError::new_err)?;

    let count = s_time.len();
    let tf_ms = dickmove_core::aggregate::timeframe_seconds(timeframe).map(|s| s * 1000);
    let mut equity = vec![0.0_f64; count];
    let mut pending_market: Option<MarketOrder> = None;
    let recorder = ctx.getattr_opt("_recorder")?.filter(|value| !value.is_none());

    for index in 0..count {
        let start = s_first[index] as usize;
        let end = if index + 1 < count {
            s_first[index + 1] as usize
        } else {
            b_time.len()
        };
        let close = s_close[index];

        let order_ref = pending_market.take();
        let (bal, eq, executed) = py
            .detach(|| broker.step_bar(start, end, close, order_ref.as_ref(), &base))
            .map_err(PyValueError::new_err)?;

        if let (Some(recorder), Some((status, price))) = (&recorder, executed) {
            recorder.call_method1("executed", (index as isize - 1, status, b_time[start], price))?;
        }

        // Write 6 progressive buffer scalars directly (anti-lookahead: future stays 0)
        unsafe {
            buf_time.as_slice_mut()?[index] = s_time[index];
            buf_open.as_slice_mut()?[index] = s_open[index];
            buf_high.as_slice_mut()?[index] = s_high[index];
            buf_low.as_slice_mut()?[index] = s_low[index];
            buf_close.as_slice_mut()?[index] = close;
            buf_volume.as_slice_mut()?[index] = s_vol[index];
        }

        // Sync context state
        sync_position_to_ctx(py, ctx, pos_cls, &mut broker)?;
        sync_pending_to_ctx(py, ctx, &mut broker)?;
        ctx.setattr("balance", bal)?;
        ctx.setattr("equity", eq)?;
        ctx.setattr("index", index)?;
        ctx.setattr("_end_index", end)?;
        if let Some(ends) = s_end {
            ctx.setattr("_decision", ends[index])?;
        } else if let Some(dur) = tf_ms {
            ctx.setattr("_decision", s_time[index] + dur)?;
        }
        let now_ts = b_time[end - 1];
        ctx.setattr("_now", now_ts)?;

        // Invoke user strategy (or overlay.wrap(on_bar))
        on_bar.call1((ctx,))?;

        // Sync any ctx.move_stop() calls made during on_bar back to Rust broker
        if let Some(pos) = &broker.position {
            let py_pos = ctx.getattr("position")?;
            if !py_pos.is_none() {
                let py_stops = py_pos.getattr("stops")?;
                let stops_list = py_stops.cast::<PyList>()?;
                let old_len = pos.stops.len();
                if stops_list.len() > old_len {
                    for k in old_len..stops_list.len() {
                        let pair = stops_list.get_item(k)?;
                        let t: i64 = pair.get_item(0)?.extract()?;
                        let p: f64 = pair.get_item(1)?.extract()?;
                        broker.move_stop(t, p);
                    }
                    broker.position_dirty = false; // Python ctx.position already has these stops
                }
            }
        }

        // Collect market order (may have been modified or cleared by overlay.wrap)
        let py_order = ctx.getattr("_order")?;
        if !py_order.is_none() {
            pending_market = Some(parse_order(&py_order)?);
            ctx.setattr("_order", py.None())?;
        }

        // Collect pending order requests (may have been filtered by overlay.wrap)
        let py_reqs = ctx.getattr("_requests")?;
        let req_list = py_reqs.cast::<PyList>()?;
        if !req_list.is_empty() {
            let reqs = parse_requests(&py_reqs)?;
            ctx.setattr("_requests", PyList::empty(py))?;
            broker.apply_requests(&reqs);
            sync_pending_to_ctx(py, ctx, &mut broker)?;
        }

        equity[index] = eq;
    }

    if broker.position.is_some() && count > 0 {
        let last_base_time = b_time[b_time.len() - 1];
        let last_close = s_close[count - 1];
        broker
            .exit_at_market(last_base_time, last_close, "end", None, &base)
            .map_err(PyValueError::new_err)?;
        equity[count - 1] = broker.balance;
    }
    broker.finish_pending(None, "open_at_end", None, None);

    let trade_pnls: Vec<f64> = broker.trades.iter().map(|t| t.pnl).collect();
    let (metrics, eq_points) = py.detach(|| {
        compute_metrics_and_equity(&trade_pnls, s_time, &equity, broker.config.capital)
    });

    // Convert result to exact Python dict schema
    let out = PyDict::new(py);
    out.set_item("engine_version", ENGINE_VERSION)?;

    // trades
    let py_trades = PyList::empty(py);
    for tr in &broker.trades {
        let td = PyDict::new(py);
        td.set_item("side", tr.side.as_str())?;
        td.set_item("lots", tr.lots)?;
        td.set_item("entry_time", tr.entry_time)?;
        td.set_item("entry_price", tr.entry_price)?;
        td.set_item("exit_time", tr.exit_time)?;
        td.set_item("exit_price", tr.exit_price)?;
        td.set_item("sl", tr.sl)?;
        td.set_item("tp", tr.tp)?;
        td.set_item("reason", tr.reason)?;
        td.set_item("commission", tr.commission)?;
        td.set_item("swap", tr.swap)?;
        td.set_item("pnl", tr.pnl)?;
        td.set_item("initial_sl", tr.initial_sl)?;
        let stops = PyList::empty(py);
        for &(t, p) in &tr.stops {
            let pair = PyList::empty(py);
            pair.append(t)?;
            pair.append(p)?;
            stops.append(pair)?;
        }
        td.set_item("stops", stops)?;
        td.set_item("r_multiple", tr.r_multiple)?;
        if let Some(cap) = &tr.capture {
            td.set_item("id", cap.id)?;
            td.set_item("position_id", cap.position_id)?;
            td.set_item("direction", cap.direction)?;
            td.set_item("entry_index", cap.entry_index)?;
            td.set_item("exit_index", cap.exit_index)?;
            td.set_item("risk_price", cap.risk_price)?;
            td.set_item("risk_money", cap.risk_money)?;
            td.set_item("spread_cost", cap.spread_cost)?;
            td.set_item("slippage_cost", cap.slippage_cost)?;
            td.set_item("costs_total", cap.costs_total)?;
            td.set_item("mfe_price", cap.mfe_price)?;
            td.set_item("mae_price", cap.mae_price)?;
            td.set_item("mfe_r", cap.mfe_r)?;
            td.set_item("mae_r", cap.mae_r)?;
            td.set_item("flags", cap.flags.clone())?;
        }
        py_trades.append(td)?;
    }
    out.set_item("trades", py_trades)?;
    out.set_item("skipped_orders", broker.skipped)?;
    out.set_item("fixed_lot_orders", broker.fixed)?;

    // stop_outs
    let py_stop_outs = PyList::empty(py);
    for so in &broker.stop_outs {
        let sd = PyDict::new(py);
        sd.set_item("time", so.time)?;
        sd.set_item("side", so.side.as_str())?;
        sd.set_item("equity", so.equity)?;
        sd.set_item("margin", so.margin)?;
        sd.set_item("level", so.level)?;
        py_stop_outs.append(sd)?;
    }
    out.set_item("stop_outs", py_stop_outs)?;

    // orders & fills_report
    let py_orders = PyList::empty(py);
    let mut status_counts: HashMap<&str, usize> = HashMap::new();
    for o in &broker.orders {
        *status_counts.entry(o.status).or_insert(0) += 1;
        let od = PyDict::new(py);
        od.set_item("id", o.id)?;
        od.set_item("side", o.side.as_str())?;
        od.set_item("kind", o.kind.as_str())?;
        od.set_item("price", o.price)?;
        od.set_item("sl", o.sl)?;
        od.set_item("tp", o.tp)?;
        od.set_item("risk", o.risk)?;
        od.set_item("target_r", o.target_r)?;
        od.set_item("weight", o.weight)?;
        od.set_item("placed_at", o.placed_at)?;
        od.set_item("expires_at", o.expires_at)?;
        od.set_item("status", o.status)?;
        od.set_item("status_time", o.status_time)?;
        od.set_item("fill_price", o.fill_price)?;
        od.set_item("reason", o.reason)?;
        py_orders.append(od)?;
    }
    out.set_item("orders", py_orders)?;

    let fills = PyDict::new(py);
    fills.set_item("swap", broker.swap_total)?;
    fills.set_item("stop_outs", broker.stop_outs.len())?;
    let skipped_dict = PyDict::new(py);
    for (k, v) in &broker.skip_reasons {
        skipped_dict.set_item(*k, *v)?;
    }
    fills.set_item("skipped", skipped_dict)?;
    fills.set_item("resizes", broker.resizes)?;
    let order_summary = PyDict::new(py);
    for st in ORDER_STATUSES {
        order_summary.set_item(st, status_counts.get(st).copied().unwrap_or(0))?;
    }
    fills.set_item("orders", order_summary)?;
    out.set_item("fills_report", fills)?;

    // metrics
    let md = daily_mtm_to_pydict(py, &metrics.daily_mtm)?;
    md.set_item("trades", metrics.trades)?;
    md.set_item("net_profit", metrics.net_profit)?;
    md.set_item("win_rate", metrics.win_rate)?;
    md.set_item("profit_factor", metrics.profit_factor)?;
    md.set_item("expectancy", metrics.expectancy)?;
    md.set_item("max_drawdown", metrics.max_drawdown)?;
    md.set_item("max_drawdown_percent", metrics.max_drawdown_percent)?;
    md.set_item("total_return_percent", metrics.total_return_percent)?;
    md.set_item("cagr", metrics.cagr)?;
    md.set_item("return_to_drawdown", metrics.return_to_drawdown)?;
    let py_yearly = PyList::empty(py);
    for y in &metrics.yearly {
        let yd = PyDict::new(py);
        yd.set_item("year", y.year)?;
        yd.set_item("return_percent", y.return_percent)?;
        py_yearly.append(yd)?;
    }
    md.set_item("yearly", py_yearly)?;
    out.set_item("metrics", md)?;

    // equity points
    let py_eq = PyList::empty(py);
    for pt in &eq_points {
        let ed = PyDict::new(py);
        ed.set_item("timestamp", pt.timestamp)?;
        ed.set_item("equity", pt.equity)?;
        ed.set_item("drawdown", pt.drawdown)?;
        py_eq.append(ed)?;
    }
    out.set_item("equity", py_eq)?;

    // capture summary when enabled
    if broker.config.capture_enabled {
        let mut flagged: HashMap<&str, usize> = HashMap::new();
        for tr in &broker.trades {
            if let Some(cap) = &tr.capture {
                for &f in &cap.flags {
                    *flagged.entry(f).or_insert(0) += 1;
                }
            }
        }
        let cd = PyDict::new(py);
        cd.set_item("version", CAPTURE_VERSION)?;
        cd.set_item("legacy", false)?;
        cd.set_item("trades", broker.trades.len())?;
        let fd = PyDict::new(py);
        for (k, v) in flagged {
            fd.set_item(k, v)?;
        }
        cd.set_item("flagged", fd)?;
        cd.set_item("note", "")?;
        out.set_item("capture", cd)?;
    }

    Ok(out.unbind())
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(run_backtest_rust, m)?)?;
    Ok(())
}
