//! PyO3 bindings for Wave 4: CSV importer (`importer.py`) and market quality detectors (`market.py`).

use dickmove_core::importer::{detect as core_detect, read_csv_bytes as core_read_csv, DetectedMapping};
use dickmove_core::market::{
    bad_ticks as core_bad_ticks, friday_close as core_friday_close, market_gaps as core_market_gaps,
    rollover as core_rollover, BadTick, FridayCloseInfo, GapRecord, MarketGaps, RolloverInfo,
};
use numpy::{PyArray1, PyReadonlyArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyList};

fn gap_list_to_py<'py>(py: Python<'py>, gaps: &[GapRecord]) -> PyResult<Bound<'py, PyList>> {
    let list = PyList::empty(py);
    for g in gaps {
        let d = PyDict::new(py);
        d.set_item("from", g.from)?;
        d.set_item("to", g.to)?;
        d.set_item("missing", g.missing)?;
        list.append(d)?;
    }
    Ok(list)
}

fn friday_close_to_py<'py>(
    py: Python<'py>,
    fc: Option<&FridayCloseInfo>,
) -> PyResult<Py<PyAny>> {
    let Some(c) = fc else {
        return Ok(py.None());
    };
    let d = PyDict::new(py);
    d.set_item("weeks", c.weeks)?;
    d.set_item("hour_utc", c.hour_utc)?;
    d.set_item("expected_utc", c.expected_utc)?;
    d.set_item("offset_hours", c.offset_hours)?;
    Ok(d.into_any().unbind())
}

fn rollover_to_py<'py>(py: Python<'py>, roll: Option<&RolloverInfo>) -> PyResult<Py<PyAny>> {
    let Some(r) = roll else {
        return Ok(py.None());
    };
    let d = PyDict::new(py);
    d.set_item("count", r.count)?;
    d.set_item("hour_utc", r.hour_utc)?;
    d.set_item("offset_hours", r.offset_hours)?;
    Ok(d.into_any().unbind())
}

fn market_gaps_to_py<'py>(py: Python<'py>, mg: &MarketGaps) -> PyResult<Bound<'py, PyDict>> {
    let d = PyDict::new(py);
    let sched = PyDict::new(py);
    sched.set_item("count", mg.scheduled_count)?;
    sched.set_item("minutes", mg.scheduled_minutes)?;
    sched.set_item("weekend", mg.weekend)?;
    sched.set_item("rollover", mg.rollover)?;
    d.set_item("scheduled", sched)?;

    let out = PyDict::new(py);
    out.set_item("count", mg.outages_count)?;
    out.set_item("minutes", mg.outages_minutes)?;
    out.set_item("largest", gap_list_to_py(py, &mg.outages_largest)?)?;
    d.set_item("outages", out)?;

    let minor = PyDict::new(py);
    minor.set_item("count", mg.minor_count)?;
    minor.set_item("minutes", mg.minor_minutes)?;
    d.set_item("minor", minor)?;
    Ok(d)
}

fn bad_tick_to_py<'py>(py: Python<'py>, bt: &BadTick) -> PyResult<Bound<'py, PyDict>> {
    let d = PyDict::new(py);
    d.set_item("kind", "bad_tick")?;
    d.set_item("time", bt.time)?;
    d.set_item("high", bt.high)?;
    d.set_item("low", bt.low)?;
    d.set_item("open", bt.open)?;
    d.set_item("close", bt.close)?;
    d.set_item("volume", bt.volume)?;
    d.set_item("message", &bt.message)?;
    Ok(d)
}

