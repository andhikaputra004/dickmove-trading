//! Portfolio Risk X-Ray and FUSED correlation regime with causal hysteresis.
//! Mirrors `server/app/portfolio_xray.py`.

use std::collections::BTreeMap;

use crate::validation::{
    daily_mtm_metrics, daily_series, DailyMtmMetrics, DAY_MS, DEGENERATE_DISPERSION, TRADING_DAYS,
};

pub const MIN_RUNS: usize = 2;
pub const MIN_DAYS: usize = 3;
pub const REGIME_WINDOW: usize = 20;
pub const REGIME_ENTER: f64 = 0.65;
pub const REGIME_EXIT: f64 = 0.45;
pub const EDGE_CORRELATION: f64 = 0.5;
pub const PORTFOLIO_BASE: f64 = 100.0;

/// Causal Schmitt trigger: on at score >= enter, off at score < exit, None/NaN keeps state.
pub fn hysteresis(scores: &[Option<f64>], enter: f64, exit: f64) -> Vec<bool> {
    let mut state = false;
    let mut out = Vec::with_capacity(scores.len());
    for &opt in scores {
        if let Some(score) = opt {
            if !score.is_nan() {
                if !state && score >= enter {
                    state = true;
                } else if state && score < exit {
                    state = false;
                }
            }
        }
        out.push(state);
    }
    out
}

#[derive(Debug, Clone)]
pub struct RegimePoint {
    pub time: i64,
    pub score: Option<f64>,
    pub edge_density: Option<f64>,
    pub mean_correlation: Option<f64>,
    pub crowded: bool,
}

#[derive(Debug, Clone)]
pub struct RegimeSegment {
    pub start: i64,
    pub end: i64,
    pub days: usize,
}

#[derive(Debug, Clone)]
pub struct RegimeResult {
    pub window: usize,
    pub enter: f64,
    pub exit: f64,
    pub timeline: Vec<RegimePoint>,
    pub segments: Vec<RegimeSegment>,
    pub crowded_share: f64,
    pub crowded_now: bool,
}

#[derive(Debug, Clone)]
pub struct XRayResult {
    pub weights: Vec<f64>,
    pub aligned_days: usize,
    pub start: i64,
    pub end: i64,
    pub dropped_days: usize,
    pub hhi: f64,
    pub effective_n: f64,
    pub risk_contribution: Option<Vec<f64>>,
    pub diversification_ratio: Option<f64>,
    pub top_weight: f64,
    pub portfolio_annual_vol: f64,
    pub runs_annual_vol: Vec<f64>,
    pub metrics: DailyMtmMetrics,
    pub correlation_matrix: Vec<Vec<Option<f64>>>,
    pub equity: Vec<(i64, f64)>,
    pub regime: RegimeResult,
}

fn day_return_map(times: &[i64], equity: &[f64], capital: f64) -> (BTreeMap<i64, f64>, usize) {
    let (days, closes) = daily_series(times, equity);
    let raw_len = days.len();
    let mut map = BTreeMap::new();
    let mut prior = capital;
    for (&day, &close) in days.iter().zip(closes.iter()) {
        if prior > 0.0 && close.is_finite() && prior.is_finite() {
            map.insert(day, close / prior - 1.0);
        }
        prior = close;
    }
    (map, raw_len)
}

fn normalize_weights(weights: Option<&[f64]>, count: usize) -> Result<Vec<f64>, String> {
    match weights {
        None => Ok(vec![1.0 / (count as f64); count]),
        Some(w) => {
            if w.len() != count || w.iter().any(|&v| !v.is_finite() || v < 0.0) {
                return Err("Bobot harus satu angka >= 0 per run, dengan jumlah > 0.".to_string());
            }
            let sum: f64 = w.iter().sum();
            if sum <= 0.0 {
                return Err("Bobot harus satu angka >= 0 per run, dengan jumlah > 0.".to_string());
            }
            Ok(w.iter().map(|&v| v / sum).collect())
        }
    }
}

