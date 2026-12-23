//! DIAGNOSIS 04: native entry-variants micro-backtest engine (directly over `aggregate` + `Broker`
//! without GIL/Context/metrics), O(T+O) entry timing, SL/TP efficiency, and gross-to-net cost bridge.
//! Mirrors `server/app/entry_exit.py`.

use std::collections::HashMap;

use rayon::prelude::*;

use crate::aggregate::{aggregate, timeframe_seconds, BaseBars};
use crate::broker::{
    Broker, BrokerConfig, MarketOrder, OrderSide, PendingKind, PendingRequest, Side,
};
use crate::diagnosis::{
    closed_candles, fsum, norm_zero, percentile_linear, round_places, with_last,
};

pub const HORIZON: usize = 100;
pub const EXPIRY: i64 = 6;
pub const MIN_SAMPLE: usize = 10;

pub const VARIANT_SPECS: [(&str, &str, usize, f64); 5] = [
    ("baseline", "market", 0, 0.0),
    ("delay_1", "market", 1, 0.0),
    ("delay_2", "market", 2, 0.0),
    ("limit_0.25R", "limit", 0, 0.25),
    ("limit_0.5R", "limit", 0, 0.5),
];

// ---- K4.2 efficiency -------------------------------------------------------------------------

#[derive(Debug, Clone)]
pub struct EfficiencyTradeInput {
    pub direction: i32,
    pub entry_price: f64,
    pub exit_price: f64,
    pub mfe_price: Option<f64>,
    pub mae_price: Option<f64>,
    pub risk_price: Option<f64>,
    pub tp: Option<f64>,
    pub pnl: f64,
    pub intrabar_ambiguous: bool,
}

#[derive(Debug, Clone, Default)]
pub struct MetricStats {
    pub n: usize,
    pub mean: Option<f64>,
    pub median: Option<f64>,
}

#[derive(Debug, Clone)]
pub struct EfficiencyReport {
    pub trades: usize,
    pub n_ambiguous: usize,
    pub metrics: [MetricStats; 4], // exit_efficiency, sl_usage, tp_reach, unrealized_r
    pub win: [MetricStats; 4],
    pub loss: [MetricStats; 4],
    pub small_sample: bool,
}

#[inline]
fn stats_of(values: &[f64]) -> MetricStats {
    if values.is_empty() {
        return MetricStats::default();
    }
    MetricStats {
        n: values.len(),
        mean: Some(fsum(values) / (values.len() as f64)),
        median: percentile_linear(values, 50.0),
    }
}

pub fn efficiency(trades: &[EfficiencyTradeInput]) -> EfficiencyReport {
    let mut all: [Vec<f64>; 4] = [Vec::new(), Vec::new(), Vec::new(), Vec::new()];
    let mut win: [Vec<f64>; 4] = [Vec::new(), Vec::new(), Vec::new(), Vec::new()];
    let mut loss: [Vec<f64>; 4] = [Vec::new(), Vec::new(), Vec::new(), Vec::new()];
    let mut n_ambiguous = 0usize;

    for t in trades {
        if t.intrabar_ambiguous {
            n_ambiguous += 1;
        }
        let dir = t.direction as f64;
        let move_px = (t.exit_price - t.entry_price) * dir;
        let reach = t.tp.map(|tp| (tp - t.entry_price).abs()).unwrap_or(0.0);

        let vals = [
            match t.mfe_price {
                Some(m) if m != 0.0 => Some(move_px / m),
                _ => None,
            },
            match (t.risk_price, t.mae_price) {
                (Some(r), Some(m)) if r != 0.0 => Some(m / r),
                _ => None,
            },
            match t.mfe_price {
                Some(m) if reach != 0.0 => Some(m / reach),
                _ => None,
            },
            match (t.risk_price, t.mfe_price) {
                (Some(r), Some(m)) if r != 0.0 => Some((m - move_px.max(0.0)) / r),
                _ => None,
            },
        ];

        let is_win = t.pnl > 0.0;
        for (k, opt) in vals.iter().enumerate() {
            if let Some(v) = opt {
                all[k].push(*v);
                if is_win {
                    win[k].push(*v);
                } else {
                    loss[k].push(*v);
                }
            }
        }
    }

    EfficiencyReport {
        trades: trades.len(),
        n_ambiguous,
        metrics: [
            stats_of(&all[0]),
            stats_of(&all[1]),
            stats_of(&all[2]),
            stats_of(&all[3]),
        ],
        win: [
            stats_of(&win[0]),
            stats_of(&win[1]),
            stats_of(&win[2]),
            stats_of(&win[3]),
        ],
        loss: [
            stats_of(&loss[0]),
            stats_of(&loss[1]),
            stats_of(&loss[2]),
            stats_of(&loss[3]),
        ],
        small_sample: trades.len() < MIN_SAMPLE,
    }
}