#[pyfunction]
pub fn detect_csv(py: Python<'_>, head: &str) -> PyResult<Py<PyDict>> {
    let m = core_detect(head).map_err(PyValueError::new_err)?;
    let cols = PyDict::new(py);
    if !m.time_cols.is_empty() {
        cols.set_item("time", m.time_cols)?;
    }
    if let Some(c) = m.open_col {
        cols.set_item("open", c)?;
    }
    if let Some(c) = m.high_col {
        cols.set_item("high", c)?;
    }
    if let Some(c) = m.low_col {
        cols.set_item("low", c)?;
    }
    if let Some(c) = m.close_col {
        cols.set_item("close", c)?;
    }
    if let Some(c) = m.volume_col {
        cols.set_item("volume", c)?;
    }
    let out = PyDict::new(py);
    out.set_item("delimiter", (m.delimiter as char).to_string())?;
    out.set_item("has_header", m.has_header)?;
    out.set_item("columns", cols)?;
    out.set_item("datetime_format", m.datetime_format)?;
    Ok(out.unbind())
}

fn parse_py_mapping(mapping: &Bound<'_, PyDict>) -> PyResult<DetectedMapping> {
    let delim_str: String = match mapping.get_item("delimiter")? {
        Some(v) if !v.is_none() => v.extract()?,
        _ => ",".to_string(),
    };
    let delim = delim_str.bytes().next().unwrap_or(b',');
    let has_header: bool = match mapping.get_item("has_header")? {
        Some(v) if !v.is_none() => v.is_truthy()?,
        _ => false,
    };
    let datetime_format: Option<String> = match mapping.get_item("datetime_format")? {
        Some(v) if !v.is_none() => {
            let s: String = v.extract()?;
            if s.is_empty() { None } else { Some(s) }
        }
        _ => None,
    };
    let mut time_cols = Vec::new();
    let mut open_col = None;
    let mut high_col = None;
    let mut low_col = None;
    let mut close_col = None;
    let mut volume_col = None;

    if let Some(cols_obj) = mapping.get_item("columns")? {
        if !cols_obj.is_none() {
            let cols = cols_obj.cast::<PyDict>()?;
            if let Some(t) = cols.get_item("time")? {
                if !t.is_none() {
                    if let Ok(list) = t.extract::<Vec<usize>>() {
                        time_cols = list;
                    } else if let Ok(single) = t.extract::<usize>() {
                        time_cols = vec![single];
                    }
                }
            }
            let get_opt = |k: &str| -> PyResult<Option<usize>> {
                match cols.get_item(k)? {
                    Some(v) if !v.is_none() => Ok(v.extract::<usize>().ok()),
                    _ => Ok(None),
                }
            };
            open_col = get_opt("open")?;
            high_col = get_opt("high")?;
            low_col = get_opt("low")?;
            close_col = get_opt("close")?;
            volume_col = get_opt("volume")?;
        }
    }

    Ok(DetectedMapping {
        delimiter: delim,
        has_header,
        time_cols,
        open_col,
        high_col,
        low_col,
        close_col,
        volume_col,
        datetime_format,
    })
}

#[pyfunction]
#[pyo3(signature = (raw, mapping=None, timezone="UTC"))]
pub fn read_csv_bytes<'py>(
    py: Python<'py>,
    raw: &Bound<'py, PyBytes>,
    mapping: Option<&Bound<'py, PyDict>>,
    timezone: &str,
) -> PyResult<(Py<PyDict>, Py<PyDict>)> {
    let parsed_map = match mapping {
        Some(m) => Some(parse_py_mapping(m)?),
        None => None,
    };
    let bytes = raw.as_bytes();
    let (bars, rep) = py
        .detach(|| core_read_csv(bytes, parsed_map, timezone))
        .map_err(PyValueError::new_err)?;

    let arrays = PyDict::new(py);
    arrays.set_item("time", PyArray1::from_vec(py, bars.time))?;
    arrays.set_item("open", PyArray1::from_vec(py, bars.open))?;
    arrays.set_item("high", PyArray1::from_vec(py, bars.high))?;
    arrays.set_item("low", PyArray1::from_vec(py, bars.low))?;
    arrays.set_item("close", PyArray1::from_vec(py, bars.close))?;
    arrays.set_item("volume", PyArray1::from_vec(py, bars.volume))?;

    let report = PyDict::new(py);
    report.set_item("duplicates", rep.duplicates)?;
    report.set_item("out_of_order", rep.out_of_order)?;
    report.set_item("invalid_ohlc", rep.invalid_ohlc)?;
    report.set_item("gaps", rep.gaps)?;
    report.set_item("largest_gaps", gap_list_to_py(py, &rep.largest_gaps)?)?;
    report.set_item("base_seconds", rep.base_seconds)?;
    report.set_item("dense_from", rep.dense_from)?;
    report.set_item("market_gaps", market_gaps_to_py(py, &rep.market_gaps)?)?;

    let anomalies = PyList::empty(py);
    if rep.has_intraday {
        report.set_item("friday_close", friday_close_to_py(py, rep.friday_close.as_ref())?)?;
        report.set_item("rollover", rollover_to_py(py, rep.rollover.as_ref())?)?;
        if let Some(ow) = &rep.offset_warning {
            let od = PyDict::new(py);
            od.set_item("kind", "offset")?;
            od.set_item("offset_hours", ow.offset_hours)?;
            od.set_item("message", &ow.message)?;
            anomalies.append(od)?;
        }
    }
    if let Some(cnt) = rep.bad_ticks_count {
        report.set_item("bad_ticks", cnt)?;
        for bt in &rep.bad_ticks_listed {
            anomalies.append(bad_tick_to_py(py, bt)?)?;
        }
    }
    report.set_item("anomalies", anomalies)?;
    Ok((arrays.unbind(), report.unbind()))
}

