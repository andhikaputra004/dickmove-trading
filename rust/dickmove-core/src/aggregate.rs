//! Single source of timeframe candle aggregation and replay truncation.
//! Mirrors `server/app/aggregate.py` bit-for-bit across all 8 timeframes (`M1..W1`).

use crate::time_tz::{check_day, local_ms_to_utc_ms, FastLocalMapper, DAY_MS, HOUR_MS};

/// W1 opens on Sunday at the day boundary (17:00 NY). 1970-01-01 was Thursday -> day 3 is Sunday.
pub const WEEK_ANCHOR_MS: i64 = 3 * DAY_MS;

/// Return timeframe duration in seconds, or `None` if unknown.
pub fn timeframe_seconds(tf: &str) -> Option<i64> {
    match tf {
        "M1" => Some(60),
        "M5" => Some(300),
        "M15" => Some(900),
        "M30" => Some(1800),
        "H1" => Some(3600),
        "H4" => Some(14400),
        "D1" => Some(86400),
        "W1" => Some(604800),
        _ => None,
    }
}

/// Columnar aggregated bars matching `server/app/aggregate.py::Bars`.
#[derive(Debug, Clone, Default)]
pub struct Bars {
    pub time: Vec<i64>,
    pub open: Vec<f64>,
    pub high: Vec<f64>,
    pub low: Vec<f64>,
    pub close: Vec<f64>,
    pub volume: Vec<f64>,
    pub first: Vec<i64>,
    pub end: Vec<i64>,
}

impl Bars {
    pub fn len(&self) -> usize {
        self.time.len()
    }

    pub fn is_empty(&self) -> bool {
        self.time.is_empty()
    }

    pub fn with_capacity(cap: usize) -> Self {
        Self {
            time: Vec::with_capacity(cap),
            open: Vec::with_capacity(cap),
            high: Vec::with_capacity(cap),
            low: Vec::with_capacity(cap),
            close: Vec::with_capacity(cap),
            volume: Vec::with_capacity(cap),
            first: Vec::with_capacity(cap),
            end: Vec::with_capacity(cap),
        }
    }
}

/// Borrowed view over base OHLCV arrays.
pub struct BaseBars<'a> {
    pub time: &'a [i64],
    pub open: &'a [f64],
    pub high: &'a [f64],
    pub low: &'a [f64],
    pub close: &'a [f64],
    pub volume: &'a [f64],
}

#[inline]
fn f64_max_nan_prop(a: f64, b: f64) -> f64 {
    // Matches numpy.maximum: NaN propagates; otherwise larger value
    if a.is_nan() || b.is_nan() {
        f64::NAN
    } else if a >= b {
        a
    } else {
        b
    }
}

#[inline]
fn f64_min_nan_prop(a: f64, b: f64) -> f64 {
    if a.is_nan() || b.is_nan() {
        f64::NAN
    } else if a <= b {
        a
    } else {
        b
    }
}

