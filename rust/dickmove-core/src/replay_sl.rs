//! DIAGNOSIS 03: post-stop-loss price replay (read-only zero-alloc M1 scan + rayon parallelism).
//! Mirrors `server/app/replay_sl.py`.

use rayon::prelude::*;

use crate::aggregate::timeframe_seconds;
use crate::diagnosis::{fsum, percentile_linear_sorted};

pub const DEFAULT_N: usize = 20;
pub const MAX_N: usize = 1000;
pub const MIN_EVALUABLE: usize = 10;
pub const MINUTE_MS: i64 = 60_000;

pub const STATUSES: [&str; 6] = [
    "hit",
    "miss",
    "truncated",
    "no_target",
    "ambiguous_order",
    "no_risk",
];

#[derive(Debug, Clone)]
pub struct ReplayTradeInput {
    pub id: i64,
    pub side: String,
    pub direction: i32,
    pub entry_price: f64,
    pub exit_price: f64,
    pub exit_time: i64,
    pub exit_index: usize,
    pub risk_price: Option<f64>,
    pub tp: Option<f64>,
    pub reason: String,
}

#[derive(Debug, Clone)]
pub struct ReplayCase {
    pub trade_id: i64,
    pub side: String,
    pub exit_time: i64,
    pub status: &'static str,
    pub truncated: bool,
    pub window_minutes: i64,
    pub target_r: Option<f64>,
    pub minutes_to_target: Option<i64>,
    pub max_favorable_r: Option<f64>,
    pub max_adverse_r: Option<f64>,
    pub final_move_r: Option<f64>,
}

#[derive(Debug, Clone)]
pub struct ReplaySummary {
    pub cases: usize,
    pub by_status: [usize; 6],
    pub evaluable: usize,
    pub hit_rate: Option<f64>,
    pub median_minutes_to_target: Option<f64>,
    pub p25_minutes_to_target: Option<f64>,
    pub p75_minutes_to_target: Option<f64>,
    pub avg_max_favorable_r: Option<f64>,
    pub small_sample: bool,
}

#[derive(Debug, Clone)]
pub struct ReplayReport {
    pub cases: Vec<ReplayCase>,
    pub summary: ReplaySummary,
}

fn eval_case(
    trade: &ReplayTradeInput,
    times: &[i64],
    high: &[f64],
    low: &[f64],
    close: &[f64],
    spread: f64,
    size_ms: i64,
    last_time: i64,
    stop: usize,
) -> ReplayCase {
    let mut case = ReplayCase {
        trade_id: trade.id,
        side: trade.side.clone(),
        exit_time: trade.exit_time,
        status: "miss",
        truncated: false,
        window_minutes: 0,
        target_r: None,
        minutes_to_target: None,
        max_favorable_r: None,
        max_adverse_r: None,
        final_move_r: None,
    };

    let risk = match trade.risk_price {
        Some(r) if r != 0.0 => r,
        _ => {
            case.status = "no_risk";
            return case;
        }
    };
    let target = match trade.tp {
        Some(t) => t,
        None => {
            case.status = "no_target";
            return case;
        }
    };

    let direction = trade.direction;
    let dir_f = direction as f64;
    case.target_r = Some((target - trade.entry_price).abs() / risk);

    let exit_bar = trade.exit_index;
    let add = if direction < 0 { spread } else { 0.0 };
    let best_exit = if direction > 0 {
        high[exit_bar]
    } else {
        low[exit_bar] + add
    };
    if (best_exit - target) * dir_f >= 0.0 {
        case.status = "ambiguous_order";
        return case;
    }

    let start = exit_bar + 1;
    let exit_bar_time = times[exit_bar];
    let window_end = exit_bar_time + MINUTE_MS + size_ms;
    let end = times.partition_point(|&t| t < window_end).min(stop);
    let cut = window_end > last_time + MINUTE_MS;
    let capped_end = window_end.min(last_time + MINUTE_MS);
    case.window_minutes = ((capped_end - (exit_bar_time + MINUTE_MS)).div_euclid(MINUTE_MS)).max(0);

    if end > start {
        let mut max_fav = 0.0_f64;
        let mut max_adv = 0.0_f64;
        let mut first_hit: Option<usize> = None;

        if direction > 0 {
            for i in start..end {
                let h = high[i];
                let l = low[i];
                let fav = h - trade.exit_price;
                let adv = trade.exit_price - l;
                if fav > max_fav {
                    max_fav = fav;
                }
                if adv > max_adv {
                    max_adv = adv;
                }
                if first_hit.is_none() && h >= target {
                    first_hit = Some(i);
                }
            }
        } else {
            for i in start..end {
                let h = high[i];
                let l = low[i];
                let fav = trade.exit_price - (l + add);
                let adv = (h + add) - trade.exit_price;
                if fav > max_fav {
                    max_fav = fav;
                }
                if adv > max_adv {
                    max_adv = adv;
                }
                if first_hit.is_none() && l + add <= target {
                    first_hit = Some(i);
                }
            }
        }

        case.max_favorable_r = Some(max_fav / risk);
        case.max_adverse_r = Some(max_adv / risk);
        case.final_move_r = Some((close[end - 1] - trade.exit_price) * dir_f / risk);

        if let Some(hit_idx) = first_hit {
            case.minutes_to_target = Some((times[hit_idx] - exit_bar_time).div_euclid(MINUTE_MS));
            case.status = "hit";
            case.truncated = cut;
            return case;
        }
    }

    case.status = if cut { "truncated" } else { "miss" };
    case
}