fn correlation_regime(
    days: &[i64],
    values: &[Vec<f64>], // values[day][run]
    k: usize,
    regime_window: usize,
) -> RegimeResult {
    let n = values.len();
    let window = regime_window.min(n).max(3);
    let mut scores = vec![None; n];
    let mut densities = vec![None; n];
    let mut mean_corrs = vec![None; n];
    let wf = window as f64;
    let n_pairs = (k * (k - 1)) / 2;

    if n >= window && n_pairs > 0 {
        for t in (window - 1)..n {
            let start = t + 1 - window;
            // Per-column mean & std (ddof=0, matching `block.std(axis=0)` in portfolio_xray.py)
            let mut means = vec![0.0_f64; k];
            let mut stds = vec![0.0_f64; k];
            let mut all_ok = true;
            for c in 0..k {
                let mut s = 0.0;
                for row in &values[start..=t] {
                    s += row[c];
                }
                let mean = s / wf;
                means[c] = mean;
                let mut v = 0.0;
                for row in &values[start..=t] {
                    let d = row[c] - mean;
                    v += d * d;
                }
                let std = (v / wf).sqrt();
                if !(std > DEGENERATE_DISPERSION) {
                    all_ok = false;
                    break;
                }
                stds[c] = std;
            }
            if !all_ok {
                continue;
            }
            let mut edges = 0_usize;
            let mut corr_sum = 0.0_f64;
            for i in 0..k {
                for j in (i + 1)..k {
                    let mut cov = 0.0;
                    for row in &values[start..=t] {
                        cov += (row[i] - means[i]) * (row[j] - means[j]);
                    }
                    let corr = (cov / wf) / (stds[i] * stds[j]);
                    if corr >= EDGE_CORRELATION {
                        edges += 1;
                    }
                    corr_sum += corr;
                }
            }
            let density = (edges as f64) / (n_pairs as f64);
            let mean_c = corr_sum / (n_pairs as f64);
            densities[t] = Some(density);
            mean_corrs[t] = Some(mean_c);
            scores[t] = Some(0.5 * density + 0.5 * mean_c.clamp(0.0, 1.0));
        }
    }

    let crowded = hysteresis(&scores, REGIME_ENTER, REGIME_EXIT);
    let timeline: Vec<RegimePoint> = (0..n)
        .map(|i| RegimePoint {
            time: days[i],
            score: scores[i],
            edge_density: densities[i],
            mean_correlation: mean_corrs[i],
            crowded: crowded[i],
        })
        .collect();
    let mut segments = Vec::new();
    let mut begin: Option<usize> = None;
    for (i, &flag) in crowded.iter().enumerate() {
        if flag && begin.is_none() {
            begin = Some(i);
        }
        if let Some(b) = begin {
            if !flag || i == n - 1 {
                let last = if flag { i } else { i - 1 };
                segments.push(RegimeSegment {
                    start: days[b],
                    end: days[last],
                    days: last - b + 1,
                });
                begin = None;
            }
        }
    }
    let crowded_share = if crowded.is_empty() {
        0.0
    } else {
        (crowded.iter().filter(|&&c| c).count() as f64) / (crowded.len() as f64)
    };
    let crowded_now = crowded.last().copied().unwrap_or(false);
    RegimeResult {
        window,
        enter: REGIME_ENTER,
        exit: REGIME_EXIT,
        timeline,
        segments,
        crowded_share,
        crowded_now,
    }
}