// ---- K4.3 cost bridge ------------------------------------------------------------------------

#[derive(Debug, Clone)]
pub struct BridgeTradeInput {
    pub pnl: f64,
    pub costs_total: f64,
    pub spread_cost: f64,
    pub slippage_cost: f64,
    pub commission: f64,
    pub swap: f64,
}

#[derive(Debug, Clone)]
pub struct CostBridgeReport {
    pub trades: usize,
    pub gross: f64,
    pub spread: f64,
    pub slippage: f64,
    pub commission: f64,
    pub swap_cost: f64,
    pub costs_total: f64,
    pub net: f64,
    pub cost_share_pct: Option<f64>,
    pub reconciliation: f64,
}

pub fn cost_bridge(trades: &[BridgeTradeInput]) -> CostBridgeReport {
    let n = trades.len();
    let pnls: Vec<f64> = trades.iter().map(|t| t.pnl).collect();
    let costs_v: Vec<f64> = trades.iter().map(|t| t.costs_total).collect();
    let spreads: Vec<f64> = trades.iter().map(|t| t.spread_cost).collect();
    let slips: Vec<f64> = trades.iter().map(|t| t.slippage_cost).collect();
    let comms: Vec<f64> = trades.iter().map(|t| t.commission).collect();
    let swaps: Vec<f64> = trades.iter().map(|t| t.swap).collect();

    let net = fsum(&pnls);
    let costs = fsum(&costs_v);
    let spread = fsum(&spreads);
    let slippage = fsum(&slips);
    let commission = fsum(&comms);
    let swap_cost = norm_zero(-fsum(&swaps));
    let gross = net + costs;
    let cost_share_pct = if gross > 0.0 {
        Some(100.0 * costs / gross)
    } else {
        None
    };
    let reconciliation = round_places(
        gross - spread - slippage - commission - swap_cost - net,
        6,
    );

    CostBridgeReport {
        trades: n,
        gross,
        spread,
        slippage,
        commission,
        swap_cost,
        costs_total: costs,
        net,
        cost_share_pct,
        reconciliation,
    }
}

// ---- K4.1 entry timing & pending matching O(T + O) ------------------------------------------

#[derive(Debug, Clone)]
pub struct FilledOrderInput {
    pub status_time: i64,
    pub is_long: bool,
    pub fill_price: f64,
    pub placed_at: i64,
    pub kind: String,
}

#[derive(Debug, Clone)]
pub struct TimingTradeInput {
    pub id: i64,
    pub is_long: bool,
    pub direction: i32,
    pub entry_time: i64,
    pub entry_price: f64,
    pub risk_price: Option<f64>,
}

#[derive(Debug, Clone)]
pub struct TimingRow {
    pub trade_id: i64,
    pub source: &'static str,
    pub kind: Option<String>,
    pub signal_time: i64,
    pub signal_close: Option<f64>,
    pub entry_time: i64,
    pub entry_price: f64,
    pub delay_minutes: i64,
    pub entry_vs_signal_r: Option<f64>,
}

