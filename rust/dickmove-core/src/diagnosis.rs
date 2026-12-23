//! DIAGNOSIS 02: entry-condition grouping (sessions with DST, trading day/hour, ER regime,
//! rolling ATR percentile volatility, HTF SMA trend alignment) and exact reconciliation stats.
//! Mirrors `server/app/diagnosis.py`.

use std::collections::HashMap;

use chrono_tz::Tz;

use crate::aggregate::{aggregate, timeframe_seconds, Bars, BaseBars};
use crate::time_tz::{check_day, FastLocalMapper, DAY_MS, HOUR_MS, MINUTE_MS};

pub const VERSION: i32 = 1;
pub const MIN_SAMPLE: usize = 10;
pub const ER_PERIOD: usize = 20;
pub const ER_TREND: f64 = 0.30;
pub const ATR_PERIOD: usize = 14;
pub const ATR_WINDOW: usize = 100;
pub const VOL_LOW: f64 = 100.0 / 3.0;
pub const VOL_HIGH: f64 = 200.0 / 3.0;
pub const HTF_SMA: usize = 20;

pub const DATASET_CHANGED_PREFIX: &str = "DATASET_CHANGED:";

pub const WEEKDAYS: [&str; 7] = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];

/// 3-bit session mask -> static label string (bit 0 = asia, bit 1 = london, bit 2 = newyork).
const SESSION_LABELS: [&str; 8] = [
    "off",
    "asia",
    "london",
    "asia+london",
    "newyork",
    "asia+newyork",
    "london+newyork",
    "asia+london+newyork",
];

pub const SESSION_ORDER: [&str; 8] = [
    "asia",
    "asia+london",
    "london",
    "london+newyork",
    "newyork",
    "asia+newyork",
    "asia+london+newyork",
    "off",
];

pub const DIRECTION_ORDER: [&str; 2] = ["long", "short"];
pub const REGIME_ORDER: [&str; 3] = ["trend", "range", "unknown"];
pub const VOLATILITY_ORDER: [&str; 4] = ["low", "mid", "high", "unknown"];
pub const HTF_TREND_ORDER: [&str; 3] = ["aligned", "counter", "unknown"];

/// Exact IEEE-754 floating-point summation matching Python `math.fsum` (Shewchuk algorithm).
pub fn fsum(values: &[f64]) -> f64 {
    let mut partials: Vec<f64> = Vec::with_capacity(8);
    for &x_in in values {
        if !x_in.is_finite() {
            return values.iter().copied().sum();
        }
        let mut x = x_in;
        let mut i = 0usize;
        for j in 0..partials.len() {
            let mut y = partials[j];
            if x.abs() < y.abs() {
                std::mem::swap(&mut x, &mut y);
            }
            let hi = x + y;
            let lo = y - (hi - x);
            if lo != 0.0 {
                partials[i] = lo;
                i += 1;
            }
            x = hi;
        }
        partials.truncate(i);
        partials.push(x);
    }
    let mut n = partials.len();
    let mut hi = 0.0_f64;
    if n > 0 {
        n -= 1;
        hi = partials[n];
        while n > 0 {
            n -= 1;
            let x = hi;
            let y = partials[n];
            hi = x + y;
            let lo = y - (hi - x);
            if lo != 0.0 {
                if n > 0
                    && ((lo < 0.0 && partials[n - 1] < 0.0)
                        || (lo > 0.0 && partials[n - 1] > 0.0))
                {
                    let y2 = lo * 2.0;
                    let x2 = hi + y2;
                    if y2 == x2 - hi {
                        hi = x2;
                    }
                }
                break;
            }
        }
    }
    norm_zero(hi)
}

/// Normalize `-0.0` to `+0.0`.
#[inline]
pub fn norm_zero(x: f64) -> f64 {
    if x == 0.0 {
        0.0
    } else {
        x
    }
}

/// Round to `places` decimal digits with banker's rounding and `-0.0 -> 0.0`, matching `round(x, places) + 0.0`.
#[inline]
pub fn round_places(x: f64, places: i32) -> f64 {
    let scale = 10_f64.powi(places);
    norm_zero((x * scale).round_ties_even() / scale)
}

/// Linear-interpolated percentile matching `numpy.percentile(values, q)` (`method="linear"`).
pub fn percentile_linear(values: &[f64], q: f64) -> Option<f64> {
    if values.is_empty() {
        return None;
    }
    let mut sorted = values.to_vec();
    sorted.sort_by(|a, b| a.total_cmp(b));
    Some(percentile_linear_sorted(&sorted, q))
}

