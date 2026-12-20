//! Market-structure quality checks on clean M1 bars: scheduled gaps vs feed outages,
//! Friday close / daily rollover session offset, and bad ticks.
//! Mirrors `server/app/market.py`.

use std::collections::HashMap;

use chrono::{Datelike, DateTime, Timelike};
use chrono_tz::America::New_York;

use crate::time_tz::{local_ms_to_utc_ms, utc_ms_to_local_ms, FastLocalMapper, DAY_MS, HOUR_MS, MINUTE_MS};

pub const OUTAGE_MINUTES: i64 = 60;
pub const BAD_TICK_RANGE: f64 = 0.03;
pub const BAD_TICK_BODY: f64 = 0.003;
pub const LIMIT: usize = 50;

fn median_f64(vals: &mut [f64]) -> f64 {
    vals.sort_by(f64::total_cmp);
    let n = vals.len();
    if n % 2 == 1 {
        vals[n / 2]
    } else {
        0.5 * (vals[n / 2 - 1] + vals[n / 2])
    }
}

fn infer_step(times: &[i64]) -> i64 {
    if times.len() < 2 {
        return MINUTE_MS;
    }
    let mut counts: HashMap<i64, usize> = HashMap::new();
    for w in times.windows(2) {
        *counts.entry(w[1] - w[0]).or_insert(0) += 1;
    }
    // Match np.unique + argmax (smallest value wins ties)
    counts
        .into_iter()
        .max_by(|(va, ca), (vb, cb)| ca.cmp(cb).then_with(|| vb.cmp(va)))
        .map(|(v, _)| v)
        .unwrap_or(MINUTE_MS)
}

/// 17:00 New York of the New York calendar day of `utc_ms`, as UTC epoch ms.
fn ny_17_utc_ms(utc_ms: i64) -> i64 {
    let local_ms = utc_ms_to_local_ms(utc_ms, New_York);
    let day_start = local_ms.div_euclid(DAY_MS) * DAY_MS;
    let five_pm_local = day_start + 17 * HOUR_MS;
    local_ms_to_utc_ms(five_pm_local, New_York, true)
}

fn offset_hours(actual: &[i64], expected: &[i64]) -> i32 {
    let mut diffs: Vec<f64> = actual
        .iter()
        .zip(expected.iter())
        .map(|(&a, &e)| (a - e) as f64)
        .collect();
    let med = median_f64(&mut diffs);
    (med / (HOUR_MS as f64)).round_ties_even() as i32
}

#[derive(Debug, Clone)]
pub struct FridayCloseInfo {
    pub weeks: usize,
    pub hour_utc: f64,
    pub expected_utc: f64,
    pub offset_hours: i32,
}

pub fn friday_close(times: &[i64], step: Option<i64>) -> Option<FridayCloseInfo> {
    if times.len() < 2 {
        return None;
    }
    let step = step.unwrap_or_else(|| infer_step(times));
    let mut last = Vec::new();
    for w in times.windows(2) {
        if w[1] - w[0] >= 24 * HOUR_MS {
            let dt = DateTime::from_timestamp_millis(w[0]).expect("ts");
            if dt.weekday().num_days_from_monday() == 4 {
                last.push(w[0] + step);
            }
        }
    }
    if last.is_empty() {
        return None;
    }
    let expected: Vec<i64> = last.iter().map(|&t| ny_17_utc_ms(t - 1)).collect();
    let mut hours: Vec<f64> = last
        .iter()
        .map(|&t| (t.rem_euclid(DAY_MS) as f64) / (HOUR_MS as f64))
        .collect();
    let mut exp_hours: Vec<f64> = expected
        .iter()
        .map(|&t| (t.rem_euclid(DAY_MS) as f64) / (HOUR_MS as f64))
        .collect();
    let hour_utc = (median_f64(&mut hours) * 100.0).round_ties_even() / 100.0;
    let expected_utc = (median_f64(&mut exp_hours) * 100.0).round_ties_even() / 100.0;
    Some(FridayCloseInfo {
        weeks: last.len(),
        hour_utc,
        expected_utc,
        offset_hours: offset_hours(&last, &expected),
    })
}