/// Match trades to their originating filled pending order in O(T + O) preserving first-match order.
pub fn match_pending_orders<'a>(
    trades: &[TimingTradeInput],
    filled_orders: &'a [FilledOrderInput],
) -> Vec<Option<&'a FilledOrderInput>> {
    let mut buckets: HashMap<(i64, bool), Vec<&'a FilledOrderInput>> =
        HashMap::with_capacity(filled_orders.len());
    for o in filled_orders {
        buckets.entry((o.status_time, o.is_long)).or_default().push(o);
    }

    let mut matched = Vec::with_capacity(trades.len());
    for t in trades {
        let hit = buckets
            .get(&(t.entry_time, t.is_long))
            .and_then(|list| {
                list.iter()
                    .copied()
                    .find(|o| (o.fill_price - t.entry_price).abs() < 1e-9)
            });
        matched.push(hit);
    }
    matched
}

pub fn entry_timing(
    trades: &[TimingTradeInput],
    filled_orders: &[FilledOrderInput],
    base: &BaseBars<'_>,
    timeframe: &str,
    day_tz: &str,
    day_hour: i32,
) -> Result<Vec<TimingRow>, String> {
    if trades.is_empty() {
        return Ok(Vec::new());
    }
    let bars = aggregate(base, timeframe, day_tz, day_hour)?;
    let last = with_last(&bars, base.time.len());
    let pending = match_pending_orders(trades, filled_orders);

    let mut out = Vec::with_capacity(trades.len());
    for (t, order_opt) in trades.iter().zip(pending.into_iter()) {
        let reference = order_opt.map(|o| o.placed_at).unwrap_or(t.entry_time);
        let index = base.time.partition_point(|&tm| tm < reference) as i64;
        let count = closed_candles(&bars, &last, reference, index);
        let signal_close = if count > 0 {
            Some(bars.close[count - 1])
        } else {
            None
        };
        let delay_minutes = (t.entry_time - reference).div_euclid(60_000);
        let entry_vs_signal_r = match (signal_close, t.risk_price) {
            (Some(sc), Some(r)) if r != 0.0 => {
                Some((t.entry_price - sc) * (t.direction as f64) / r)
            }
            _ => None,
        };
        out.push(TimingRow {
            trade_id: t.id,
            source: if order_opt.is_some() {
                "pending"
            } else {
                "market"
            },
            kind: order_opt.map(|o| o.kind.clone()),
            signal_time: reference,
            signal_close,
            entry_time: t.entry_time,
            entry_price: t.entry_price,
            delay_minutes,
            entry_vs_signal_r,
        });
    }
    Ok(out)
}

// ---- K4.1 native entry variants --------------------------------------------------------------

#[derive(Debug, Clone)]
pub struct VariantTradeWork {
    pub id: i64,
    pub side: Side,
    pub direction: i32,
    pub entry_price: f64,
    pub exit_price: f64,
    pub exit_time: i64,
    pub initial_sl: f64,
    pub tp: Option<f64>,
    pub risk_price: f64,
    pub lots: f64,
    pub pnl: f64,
    pub reason: String,
    pub ci: usize,
    pub xi: usize,
}

#[derive(Debug, Clone)]
pub struct VariantCaseOutcome {
    pub trade_id: i64,
    pub original_pnl: f64,
    pub status: &'static str,
    pub reason: Option<String>,
    pub entry_time: Option<i64>,
    pub entry_price: Option<f64>,
    pub exit_time: Option<i64>,
    pub exit_price: Option<f64>,
    pub exit_reason: Option<String>,
    pub pnl: Option<f64>,
    pub unresolved: Option<bool>,
    pub matches_original: Option<bool>,
}

#[derive(Debug, Clone)]
pub struct VariantSummary {
    pub trades: usize,
    pub filled: usize,
    pub not_filled: usize,
    pub skipped: usize,
    pub unresolved: usize,
    pub matches_original: usize,
    pub variant_total: f64,
    pub original_total: f64,
    pub delta_pnl: f64,
    pub filled_delta: f64,
    pub missed_winners: usize,
    pub missed_winners_pnl: f64,
    pub avoided_losers: usize,
    pub avoided_losers_pnl: f64,
    pub small_sample: bool,
}

