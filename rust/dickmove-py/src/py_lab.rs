//! PyO3 bindings for the Quant Lab kernels (`dickmove_core::lab`).

use dickmove_core::{lab, lab_research};
use numpy::{IntoPyArray, PyReadonlyArray1};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyDict;

type Ints<'py> = PyReadonlyArray1<'py, i64>;
type Floats<'py> = PyReadonlyArray1<'py, f64>;

fn check(name: &str, lengths: &[usize]) -> PyResult<()> {
    if lengths.windows(2).any(|w| w[0] != w[1]) {
        return Err(PyValueError::new_err(format!(
            "Panjang kolom {name} tidak sama."
        )));
    }
    Ok(())
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn lab_detect<'py>(
    py: Python<'py>,
    m15_time: Ints<'py>,
    m15_end: Ints<'py>,
    m15_high: Floats<'py>,
    m15_low: Floats<'py>,
    m15_close: Floats<'py>,
    h1_time: Ints<'py>,
    h1_end: Ints<'py>,
    h1_high: Floats<'py>,
    h1_low: Floats<'py>,
    h1_close: Floats<'py>,
    h4_time: Ints<'py>,
    h4_end: Ints<'py>,
    h4_high: Floats<'py>,
    h4_low: Floats<'py>,
    segment: Ints<'py>,
    params: [i64; 5],
    first: i64,
    last: i64,
) -> PyResult<Bound<'py, PyDict>> {
    let (time, end, high, low, close) = (
        m15_time.as_slice()?,
        m15_end.as_slice()?,
        m15_high.as_slice()?,
        m15_low.as_slice()?,
        m15_close.as_slice()?,
    );
    let m15 = lab::Series {
        time,
        end,
        high,
        low,
    };
    let hour = lab::Series {
        time: h1_time.as_slice()?,
        end: h1_end.as_slice()?,
        high: h1_high.as_slice()?,
        low: h1_low.as_slice()?,
    };
    let four = lab::Series {
        time: h4_time.as_slice()?,
        end: h4_end.as_slice()?,
        high: h4_high.as_slice()?,
        low: h4_low.as_slice()?,
    };
    let segment = segment.as_slice()?;
    let hour_close = h1_close.as_slice()?;
    check(
        "M15",
        &[
            time.len(),
            end.len(),
            high.len(),
            low.len(),
            close.len(),
            segment.len(),
        ],
    )?;
    check(
        "H1",
        &[
            hour.time.len(),
            hour.end.len(),
            hour.high.len(),
            hour.low.len(),
            hour_close.len(),
        ],
    )?;
    check(
        "H4",
        &[
            four.time.len(),
            four.end.len(),
            four.high.len(),
            four.low.len(),
        ],
    )?;
    if params.iter().any(|&v| v < 1) {
        return Err(PyValueError::new_err("Parameter detektor harus positif."));
    }
    let params = lab::Params {
        lookback_h1: params[0] as usize,
        pivot_wing: params[1] as usize,
        pivot_window: params[2] as usize,
        wait_bars: params[3] as usize,
        lockout_bars: params[4],
    };
    let found = py.detach(|| {
        lab::detect(
            &m15, close, &hour, hour_close, &four, segment, params, first, last,
        )
    });
    let dict = PyDict::new(py);
    macro_rules! column {
        ($name:ident) => {
            dict.set_item(
                stringify!($name),
                found
                    .iter()
                    .map(|o| o.$name)
                    .collect::<Vec<_>>()
                    .into_pyarray(py),
            )?;
        };
    }
    column!(h1_index);
    column!(i0);
    column!(direction);
    column!(status);
    column!(level);
    column!(wick);
    column!(htf_end);
    column!(htf_high);
    column!(htf_low);
    column!(pivot_index);
    column!(pivot_price);
    column!(bos);
    column!(bos_index);
    Ok(dict)
}

#[pyfunction]
fn lab_bootstrap_means<'py>(
    py: Python<'py>,
    values: Floats<'py>,
    domains: Vec<usize>,
    block: f64,
    replicates: usize,
    seed: u64,
) -> PyResult<Bound<'py, numpy::PyArray1<f64>>> {
    let values = values.as_slice()?;
    if values.is_empty()
        || domains.contains(&0)
        || domains.iter().sum::<usize>() != values.len()
        || block.is_nan()
        || block < 1.0
        || replicates == 0
    {
        return Err(PyValueError::new_err("Argumen bootstrap tidak valid."));
    }
    let means = py.detach(|| lab::stationary_means(values, &domains, block, replicates, seed));
    Ok(means.into_pyarray(py))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn lab_block_ic<'py>(
    py: Python<'py>,
    x: Floats<'py>,
    y: Floats<'py>,
    day: Ints<'py>,
    domains: Vec<usize>,
    block: f64,
    replicates: usize,
    seed: u64,
) -> PyResult<Bound<'py, numpy::PyArray1<f64>>> {
    let (x, y, day) = (x.as_slice()?, y.as_slice()?, day.as_slice()?);
    check("IC", &[x.len(), y.len(), day.len()])?;
    let days: usize = domains.iter().sum();
    let ordered = day.windows(2).all(|w| w[0] <= w[1])
        && day.first().is_none_or(|&d| d >= 0)
        && day.last().is_none_or(|&d| (d as usize) < days);
    if days == 0
        || domains.contains(&0)
        || block.is_nan()
        || block < 1.0
        || replicates == 0
        || !ordered
    {
        return Err(PyValueError::new_err("Argumen bootstrap tidak valid."));
    }
    let values = py.detach(|| lab_research::block_ic(x, y, day, &domains, block, replicates, seed));
    Ok(values.into_pyarray(py))
}

type Triple<'py> = (
    Bound<'py, numpy::PyArray1<f64>>,
    Bound<'py, numpy::PyArray1<f64>>,
    Bound<'py, numpy::PyArray1<f64>>,
);

#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn lab_path_stats<'py>(
    py: Python<'py>,
    values: Floats<'py>,
    columns: usize,
    domains: Vec<usize>,
    fold_days: Vec<usize>,
    block: f64,
    replicates: usize,
    seed: u64,
    capital: f64,
) -> PyResult<Triple<'py>> {
    let values = values.as_slice()?;
    let days: usize = domains.iter().sum();
    if columns == 0
        || days == 0
        || values.len() != days * columns
        || domains.contains(&0)
        || fold_days.contains(&0)
        || fold_days.iter().sum::<usize>() != days
        || block.is_nan()
        || block < 1.0
        || replicates == 0
        || capital.is_nan()
        || capital <= 0.0
    {
        return Err(PyValueError::new_err("Argumen bootstrap tidak valid."));
    }
    let out = py.detach(|| {
        lab_research::path_stats(
            values, columns, &domains, &fold_days, block, replicates, seed, capital,
        )
    });
    Ok((
        out.mean.into_pyarray(py),
        out.drawdown.into_pyarray(py),
        out.underwater.into_pyarray(py),
    ))
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(lab_detect, m)?)?;
    m.add_function(wrap_pyfunction!(lab_bootstrap_means, m)?)?;
    m.add_function(wrap_pyfunction!(lab_block_ic, m)?)?;
    m.add_function(wrap_pyfunction!(lab_path_stats, m)?)?;
    Ok(())
}
