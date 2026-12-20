//! Trading-day calendar & IANA timezone/DST helpers matching `pandas` + `zoneinfo`.
//!
//! Conventions (identical to `server/app/aggregate.py` & `server/app/backtest.py`):
//! - Default trading day boundary: `America/New_York` 17:00 local time (follows DST).
//! - Ambiguous local times (fall-back): `prefer_dst = true` picks the earliest (DST) instant,
//!   matching pandas `ambiguous=True`.
//! - Nonexistent local times (spring-forward): shifts forward to the exact DST transition
//!   instant, matching pandas `nonexistent="shift_forward"`.

use chrono::{DateTime, LocalResult, NaiveDateTime, Offset, TimeZone};
use chrono_tz::Tz;

pub const MINUTE_MS: i64 = 60_000;
pub const HOUR_MS: i64 = 3_600_000;
pub const DAY_MS: i64 = 24 * HOUR_MS;

/// Parse an IANA timezone name (or return an Indonesian error message).
pub fn parse_tz(day_tz: &str) -> Result<Tz, String> {
    day_tz
        .parse::<Tz>()
        .map_err(|_| format!("Zona waktu batas hari tidak dikenal: {day_tz}"))
}

/// Validate `(day_tz, day_hour)` matching `aggregate.check_day`.
pub fn check_day(day_tz: &str, day_hour: i32) -> Result<Tz, String> {
    let tz = parse_tz(day_tz)?;
    if !(0..=23).contains(&day_hour) {
        return Err("Jam batas hari harus 0-23.".to_string());
    }
    Ok(tz)
}

/// Convert UTC epoch milliseconds to wall-clock local milliseconds (as naive epoch ms).
#[inline]
pub fn utc_ms_to_local_ms(utc_ms: i64, tz: Tz) -> i64 {
    let dt = DateTime::from_timestamp_millis(utc_ms)
        .expect("timestamp out of range")
        .with_timezone(&tz);
    dt.naive_local().and_utc().timestamp_millis()
}

/// Convert wall-clock local milliseconds (naive epoch ms) to UTC epoch milliseconds.
///
/// Mirrors `pandas.DatetimeIndex.tz_localize(tz, ambiguous=prefer_dst, nonexistent="shift_forward")`.
pub fn local_ms_to_utc_ms(local_ms: i64, tz: Tz, prefer_dst: bool) -> i64 {
    let naive = DateTime::from_timestamp_millis(local_ms)
        .expect("local timestamp out of range")
        .naive_utc();
    match tz.from_local_datetime(&naive) {
        LocalResult::Single(dt) => dt.timestamp_millis(),
        LocalResult::Ambiguous(earliest, latest) => {
            if prefer_dst {
                earliest.timestamp_millis()
            } else {
                latest.timestamp_millis()
            }
        }
        LocalResult::None => shift_forward_nonexistent(naive, tz),
    }
}

/// Binary search the exact transition instant after a spring-forward gap (matches pandas `shift_forward`).
fn shift_forward_nonexistent(naive: NaiveDateTime, tz: Tz) -> i64 {
    let base_secs = naive.and_utc().timestamp();
    // Find an upper bound within 4 hours that is valid
    let mut hi: i64 = 60;
    while hi <= 4 * 3600 {
        let probe = DateTime::from_timestamp(base_secs + hi, 0)
            .expect("probe out of range")
            .naive_utc();
        if !matches!(tz.from_local_datetime(&probe), LocalResult::None) {
            break;
        }
        hi += 60;
    }
    let mut lo: i64 = 0;
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        let probe = DateTime::from_timestamp(base_secs + mid, 0)
            .expect("probe out of range")
            .naive_utc();
        if matches!(tz.from_local_datetime(&probe), LocalResult::None) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    let valid = DateTime::from_timestamp(base_secs + lo, 0)
        .expect("valid out of range")
        .naive_utc();
    match tz.from_local_datetime(&valid) {
        LocalResult::Single(dt) => dt.timestamp_millis(),
        LocalResult::Ambiguous(earliest, _) => earliest.timestamp_millis(),
        LocalResult::None => naive.and_utc().timestamp_millis(),
    }
}

/// Hourly-verified UTC->local offset cache.
///
/// For any hour bucket `[h*3600s, h*3600s + 3599.999s]` whose start and end have the exact same
/// UTC offset, every timestamp in that hour is guaranteed to have no DST transition and converts via
/// a single addition `utc_ms + offset_ms`. Hours containing a transition fall back to per-bar `chrono-tz`.
pub struct FastLocalMapper {
    tz: Tz,
    cached_hour: i64,
    cached_offset_ms: Option<i64>,
}

impl FastLocalMapper {
    pub fn new(tz: Tz) -> Self {
        Self {
            tz,
            cached_hour: i64::MIN,
            cached_offset_ms: None,
        }
    }