fn simulate_one(
    base: &BaseBars<'_>,
    first: &[i64],
    base_cfg: &BrokerConfig,
    symbol: &str,
    timeframe: &str,
    tf_secs: i64,
    day_tz: &str,
    day_hour: i32,
    limit_candle: usize,
    last_base: usize,
    trade: &VariantTradeWork,
    is_limit: bool,
    delay: usize,
    fraction: f64,
) -> Result<VariantCaseOutcome, String> {
    let size = base.time.len();
    let lo = trade.ci - 1 + delay;
    let time_exit: Option<isize> = if trade.reason == "signal" {
        Some((trade.xi as isize) - 1 - (lo as isize))
    } else {
        None
    };
    if let Some(te) = time_exit {
        if te < 1 {
            return Ok(VariantCaseOutcome {
                trade_id: trade.id,
                original_pnl: trade.pnl,
                status: "not_filled",
                reason: Some("entry_after_exit".to_string()),
                entry_time: None,
                entry_price: None,
                exit_time: None,
                exit_price: None,
                exit_reason: None,
                pnl: None,
                unresolved: None,
                matches_original: None,
            });
        }
    }

    let top = (trade.xi + HORIZON).min(limit_candle);
    let end_base = if top + 1 < first.len() {
        first[top + 1] as usize
    } else {
        size
    };
    if lo >= first.len() {
        return Ok(VariantCaseOutcome {
            trade_id: trade.id,
            original_pnl: trade.pnl,
            status: "not_filled",
            reason: Some("no_order".to_string()),
            entry_time: None,
            entry_price: None,
            exit_time: None,
            exit_price: None,
            exit_reason: None,
            pnl: None,
            unresolved: None,
            matches_original: None,
        });
    }
    let b0 = first[lo] as usize;
    let b1 = end_base.min(last_base);
    if b0 >= b1 {
        return Ok(VariantCaseOutcome {
            trade_id: trade.id,
            original_pnl: trade.pnl,
            status: "not_filled",
            reason: Some("no_order".to_string()),
            entry_time: None,
            entry_price: None,
            exit_time: None,
            exit_price: None,
            exit_reason: None,
            pnl: None,
            unresolved: None,
            matches_original: None,
        });
    }

    let sub = BaseBars {
        time: &base.time[b0..b1],
        open: &base.open[b0..b1],
        high: &base.high[b0..b1],
        low: &base.low[b0..b1],
        close: &base.close[b0..b1],
        volume: &base.volume[b0..b1],
    };
    let sub_bars = aggregate(&sub, timeframe, day_tz, day_hour)?;

    let mut cfg = base_cfg.clone();
    cfg.lots = trade.lots;
    cfg.risk_percent = 0.0;
    cfg.capture_enabled = false;

    let mut broker = Broker::new(cfg, symbol.to_string(), None, sub.time, day_tz, day_hour)?;
    let count = sub_bars.len();
    let mut pending_market: Option<MarketOrder> = None;

    let price = trade.entry_price - (trade.direction as f64) * fraction * trade.risk_price;
    let sl = Some(trade.initial_sl);
    let tp = trade.tp;
    let dir_f = trade.direction as f64;
    let time_exit_idx = time_exit.map(|t| t as usize);

    for index in 0..count {
        let start = sub_bars.first[index] as usize;
        let end = if index + 1 < count {
            sub_bars.first[index + 1] as usize
        } else {
            sub.time.len()
        };
        let close = sub_bars.close[index];

        let order_ref = pending_market.take();
        broker.step_bar(start, end, close, order_ref.as_ref(), &sub)?;

        if !broker.trades.is_empty() {
            break;
        }

        if index == 0 {
            if is_limit {
                if !price.is_finite() || price <= 0.0 {
                    return Err(format!("Harga order pending tidak valid: {price}."));
                }
                if let Some(s) = sl {
                    if (price - s) * dir_f <= 0.0 {
                        return Err(format!(
                            "sl ({s}) harus berada di sisi rugi dari harga order pending {price}."
                        ));
                    }
                }
                if let Some(t) = tp {
                    if (t - price) * dir_f <= 0.0 {
                        return Err(format!(
                            "tp ({t}) harus berada di sisi untung dari harga order pending {price}."
                        ));
                    }
                }
                let placed_at = sub_bars.end[0];
                let expires_at = placed_at + EXPIRY * tf_secs * 1000;
                broker.apply_requests(&[PendingRequest::Place {
                    side: trade.side,
                    kind: PendingKind::Limit,
                    price,
                    sl,
                    tp,
                    risk: None,
                    target_r: None,
                    weight: None,
                    placed_at,
                    expires_at,
                }]);
            } else {
                pending_market = Some(MarketOrder {
                    side: match trade.side {
                        Side::Long => OrderSide::Long,
                        Side::Short => OrderSide::Short,
                    },
                    sl,
                    tp,
                    risk: None,
                    target_r: None,
                    weight: None,
                });
            }
        }

        if let Some(te) = time_exit_idx {
            if index == te {
                broker.apply_requests(&[PendingRequest::Cancel {
                    time: sub_bars.end[index],
                }]);
                pending_market = Some(MarketOrder {
                    side: OrderSide::Flat,
                    sl: None,
                    tp: None,
                    risk: None,
                    target_r: None,
                    weight: None,
                });
            }
        }

        if index > 0
            && broker.position.is_none()
            && broker.active.is_none()
            && pending_market.is_none()
        {
            break;
        }
    }

    if broker.trades.is_empty() {
        if broker.position.is_some() && count > 0 {
            let last_base_time = sub.time[sub.time.len() - 1];
            let last_close = sub_bars.close[count - 1];
            broker.exit_at_market(last_base_time, last_close, "end", None, &sub)?;
        }
        broker.finish_pending(None, "open_at_end", None, None);
    }

    if let Some(done) = broker.trades.first() {
        let same = (done.entry_price - trade.entry_price).abs() < 1e-9
            && (done.exit_price - trade.exit_price).abs() < 1e-9
            && done.exit_time == trade.exit_time;
        let unresolved = done.reason == "end" && (trade.reason == "sl" || trade.reason == "tp");
        return Ok(VariantCaseOutcome {
            trade_id: trade.id,
            original_pnl: trade.pnl,
            status: "filled",
            reason: None,
            entry_time: Some(done.entry_time),
            entry_price: Some(done.entry_price),
            exit_time: Some(done.exit_time),
            exit_price: Some(done.exit_price),
            exit_reason: Some(done.reason.to_string()),
            pnl: Some(done.pnl),
            unresolved: Some(unresolved),
            matches_original: Some(same),
        });
    }

    if !broker.skip_reasons.is_empty() {
        let mut keys: Vec<&str> = broker.skip_reasons.keys().copied().collect();
        keys.sort_unstable();
        return Ok(VariantCaseOutcome {
            trade_id: trade.id,
            original_pnl: trade.pnl,
            status: "skipped",
            reason: Some(keys[0].to_string()),
            entry_time: None,
            entry_price: None,
            exit_time: None,
            exit_price: None,
            exit_reason: None,
            pnl: None,
            unresolved: None,
            matches_original: None,
        });
    }

    let reason = broker
        .orders
        .first()
        .map(|o| o.reason.unwrap_or(o.status).to_string())
        .unwrap_or_else(|| "no_order".to_string());

    Ok(VariantCaseOutcome {
        trade_id: trade.id,
        original_pnl: trade.pnl,
        status: "not_filled",
        reason: Some(reason),
        entry_time: None,
        entry_price: None,
        exit_time: None,
        exit_price: None,
        exit_reason: None,
        pnl: None,
        unresolved: None,
        matches_original: None,
    })
}

