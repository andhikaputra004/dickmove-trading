//! Backtest summary metrics, CAGR, yearly UTC returns, and downsampled equity curve.
//! Mirrors `server/app/backtest.py::{metrics, cagr, yearly, equity_points}`.

use chrono::{Datelike, DateTime};

use crate::validation::{daily_mtm_metrics, DailyMtmMetrics};

pub const MAX_EQUITY_POINTS: usize = 2000;
pub const YEAR_MS: f64 = 365.25 * 86_400_000.0;

#[derive(Debug, Clone)]
pub struct YearlyReturn {
    pub year: i32,
    pub return_percent: Option<f64>,
}

#[derive(Debug, Clone)]
pub struct EquityPoint {
    pub timestamp: i64,
    pub equity: f64,
    pub drawdown: f64,
}

#[derive(Debug, Clone)]
pub struct BacktestMetrics {
    pub trades: usize,
    pub net_profit: f64,
    pub win_rate: Option<f64>,
    pub profit_factor: Option<f64>,
    pub expectancy: Option<f64>,
    pub max_drawdown: f64,
    pub max_drawdown_percent: f64,
    pub total_return_percent: f64,
    pub cagr: Option<f64>,
    pub return_to_drawdown: Option<f64>,
    pub yearly: Vec<YearlyReturn>,
    pub daily_mtm: DailyMtmMetrics,
}

pub fn cagr(times: &[i64], final_equity: f64, capital: f64) -> Option<f64> {
    if times.len() < 2 || final_equity <= 0.0 {
        return None;
    }
    let years = ((times[times.len() - 1] - times[0]) as f64) / YEAR_MS;
    if years < 1.0 / 12.0 {
        return None;
    }
    let val = ((final_equity / capital).powf(1.0 / years) - 1.0) * 100.0;
    if val.is_finite() { Some(val) } else { None }
}

pub fn yearly(times: &[i64], equity: &[f64], capital: f64) -> Vec<YearlyReturn> {
    let n = times.len();
    if n == 0 {
        return Vec::new();
    }
    let years: Vec<i32> = times
        .iter()
        .map(|&t| DateTime::from_timestamp_millis(t).expect("ts").year())
        .collect();
    let mut out = Vec::new();
    let mut before = capital;
    for i in 0..n {
        if i + 1 == n || years[i + 1] != years[i] {
            let after = equity[i];
            let ret = if before > 0.0 {
                Some((after / before - 1.0) * 100.0)
            } else {
                None
            };
            out.push(YearlyReturn {
                year: years[i],
                return_percent: ret,
            });
            before = after;
        }
    }
    out
}

pub fn equity_points(times: &[i64], equity: &[f64], drawdown: &[f64]) -> Vec<EquityPoint> {
    let count = times.len();
    if count == 0 {
        return Vec::new();
    }
    let stride = (count + MAX_EQUITY_POINTS - 1) / MAX_EQUITY_POINTS;
    let mut out = Vec::with_capacity((count + stride - 1) / stride);
    let mut start = 0;
    while start < count {
        let end = (start + stride).min(count) - 1;
        let mut worst = drawdown[start];
        for &d in &drawdown[start + 1..=end] {
            if d > worst {
                worst = d;
            }
        }
        out.push(EquityPoint {
            timestamp: times[end],
            equity: equity[end],
            drawdown: worst,
        });
        start += stride;
    }
    out
}

pub fn compute_metrics_and_equity(
    trade_pnls: &[f64],
    times: &[i64],
    equity: &[f64],
    capital: f64,
) -> (BacktestMetrics, Vec<EquityPoint>) {
    let n = equity.len();
    let mut peaks = Vec::with_capacity(n);
    let mut drawdown = Vec::with_capacity(n);
    let mut peak = capital;
    let mut max_dd = 0.0_f64;
    let mut max_dd_pct = 0.0_f64;
    for &e in equity {
        if e > peak {
            peak = e;
        }
        let dd = peak - e;
        peaks.push(peak);
        drawdown.push(dd);
        if dd > max_dd {
            max_dd = dd;
        }
        let pct = (dd / peak) * 100.0;
        if pct > max_dd_pct {
            max_dd_pct = pct;
        }
    }

    let total = trade_pnls.len();
    let mut sum_pnl = 0.0_f64;
    let mut gains = 0.0_f64;
    let mut losses = 0.0_f64;
    let mut wins = 0_usize;
    for &r in trade_pnls {
        sum_pnl += r;
        if r > 0.0 {
            gains += r;
            wins += 1;
        } else if r < 0.0 {
            losses -= r;
        }
    }
    let final_eq = equity.last().copied().unwrap_or(capital);
    let total_return = (final_eq / capital - 1.0) * 100.0;
    let r2d = if max_dd_pct != 0.0 {
        Some(total_return / max_dd_pct)
    } else {
        None
    };

    let metrics = BacktestMetrics {
        trades: total,
        net_profit: sum_pnl,
        win_rate: if total > 0 {
            Some(100.0 * (wins as f64) / (total as f64))
        } else {
            None
        },
        profit_factor: if losses != 0.0 {
            Some(gains / losses)
        } else {
            None
        },
        expectancy: if total > 0 {
            Some(sum_pnl / (total as f64))
        } else {
            None
        },
        max_drawdown: if n > 0 { max_dd } else { 0.0 },
        max_drawdown_percent: if n > 0 { max_dd_pct } else { 0.0 },
        total_return_percent: total_return,
        cagr: cagr(times, final_eq, capital),
        return_to_drawdown: r2d,
        yearly: yearly(times, equity, capital),
        daily_mtm: daily_mtm_metrics(times, equity, capital),
    };
    let points = equity_points(times, equity, &drawdown);
    (metrics, points)
}