#[pyfunction]
#[pyo3(signature = (times, step=None))]
pub fn market_friday_close(
    py: Python<'_>,
    times: PyReadonlyArray1<'_, i64>,
    step: Option<i64>,
) -> PyResult<Py<PyAny>> {
    let ts = times.as_slice()?;
    let fc = py.detach(|| core_friday_close(ts, step));
    friday_close_to_py(py, fc.as_ref())
}

#[pyfunction]
#[pyo3(signature = (times, step=None))]
pub fn market_rollover(
    py: Python<'_>,
    times: PyReadonlyArray1<'_, i64>,
    step: Option<i64>,
) -> PyResult<Py<PyAny>> {
    let ts = times.as_slice()?;
    let r = py.detach(|| core_rollover(ts, step));
    rollover_to_py(py, r.as_ref())
}

#[pyfunction]
#[pyo3(signature = (times, step=None))]
pub fn market_gaps_rs(
    py: Python<'_>,
    times: PyReadonlyArray1<'_, i64>,
    step: Option<i64>,
) -> PyResult<Py<PyDict>> {
    let ts = times.as_slice()?;
    let mg = py.detach(|| core_market_gaps(ts, step));
    Ok(market_gaps_to_py(py, &mg)?.unbind())
}

#[pyfunction]
pub fn market_bad_ticks(
    py: Python<'_>,
    times: PyReadonlyArray1<'_, i64>,
    open: PyReadonlyArray1<'_, f64>,
    high: PyReadonlyArray1<'_, f64>,
    low: PyReadonlyArray1<'_, f64>,
    close: PyReadonlyArray1<'_, f64>,
    volume: PyReadonlyArray1<'_, f64>,
) -> PyResult<Py<PyList>> {
    let (ts, o, h, l, c, v) = (
        times.as_slice()?,
        open.as_slice()?,
        high.as_slice()?,
        low.as_slice()?,
        close.as_slice()?,
        volume.as_slice()?,
    );
    let found = py.detach(|| core_bad_ticks(ts, o, h, l, c, v));
    let list = PyList::empty(py);
    for bt in &found {
        list.append(bad_tick_to_py(py, bt)?)?;
    }
    Ok(list.unbind())
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(detect_csv, m)?)?;
    m.add_function(wrap_pyfunction!(read_csv_bytes, m)?)?;
    m.add_function(wrap_pyfunction!(market_friday_close, m)?)?;
    m.add_function(wrap_pyfunction!(market_rollover, m)?)?;
    m.add_function(wrap_pyfunction!(market_gaps_rs, m)?)?;
    m.add_function(wrap_pyfunction!(market_bad_ticks, m)?)?;
    Ok(())
}