/// Simulate all 5 entry variants for a chunk of trades in parallel (`rayon`), returning
/// `outcomes[trade_idx][variant_idx]` in exact original order.
#[allow(clippy::too_many_arguments)]
pub fn simulate_variants_chunk(
    base: &BaseBars<'_>,
    first: &[i64],
    base_cfg: &BrokerConfig,
    symbol: &str,
    timeframe: &str,
    day_tz: &str,
    day_hour: i32,
    limit_candle: usize,
    last_base: usize,
    chunk: &[VariantTradeWork],
) -> Result<Vec<[VariantCaseOutcome; 5]>, String> {
    let tf_secs = timeframe_seconds(timeframe)
        .ok_or_else(|| format!("Timeframe tidak dikenal: {timeframe}"))?;

    let run_trade = |trade: &VariantTradeWork| -> Result<[VariantCaseOutcome; 5], String> {
        let mut res: Vec<VariantCaseOutcome> = Vec::with_capacity(5);
        for &(_name, kind, delay, fraction) in &VARIANT_SPECS {
            res.push(simulate_one(
                base,
                first,
                base_cfg,
                symbol,
                timeframe,
                tf_secs,
                day_tz,
                day_hour,
                limit_candle,
                last_base,
                trade,
                kind == "limit",
                delay,
                fraction,
            )?);
        }
        Ok(res.try_into().unwrap())
    };

    if chunk.len() >= 4 {
        chunk.par_iter().map(run_trade).collect()
    } else {
        chunk.iter().map(run_trade).collect()
    }
}