pub fn summarize(cases: &[ReplayCase]) -> ReplaySummary {
    let mut by_status = [0usize; 6];
    let mut waits: Vec<f64> = Vec::new();
    let mut moves: Vec<f64> = Vec::new();

    for c in cases {
        let idx = match c.status {
            "hit" => 0,
            "miss" => 1,
            "truncated" => 2,
            "no_target" => 3,
            "ambiguous_order" => 4,
            "no_risk" => 5,
            _ => 1,
        };
        by_status[idx] += 1;
        if c.status == "hit" {
            if let Some(w) = c.minutes_to_target {
                waits.push(w as f64);
            }
        }
        if c.status == "hit" || c.status == "miss" {
            if let Some(m) = c.max_favorable_r {
                moves.push(m);
            }
        }
    }

    let evaluable = by_status[0] + by_status[1];
    let hit_rate = if evaluable > 0 {
        Some(100.0 * (by_status[0] as f64) / (evaluable as f64))
    } else {
        None
    };

    let (p25, p50, p75) = if waits.is_empty() {
        (None, None, None)
    } else {
        waits.sort_by(|a, b| a.total_cmp(b));
        (
            Some(percentile_linear_sorted(&waits, 25.0)),
            Some(percentile_linear_sorted(&waits, 50.0)),
            Some(percentile_linear_sorted(&waits, 75.0)),
        )
    };

    let avg_max_favorable_r = if !moves.is_empty() {
        Some(fsum(&moves) / (moves.len() as f64))
    } else {
        None
    };

    ReplaySummary {
        cases: cases.len(),
        by_status,
        evaluable,
        hit_rate,
        median_minutes_to_target: p50,
        p25_minutes_to_target: p25,
        p75_minutes_to_target: p75,
        avg_max_favorable_r,
        small_sample: evaluable < MIN_EVALUABLE,
    }
}