#[derive(Debug, Clone)]
pub struct RolloverInfo {
    pub count: usize,
    pub hour_utc: f64,
    pub offset_hours: i32,
}

pub fn rollover(times: &[i64], step: Option<i64>) -> Option<RolloverInfo> {
    if times.len() < 2 {
        return None;
    }
    let step = step.unwrap_or_else(|| infer_step(times));
    let mut starts = Vec::new();
    for w in times.windows(2) {
        let diff = w[1] - w[0];
        if diff >= 2 * step && diff <= 120 * MINUTE_MS {
            let s = w[0] + step;
            let wd = DateTime::from_timestamp_millis(s)
                .expect("ts")
                .weekday()
                .num_days_from_monday();
            if wd <= 3 || wd == 6 {
                starts.push(s);
            }
        }
    }
    if starts.is_empty() {
        return None;
    }
    let mut counts: HashMap<i64, usize> = HashMap::new();
    for &s in &starts {
        let m = s.rem_euclid(DAY_MS) / MINUTE_MS;
        *counts.entry(m).or_insert(0) += 1;
    }
    let (top, max_count) = counts
        .into_iter()
        .max_by(|(va, ca), (vb, cb)| ca.cmp(cb).then_with(|| vb.cmp(va)))?;
    if max_count < (starts.len() / 2).max(3) {
        return None;
    }
    let chosen: Vec<i64> = starts
        .into_iter()
        .filter(|&s| s.rem_euclid(DAY_MS) / MINUTE_MS == top)
        .collect();
    let expected: Vec<i64> = chosen.iter().map(|&t| ny_17_utc_ms(t - 1)).collect();
    let hour_utc = (((top as f64) / 60.0) * 100.0).round_ties_even() / 100.0;
    Some(RolloverInfo {
        count: chosen.len(),
        hour_utc,
        offset_hours: offset_hours(&chosen, &expected),
    })
}

#[derive(Debug, Clone)]
pub struct GapRecord {
    pub from: i64,
    pub to: i64,
    pub missing: i64,
}

#[derive(Debug, Clone, Default)]
pub struct MarketGaps {
    pub scheduled_count: usize,
    pub scheduled_minutes: i64,
    pub weekend: usize,
    pub rollover: usize,
    pub outages_count: usize,
    pub outages_minutes: i64,
    pub outages_largest: Vec<GapRecord>,
    pub minor_count: usize,
    pub minor_minutes: i64,
}

pub fn market_gaps(times: &[i64], step: Option<i64>) -> MarketGaps {
    let mut res = MarketGaps::default();
    if times.len() < 2 {
        return res;
    }
    let step = step.unwrap_or_else(|| infer_step(times));
    let mut mapper = FastLocalMapper::new(New_York);
    let mut outages: Vec<(i64, i64, i64)> = Vec::new(); // (from, to, missing_min)

    for w in times.windows(2) {
        let diff = w[1] - w[0];
        if diff <= step {
            continue;
        }
        let begin = w[0] + step;
        let end = w[1];
        let minutes = ((diff / step - 1) * step) / MINUTE_MS;

        let day = begin.div_euclid(DAY_MS);
        let sat_noon = (day + (5 - (day + 3).rem_euclid(7)).rem_euclid(7)) * DAY_MS + 12 * HOUR_MS;
        let is_weekend = begin <= sat_noon && end > sat_noon;

        let is_daily = if is_weekend || diff > 120 * MINUTE_MS {
            false
        } else {
            let local_ms = mapper.to_local_ms(begin);
            let local_dt = DateTime::from_timestamp_millis(local_ms).expect("ts");
            let minute_of_day = (local_dt.hour() * 60 + local_dt.minute()) as i64;
            (minute_of_day - 17 * 60).abs() <= 5 && local_dt.weekday().num_days_from_monday() <= 4
        };

        if is_weekend || is_daily {
            res.scheduled_count += 1;
            res.scheduled_minutes += minutes;
            if is_weekend {
                res.weekend += 1;
            } else {
                res.rollover += 1;
            }
        } else if minutes >= OUTAGE_MINUTES {
            res.outages_count += 1;
            res.outages_minutes += minutes;
            outages.push((w[0], end, minutes));
        } else {
            res.minor_count += 1;
            res.minor_minutes += minutes;
        }
    }

    // Top 10 largest outages descending by missing minutes
    outages.sort_by(|a, b| b.2.cmp(&a.2));
    outages.truncate(10);
    res.outages_largest = outages
        .into_iter()
        .map(|(from, to, missing)| GapRecord { from, to, missing })
        .collect();
    res
}