pub fn variant_summary(cases: &[VariantCaseOutcome]) -> VariantSummary {
    let mut filled = 0usize;
    let mut not_filled = 0usize;
    let mut skipped = 0usize;
    let mut unresolved = 0usize;
    let mut matches_original = 0usize;
    let mut missed_winners = 0usize;
    let mut avoided_losers = 0usize;

    let mut orig_all = Vec::with_capacity(cases.len());
    let mut filled_pnls = Vec::new();
    let mut filled_orig = Vec::new();
    let mut missed_win_pnls = Vec::new();
    let mut avoided_loss_pnls = Vec::new();

    for c in cases {
        orig_all.push(c.original_pnl);
        match c.status {
            "filled" => {
                filled += 1;
                if let Some(p) = c.pnl {
                    filled_pnls.push(p);
                }
                filled_orig.push(c.original_pnl);
                if c.unresolved == Some(true) {
                    unresolved += 1;
                }
                if c.matches_original == Some(true) {
                    matches_original += 1;
                }
            }
            "not_filled" => {
                not_filled += 1;
                if c.original_pnl > 0.0 {
                    missed_winners += 1;
                    missed_win_pnls.push(c.original_pnl);
                } else if c.original_pnl < 0.0 {
                    avoided_losers += 1;
                    avoided_loss_pnls.push(c.original_pnl);
                }
            }
            "skipped" => {
                skipped += 1;
            }
            _ => {}
        }
    }

    let original_total = fsum(&orig_all);
    let variant_total = fsum(&filled_pnls);
    let filled_orig_total = fsum(&filled_orig);

    VariantSummary {
        trades: cases.len(),
        filled,
        not_filled,
        skipped,
        unresolved,
        matches_original,
        variant_total,
        original_total,
        delta_pnl: variant_total - original_total,
        filled_delta: variant_total - filled_orig_total,
        missed_winners,
        missed_winners_pnl: fsum(&missed_win_pnls),
        avoided_losers,
        avoided_losers_pnl: fsum(&avoided_loss_pnls),
        small_sample: cases.len() < MIN_SAMPLE,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn efficiency_and_cost_bridge_match_hand_calculations() {
        let trades = vec![
            EfficiencyTradeInput {
                direction: 1,
                entry_price: 100.0,
                exit_price: 103.0,
                mfe_price: Some(5.0),
                mae_price: Some(1.0),
                risk_price: Some(2.0),
                tp: Some(106.0),
                pnl: 3.0,
                intrabar_ambiguous: false,
            },
            EfficiencyTradeInput {
                direction: 1,
                entry_price: 100.0,
                exit_price: 98.0,
                mfe_price: Some(1.0),
                mae_price: Some(2.5),
                risk_price: Some(2.0),
                tp: Some(106.0),
                pnl: -2.0,
                intrabar_ambiguous: true,
            },
        ];
        let eff = efficiency(&trades);
        assert_eq!(eff.trades, 2);
        assert_eq!(eff.n_ambiguous, 1);
        assert!((eff.metrics[0].mean.unwrap() - (-0.7)).abs() < 1e-12);
        assert!((eff.win[0].mean.unwrap() - 0.6).abs() < 1e-12);
        assert!((eff.loss[0].mean.unwrap() - (-2.0)).abs() < 1e-12);

        let b = cost_bridge(&[
            BridgeTradeInput {
                pnl: 50.0,
                costs_total: 9.0,
                spread_cost: 5.0,
                slippage_cost: 2.0,
                commission: 2.0,
                swap: 0.0,
            },
            BridgeTradeInput {
                pnl: -30.0,
                costs_total: 12.0,
                spread_cost: 5.0,
                slippage_cost: 2.0,
                commission: 2.0,
                swap: -3.0,
            },
        ]);
        assert!((b.gross - 41.0).abs() < 1e-12);
        assert!((b.net - 20.0).abs() < 1e-12);
        assert_eq!(b.reconciliation, 0.0);
        assert!(b.reconciliation.is_sign_positive());
    }

    #[test]
    fn variants_baseline_delay_and_limit_match_expected_win() {
        let t0: i64 = 1_704_189_600_000;
        let quads: Vec<(f64, f64, f64, f64)> = vec![
            (100.0, 100.0, 100.0, 100.0),
            (100.0, 101.0, 99.5, 100.5),
            (101.0, 102.0, 100.5, 101.5),
            (101.5, 103.0, 101.0, 102.5),
            (102.5, 105.0, 102.0, 104.5),
            (104.5, 104.5, 104.5, 104.5),
        ];
        let mut open = Vec::new();
        let mut high = Vec::new();
        let mut low = Vec::new();
        let mut close = Vec::new();
        for &(o, h, l, c) in &quads {
            open.push(o);
            high.push(h);
            low.push(l);
            close.push(c);
        }
        for _ in 0..120 {
            open.push(104.5);
            high.push(104.5);
            low.push(104.5);
            close.push(104.5);
        }
        let n = open.len();
        let time: Vec<i64> = (0..n).map(|i| t0 + (i as i64) * 60_000).collect();
        let vol = vec![1.0; n];
        let first: Vec<i64> = (0..n).map(|i| i as i64).collect();
        let base = BaseBars {
            time: &time,
            open: &open,
            high: &high,
            low: &low,
            close: &close,
            volume: &vol,
        };
        let cfg = BrokerConfig {
            leverage: 0.0,
            lots: 1.0,
            contract_size: 1.0,
            ..BrokerConfig::default()
        };
        let work = VariantTradeWork {
            id: 1,
            side: Side::Long,
            direction: 1,
            entry_price: 100.0,
            exit_price: 104.0,
            exit_time: time[4],
            initial_sl: 98.0,
            tp: Some(104.0),
            risk_price: 2.0,
            lots: 1.0,
            pnl: 4.0,
            reason: "tp".to_string(),
            ci: 1,
            xi: 4,
        };
        let res = simulate_variants_chunk(
            &base,
            &first,
            &cfg,
            "XAUUSD",
            "M1",
            "America/New_York",
            17,
            n - 1,
            n,
            &[work],
        )
        .unwrap();
        let row = &res[0];
        // baseline
        assert_eq!(row[0].status, "filled");
        assert_eq!(row[0].matches_original, Some(true));
        assert!((row[0].pnl.unwrap() - 4.0).abs() < 1e-12);
        // delay_1
        assert!((row[1].pnl.unwrap() - 3.0).abs() < 1e-12);
        // delay_2
        assert!((row[2].pnl.unwrap() - 2.5).abs() < 1e-12);
        // limit_0.25R (99.5 touched on bar 1)
        assert_eq!(row[3].status, "filled");
        assert!((row[3].entry_price.unwrap() - 99.5).abs() < 1e-12);
        assert!((row[3].pnl.unwrap() - 4.5).abs() < 1e-12);
        // limit_0.5R (99.0 never touched)
        assert_eq!(row[4].status, "not_filled");
    }
}