/// Linear-interpolated percentile on an already-sorted non-empty slice.
#[inline]
pub fn percentile_linear_sorted(sorted: &[f64], q: f64) -> f64 {
    let n = sorted.len();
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
        sorted[lo] + frac * (sorted[hi] - sorted[lo])
    }
}

/// Compute active session labels and overlap flags for UTC millisecond timestamps.
/// Mirrors `server/app/diagnosis.py::session_labels` with automatic DST via `chrono-tz`.
pub fn session_labels(times: &[i64]) -> (Vec<&'static str>, Vec<bool>) {
    let n = times.len();
    let mut labels = Vec::with_capacity(n);
    let mut overlaps = Vec::with_capacity(n);
    if n == 0 {
        return (labels, overlaps);
    }
    let mut tokyo = FastLocalMapper::new(Tz::Asia__Tokyo);
    let mut london = FastLocalMapper::new(Tz::Europe__London);
    let mut ny = FastLocalMapper::new(Tz::America__New_York);

    for &utc_ms in times {
        let mut mask = 0usize;
        let m_asia = tokyo.to_local_ms(utc_ms).rem_euclid(DAY_MS) / MINUTE_MS;
        if (9 * 60..18 * 60).contains(&m_asia) {
            mask |= 1;
        }
        let m_lon = london.to_local_ms(utc_ms).rem_euclid(DAY_MS) / MINUTE_MS;
        if (8 * 60..17 * 60).contains(&m_lon) {
            mask |= 2;
        }
        let m_ny = ny.to_local_ms(utc_ms).rem_euclid(DAY_MS) / MINUTE_MS;
        if (8 * 60..17 * 60).contains(&m_ny) {
            mask |= 4;
        }
        labels.push(SESSION_LABELS[mask]);
        overlaps.push(mask.count_ones() > 1);
    }
    (labels, overlaps)
}

/// Compute trading weekday (shifted by `(24 - day_hour) % 24` UTC hours like pandas `Timedelta`)
/// and local hour (0..23) in `day_tz`.
/// Mirrors `server/app/diagnosis.py::day_and_hour`.
pub fn day_and_hour(
    times: &[i64],
    day_tz: &str,
    day_hour: i32,
) -> Result<(Vec<&'static str>, Vec<i32>), String> {
    let tz = check_day(day_tz, day_hour)?;
    let n = times.len();
    let mut days = Vec::with_capacity(n);
    let mut hours = Vec::with_capacity(n);
    if n == 0 {
        return Ok((days, hours));
    }
    let shift_ms = ((24 - day_hour).rem_euclid(24) as i64) * HOUR_MS;
    let mut local_mapper = FastLocalMapper::new(tz);
    let mut shifted_mapper = FastLocalMapper::new(tz);

    for &utc_ms in times {
        let local_ms = local_mapper.to_local_ms(utc_ms);
        let hour = local_ms.rem_euclid(DAY_MS).div_euclid(HOUR_MS) as i32;
        let shifted_local_ms = shifted_mapper.to_local_ms(utc_ms + shift_ms);
        // 1970-01-01 was Thursday (index 3 in mon..sun)
        let weekday_idx = (shifted_local_ms.div_euclid(DAY_MS) + 3).rem_euclid(7) as usize;
        days.push(WEEKDAYS[weekday_idx]);
        hours.push(hour);
    }
    Ok((days, hours))
}

/// Efficiency Ratio (ER_PERIOD=20) and simple-average ATR (ATR_PERIOD=14) over aggregated bars.
pub fn tf_series(bars: &Bars) -> (Vec<f64>, Vec<f64>) {
    let count = bars.close.len();
    let mut er = vec![f64::NAN; count];
    let mut atr = vec![f64::NAN; count];
    if count == 0 {
        return (er, atr);
    }

    let mut path = vec![0.0_f64; count];
    for i in 1..count {
        path[i] = path[i - 1] + (bars.close[i] - bars.close[i - 1]).abs();
    }
    if count > ER_PERIOD {
        for i in ER_PERIOD..count {
            let change = (bars.close[i] - bars.close[i - ER_PERIOD]).abs();
            let span = path[i] - path[i - ER_PERIOD];
            er[i] = if span > 0.0 { change / span } else { 0.0 };
        }
    }

    let mut tr_total = vec![0.0_f64; count];
    for i in 1..count {
        let hl = bars.high[i] - bars.low[i];
        let hc = (bars.high[i] - bars.close[i - 1]).abs();
        let lc = (bars.low[i] - bars.close[i - 1]).abs();
        let tr = hl.max(hc.max(lc));
        let val = if tr.is_nan() { 0.0 } else { tr };
        tr_total[i] = tr_total[i - 1] + val;
    }
    if count > ATR_PERIOD {
        for i in ATR_PERIOD..count {
            atr[i] = (tr_total[i] - tr_total[i - ATR_PERIOD]) / (ATR_PERIOD as f64);
        }
    }

    (er, atr)
}

