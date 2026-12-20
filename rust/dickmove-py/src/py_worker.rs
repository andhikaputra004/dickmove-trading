//! PyO3 bindings for Wave 5: native Rust Parquet OHLCV reader with slice-before-materialize.

use std::path::Path;

use dickmove_core::parquet_io::read_parquet_ohlcv as core_read_parquet;
use numpy::PyArray1;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyDict;

#[pyfunction]
#[pyo3(signature = (path, end_ms=None))]
pub fn read_parquet_ohlcv(
    py: Python<'_>,
    path: &str,
    end_ms: Option<i64>,
) -> PyResult<Py<PyDict>> {
    let p = Path::new(path);
    let bars = py
        .detach(|| core_read_parquet(p, end_ms))
        .map_err(PyValueError::new_err)?;
    let dict = PyDict::new(py);
    dict.set_item("time", PyArray1::from_vec(py, bars.time))?;
    dict.set_item("open", PyArray1::from_vec(py, bars.open))?;
    dict.set_item("high", PyArray1::from_vec(py, bars.high))?;
    dict.set_item("low", PyArray1::from_vec(py, bars.low))?;
    dict.set_item("close", PyArray1::from_vec(py, bars.close))?;
    dict.set_item("volume", PyArray1::from_vec(py, bars.volume))?;
    Ok(dict.unbind())
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(read_parquet_ohlcv, m)?)?;
    Ok(())
}