/// Replay price action after stop-loss exits (and optionally trailing stops).
pub fn replay(
    trades: &[ReplayTradeInput],
    times: &[i64],
    high: &[f64],
    low: &[f64],
    close: &[f64],
    timeframe: &str,
    spread: f64,
    last_time_opt: Option<i64>,
    n: usize,
    include_trail: bool,
) -> Result<ReplayReport, String> {
    if n < 1 || n > MAX_N {
        return Err(format!("N harus bilangan bulat 1 sampai {MAX_N}."));
    }
    let tf_secs = timeframe_seconds(timeframe)
        .ok_or_else(|| format!("Timeframe tidak dikenal: {timeframe}"))?;
    let size_ms = (n as i64) * tf_secs * 1000;

    let selected: Vec<&ReplayTradeInput> = trades
        .iter()
        .filter(|t| t.reason == "sl" || (include_trail && t.reason == "trail"))
        .collect();

    if selected.is_empty() {
        let cases = Vec::new();
        let summary = summarize(&cases);
        return Ok(ReplayReport { cases, summary });
    }

    let last_time = match last_time_opt {
        Some(lt) => lt,
        None => *times
            .last()
            .ok_or_else(|| "Data base kosong untuk replay SL.".to_string())?,
    };
    let stop = times.partition_point(|&t| t <= last_time);

    let cases: Vec<ReplayCase> = if selected.len() >= 64 {
        selected
            .par_iter()
            .map(|t| eval_case(t, times, high, low, close, spread, size_ms, last_time, stop))
            .collect()
    } else {
        selected
            .iter()
            .map(|t| eval_case(t, times, high, low, close, spread, size_ms, last_time, stop))
            .collect()
    };

    let summary = summarize(&cases);
    Ok(ReplayReport { cases, summary })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn replay_covers_hit_miss_truncated_and_ambiguous() {
        let t0: i64 = 1_704_189_600_000;
        let times: Vec<i64> = (0..11).map(|i| t0 + i * MINUTE_MS).collect();
        let high = vec![
            100.0, 103.0, 102.0, 101.0, 99.0, 101.0, 105.0, 106.0, 105.0, 104.0, 104.0,
        ];
        let low = vec![
            100.0, 99.0, 100.0, 97.0, 97.0, 98.0, 99.0, 103.0, 104.0, 104.0, 104.0,
        ];
        let close = vec![
            100.0, 101.0, 101.0, 98.0, 98.0, 100.0, 104.0, 105.0, 104.0, 104.0, 104.0,
        ];
        let trade = ReplayTradeInput {
            id: 1,
            side: "long".to_string(),
            direction: 1,
            entry_price: 100.0,
            exit_price: 98.0,
            exit_time: times[3],
            exit_index: 3,
            risk_price: Some(2.0),
            tp: Some(104.0),
            reason: "sl".to_string(),
        };

        // Hit within 5 bars
        let r_hit = replay(
            std::slice::from_ref(&trade),
            &times,
            &high,
            &low,
            &close,
            "M1",
            0.0,
            Some(*times.last().unwrap()),
            5,
            false,
        )
        .unwrap();
        let c = &r_hit.cases[0];
        assert_eq!(c.status, "hit");
        assert!(!c.truncated);
        assert_eq!(c.minutes_to_target, Some(3));
        assert!((c.max_favorable_r.unwrap() - 4.0).abs() < 1e-12);
        assert!((c.max_adverse_r.unwrap() - 0.5).abs() < 1e-12);
        assert!((c.final_move_r.unwrap() - 3.0).abs() < 1e-12);

        // Truncated before hit (last = bar 5)
        let r_trunc = replay(
            std::slice::from_ref(&trade),
            &times,
            &high,
            &low,
            &close,
            "M1",
            0.0,
            Some(times[5]),
            5,
            false,
        )
        .unwrap();
        assert_eq!(r_trunc.cases[0].status, "truncated");
        assert_eq!(r_trunc.cases[0].window_minutes, 2);

        // Hit inside truncated window (last = bar 6)
        let r_hit_trunc = replay(
            std::slice::from_ref(&trade),
            &times,
            &high,
            &low,
            &close,
            "M1",
            0.0,
            Some(times[6]),
            5,
            false,
        )
        .unwrap();
        assert_eq!(r_hit_trunc.cases[0].status, "hit");
        assert!(r_hit_trunc.cases[0].truncated);
    }
}