/// Last base-bar index belonging to each aggregated candle.
#[inline]
pub fn with_last(bars: &Bars, base_len: usize) -> Vec<i64> {
    let n = bars.first.len();
    let mut last = Vec::with_capacity(n);
    for i in 0..n {
        let next_first = if i + 1 < n {
            bars.first[i + 1]
        } else {
            base_len as i64
        };
        last.push(next_first - 1);
    }
    last
}

/// Number of candles of `bars` fully closed with every minute seen at entry `(time, index)`.
#[inline]
pub fn closed_candles(bars: &Bars, last: &[i64], time: i64, index: i64) -> usize {
    let by_end = bars.end.partition_point(|&e| e <= time);
    let by_last = last.partition_point(|&l| l < index);
    by_end.min(by_last)
}

#[derive(Debug, Clone)]
pub struct TradeInput {
    pub id: i64,
    pub entry_index: i64,
    pub entry_time: i64,
    pub direction: i32,
    pub pnl: f64,
    pub risk_money: Option<f64>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EntryFeature {
    pub session: &'static str,
    pub overlap: bool,
    pub weekday: &'static str,
    pub hour: i32,
    pub direction: &'static str,
    pub regime: &'static str,
    pub volatility: &'static str,
    pub htf_trend: &'static str,
}

#[derive(Debug, Clone)]
pub struct GroupStats {
    pub key_str: Option<String>,
    pub key_int: Option<i32>,
    pub overlap: Option<bool>,
    pub n: usize,
    pub wins: usize,
    pub win_rate: Option<f64>,
    pub avg_r: Option<f64>,
    pub n_r: usize,
    pub n_without_r: usize,
    pub profit_factor: Option<f64>,
    pub net_pnl: f64,
    pub small_sample: bool,
    pub trade_ids: Vec<i64>,
}

#[derive(Debug, Clone)]
pub struct DimensionReport {
    pub name: &'static str,
    pub groups: Vec<GroupStats>,
    pub n_diff: i64,
    pub pnl_diff: f64,
}

#[derive(Debug, Clone)]
pub struct DiagnosisReport {
    pub htf: String,
    pub trades: usize,
    pub total_pnl: f64,
    pub ok: bool,
    pub has_session_overlap: bool,
    pub dimensions: Vec<DimensionReport>,
}

/// Resolve default HTF name for a strategy timeframe.
pub fn resolve_htf(timeframe: &str, htf: Option<&str>) -> Result<String, String> {
    if let Some(h) = htf {
        return Ok(h.to_string());
    }
    let tf_secs = timeframe_seconds(timeframe)
        .ok_or_else(|| format!("Timeframe tidak dikenal: {timeframe}"))?;
    let d1_secs = timeframe_seconds("D1").unwrap();
    Ok(if tf_secs >= d1_secs {
        "W1".to_string()
    } else {
        "D1".to_string()
    })
}

/// Compute entry-time features for every trade (anti-lookahead).
/// Returns an error prefixed with `DATASET_CHANGED:` if any trade's `entry_time` mismatches `base.time[entry_index]`.
pub fn entry_features(
    trades: &[TradeInput],
    base: &BaseBars<'_>,
    timeframe: &str,
    day_tz: &str,
    day_hour: i32,
    htf: Option<&str>,
) -> Result<Vec<EntryFeature>, String> {
    if trades.is_empty() {
        return Ok(Vec::new());
    }
    let n_base = base.time.len();
    for t in trades {
        if t.entry_index < 0
            || (t.entry_index as usize) >= n_base
            || base.time[t.entry_index as usize] != t.entry_time
        {
            return Err(format!(
                "{DATASET_CHANGED_PREFIX}Data dataset tidak lagi cocok dengan run ini (waktu entry berbeda); jalankan ulang backtest."
            ));
        }
    }

    let bars = aggregate(base, timeframe, day_tz, day_hour)?;
    let high_name = resolve_htf(timeframe, htf)?;
    let higher = aggregate(base, &high_name, day_tz, day_hour)?;

    let last = with_last(&bars, n_base);
    let higher_last = with_last(&higher, n_base);
    let (er, atr) = tf_series(&bars);

    let h_len = higher.close.len();
    let mut sma = vec![f64::NAN; h_len];
    if h_len >= HTF_SMA {
        let mut total = vec![0.0_f64; h_len + 1];
        for i in 0..h_len {
            total[i + 1] = total[i] + higher.close[i];
        }
        for i in (HTF_SMA - 1)..h_len {
            sma[i] = (total[i + 1] - total[i + 1 - HTF_SMA]) / (HTF_SMA as f64);
        }
    }

    let entry_times: Vec<i64> = trades.iter().map(|t| t.entry_time).collect();
    let (sessions, overlaps) = session_labels(&entry_times);
    let (days, hours) = day_and_hour(&entry_times, day_tz, day_hour)?;

    let mut out = Vec::with_capacity(trades.len());
    for (idx, t) in trades.iter().enumerate() {
        let mut regime = "unknown";
        let mut volatility = "unknown";
        let mut trend = "unknown";

        let count = closed_candles(&bars, &last, t.entry_time, t.entry_index);
        if count > 0 && !er[count - 1].is_nan() {
            regime = if er[count - 1] >= ER_TREND {
                "trend"
            } else {
                "range"
            };
        }
        if count >= ATR_WINDOW + ATR_PERIOD {
            let window = &atr[count - ATR_WINDOW..count];
            if !window.iter().any(|x| x.is_nan()) {
                let current = window[ATR_WINDOW - 1];
                let le_count = window.iter().filter(|&&x| x <= current).count();
                let rank = 100.0 * (le_count as f64) / (ATR_WINDOW as f64);
                volatility = if rank < VOL_LOW {
                    "low"
                } else if rank >= VOL_HIGH {
                    "high"
                } else {
                    "mid"
                };
            }
        }

        let seen = closed_candles(&higher, &higher_last, t.entry_time, t.entry_index);
        if seen > 0 && !sma[seen - 1].is_nan() {
            let diff = higher.close[seen - 1] - sma[seen - 1];
            let side = if diff > 0.0 {
                1
            } else if diff < 0.0 {
                -1
            } else {
                0
            };
            trend = if side == 0 {
                "unknown"
            } else if side == t.direction {
                "aligned"
            } else {
                "counter"
            };
        }

        out.push(EntryFeature {
            session: sessions[idx],
            overlap: overlaps[idx],
            weekday: days[idx],
            hour: hours[idx],
            direction: if t.direction > 0 { "long" } else { "short" },
            regime,
            volatility,
            htf_trend: trend,
        });
    }
    Ok(out)
}

/// Compute group statistics with Shewchuk exact summation (`fsum`).
pub fn group_stats(trades: &[&TradeInput], min_sample: usize) -> GroupStats {
    let n = trades.len();
    let mut pnls = Vec::with_capacity(n);
    let mut pos = Vec::new();
    let mut neg = Vec::new();
    let mut ratios = Vec::new();
    let mut wins = 0usize;
    let mut trade_ids = Vec::with_capacity(n);

    for t in trades {
        let p = t.pnl;
        pnls.push(p);
        if p > 0.0 {
            wins += 1;
            pos.push(p);
        } else if p < 0.0 {
            neg.push(p);
        }
        if let Some(rm) = t.risk_money {
            if rm != 0.0 {
                ratios.push(p / rm);
            }
        }
        trade_ids.push(t.id);
    }

    let gains = fsum(&pos);
    let losses = norm_zero(-fsum(&neg));
    let n_r = ratios.len();
    let avg_r = if n_r > 0 {
        Some(fsum(&ratios) / (n_r as f64))
    } else {
        None
    };
    let win_rate = if n > 0 {
        Some(100.0 * (wins as f64) / (n as f64))
    } else {
        None
    };
    let profit_factor = if losses != 0.0 {
        Some(gains / losses)
    } else {
        None
    };
    let net_pnl = fsum(&pnls);

    GroupStats {
        key_str: None,
        key_int: None,
        overlap: None,
        n,
        wins,
        win_rate,
        avg_r,
        n_r,
        n_without_r: n - n_r,
        profit_factor,
        net_pnl,
        small_sample: n < min_sample,
        trade_ids,
    }
}

fn build_str_dimension<'a>(
    name: &'static str,
    order: &[&str],
    trades: &'a [TradeInput],
    keys: &[&'a str],
    total_pnl: f64,
    min_sample: usize,
    is_session: bool,
) -> DimensionReport {
    let mut members: HashMap<&str, Vec<&TradeInput>> = HashMap::new();
    for (t, &k) in trades.iter().zip(keys.iter()) {
        members.entry(k).or_default().push(t);
    }

    let mut ordered_keys: Vec<&str> = Vec::with_capacity(members.len());
    for &k in order {
        if members.contains_key(k) {
            ordered_keys.push(k);
        }
    }
    let mut extra: Vec<&str> = members
        .keys()
        .copied()
        .filter(|k| !order.contains(k))
        .collect();
    extra.sort_unstable();
    ordered_keys.extend(extra);

    let mut groups = Vec::with_capacity(ordered_keys.len());
    let mut group_pnls = Vec::with_capacity(ordered_keys.len());
    let mut sum_n = 0usize;
    for k in ordered_keys {
        let mut st = group_stats(&members[k], min_sample);
        st.key_str = Some(k.to_string());
        if is_session {
            st.overlap = Some(k.contains('+'));
        }
        sum_n += st.n;
        group_pnls.push(st.net_pnl);
        groups.push(st);
    }
    let n_diff = (trades.len() as i64) - (sum_n as i64);
    let pnl_diff = round_places(total_pnl - fsum(&group_pnls), 9);

    DimensionReport {
        name,
        groups,
        n_diff,
        pnl_diff,
    }
}

fn build_hour_dimension(
    trades: &[TradeInput],
    hours: &[i32],
    total_pnl: f64,
    min_sample: usize,
) -> DimensionReport {
    let mut members: HashMap<i32, Vec<&TradeInput>> = HashMap::new();
    for (t, &h) in trades.iter().zip(hours.iter()) {
        members.entry(h).or_default().push(t);
    }
    let mut ordered_keys: Vec<i32> = (0..24).filter(|h| members.contains_key(h)).collect();
    let mut extra: Vec<i32> = members
        .keys()
        .copied()
        .filter(|h| !(0..24).contains(h))
        .collect();
    extra.sort_unstable();
    ordered_keys.extend(extra);

    let mut groups = Vec::with_capacity(ordered_keys.len());
    let mut group_pnls = Vec::with_capacity(ordered_keys.len());
    let mut sum_n = 0usize;
    for h in ordered_keys {
        let mut st = group_stats(&members[&h], min_sample);
        st.key_int = Some(h);
        sum_n += st.n;
        group_pnls.push(st.net_pnl);
        groups.push(st);
    }
    let n_diff = (trades.len() as i64) - (sum_n as i64);
    let pnl_diff = round_places(total_pnl - fsum(&group_pnls), 9);

    DimensionReport {
        name: "hour",
        groups,
        n_diff,
        pnl_diff,
    }
}

/// Full DIAGNOSIS 02 report across all 7 dimensions with exact reconciliation.
pub fn diagnose(
    trades: &[TradeInput],
    base: &BaseBars<'_>,
    timeframe: &str,
    day_tz: &str,
    day_hour: i32,
    htf: Option<&str>,
    min_sample: usize,
) -> Result<DiagnosisReport, String> {
    let resolved_htf = resolve_htf(timeframe, htf)?;
    let features = entry_features(trades, base, timeframe, day_tz, day_hour, htf)?;
    let all_pnls: Vec<f64> = trades.iter().map(|t| t.pnl).collect();
    let total_pnl = fsum(&all_pnls);

    let sessions: Vec<&str> = features.iter().map(|f| f.session).collect();
    let weekdays: Vec<&str> = features.iter().map(|f| f.weekday).collect();
    let hours: Vec<i32> = features.iter().map(|f| f.hour).collect();
    let directions: Vec<&str> = features.iter().map(|f| f.direction).collect();
    let regimes: Vec<&str> = features.iter().map(|f| f.regime).collect();
    let volatilities: Vec<&str> = features.iter().map(|f| f.volatility).collect();
    let htf_trends: Vec<&str> = features.iter().map(|f| f.htf_trend).collect();

    let dim_session = build_str_dimension(
        "session",
        &SESSION_ORDER,
        trades,
        &sessions,
        total_pnl,
        min_sample,
        true,
    );
    let has_session_overlap = dim_session
        .groups
        .iter()
        .any(|g| g.overlap.unwrap_or(false));

    let dimensions = vec![
        dim_session,
        build_str_dimension(
            "weekday",
            &WEEKDAYS,
            trades,
            &weekdays,
            total_pnl,
            min_sample,
            false,
        ),
        build_hour_dimension(trades, &hours, total_pnl, min_sample),
        build_str_dimension(
            "direction",
            &DIRECTION_ORDER,
            trades,
            &directions,
            total_pnl,
            min_sample,
            false,
        ),
        build_str_dimension(
            "regime",
            &REGIME_ORDER,
            trades,
            &regimes,
            total_pnl,
            min_sample,
            false,
        ),
        build_str_dimension(
            "volatility",
            &VOLATILITY_ORDER,
            trades,
            &volatilities,
            total_pnl,
            min_sample,
            false,
        ),
        build_str_dimension(
            "htf_trend",
            &HTF_TREND_ORDER,
            trades,
            &htf_trends,
            total_pnl,
            min_sample,
            false,
        ),
    ];

    let ok = dimensions
        .iter()
        .all(|d| d.n_diff == 0 && d.pnl_diff == 0.0);

    Ok(DiagnosisReport {
        htf: resolved_htf,
        trades: trades.len(),
        total_pnl,
        ok,
        has_session_overlap,
        dimensions,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::NaiveDateTime;

    fn utc_ms(s: &str) -> i64 {
        NaiveDateTime::parse_from_str(s, "%Y-%m-%d %H:%M")
            .unwrap()
            .and_utc()
            .timestamp_millis()
    }

    #[test]
    fn fsum_and_norm_zero_handle_cancellation() {
        let vals = [1e16, 1.0, -1e16, 0.1, 0.2, -0.3];
        assert!((fsum(&vals) - 1.0).abs() < 1e-15);
        assert!(fsum(&[-0.0, 0.0]).is_sign_positive());
        assert!(round_places(-1e-12, 9).is_sign_positive());
    }

    #[test]
    fn percentile_linear_matches_numpy() {
        assert_eq!(percentile_linear(&[], 50.0), None);
        assert_eq!(percentile_linear(&[7.0], 25.0), Some(7.0));
        assert_eq!(percentile_linear(&[10.0, 20.0, 30.0, 40.0], 25.0), Some(17.5));
        assert_eq!(percentile_linear(&[10.0, 20.0, 30.0, 40.0], 50.0), Some(25.0));
        assert_eq!(percentile_linear(&[10.0, 20.0, 30.0, 40.0], 75.0), Some(32.5));
    }

    #[test]
    fn session_labels_follow_dst_and_overlap() {
        let stamps = [
            utc_ms("2024-03-28 07:30"),
            utc_ms("2024-04-02 07:30"),
            utc_ms("2024-04-02 07:00"),
            utc_ms("2024-04-02 12:30"),
            utc_ms("2024-01-09 12:30"),
            utc_ms("2024-04-02 17:00"),
            utc_ms("2024-04-02 22:00"),
            utc_ms("2024-04-02 16:00"),
        ];
        let (labels, overlaps) = session_labels(&stamps);
        assert_eq!(
            labels,
            vec![
                "asia",
                "asia+london",
                "asia+london",
                "london+newyork",
                "london",
                "newyork",
                "off",
                "newyork",
            ]
        );
        assert_eq!(
            overlaps,
            vec![false, true, true, true, false, false, false, false]
        );
    }

    #[test]
    fn day_and_hour_match_ny_boundary_and_dst() {
        let stamps = [
            utc_ms("2024-01-07 22:30"),
            utc_ms("2024-01-12 21:59"),
            utc_ms("2024-01-08 12:00"),
            utc_ms("2024-03-10 20:59"),
            utc_ms("2024-03-10 21:00"),
        ];
        let (days, hours) = day_and_hour(&stamps, "America/New_York", 17).unwrap();
        assert_eq!(days, vec!["mon", "fri", "mon", "sun", "mon"]);
        assert_eq!(hours, vec![17, 16, 7, 16, 17]);
    }
}
