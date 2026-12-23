//! PyO3 bindings exposing `dickmove-core` to Python as `_dickmove_rs`.

mod py_aggregate;
mod py_backtest;
mod py_diagnosis;
mod py_entry_exit;
mod py_importer;
mod py_lab;
mod py_validation;
mod py_worker;

use pyo3::prelude::*;
use pyo3::types::PyDict;

/// Return the semantic version of `dickmove-core`.
#[pyfunction]
fn core_version() -> &'static str {
    dickmove_core::CORE_VERSION
}

/// Return the engine semantics version (must match `app.backtest.ENGINE_VERSION`).
#[pyfunction]
fn engine_version() -> &'static str {
    dickmove_core::ENGINE_VERSION
}

/// Return build and readiness metadata as a plain strict-JSON-safe Python dict.
#[pyfunction]
fn healthcheck(py: Python<'_>) -> PyResult<Py<PyDict>> {
    let info = dickmove_core::healthcheck();
    let dict = PyDict::new(py);
    dict.set_item("ok", true)?;
    dict.set_item("core_version", info.core_version)?;
    dict.set_item("engine_version", info.engine_version)?;
    dict.set_item("arch", info.arch)?;
    dict.set_item("os", info.os)?;
    dict.set_item("debug", info.debug)?;
    dict.set_item("abi", "abi3-py39")?;
    dict.set_item("ready_modules", info.modules.to_vec())?;
    Ok(dict.unbind())
}

#[pymodule]
fn _dickmove_rs(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("__version__", dickmove_core::CORE_VERSION)?;
    m.add("ENGINE_VERSION", dickmove_core::ENGINE_VERSION)?;
    m.add("DECISION_LOG", 1)?;
    m.add_function(wrap_pyfunction!(core_version, m)?)?;
    m.add_function(wrap_pyfunction!(engine_version, m)?)?;
    m.add_function(wrap_pyfunction!(healthcheck, m)?)?;
    py_aggregate::register(m)?;
    py_backtest::register(m)?;
    py_diagnosis::register(m)?;
    py_entry_exit::register(m)?;
    py_importer::register(m)?;
    py_lab::register(m)?;
    py_validation::register(m)?;
    py_worker::register(m)?;
    Ok(())
}