/// Aggregate base bars to `timeframe` anchored on `(day_tz, day_hour)` for H4/D1/W1.
pub fn aggregate(
    base: &BaseBars<'_>,
    timeframe: &str,
    day_tz: &str,
    day_hour: i32,
) -> Result<Bars, String> {
    let seconds = timeframe_seconds(timeframe)
        .ok_or_else(|| format!("Timeframe tidak dikenal: {timeframe}"))?;
    let n = base.time.len();
    if n == 0 {
        return Ok(Bars::default());
    }
    let size = seconds * 1000;

    if seconds <= 3600 {
        let est = (n / ((seconds / 60).max(1) as usize)).max(16);
        let mut out = Bars::with_capacity(est);
        let mut cur_key = base.time[0].div_euclid(size);
        let mut cur_first: i64 = 0;
        let mut cur_open = base.open[0];
        let mut cur_high = base.high[0];
        let mut cur_low = base.low[0];
        let mut cur_close = base.close[0];
        let mut cur_vol = base.volume[0];

        for i in 1..n {
            let k = base.time[i].div_euclid(size);
            if k != cur_key {
                let start = cur_key * size;
                out.time.push(start);
                out.open.push(cur_open);
                out.high.push(cur_high);
                out.low.push(cur_low);
                out.close.push(cur_close);
                out.volume.push(cur_vol);
                out.first.push(cur_first);
                out.end.push(start + size);

                cur_key = k;
                cur_first = i as i64;
                cur_open = base.open[i];
                cur_high = base.high[i];
                cur_low = base.low[i];
                cur_close = base.close[i];
                cur_vol = base.volume[i];
            } else {
                cur_high = f64_max_nan_prop(cur_high, base.high[i]);
                cur_low = f64_min_nan_prop(cur_low, base.low[i]);
                cur_close = base.close[i];
                cur_vol += base.volume[i];
            }
        }
        let start = cur_key * size;
        out.time.push(start);
        out.open.push(cur_open);
        out.high.push(cur_high);
        out.low.push(cur_low);
        out.close.push(cur_close);
        out.volume.push(cur_vol);
        out.first.push(cur_first);
        out.end.push(start + size);
        return Ok(out);
    }

    // H4, D1, W1 anchored to local trading day boundary (follows DST).
    let tz = check_day(day_tz, day_hour)?;
    let anchor = if seconds >= 604800 {
        WEEK_ANCHOR_MS
    } else {
        0
    };
    let shift = (day_hour as i64) * HOUR_MS + anchor;
    let mut mapper = FastLocalMapper::new(tz);

    let est = (n / ((seconds / 60).max(1) as usize)).max(16);
    let mut out = Bars::with_capacity(est);

    let mut cur_key = (mapper.to_local_ms(base.time[0]) - shift).div_euclid(size);
    let mut cur_first: i64 = 0;
    let mut cur_open = base.open[0];
    let mut cur_high = base.high[0];
    let mut cur_low = base.low[0];
    let mut cur_close = base.close[0];
    let mut cur_vol = base.volume[0];

    for i in 1..n {
        let local_ms = mapper.to_local_ms(base.time[i]);
        let k = (local_ms - shift).div_euclid(size);
        if k != cur_key {
            let start_local = cur_key * size + shift;
            let end_local = (cur_key + 1) * size + shift;
            out.time.push(local_ms_to_utc_ms(start_local, tz, true));
            out.open.push(cur_open);
            out.high.push(cur_high);
            out.low.push(cur_low);
            out.close.push(cur_close);
            out.volume.push(cur_vol);
            out.first.push(cur_first);
            out.end.push(local_ms_to_utc_ms(end_local, tz, true));

            cur_key = k;
            cur_first = i as i64;
            cur_open = base.open[i];
            cur_high = base.high[i];
            cur_low = base.low[i];
            cur_close = base.close[i];
            cur_vol = base.volume[i];
        } else {
            cur_high = f64_max_nan_prop(cur_high, base.high[i]);
            cur_low = f64_min_nan_prop(cur_low, base.low[i]);
            cur_close = base.close[i];
            cur_vol += base.volume[i];
        }
    }
    let start_local = cur_key * size + shift;
    let end_local = (cur_key + 1) * size + shift;
    out.time.push(local_ms_to_utc_ms(start_local, tz, true));
    out.open.push(cur_open);
    out.high.push(cur_high);
    out.low.push(cur_low);
    out.close.push(cur_close);
    out.volume.push(cur_vol);
    out.first.push(cur_first);
    out.end.push(local_ms_to_utc_ms(end_local, tz, true));
    Ok(out)
}

