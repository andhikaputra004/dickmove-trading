//! Research kernels (Q6, Q7). Twins of `server/app/lab/kernels.py`; parity is tested from Python.

use crate::lab::mix;
use rayon::prelude::*;

/// Positions of one stationary bootstrap replicate: the same draws as `lab::stationary_means`.
fn draw(key: u64, domains: &[usize], block: f64, out: &mut Vec<usize>) {
    let restart = 1.0 / block;
    let (mut position, mut start) = (0u64, 0usize);
    out.clear();
    for &length in domains {
        let mut index = 0usize;
        for t in 0..length {
            let value = mix(key ^ (2 * position));
            if t == 0 || ((value >> 11) as f64) * (1.0 / (1u64 << 53) as f64) < restart {
                index = (mix(key ^ (2 * position + 1)) % length as u64) as usize;
            } else {
                index = (index + 1) % length;
            }
            out.push(start + index);
            position += 1;
        }
        start += length;
    }
}

fn midrank(values: &[f64]) -> Vec<f64> {
    let mut order: Vec<usize> = (0..values.len()).collect();
    order.sort_by(|&a, &b| values[a].total_cmp(&values[b]));
    let mut ranks = vec![0.0; values.len()];
    let mut i = 0;
    while i < order.len() {
        let mut j = i + 1;
        while j < order.len() && values[order[j]] == values[order[i]] {
            j += 1;
        }
        let rank = (i + j + 1) as f64 / 2.0;
        for &k in &order[i..j] {
            ranks[k] = rank;
        }
        i = j;
    }
    ranks
}

/// Correlation of the mid ranks; NaN when fewer than three points or one side is constant.
pub fn spearman(x: &[f64], y: &[f64]) -> f64 {
    let n = x.len();
    if n < 3 {
        return f64::NAN;
    }
    let (a, b) = (midrank(x), midrank(y));
    let mean = (n as f64 + 1.0) / 2.0;
    let (mut ab, mut aa, mut bb) = (0.0, 0.0, 0.0);
    for i in 0..n {
        let (u, v) = (a[i] - mean, b[i] - mean);
        ab += u * v;
        aa += u * u;
        bb += v * v;
    }
    let scale = aa * bb;
    if scale == 0.0 {
        return f64::NAN;
    }
    (ab / scale.sqrt()).clamp(-1.0, 1.0)
}

/// Rank correlation per replicate when whole days are resampled. `day` is ascending, one entry per row.
#[allow(clippy::too_many_arguments)]
pub fn block_ic(
    x: &[f64],
    y: &[f64],
    day: &[i64],
    domains: &[usize],
    block: f64,
    replicates: usize,
    seed: u64,
) -> Vec<f64> {
    let days: usize = domains.iter().sum();
    let bounds: Vec<usize> = (0..=days)
        .map(|d| day.partition_point(|&v| v < d as i64))
        .collect();
    let root = mix(seed);
    (0..replicates as u64)
        .into_par_iter()
        .map(|replicate| {
            let mut drawn = Vec::with_capacity(days);
            draw(mix(root ^ replicate), domains, block, &mut drawn);
            let (mut a, mut b) = (Vec::new(), Vec::new());
            for d in drawn {
                a.extend_from_slice(&x[bounds[d]..bounds[d + 1]]);
                b.extend_from_slice(&y[bounds[d]..bounds[d + 1]]);
            }
            spearman(&a, &b)
        })
        .collect()
}

/// Per replicate: mean of every column, and per fold the maximum drawdown (percent) and longest stretch under
/// water (days) of the equity path `capital + cumulative change`. All columns use the same drawn days.
pub struct PathStats {
    pub mean: Vec<f64>,       // replicates x columns
    pub drawdown: Vec<f64>,   // replicates x folds x columns
    pub underwater: Vec<f64>, // replicates x folds x columns
}

#[allow(clippy::too_many_arguments)]
pub fn path_stats(
    values: &[f64],
    columns: usize,
    domains: &[usize],
    fold_days: &[usize],
    block: f64,
    replicates: usize,
    seed: u64,
    capital: f64,
) -> PathStats {
    let days = values.len() / columns;
    let folds = fold_days.len();
    let root = mix(seed);
    let rows: Vec<(Vec<f64>, Vec<f64>, Vec<f64>)> = (0..replicates as u64)
        .into_par_iter()
        .map(|replicate| {
            let mut drawn = Vec::with_capacity(days);
            draw(mix(root ^ replicate), domains, block, &mut drawn);
            let mut mean = vec![0.0; columns];
            let mut drawdown = vec![0.0; folds * columns];
            let mut underwater = vec![0.0; folds * columns];
            for column in 0..columns {
                let mut start = 0;
                for (fold, &length) in fold_days.iter().enumerate() {
                    let (mut change, mut peak, mut worst) = (0.0f64, capital, 0.0f64);
                    let (mut run, mut longest) = (0u32, 0u32);
                    for &d in &drawn[start..start + length] {
                        let value = values[d * columns + column];
                        mean[column] += value;
                        change += value;
                        let equity = capital + change;
                        peak = peak.max(equity);
                        worst = worst.max(100.0 * (1.0 - equity / peak));
                        run = if equity < peak { run + 1 } else { 0 };
                        longest = longest.max(run);
                    }
                    drawdown[fold * columns + column] = worst;
                    underwater[fold * columns + column] = f64::from(longest);
                    start += length;
                }
                mean[column] /= days as f64;
            }
            (mean, drawdown, underwater)
        })
        .collect();
    let mut out = PathStats {
        mean: Vec::with_capacity(replicates * columns),
        drawdown: Vec::with_capacity(replicates * folds * columns),
        underwater: Vec::with_capacity(replicates * folds * columns),
    };
    for (mean, drawdown, underwater) in rows {
        out.mean.extend(mean);
        out.drawdown.extend(drawdown);
        out.underwater.extend(underwater);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reversed_ranks_and_constants() {
        assert_eq!(spearman(&[1.0, 2.0, 3.0], &[3.0, 2.0, 1.0]), -1.0);
        assert!(spearman(&[1.0, 1.0, 1.0], &[3.0, 2.0, 1.0]).is_nan());
    }

    #[test]
    fn drawdown_of_120_to_90_is_25_percent() {
        // one draw of one day cannot reorder a single-day fold
        let out = path_stats(&[20.0, -30.0], 1, &[1, 1], &[2], 5.0, 1, 1, 100.0);
        assert_eq!(out.drawdown, vec![25.0]);
        assert_eq!(out.underwater, vec![1.0]);
        assert_eq!(out.mean, vec![-5.0]);
    }
}
