//! Risk metrics, drawdown episodes, PSR/DSR, purged walk-forward splits, and
//! deterministic parallel Monte Carlo permutation & Bootstrap Sharpe CI.
//! Mirrors `server/app/validation.py`.

use rayon::prelude::*;

pub const DAY_MS: i64 = 86_400_000;
pub const TRADING_DAYS: f64 = 252.0;
pub const DEGENERATE_DISPERSION: f64 = 1e-12;
pub const MAX_PATH_POINTS: usize = 400;
pub const EULER_GAMMA: f64 = 0.5772156649015329;

/// Standard normal CDF matching Python `statistics.NormalDist().cdf`.
#[inline]
pub fn norm_cdf(x: f64) -> f64 {
    0.5 * libm::erfc(-x * std::f64::consts::FRAC_1_SQRT_2)
}

/// Standard normal inverse CDF (Wichura AS241 — identical algorithm to Python `statistics.NormalDist.inv_cdf`).
pub fn norm_inv_cdf(p: f64) -> f64 {
    if !(p > 0.0 && p < 1.0) {
        return f64::NAN;
    }
    let q = p - 0.5;
    if q.abs() <= 0.425 {
        let r = 0.180625 - q * q;
        let num = (((((((2.5090809287301226727e3 * r + 3.3430575583588128105e4) * r
            + 6.7265770927008700853e4)
            * r
            + 4.5921953931549871457e4)
            * r
            + 1.3731693765509461125e4)
            * r
            + 1.9715909503065514427e3)
            * r
            + 1.3314166789178437745e2)
            * r
            + 3.3871328727963666080e0)
            * q;
        let den = ((((((5.2264952788528545610e3 * r + 2.8729085735721942674e4) * r
            + 3.9307895800092710610e4)
            * r
            + 2.1213794301586595867e4)
            * r
            + 5.3941960214247511077e3)
            * r
            + 6.8718700749205790830e2)
            * r
            + 4.2313330701600911252e1)
            * r
            + 1.0;
        return num / den;
    }
    let r = if q < 0.0 { p } else { 1.0 - p };
    let r = (-r.ln()).sqrt();
    let val = if r <= 5.0 {
        let r = r - 1.6;
        let num = ((((((7.74545014278341407640e-4 * r + 2.27238449892691845833e-2) * r
            + 2.41780725177450611770e-1)
            * r
            + 1.27045825245236838258e0)
            * r
            + 3.64784832476320460504e0)
            * r
            + 5.76949722146069140550e0)
            * r
            + 4.63033784615654529590e0)
            * r
            + 1.42343711074968357734e0;
        let den = ((((((1.05075007164441684324e-9 * r + 5.47593808499534494600e-4) * r
            + 1.51986665636164571966e-2)
            * r
            + 1.48103976427480074590e-1)
            * r
            + 6.89767334985100004550e-1)
            * r
            + 1.67638483018380384940e0)
            * r
            + 2.05319162663775882187e0)
            * r
            + 1.0;
        num / den
    } else {
        let r = r - 5.0;
        let num = ((((((2.01033439929228813265e-7 * r + 2.71155556874348757815e-5) * r
            + 1.24266094738807843860e-3)
            * r
            + 2.65321895265761230930e-2)
            * r
            + 2.96560571828504891230e-1)
            * r
            + 1.78482653991729133580e0)
            * r
            + 5.46378491116411436990e0)
            * r
            + 6.65790464350110377720e0;
        let den = ((((((2.04426310338993978564e-15 * r + 1.42151175831644588870e-7) * r
            + 1.84631831751005468180e-5)
            * r
            + 7.86869131145613259100e-4)
            * r
            + 1.48753612908506148525e-2)
            * r
            + 1.36929880922735805310e-1)
            * r
            + 5.99832206555887937690e-1)
            * r
            + 1.0;
        num / den
    };
    if q < 0.0 { -val } else { val }
}