/// Replay truncation: candles as they looked when `until` was the newest base bar.
/// Mirrors `server/app/aggregate.py::truncated`.
pub fn truncated(
    base: &BaseBars<'_>,
    full_time: &[i64],
    full_open: &[f64],
    full_high: &[f64],
    full_low: &[f64],
    full_close: &[f64],
    full_volume: &[f64],
    full_first: &[i64],
    full_end: &[i64],
    until: i64,
    timeframe: &str,
    day_tz: &str,
    day_hour: i32,
) -> Result<Bars, String> {
    let count = base.time.partition_point(|&t| t <= until);
    if count == 0 {
        return Ok(Bars::default());
    }
    if count == base.time.len() {
        return Ok(Bars {
            time: full_time.to_vec(),
            open: full_open.to_vec(),
            high: full_high.to_vec(),
            low: full_low.to_vec(),
            close: full_close.to_vec(),
            volume: full_volume.to_vec(),
            first: full_first.to_vec(),
            end: full_end.to_vec(),
        });
    }
    let last_base_idx = (count - 1) as i64;
    let current = full_first.partition_point(|&f| f <= last_base_idx) - 1;
    let start = full_first[current] as usize;
    let slice = BaseBars {
        time: &base.time[start..count],
        open: &base.open[start..count],
        high: &base.high[start..count],
        low: &base.low[start..count],
        close: &base.close[start..count],
        volume: &base.volume[start..count],
    };
    let partial = aggregate(&slice, timeframe, day_tz, day_hour)?;
    let total = current + partial.len();
    let mut out = Bars::with_capacity(total);
    out.time.extend_from_slice(&full_time[..current]);
    out.open.extend_from_slice(&full_open[..current]);
    out.high.extend_from_slice(&full_high[..current]);
    out.low.extend_from_slice(&full_low[..current]);
    out.close.extend_from_slice(&full_close[..current]);
    out.volume.extend_from_slice(&full_volume[..current]);
    out.first.extend_from_slice(&full_first[..current]);
    out.end.extend_from_slice(&full_end[..current]);

    out.time.extend_from_slice(&partial.time);
    out.open.extend_from_slice(&partial.open);
    out.high.extend_from_slice(&partial.high);
    out.low.extend_from_slice(&partial.low);
    out.close.extend_from_slice(&partial.close);
    out.volume.extend_from_slice(&partial.volume);
    for &f in &partial.first {
        out.first.push(f + start as i64);
    }
    out.end.extend_from_slice(&partial.end);
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::time_tz::MINUTE_MS;

    #[test]
    fn aggregates_m1_to_m5_and_h1() {
        let n = 120;
        let t0 = 1704189600000_i64; // 2024-01-02 10:00 UTC
        let time: Vec<i64> = (0..n).map(|i| t0 + (i as i64) * MINUTE_MS).collect();
        let open: Vec<f64> = (0..n).map(|i| 100.0 + i as f64).collect();
        let high: Vec<f64> = open.iter().map(|&x| x + 2.0).collect();
        let low: Vec<f64> = open.iter().map(|&x| x - 1.0).collect();
        let close: Vec<f64> = open.iter().map(|&x| x + 0.5).collect();
        let volume = vec![10.0; n];
        let base = BaseBars {
            time: &time,
            open: &open,
            high: &high,
            low: &low,
            close: &close,
            volume: &volume,
        };
        let m5 = aggregate(&base, "M5", "America/New_York", 17).unwrap();
        assert_eq!(m5.len(), 24);
        assert_eq!(m5.first[0], 0);
        assert_eq!(m5.first[1], 5);
        assert_eq!(m5.open[0], 100.0);
        assert_eq!(m5.high[0], 106.0);
        assert_eq!(m5.low[0], 99.0);
        assert_eq!(m5.close[0], 104.5);
        assert_eq!(m5.volume[0], 50.0);
        assert_eq!(m5.end[0], t0 + 300_000);

        let h1 = aggregate(&base, "H1", "America/New_York", 17).unwrap();
        assert_eq!(h1.len(), 2);
        assert_eq!(h1.volume[0], 600.0);
    }

    #[test]
    fn empty_returns_empty() {
        let base = BaseBars {
            time: &[],
            open: &[],
            high: &[],
            low: &[],
            close: &[],
            volume: &[],
        };
        let d1 = aggregate(&base, "D1", "America/New_York", 17).unwrap();
        assert!(d1.is_empty());
    }
}