/// Compute Portfolio Risk X-Ray across `runs_times`/`runs_equity`/`capitals`.
pub fn xray(
    runs_times: &[&[i64]],
    runs_equity: &[&[f64]],
    capitals: &[f64],
    weights: Option<&[f64]>,
    regime_window: usize,
) -> Result<XRayResult, String> {
    let k = runs_times.len();
    if k < MIN_RUNS {
        return Err("Portfolio X-Ray butuh minimal 2 run.".to_string());
    }
    let w = normalize_weights(weights, k)?;
    let mut maps = Vec::with_capacity(k);
    let mut max_raw_days = 0_usize;
    for i in 0..k {
        let (map, raw_len) = day_return_map(runs_times[i], runs_equity[i], capitals[i]);
        if raw_len > max_raw_days {
            max_raw_days = raw_len;
        }
        maps.push(map);
    }

    // Inner join over keys of maps[0]
    let mut days = Vec::new();
    let mut values: Vec<Vec<f64>> = Vec::new();
    for (&day, &v0) in &maps[0] {
        let mut row = Vec::with_capacity(k);
        row.push(v0);
        let mut ok = true;
        for m in &maps[1..] {
            match m.get(&day) {
                Some(&v) => row.push(v),
                None => {
                    ok = false;
                    break;
                }
            }
        }
        if ok {
            days.push(day);
            values.push(row);
        }
    }

    let n = days.len();
    if n < MIN_DAYS {
        return Err(format!(
            "Hari yang tumpang tindih antar run hanya {n} (butuh minimal {MIN_DAYS}): rentang run tidak cukup tumpang tindih."
        ));
    }

    let mut base = Vec::with_capacity(n);
    let mut acc = PORTFOLIO_BASE;
    for row in &values {
        let p_ret: f64 = row.iter().zip(w.iter()).map(|(r, wi)| r * wi).sum();
        acc *= 1.0 + p_ret;
        base.push(acc);
    }
    let mid_days: Vec<i64> = days.iter().map(|&d| d + DAY_MS / 2).collect();
    let metrics = daily_mtm_metrics(&mid_days, &base, PORTFOLIO_BASE);

    // Covariance matrix (ddof=1)
    let nf = n as f64;
    let mut means = vec![0.0_f64; k];
    for row in &values {
        for c in 0..k {
            means[c] += row[c];
        }
    }
    for m in &mut means {
        *m /= nf;
    }

    let mut cov = vec![vec![0.0_f64; k]; k];
    if n > 1 {
        let denom = (n - 1) as f64;
        for i in 0..k {
            for j in i..k {
                let mut s = 0.0;
                for row in &values {
                    s += (row[i] - means[i]) * (row[j] - means[j]);
                }
                let c_ij = s / denom;
                cov[i][j] = c_ij;
                cov[j][i] = c_ij;
            }
        }
    }

    let mut cov_w = vec![0.0_f64; k];
    for i in 0..k {
        cov_w[i] = (0..k).map(|j| cov[i][j] * w[j]).sum();
    }
    let variance: f64 = (0..k).map(|i| w[i] * cov_w[i]).sum();
    let vols: Vec<f64> = (0..k).map(|i| cov[i][i].max(0.0).sqrt()).collect();

    let mut risk_contribution = None;
    let mut diversification_ratio = None;
    if variance > DEGENERATE_DISPERSION * DEGENERATE_DISPERSION {
        risk_contribution = Some((0..k).map(|i| w[i] * cov_w[i] / variance).collect());
        let weighted_vol: f64 = (0..k).map(|i| w[i] * vols[i]).sum();
        if weighted_vol > 0.0 {
            diversification_ratio = Some(weighted_vol / variance.sqrt());
        }
    }
    let hhi: f64 = w.iter().map(|&x| x * x).sum();
    let top_weight = w.iter().copied().fold(0.0_f64, f64::max);

    let mut corr_matrix = vec![vec![None; k]; k];
    for i in 0..k {
        for j in 0..k {
            if vols[i] <= DEGENERATE_DISPERSION || vols[j] <= DEGENERATE_DISPERSION {
                corr_matrix[i][j] = None;
            } else if i == j {
                corr_matrix[i][j] = Some(1.0);
            } else {
                let r = (cov[i][j] / (vols[i] * vols[j])).clamp(-1.0, 1.0);
                corr_matrix[i][j] = if r.is_finite() { Some(r) } else { None };
            }
        }
    }

    let mut equity = Vec::with_capacity(n + 1);
    equity.push((days[0] - DAY_MS, PORTFOLIO_BASE));
    for (&d, &e) in days.iter().zip(base.iter()) {
        equity.push((d, e));
    }

    let sqrt252 = TRADING_DAYS.sqrt();
    let regime = correlation_regime(&days, &values, k, regime_window);

    Ok(XRayResult {
        weights: w,
        aligned_days: n,
        start: days[0],
        end: days[n - 1],
        dropped_days: max_raw_days.saturating_sub(n),
        hhi,
        effective_n: 1.0 / hhi,
        risk_contribution,
        diversification_ratio,
        top_weight,
        portfolio_annual_vol: variance.max(0.0).sqrt() * sqrt252,
        runs_annual_vol: vols.iter().map(|&v| v * sqrt252).collect(),
        metrics,
        correlation_matrix: corr_matrix,
        equity,
        regime,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hysteresis_is_causal_and_holds_on_none() {
        let scores = [Some(0.4), Some(0.65), Some(0.5), None, Some(0.44), Some(0.6)];
        assert_eq!(
            hysteresis(&scores, 0.65, 0.45),
            vec![false, true, true, true, false, false]
        );
    }
}
