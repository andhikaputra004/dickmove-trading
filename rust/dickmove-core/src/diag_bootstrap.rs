//! DIAGNOSIS 05: streaming parallel bootstrap confidence intervals for `findings.py` and `experiments.py`.
//! Avoids allocating a `(resamples, N)` f64 matrix in RAM (O(resamples) memory only), deterministic per seed.

use rayon::prelude::*;

use crate::diagnosis::percentile_linear_sorted;
use crate::validation::FastRng;

const PARALLEL_WORK_THRESHOLD: usize = 20_000;

/// Streaming bootstrap CI for `mean(values)` at confidence `level` over `resamples` draws.
/// Mirrors `server/app/findings.py::bootstrap_mean_ci` (deterministic per `seed`).
pub fn bootstrap_mean_ci(
    values: &[f64],
    seed: u64,
    level: f64,
    resamples: usize,
) -> Option<(f64, f64)> {
    let n = values.len();
    if n < 2 || resamples == 0 {
        return None;
    }
    let inv_n = 1.0 / (n as f64);

    let eval_one = |r: usize| -> f64 {
        let mut rng = FastRng::from_seed(seed, r as u64);
        let mut acc = 0.0_f64;
        for _ in 0..n {
            acc += values[rng.gen_range(n)];
        }
        acc * inv_n
    };

    let mut means: Vec<f64> = if resamples.saturating_mul(n) >= PARALLEL_WORK_THRESHOLD {
        (0..resamples).into_par_iter().map(eval_one).collect()
    } else {
        (0..resamples).map(eval_one).collect()
    };

    means.sort_by(|a, b| a.total_cmp(b));
    let tail = (1.0 - level) / 2.0 * 100.0;
    Some((
        percentile_linear_sorted(&means, tail),
        percentile_linear_sorted(&means, 100.0 - tail),
    ))
}

/// Streaming bootstrap CI for `mean(b) - mean(a)` from independent resamples.
/// Mirrors `server/app/experiments.py::bootstrap_difference_ci` (deterministic per `seed`).
pub fn bootstrap_difference_ci(
    a: &[f64],
    b: &[f64],
    seed: u64,
    level: f64,
    resamples: usize,
) -> Option<(f64, f64)> {
    let na = a.len();
    let nb = b.len();
    if na < 2 || nb < 2 || resamples == 0 {
        return None;
    }
    let inv_a = 1.0 / (na as f64);
    let inv_b = 1.0 / (nb as f64);

    let eval_one = |r: usize| -> f64 {
        let mut rng_a = FastRng::from_seed(seed, (r as u64) * 2);
        let mut acc_a = 0.0_f64;
        for _ in 0..na {
            acc_a += a[rng_a.gen_range(na)];
        }
        let mut rng_b = FastRng::from_seed(seed, (r as u64) * 2 + 1);
        let mut acc_b = 0.0_f64;
        for _ in 0..nb {
            acc_b += b[rng_b.gen_range(nb)];
        }
        acc_b * inv_b - acc_a * inv_a
    };

    let work = resamples.saturating_mul(na.saturating_add(nb));
    let mut diffs: Vec<f64> = if work >= PARALLEL_WORK_THRESHOLD {
        (0..resamples).into_par_iter().map(eval_one).collect()
    } else {
        (0..resamples).map(eval_one).collect()
    };

    diffs.sort_by(|x, y| x.total_cmp(y));
    let tail = (1.0 - level) / 2.0 * 100.0;
    Some((
        percentile_linear_sorted(&diffs, tail),
        percentile_linear_sorted(&diffs, 100.0 - tail),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bootstrap_mean_ci_is_deterministic_and_handles_edge_cases() {
        assert_eq!(bootstrap_mean_ci(&[], 42, 0.95, 1000), None);
        assert_eq!(bootstrap_mean_ci(&[1.0], 42, 0.95, 1000), None);

        let vals: Vec<f64> = (0..40).map(|i| -1.0 + 0.1 * ((i % 5) as f64 - 2.0)).collect();
        let a = bootstrap_mean_ci(&vals, 7, 0.95, 1000).unwrap();
        let b = bootstrap_mean_ci(&vals, 7, 0.95, 1000).unwrap();
        let c = bootstrap_mean_ci(&vals, 8, 0.95, 1000).unwrap();
        assert_eq!(a, b);
        assert_ne!(a, c);
        assert!(a.0 < -1.0 && a.1 < 0.0);
    }

    #[test]
    fn bootstrap_difference_ci_is_deterministic_and_centered() {
        let mut a = Vec::with_capacity(40);
        let mut b = Vec::with_capacity(40);
        for _ in 0..20 {
            a.extend_from_slice(&[1.0, -1.0]);
            b.extend_from_slice(&[2.0, 0.0]);
        }
        let first = bootstrap_difference_ci(&a, &b, 5, 0.95, 1000).unwrap();
        let second = bootstrap_difference_ci(&a, &b, 5, 0.95, 1000).unwrap();
        let other = bootstrap_difference_ci(&a, &b, 6, 0.95, 1000).unwrap();
        assert_eq!(first, second);
        assert_ne!(first, other);
        assert!(first.0 < 1.0 && 1.0 < first.1);
    }
}