    #[inline]
    pub fn to_local_ms(&mut self, utc_ms: i64) -> i64 {
        let hour = utc_ms.div_euclid(HOUR_MS);
        if hour != self.cached_hour {
            self.cached_hour = hour;
            let start_ms = hour * HOUR_MS;
            let end_ms = start_ms + HOUR_MS - 1;
            let off_start = self
                .tz
                .offset_from_utc_datetime(
                    &DateTime::from_timestamp_millis(start_ms)
                        .expect("ts")
                        .naive_utc(),
                )
                .fix()
                .local_minus_utc() as i64
                * 1000;
            let off_end = self
                .tz
                .offset_from_utc_datetime(
                    &DateTime::from_timestamp_millis(end_ms)
                        .expect("ts")
                        .naive_utc(),
                )
                .fix()
                .local_minus_utc() as i64
                * 1000;
            self.cached_offset_ms = if off_start == off_end {
                Some(off_start)
            } else {
                None
            };
        }
        match self.cached_offset_ms {
            Some(off) => utc_ms + off,
            None => utc_ms_to_local_ms(utc_ms, self.tz),
        }
    }
}

/// Swap nights charged on each base bar opening a new trading day (`day_hour` in `day_tz`).
/// Mirrors `server/app/backtest.py::rollover_nights`.
pub fn rollover_nights(
    times: &[i64],
    day_tz: &str,
    day_hour: i32,
    triple_day: i32,
) -> Result<Vec<i64>, String> {
    let tz = check_day(day_tz, day_hour)?;
    let n = times.len();
    let mut nights = vec![0_i64; n];
    if n < 2 {
        return Ok(nights);
    }
    let shift = (day_hour as i64) * HOUR_MS;
    let mut mapper = FastLocalMapper::new(tz);
    let mut prev_day = (mapper.to_local_ms(times[0]) - shift).div_euclid(DAY_MS);
    for i in 1..n {
        let cur_day = (mapper.to_local_ms(times[i]) - shift).div_euclid(DAY_MS);
        if cur_day != prev_day {
            if cur_day > prev_day {
                let mut acc = 0_i64;
                for day in (prev_day + 1)..=cur_day {
                    let weekday = (day + 3).rem_euclid(7) as i32; // 1970-01-01 was Thursday
                    if weekday < 5 {
                        acc += if weekday == triple_day { 3 } else { 1 };
                    }
                }
                nights[i] = acc;
            }
            prev_day = cur_day;
        }
    }
    Ok(nights)
}

/// The `days`-th trading day boundary (`day_hour` local in `day_tz`, follows DST) after `decision_ms`.
/// Mirrors `server/app/backtest.py::Context._day_deadline`.
pub fn day_deadline(
    decision_ms: i64,
    days: i64,
    day_tz: &str,
    day_hour: i32,
) -> Result<i64, String> {
    let tz = check_day(day_tz, day_hour)?;
    let shift = (day_hour as i64) * HOUR_MS;
    let local_ms = utc_ms_to_local_ms(decision_ms, tz);
    let trading_day = (local_ms - shift).div_euclid(DAY_MS);
    let boundary_local_ms = (trading_day + days) * DAY_MS + shift;
    Ok(local_ms_to_utc_ms(boundary_local_ms, tz, true))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ny_dst_boundaries_match_expected_utc() {
        let tz = parse_tz("America/New_York").unwrap();
        // 2024-03-08 17:00 EST = 22:00 UTC
        let est = local_ms_to_utc_ms(
            NaiveDateTime::parse_from_str("2024-03-08 17:00:00", "%Y-%m-%d %H:%M:%S")
                .unwrap()
                .and_utc()
                .timestamp_millis(),
            tz,
            true,
        );
        assert_eq!(est, 1709935200000);
        // 2024-03-10 17:00 EDT = 21:00 UTC
        let edt = local_ms_to_utc_ms(
            NaiveDateTime::parse_from_str("2024-03-10 17:00:00", "%Y-%m-%d %H:%M:%S")
                .unwrap()
                .and_utc()
                .timestamp_millis(),
            tz,
            true,
        );
        assert_eq!(edt, 1710104400000);
    }

    #[test]
    fn spring_forward_nonexistent_shifts_forward() {
        let tz = parse_tz("America/New_York").unwrap();
        // 2024-03-10 02:30 local doesn't exist -> shifts forward to 03:00 EDT = 07:00 UTC
        let nonexistent = NaiveDateTime::parse_from_str("2024-03-10 02:30:00", "%Y-%m-%d %H:%M:%S")
            .unwrap()
            .and_utc()
            .timestamp_millis();
        let expected = NaiveDateTime::parse_from_str("2024-03-10 07:00:00", "%Y-%m-%d %H:%M:%S")
            .unwrap()
            .and_utc()
            .timestamp_millis();
        assert_eq!(local_ms_to_utc_ms(nonexistent, tz, true), expected);
    }

    #[test]
    fn rollover_counts_triple_wednesday_and_skips_weekend() {
        // 2024-01-03 Wed 16:59 EST (21:59 UTC) -> 17:00 EST (22:00 UTC): local-17h enters 2024-01-03 (Wed, weekday=2) -> 3 nights
        let wed_2159 = NaiveDateTime::parse_from_str("2024-01-03 21:59:00", "%Y-%m-%d %H:%M:%S")
            .unwrap()
            .and_utc()
            .timestamp_millis();
        let wed_2200 = wed_2159 + MINUTE_MS;
        let nights = rollover_nights(&[wed_2159, wed_2200], "America/New_York", 17, 2).unwrap();
        assert_eq!(nights, vec![0, 3]);
    }
}