/// Deterministic Xoshiro256++ PRNG seeded via SplitMix64 from `(seed, stream_index)`.
pub(crate) struct FastRng {
    s: [u64; 4],
}

impl FastRng {
    #[inline]
    fn splitmix64(x: &mut u64) -> u64 {
        *x = x.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = *x;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }

    pub(crate) fn from_seed(seed: u64, stream: u64) -> Self {
        let mut x = seed ^ stream.wrapping_mul(0xD1B5_4A32_D192_ED03);
        let s = [
            Self::splitmix64(&mut x),
            Self::splitmix64(&mut x),
            Self::splitmix64(&mut x),
            Self::splitmix64(&mut x),
        ];
        Self { s }
    }

    #[inline]
    fn next_u64(&mut self) -> u64 {
        let result = self.s[0]
            .wrapping_add(self.s[3])
            .rotate_left(23)
            .wrapping_add(self.s[0]);
        let t = self.s[1] << 17;
        self.s[2] ^= self.s[0];
        self.s[3] ^= self.s[1];
        self.s[1] ^= self.s[2];
        self.s[0] ^= self.s[3];
        self.s[2] ^= t;
        self.s[3] = self.s[3].rotate_left(45);
        result
    }

    /// Unbiased bounded integer in `0..bound` (Lemire's fast range).
    #[inline]
    pub(crate) fn gen_range(&mut self, bound: usize) -> usize {
        let b = bound as u64;
        let mut x = self.next_u64();
        let mut m = (x as u128) * (b as u128);
        let mut l = m as u64;
        if l < b {
            let threshold = b.wrapping_neg() % b;
            while l < threshold {
                x = self.next_u64();
                m = (x as u128) * (b as u128);
                l = m as u64;
            }
        }
        (m >> 64) as usize
    }

    fn shuffle<T>(&mut self, slice: &mut [T]) {
        for i in (1..slice.len()).rev() {
            let j = self.gen_range(i + 1);
            slice.swap(i, j);
        }
    }
}

/// Linear percentile matching `numpy.percentile(sorted, q, method="linear")`.
fn percentile_sorted(sorted: &[f64], q: f64) -> f64 {
    let n = sorted.len();
    debug_assert!(n > 0);
    if n == 1 {
        return sorted[0];
    }
    let pos = (q / 100.0) * ((n - 1) as f64);
    let lo = pos.floor() as usize;
    let hi = pos.ceil() as usize;
    if lo == hi {
        sorted[lo]
    } else {
        let frac = pos - (lo as f64);
        sorted[lo] + (sorted[hi] - sorted[lo]) * frac
    }
}

#[inline]
fn finite_opt(v: f64) -> Option<f64> {
    if v.is_finite() { Some(v) } else { None }
}

/// Last equity of every UTC day: `(day_start_ms, equity)`.
pub fn daily_series(times: &[i64], equity: &[f64]) -> (Vec<i64>, Vec<f64>) {
    let n = times.len();
    if n == 0 || n != equity.len() {
        return (Vec::new(), Vec::new());
    }
    let mut out_t = Vec::new();
    let mut out_e = Vec::new();
    let mut cur_day = times[0].div_euclid(DAY_MS);
    for i in 1..n {
        let d = times[i].div_euclid(DAY_MS);
        if d != cur_day {
            out_t.push(cur_day * DAY_MS);
            out_e.push(equity[i - 1]);
            cur_day = d;
        }
    }
    out_t.push(cur_day * DAY_MS);
    out_e.push(equity[n - 1]);
    (out_t, out_e)
}

/// Step returns from prior value (starting at `capital`), dropping steps with prior <= 0 or non-finite.
pub fn step_returns(values: &[f64], capital: f64) -> Vec<f64> {
    let mut out = Vec::with_capacity(values.len());
    let mut prior = capital;
    for &v in values {
        if prior > 0.0 && v.is_finite() && prior.is_finite() {
            out.push((v / prior) - 1.0);
        }
        prior = v;
    }
    out
}