#[derive(Debug, Clone)]
pub struct BadTick {
    pub time: i64,
    pub high: f64,
    pub low: f64,
    pub open: f64,
    pub close: f64,
    pub volume: f64,
    pub message: String,
}

pub fn bad_ticks(
    times: &[i64],
    open: &[f64],
    high: &[f64],
    low: &[f64],
    close: &[f64],
    volume: &[f64],
) -> Vec<BadTick> {
    let n = open.len();
    if n == 0 {
        return Vec::new();
    }
    let mut found = Vec::new();
    let mut buf = [0.0_f64; 21];
    for i in 0..n {
        let o = open[i];
        if !(o > 0.0) {
            continue;
        }
        let range_ratio = (high[i] - low[i]) / o;
        if !(range_ratio > BAD_TICK_RANGE) {
            continue;
        }
        let body_ratio = (close[i] - o).abs() / o;
        if !(body_ratio < BAD_TICK_BODY) {
            continue;
        }
        // Only compute centered 21-bar median volume for candidate wide+flat bars (massive speedup!)
        let lo = i.saturating_sub(10);
        let hi = (i + 11).min(n);
        let len = hi - lo;
        buf[..len].copy_from_slice(&volume[lo..hi]);
        let typical = median_f64(&mut buf[..len]);
        if !(volume[i] <= 0.5 * typical) {
            continue;
        }
        let before = i == 0 || (close[i - 1] - o).abs() / o < BAD_TICK_BODY;
        let after = i + 1 == n || (open[i + 1] - close[i]).abs() / o < BAD_TICK_BODY;
        if before && after {
            found.push(BadTick {
                time: times[i],
                high: high[i],
                low: low[i],
                open: o,
                close: close[i],
                volume: volume[i],
                message: format!(
                    "Bar M1 melonjak {:.1}% lalu kembali penuh dengan volume tipis; kemungkinan bad tick.",
                    100.0 * range_ratio
                ),
            });
        }
    }
    found
}

#[derive(Debug, Clone)]
pub struct OffsetWarning {
    pub offset_hours: i32,
    pub message: String,
}

pub fn offset_warning(
    close: Option<&FridayCloseInfo>,
    roll: Option<&RolloverInfo>,
) -> Option<OffsetWarning> {
    if let Some(c) = close {
        if c.offset_hours != 0 {
            let h = c.hour_utc as i32;
            let m = ((c.hour_utc % 1.0) * 60.0).round_ties_even() as i32;
            return Some(OffsetWarning {
                offset_hours: c.offset_hours,
                message: format!(
                    "Jam tutup jumat sekitar {:02}:{:02} UTC, berbeda {:+} jam dari 17:00 New York; periksa zona waktu file.",
                    h, m, c.offset_hours
                ),
            });
        }
    }
    if let Some(r) = roll {
        if r.offset_hours != 0 {
            let h = r.hour_utc as i32;
            let m = ((r.hour_utc % 1.0) * 60.0).round_ties_even() as i32;
            return Some(OffsetWarning {
                offset_hours: r.offset_hours,
                message: format!(
                    "Rollover harian sekitar {:02}:{:02} UTC, berbeda {:+} jam dari 17:00 New York; periksa zona waktu file.",
                    h, m, r.offset_hours
                ),
            });
        }
    }
    None
}
