//! PyO3 bindings for Wave 1: instruments, NY 17:00 DST calendar, and OHLCV aggregation.

use dickmove_core::aggregate::{aggregate as core_aggregate, truncated as core_truncated, Bars, BaseBars};
use dickmove_core::instruments::{
    contract_size as core_contract_size, parse_pair as core_parse_pair, pip_size as core_pip_size,
    quote_to_account_rate as core_rate, FxSeries,
};
use dickmove_core::time_tz::{day_deadline as core_day_deadline, rollover_nights as core_rollover_nights};
use numpy::{PyArray1, PyReadonlyArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyDict;

fn bars_to_pydict(py: Python<'_>, bars: Bars) -> PyResult<Py<PyDict>> {
    let dict = PyDict::new(py);
    dict.set_item("time", PyArray1::from_vec(py, bars.time))?;
    dict.set_item("open", PyArray1::from_vec(py, bars.open))?;
    dict.set_item("high", PyArray1::from_vec(py, bars.high))?;
    dict.set_item("low", PyArray1::from_vec(py, bars.low))?;
    dict.set_item("close", PyArray1::from_vec(py, bars.close))?;
    dict.set_item("volume", PyArray1::from_vec(py, bars.volume))?;
    dict.set_item("first", PyArray1::from_vec(py, bars.first))?;
    dict.set_item("end", PyArray1::from_vec(py, bars.end))?;
    Ok(dict.unbind())
}

#[pyfunction]
pub fn parse_pair(symbol: &str) -> Option<(String, String)> {
    core_parse_pair(symbol)
}

#[pyfunction]
pub fn pip_size(symbol: &str) -> Option<f64> {
    core_pip_size(symbol)
}

#[pyfunction]
pub fn contract_size(symbol: &str) -> Option<f64> {
    core_contract_size(symbol)
}

#[pyfunction]
#[pyo3(signature = (symbol, account_ccy, price=None, time=None, fx_rate=None, fx_pair=None, fx_times=None, fx_closes=None))]
pub fn quote_to_account_rate(
    symbol: &str,
    account_ccy: &str,
    price: Option<f64>,
    time: Option<i64>,
    fx_rate: Option<f64>,
    fx_pair: Option<&str>,
    fx_times: Option<PyReadonlyArray1<'_, i64>>,
    fx_closes: Option<PyReadonlyArray1<'_, f64>>,
) -> PyResult<f64> {
    let times_slice = match &fx_times {
        Some(arr) => Some(arr.as_slice()?),
        None => None,
    };
    let closes_slice = match &fx_closes {
        Some(arr) => Some(arr.as_slice()?),
        None => None,
    };
    let series = match (fx_pair, times_slice, closes_slice) {
        (Some(p), Some(t), Some(c)) => Some(FxSeries {
            pair: p,
            times: t,
            closes: c,
        }),
        _ => None,
    };
    core_rate(symbol, account_ccy, price, time, fx_rate, series.as_ref())
        .map_err(PyValueError::new_err)
}

#[pyfunction]
#[pyo3(signature = (time, open, high, low, close, volume, timeframe, day_tz="America/New_York", day_hour=17))]
pub fn aggregate_bars(
    py: Python<'_>,
    time: PyReadonlyArray1<'_, i64>,
    open: PyReadonlyArray1<'_, f64>,
    high: PyReadonlyArray1<'_, f64>,
    low: PyReadonlyArray1<'_, f64>,
    close: PyReadonlyArray1<'_, f64>,
    volume: PyReadonlyArray1<'_, f64>,
    timeframe: &str,
    day_tz: &str,
    day_hour: i32,
) -> PyResult<Py<PyDict>> {
    let base = BaseBars {
        time: time.as_slice()?,
        open: open.as_slice()?,
        high: high.as_slice()?,
        low: low.as_slice()?,
        close: close.as_slice()?,
        volume: volume.as_slice()?,
    };
    let bars = py
        .detach(|| core_aggregate(&base, timeframe, day_tz, day_hour))
        .map_err(PyValueError::new_err)?;
    bars_to_pydict(py, bars)
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn truncated_bars(
    py: Python<'_>,
    base_time: PyReadonlyArray1<'_, i64>,
    base_open: PyReadonlyArray1<'_, f64>,
    base_high: PyReadonlyArray1<'_, f64>,
    base_low: PyReadonlyArray1<'_, f64>,
    base_close: PyReadonlyArray1<'_, f64>,
    base_volume: PyReadonlyArray1<'_, f64>,
    full_time: PyReadonlyArray1<'_, i64>,
    full_open: PyReadonlyArray1<'_, f64>,
    full_high: PyReadonlyArray1<'_, f64>,
    full_low: PyReadonlyArray1<'_, f64>,
    full_close: PyReadonlyArray1<'_, f64>,
    full_volume: PyReadonlyArray1<'_, f64>,
    full_first: PyReadonlyArray1<'_, i64>,
    full_end: PyReadonlyArray1<'_, i64>,
    until: i64,
    timeframe: &str,
    day_tz: &str,
    day_hour: i32,
) -> PyResult<Py<PyDict>> {
    let base = BaseBars {
        time: base_time.as_slice()?,
        open: base_open.as_slice()?,
        high: base_high.as_slice()?,
        low: base_low.as_slice()?,
        close: base_close.as_slice()?,
        volume: base_volume.as_slice()?,
    };
    let ft = full_time.as_slice()?;
    let fo = full_open.as_slice()?;
    let fh = full_high.as_slice()?;
    let fl = full_low.as_slice()?;
    let fc = full_close.as_slice()?;
    let fv = full_volume.as_slice()?;
    let ff = full_first.as_slice()?;
    let fe = full_end.as_slice()?;
    let bars = py
        .detach(|| {
            core_truncated(
                &base, ft, fo, fh, fl, fc, fv, ff, fe, until, timeframe, day_tz, day_hour,
            )
        })
        .map_err(PyValueError::new_err)?;
    bars_to_pydict(py, bars)
}

#[pyfunction]
pub fn rollover_nights<'py>(
    py: Python<'py>,
    times: PyReadonlyArray1<'_, i64>,
    day_tz: &str,
    day_hour: i32,
    triple_day: i32,
) -> PyResult<Bound<'py, PyArray1<i64>>> {
    let slice = times.as_slice()?;
    let out = py
        .detach(|| core_rollover_nights(slice, day_tz, day_hour, triple_day))
        .map_err(PyValueError::new_err)?;
    Ok(PyArray1::from_vec(py, out))
}

#[pyfunction]
pub fn day_deadline(decision_ms: i64, days: i64, day_tz: &str, day_hour: i32) -> PyResult<i64> {
    core_day_deadline(decision_ms, days, day_tz, day_hour).map_err(PyValueError::new_err)
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(parse_pair, m)?)?;
    m.add_function(wrap_pyfunction!(pip_size, m)?)?;
    m.add_function(wrap_pyfunction!(contract_size, m)?)?;
    m.add_function(wrap_pyfunction!(quote_to_account_rate, m)?)?;
    m.add_function(wrap_pyfunction!(aggregate_bars, m)?)?;
    m.add_function(wrap_pyfunction!(truncated_bars, m)?)?;
    m.add_function(wrap_pyfunction!(rollover_nights, m)?)?;
    m.add_function(wrap_pyfunction!(day_deadline, m)?)?;
    Ok(())
}