pub fn daily_returns(times: &[i64], equity: &[f64], capital: f64) -> Vec<f64> {
    let (_, day_eq) = daily_series(times, equity);
    if day_eq.is_empty() {
        Vec::new()
    } else {
        step_returns(&day_eq, capital)
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct DrawdownEpisode {
    pub start: i64,
    pub trough: i64,
    pub recovery: Option<i64>,
    pub depth_pct: f64,
    pub duration_bars: i64,
}

pub fn drawdown_episodes(times: &[i64], series: &[f64], top: usize) -> Vec<DrawdownEpisode> {
    let n = series.len();
    if n < 2 {
        return Vec::new();
    }
    let clamped: Vec<f64> = series.iter().map(|&v| v.max(0.0)).collect();
    let mut raw: Vec<(usize, usize, Option<usize>)> = Vec::new();
    let mut peak_idx = 0_usize;
    let mut trough_idx = 0_usize;
    let mut active = false;
    for i in 1..n {
        if clamped[i] >= clamped[peak_idx] {
            if active {
                raw.push((peak_idx, trough_idx, Some(i)));
                active = false;
            }
            peak_idx = i;
        } else if clamped[peak_idx] > 0.0 {
            if !active {
                active = true;
                trough_idx = i;
            } else if clamped[i] < clamped[trough_idx] {
                trough_idx = i;
            }
        }
    }
    if active {
        raw.push((peak_idx, trough_idx, None));
    }
    let mut result: Vec<DrawdownEpisode> = raw
        .into_iter()
        .map(|(peak, trough, recovery)| {
            let depth = (clamped[peak] - clamped[trough]) / clamped[peak] * 100.0;
            let end_idx = recovery.unwrap_or(n - 1);
            DrawdownEpisode {
                start: times[peak],
                trough: times[trough],
                recovery: recovery.map(|r| times[r]),
                depth_pct: depth,
                duration_bars: (end_idx - peak) as i64,
            }
        })
        .collect();
    // Stable descending sort by depth_pct matching Python's `sort(key=lambda e: -e["depth_pct"])`
    result.sort_by(|a, b| b.depth_pct.total_cmp(&a.depth_pct));
    result.truncate(top);
    result
}

fn mean_and_std_ddof1(xs: &[f64]) -> (f64, f64) {
    let n = xs.len() as f64;
    let mean = xs.iter().sum::<f64>() / n;
    let var = xs.iter().map(|&x| (x - mean) * (x - mean)).sum::<f64>() / (n - 1.0);
    (mean, var.sqrt())
}

fn var_cvar(returns: &[f64], level: f64) -> (f64, f64) {
    let mut ordered = returns.to_vec();
    ordered.sort_by(f64::total_cmp);
    let k = (((ordered.len() as f64) * (1.0 - level) - 1e-9).ceil() as isize).max(1) as usize;
    let k = k.min(ordered.len());
    let var = (-ordered[k - 1]).max(0.0);
    let mean_tail = ordered[..k].iter().sum::<f64>() / (k as f64);
    let cvar = (-mean_tail).max(0.0);
    (var, cvar)
}

#[derive(Debug, Clone)]
pub struct DailyMtmMetrics {
    pub daily_observations: usize,
    pub sharpe: Option<f64>,
    pub sortino: Option<f64>,
    pub calmar: Option<f64>,
    pub var_95: Option<f64>,
    pub cvar_95: Option<f64>,
    pub var_99: Option<f64>,
    pub cvar_99: Option<f64>,
    pub max_drawdown_daily_percent: f64,
    pub drawdown_episodes: Vec<DrawdownEpisode>,
}

pub fn daily_mtm_metrics(times: &[i64], equity: &[f64], capital: f64) -> DailyMtmMetrics {
    let (day_times, day_equity) = daily_series(times, equity);
    let returns = if day_equity.is_empty() {
        Vec::new()
    } else {
        step_returns(&day_equity, capital)
    };
    let mut out = DailyMtmMetrics {
        daily_observations: returns.len(),
        sharpe: None,
        sortino: None,
        calmar: None,
        var_95: None,
        cvar_95: None,
        var_99: None,
        cvar_99: None,
        max_drawdown_daily_percent: 0.0,
        drawdown_episodes: Vec::new(),
    };
    if !day_equity.is_empty() {
        let mut series = Vec::with_capacity(day_equity.len() + 1);
        series.push(capital.max(0.0));
        for &e in &day_equity {
            series.push(e.max(0.0));
        }
        let mut stamps = Vec::with_capacity(day_times.len() + 1);
        stamps.push(day_times[0] - DAY_MS);
        stamps.extend_from_slice(&day_times);
        let mut peak = 0.0_f64;
        let mut max_frac = 0.0_f64;
        for &v in &series {
            if v > peak {
                peak = v;
            }
            if peak > 0.0 {
                let f = (peak - v) / peak;
                if f > max_frac {
                    max_frac = f;
                }
            }
        }
        out.max_drawdown_daily_percent = max_frac * 100.0;
        out.drawdown_episodes = drawdown_episodes(&stamps, &series, 5);
    }
    if returns.len() < 2 {
        return out;
    }
    let (mean, std) = mean_and_std_ddof1(&returns);
    if std.is_finite() && std > DEGENERATE_DISPERSION {
        out.sharpe = finite_opt(mean / std * TRADING_DAYS.sqrt());
    }
    let downside = (returns
        .iter()
        .map(|&r| {
            let d = r.min(0.0);
            d * d
        })
        .sum::<f64>()
        / (returns.len() as f64))
        .sqrt();
    if downside.is_finite() && downside > DEGENERATE_DISPERSION {
        out.sortino = finite_opt(mean / downside * TRADING_DAYS.sqrt());
    }
    let depth = out.max_drawdown_daily_percent / 100.0;
    if depth > DEGENERATE_DISPERSION {
        out.calmar = finite_opt(mean * TRADING_DAYS / depth);
    }
    let (v95, c95) = var_cvar(&returns, 0.95);
    let (v99, c99) = var_cvar(&returns, 0.99);
    out.var_95 = finite_opt(v95);
    out.cvar_95 = finite_opt(c95);
    out.var_99 = finite_opt(v99);
    out.cvar_99 = finite_opt(c99);
    out
}

#[derive(Debug, Clone)]
pub struct SharpeMoments {
    pub sharpe: f64,
    pub skew: f64,
    pub kurtosis: f64,
    pub n: usize,
}

pub fn sharpe_moments(returns: &[f64]) -> Option<SharpeMoments> {
    let r: Vec<f64> = returns.iter().copied().filter(|x| x.is_finite()).collect();
    if r.len() < 4 {
        return None;
    }
    let (mean, std) = mean_and_std_ddof1(&r);
    if !std.is_finite() || std <= DEGENERATE_DISPERSION {
        return None;
    }
    let n = r.len() as f64;
    let mut s2 = 0.0_f64;
    let mut s3 = 0.0_f64;
    let mut s4 = 0.0_f64;
    for &x in &r {
        let d = x - mean;
        let d2 = d * d;
        s2 += d2;
        s3 += d2 * d;
        s4 += d2 * d2;
    }
    let m2 = s2 / n;
    let skew = (s3 / n) / m2.powf(1.5);
    let kurtosis = (s4 / n) / (m2 * m2);
    Some(SharpeMoments {
        sharpe: mean / std,
        skew,
        kurtosis,
        n: r.len(),
    })
}

#[inline]
fn variance_term(m: &SharpeMoments) -> f64 {
    let sr = m.sharpe;
    1.0 - m.skew * sr + (m.kurtosis - 1.0) / 4.0 * sr * sr
}

pub fn probabilistic_sharpe_ratio(returns: &[f64], sr_benchmark: f64) -> Option<f64> {
    let m = sharpe_moments(returns)?;
    let term = variance_term(&m);
    if term <= 0.0 || !term.is_finite() {
        return None;
    }
    let z = (m.sharpe - sr_benchmark) * ((m.n - 1) as f64).sqrt() / term.sqrt();
    finite_opt(norm_cdf(z))
}

pub fn deflated_sharpe_ratio(
    returns: &[f64],
    n_trials: usize,
    trials_sr_variance: Option<f64>,
) -> Result<Option<f64>, String> {
    if n_trials < 1 {
        return Err("n_trials harus >= 1.".to_string());
    }
    let Some(m) = sharpe_moments(returns) else {
        return Ok(None);
    };
    let mut benchmark = 0.0;
    if n_trials > 1 {
        let variance = trials_sr_variance.unwrap_or_else(|| variance_term(&m) / ((m.n - 1) as f64));
        if variance < 0.0 || !variance.is_finite() {
            return Ok(None);
        }
        let nt = n_trials as f64;
        benchmark = variance.sqrt()
            * ((1.0 - EULER_GAMMA) * norm_inv_cdf(1.0 - 1.0 / nt)
                + EULER_GAMMA * norm_inv_cdf(1.0 - 1.0 / (nt * std::f64::consts::E)));
    }
    Ok(probabilistic_sharpe_ratio(returns, benchmark))
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WalkForwardSplit {
    pub fold: usize,
    pub train_start: usize,
    pub train_end: usize,
    pub test_start: usize,
    pub test_end: usize,
}

pub fn detect_boundary_leakage(splits: &[WalkForwardSplit], embargo_bars: usize) -> Vec<String> {
    let mut problems = Vec::new();
    for s in splits {
        if s.train_start >= s.train_end || s.test_start >= s.test_end {
            problems.push(format!("fold {}: rentang kosong", s.fold));
        }
        let gap = (s.test_start as isize) - (s.train_end as isize);
        if gap < embargo_bars as isize {
            problems.push(format!(
                "fold {}: jarak train->test {} < embargo {}",
                s.fold, gap, embargo_bars
            ));
        }
    }
    for pair in splits.windows(2) {
        let a = &pair[0];
        let b = &pair[1];
        let gap = (b.train_start as isize) - (a.test_end as isize);
        if gap < embargo_bars as isize {
            problems.push(format!(
                "fold {}->{}: tumpang tindih atau jarak {} < embargo {}",
                a.fold, b.fold, gap, embargo_bars
            ));
        }
    }
    problems
}

pub fn purged_walk_forward_splits(
    n_bars: usize,
    n_folds: usize,
    train_ratio: f64,
    embargo_bars: isize,
) -> Result<Vec<WalkForwardSplit>, String> {
    if n_folds < 1 || !(train_ratio > 0.0 && train_ratio < 1.0) || embargo_bars < 0 || n_bars < 1 {
        return Err("Argumen walk-forward tidak valid.".to_string());
    }
    let embargo = embargo_bars as usize;
    let total_embargo = (n_folds - 1).saturating_mul(embargo);
    if n_bars <= total_embargo {
        return Err(format!(
            "Data terlalu pendek untuk {n_folds} fold dengan embargo {embargo} bar."
        ));
    }
    let window = (n_bars - total_embargo) / n_folds;
    let train_len = ((window as f64) * train_ratio) as usize;
    let test_len = window.saturating_sub(train_len).saturating_sub(embargo);
    if train_len < 1 || test_len < 1 || train_len + embargo >= window {
        return Err(format!(
            "Data terlalu pendek untuk {n_folds} fold dengan embargo {embargo} bar."
        ));
    }
    let mut splits = Vec::with_capacity(n_folds);
    for fold in 0..n_folds {
        let start = fold * (window + embargo);
        splits.push(WalkForwardSplit {
            fold: fold + 1,
            train_start: start,
            train_end: start + train_len,
            test_start: start + train_len + embargo,
            test_end: start + window,
        });
    }
    let problems = detect_boundary_leakage(&splits, embargo);
    if !problems.is_empty() || splits.last().map(|s| s.test_end).unwrap_or(0) > n_bars {
        return Err(format!("Kebocoran batas split: {}", problems.join("; ")));
    }
    Ok(splits)
}

#[derive(Debug, Clone)]
pub struct MonteCarloResult {
    pub n_simulations: usize,
    pub n_trades: usize,
    pub seed: u64,
    pub observed_sharpe: Option<f64>,
    pub p_value_sharpe: Option<f64>,
    pub observed_max_dd_percent: f64,
    pub p_value_max_dd: f64,
    pub sharpe_p5: Option<f64>,
    pub sharpe_p95: Option<f64>,
    pub max_dd_percent_p95: f64,
    pub equity_paths: [Vec<f64>; 5], // p5, p25, p50, p75, p95
    pub equity_path_index: Vec<usize>,
}

fn path_stats_single(pnl: &[f64], capital: f64) -> Result<(f64, f64, Vec<f64>), ()> {
    let m = pnl.len();
    let mut equity = Vec::with_capacity(m + 1);
    equity.push(capital);
    let mut cur = capital;
    let mut peak = capital;
    let mut max_dd = 0.0_f64;
    let mut sum_r = 0.0_f64;
    let mut returns = Vec::with_capacity(m);
    for &p in pnl {
        let r = p / cur;
        returns.push(r);
        sum_r += r;
        cur += p;
        if cur <= 0.0 {
            return Err(());
        }
        equity.push(cur);
        if cur > peak {
            peak = cur;
        }
        let dd = (peak - cur) / peak;
        if dd > max_dd {
            max_dd = dd;
        }
    }
    let mean = sum_r / (m as f64);
    let var = returns.iter().map(|&r| (r - mean) * (r - mean)).sum::<f64>() / ((m - 1) as f64);
    let std = var.sqrt();
    let sharpe = if std.is_finite() && std > DEGENERATE_DISPERSION {
        mean / std
    } else {
        f64::NAN
    };
    Ok((sharpe, max_dd, equity))
}

/// Deterministic parallel Monte Carlo permutation test.
pub fn monte_carlo_permutation(
    pnl: &[f64],
    capital: f64,
    n_simulations: usize,
    seed: u64,
) -> Result<MonteCarloResult, String> {
    if pnl.iter().any(|x| !x.is_finite()) {
        return Err("PnL trade harus berupa angka berhingga.".to_string());
    }
    if pnl.len() < 2 {
        return Err("Monte Carlo butuh minimal 2 trade.".to_string());
    }
    if n_simulations < 1 {
        return Err("n_simulations harus >= 1.".to_string());
    }
    let (obs_sharpe, obs_dd, _) = path_stats_single(pnl, capital).map_err(|_| {
        "Jalur ekuitas <= 0: urutan trade tertentu membuat akun bangkrut, validasi ditolak."
            .to_string()
    })?;

    // Compute keep indices identical to `np.unique(np.linspace(0, m, min(m+1, 400)).astype(int))`
    let path_len = pnl.len() + 1;
    let num_pts = path_len.min(MAX_PATH_POINTS);
    let mut keep = Vec::with_capacity(num_pts);
    if num_pts == 1 {
        keep.push(0);
    } else {
        for i in 0..num_pts {
            let idx = (((i as f64) * ((path_len - 1) as f64)) / ((num_pts - 1) as f64)) as usize;
            if keep.last().copied() != Some(idx) {
                keep.push(idx);
            }
        }
    }

    let sim_results: Result<Vec<(f64, f64, Vec<f64>)>, ()> = (0..n_simulations)
        .into_par_iter()
        .map(|sim_idx| {
            let mut rng = FastRng::from_seed(seed, sim_idx as u64 + 1);
            let mut buf = pnl.to_vec();
            rng.shuffle(&mut buf);
            let (sh, dd, full_path) = path_stats_single(&buf, capital)?;
            let sampled: Vec<f64> = keep.iter().map(|&k| full_path[k]).collect();
            Ok((sh, dd, sampled))
        })
        .collect();

    let sim_results = sim_results.map_err(|_| {
        "Jalur ekuitas <= 0: urutan trade tertentu membuat akun bangkrut, validasi ditolak."
            .to_string()
    })?;

    let mut valid_sharpes = Vec::with_capacity(n_simulations);
    let mut dds = Vec::with_capacity(n_simulations);
    let mut ge_obs_sharpe = 0_usize;
    let mut le_obs_dd = 0_usize;

    for (sh, dd, _) in &sim_results {
        if sh.is_finite() {
            valid_sharpes.push(*sh);
            if obs_sharpe.is_finite() && *sh >= obs_sharpe - 1e-12 {
                ge_obs_sharpe += 1;
            }
        }
        dds.push(*dd);
        if *dd <= obs_dd + 1e-12 {
            le_obs_dd += 1;
        }
    }

    let p_value_sharpe = if obs_sharpe.is_finite() && !valid_sharpes.is_empty() {
        Some(((1 + ge_obs_sharpe) as f64) / ((valid_sharpes.len() + 1) as f64))
    } else {
        None
    };
    let p_value_max_dd = ((1 + le_obs_dd) as f64) / ((dds.len() + 1) as f64);

    valid_sharpes.sort_by(f64::total_cmp);
    dds.sort_by(f64::total_cmp);
    let sharpe_p5 = if valid_sharpes.is_empty() {
        None
    } else {
        finite_opt(percentile_sorted(&valid_sharpes, 5.0))
    };
    let sharpe_p95 = if valid_sharpes.is_empty() {
        None
    } else {
        finite_opt(percentile_sorted(&valid_sharpes, 95.0))
    };
    let max_dd_percent_p95 = percentile_sorted(&dds, 95.0) * 100.0;

    let k_len = keep.len();
    let qs = [5.0, 25.0, 50.0, 75.0, 95.0];
    let mut bands = [
        vec![0.0; k_len],
        vec![0.0; k_len],
        vec![0.0; k_len],
        vec![0.0; k_len],
        vec![0.0; k_len],
    ];
    let mut col = vec![0.0_f64; n_simulations];
    for j in 0..k_len {
        for (i, (_, _, sampled)) in sim_results.iter().enumerate() {
            col[i] = sampled[j];
        }
        col.sort_by(f64::total_cmp);
        for (b, &q) in qs.iter().enumerate() {
            bands[b][j] = percentile_sorted(&col, q);
        }
    }

    Ok(MonteCarloResult {
        n_simulations,
        n_trades: pnl.len(),
        seed,
        observed_sharpe: finite_opt(obs_sharpe),
        p_value_sharpe,
        observed_max_dd_percent: obs_dd * 100.0,
        p_value_max_dd,
        sharpe_p5,
        sharpe_p95,
        max_dd_percent_p95,
        equity_paths: bands,
        equity_path_index: keep,
    })
}

#[derive(Debug, Clone)]
pub struct BootstrapResult {
    pub ci_lower: Option<f64>,
    pub ci_upper: Option<f64>,
    pub median_sharpe: Option<f64>,
    pub prob_positive: Option<f64>,
    pub confidence: f64,
    pub n_bootstrap: usize,
    pub n_returns: usize,
    pub seed: u64,
}

/// Deterministic parallel Bootstrap Sharpe confidence interval.
pub fn bootstrap_sharpe_ci(
    equity: &[f64],
    n_bootstrap: usize,
    confidence: f64,
    seed: u64,
    periods: f64,
) -> Result<BootstrapResult, String> {
    if equity.iter().any(|x| !x.is_finite() || *x <= 0.0) {
        return Err("Kurva ekuitas harus berhingga dan > 0.".to_string());
    }
    let empty = BootstrapResult {
        ci_lower: None,
        ci_upper: None,
        median_sharpe: None,
        prob_positive: None,
        confidence,
        n_bootstrap,
        n_returns: 0,
        seed,
    };
    if equity.len() < 3 {
        return Ok(empty);
    }
    let n_ret = equity.len() - 1;
    let returns: Vec<f64> = (0..n_ret).map(|i| equity[i + 1] / equity[i] - 1.0).collect();
    let sqrt_p = periods.sqrt();

    let mut sharpes: Vec<f64> = (0..n_bootstrap)
        .into_par_iter()
        .filter_map(|sim_idx| {
            let mut rng = FastRng::from_seed(seed, sim_idx as u64 + 1_000_003);
            let mut sum = 0.0_f64;
            let mut sum_sq = 0.0_f64;
            for _ in 0..n_ret {
                let x = returns[rng.gen_range(n_ret)];
                sum += x;
                sum_sq += x * x;
            }
            let nf = n_ret as f64;
            let mean = sum / nf;
            let var = ((sum_sq - nf * mean * mean) / (nf - 1.0)).max(0.0);
            let std = var.sqrt();
            if std.is_finite() && std > DEGENERATE_DISPERSION {
                Some(mean / std * sqrt_p)
            } else {
                None
            }
        })
        .collect();

    if sharpes.is_empty() {
        return Ok(BootstrapResult {
            n_returns: n_ret,
            ..empty
        });
    }
    sharpes.sort_by(f64::total_cmp);
    let alpha = (1.0 - confidence) / 2.0 * 100.0;
    let pos = sharpes.iter().filter(|&&s| s > 0.0).count() as f64 / (sharpes.len() as f64);
    Ok(BootstrapResult {
        ci_lower: finite_opt(percentile_sorted(&sharpes, alpha)),
        ci_upper: finite_opt(percentile_sorted(&sharpes, 100.0 - alpha)),
        median_sharpe: finite_opt(percentile_sorted(&sharpes, 50.0)),
        prob_positive: finite_opt(pos),
        confidence,
        n_bootstrap,
        n_returns: n_ret,
        seed,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn norm_cdf_and_inv_cdf_roundtrip() {
        assert!((norm_cdf(0.0) - 0.5).abs() < 1e-15);
        for &p in &[0.001, 0.05, 0.25, 0.5, 0.75, 0.95, 0.999, 0.99999] {
            let z = norm_inv_cdf(p);
            assert!((norm_cdf(z) - p).abs() < 1e-12);
        }
    }

    #[test]
    fn monte_carlo_is_deterministic_and_rejects_ruin() {
        let pnl = [120.0, -80.0, 45.0, 300.0, -150.0, 60.0, -20.0, 95.0];
        let a = monte_carlo_permutation(&pnl, 10000.0, 200, 7).unwrap();
        let b = monte_carlo_permutation(&pnl, 10000.0, 200, 7).unwrap();
        assert_eq!(a.p_value_sharpe, b.p_value_sharpe);
        assert_eq!(a.p_value_max_dd, b.p_value_max_dd);
        assert_eq!(a.equity_paths[2], b.equity_paths[2]);
        assert!(monte_carlo_permutation(&[-6000.0, -5000.0, 100.0], 10000.0, 50, 1).is_err());
    }

    #[test]
    fn splits_enforce_embargo() {
        let splits = purged_walk_forward_splits(1000, 4, 0.7, 10).unwrap();
        assert_eq!(splits.len(), 4);
        assert!(detect_boundary_leakage(&splits, 10).is_empty());
    }
}
