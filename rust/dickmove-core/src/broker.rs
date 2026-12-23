//! Event-driven single-position broker, M1 intrabar level checks, pending orders (F05/F09),
//! margin/stop-out, delta-resize, rollover swaps, and DIAGNOSIS 01 per-trade capture.
//! Mirrors `server/app/backtest.py` and `server/app/capture.py` (ENGINE_VERSION = "3").

use std::collections::HashMap;

use crate::aggregate::BaseBars;
use crate::instruments::{quote_to_account_rate, FxSeries, LOT_STEP};
use crate::time_tz::rollover_nights;

pub const CAPTURE_VERSION: i32 = 1;
const CAPTURE_EPSILON: f64 = 1e-9;

#[inline]
fn round2(x: f64) -> f64 {
    (x * 100.0).round_ties_even() / 100.0
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Side {
    Long,
    Short,
}

impl Side {
    #[inline]
    pub fn direction(self) -> f64 {
        match self {
            Side::Long => 1.0,
            Side::Short => -1.0,
        }
    }

    #[inline]
    pub fn direction_i32(self) -> i32 {
        match self {
            Side::Long => 1,
            Side::Short => -1,
        }
    }

    #[inline]
    pub fn as_str(self) -> &'static str {
        match self {
            Side::Long => "long",
            Side::Short => "short",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OrderSide {
    Long,
    Short,
    Flat,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PendingKind {
    Limit,
    Stop,
}

impl PendingKind {
    #[inline]
    pub fn as_str(self) -> &'static str {
        match self {
            PendingKind::Limit => "limit",
            PendingKind::Stop => "stop",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EntryMode {
    Open,
    Limit,
    Stop,
}

impl EntryMode {
    #[inline]
    pub fn as_str(self) -> &'static str {
        match self {
            EntryMode::Open => "open",
            EntryMode::Limit => "limit",
            EntryMode::Stop => "stop",
        }
    }
}

#[derive(Debug, Clone)]
pub struct MarketOrder {
    pub side: OrderSide,
    pub sl: Option<f64>,
    pub tp: Option<f64>,
    pub risk: Option<f64>,
    pub target_r: Option<f64>,
    pub weight: Option<f64>,
}

#[derive(Debug, Clone)]
pub enum PendingRequest {
    Cancel {
        time: i64,
    },
    Place {
        side: Side,
        kind: PendingKind,
        price: f64,
        sl: Option<f64>,
        tp: Option<f64>,
        risk: Option<f64>,
        target_r: Option<f64>,
        weight: Option<f64>,
        placed_at: i64,
        expires_at: i64,
    },
}

#[derive(Debug, Clone)]
pub struct Pending {
    pub id: usize,
    pub side: Side,
    pub kind: PendingKind,
    pub price: f64,
    pub sl: Option<f64>,
    pub tp: Option<f64>,
    pub risk: Option<f64>,
    pub target_r: Option<f64>,
    pub weight: Option<f64>,
    pub placed_at: i64,
    pub expires_at: i64,
}

#[derive(Debug, Clone)]
pub struct OrderRecord {
    pub id: usize,
    pub side: Side,
    pub kind: PendingKind,
    pub price: f64,
    pub sl: Option<f64>,
    pub tp: Option<f64>,
    pub risk: Option<f64>,
    pub target_r: Option<f64>,
    pub weight: Option<f64>,
    pub placed_at: i64,
    pub expires_at: i64,
    pub status: &'static str,
    pub status_time: Option<i64>,
    pub fill_price: Option<f64>,
    pub reason: Option<&'static str>,
}

#[derive(Debug, Clone)]
pub struct Position {
    pub side: Side,
    pub lots: f64,
    pub entry_time: i64,
    pub entry_price: f64,
    pub sl: Option<f64>,
    pub tp: Option<f64>,
    pub initial_sl: Option<f64>,
    pub stops: Vec<(i64, f64)>,
    pub entry_index: usize,
    pub margin: f64,
    pub swap: f64,
    // DIAGNOSIS 01 capture state
    pub id: usize,
    pub spread_paid: f64,
    pub slip_paid: f64,
    pub resized: bool,
    pub entry_mode: EntryMode,
}

#[derive(Debug, Clone)]
pub struct CaptureFields {
    pub id: usize,
    pub position_id: usize,
    pub direction: i32,
    pub entry_index: usize,
    pub exit_index: usize,
    pub risk_price: Option<f64>,
    pub risk_money: Option<f64>,
    pub spread_cost: f64,
    pub slippage_cost: f64,
    pub costs_total: f64,
    pub mfe_price: f64,
    pub mae_price: f64,
    pub mfe_r: Option<f64>,
    pub mae_r: Option<f64>,
    pub flags: Vec<&'static str>,
}

#[derive(Debug, Clone)]
pub struct TradeRecord {
    pub side: Side,
    pub lots: f64,
    pub entry_time: i64,
    pub entry_price: f64,
    pub exit_time: i64,
    pub exit_price: f64,
    pub sl: Option<f64>,
    pub tp: Option<f64>,
    pub reason: &'static str,
    pub commission: f64,
    pub swap: f64,
    pub pnl: f64,
    pub initial_sl: Option<f64>,
    pub stops: Vec<(i64, f64)>,
    pub r_multiple: Option<f64>,
    pub capture: Option<CaptureFields>,
}

#[derive(Debug, Clone)]
pub struct StopOutRecord {
    pub time: i64,
    pub side: Side,
    pub equity: f64,
    pub margin: f64,
    pub level: f64,
}

#[derive(Debug, Clone)]
pub struct BrokerConfig {
    pub spread: f64,
    pub slippage: f64,
    pub commission: f64,
    pub contract_size: f64,
    pub capital: f64,
    pub lots: f64,
    pub risk_percent: f64,
    pub leverage: f64,
    pub stop_out_level: f64,
    pub account_currency: String,
    pub fx_rate: f64,
    pub swap_long: f64,
    pub swap_short: f64,
    pub swap_triple_day: i32,
    pub capture_enabled: bool,
}

impl Default for BrokerConfig {
    fn default() -> Self {
        Self {
            spread: 0.0,
            slippage: 0.0,
            commission: 0.0,
            contract_size: 1.0,
            capital: 10000.0,
            lots: 1.0,
            risk_percent: 0.0,
            leverage: 30.0,
            stop_out_level: 0.5,
            account_currency: "USD".to_string(),
            fx_rate: 0.0,
            swap_long: 0.0,
            swap_short: 0.0,
            swap_triple_day: 2,
            capture_enabled: true,
        }
    }
}

/// Owned FX conversion series stored inside `Broker`.
#[derive(Debug, Clone)]
pub struct OwnedFxSeries {
    pub pair: String,
    pub times: Vec<i64>,
    pub closes: Vec<f64>,
}

impl OwnedFxSeries {
    fn as_ref(&self) -> FxSeries<'_> {
        FxSeries {
            pair: &self.pair,
            times: &self.times,
            closes: &self.closes,
        }
    }
}

/// DIAGNOSIS 01: `capture.exit_mode`
fn capture_exit_mode(
    reason: &str,
    side: Side,
    bar_open: f64,
    spread: f64,
    sl: Option<f64>,
    tp: Option<f64>,
    entry_mode: EntryMode,
    same_bar: bool,
) -> &'static str {
    if reason == "end" {
        return "bar";
    }
    if reason == "signal" || reason == "resize" {
        return "open";
    }
    if reason == "stop_out" || (same_bar && entry_mode != EntryMode::Open) {
        return "level";
    }
    let sign = side.direction();
    let shown = bar_open + if sign < 0.0 { spread } else { 0.0 };
    if (reason == "sl" || reason == "trail")
        && sl.map(|s| (shown - s) * sign <= 0.0).unwrap_or(false)
    {
        return "open";
    }
    if reason == "tp" && tp.map(|t| (shown - t) * sign >= 0.0).unwrap_or(false) {
        return "open";
    }
    "level"
}

/// DIAGNOSIS 01: `capture.excursions`
fn capture_excursions(
    side: Side,
    entry_price: f64,
    spread: f64,
    open: &[f64],
    high: &[f64],
    low: &[f64],
    exit_price: f64,
    reason: &str,
    entry_mode: EntryMode,
    sl: Option<f64>,
    tp: Option<f64>,
) -> (f64, f64, bool) {
    let count = open.len();
    let sign = side.direction();
    let mode = capture_exit_mode(
        reason,
        side,
        open[count - 1],
        spread,
        sl,
        tp,
        entry_mode,
        count == 1,
    );
    let move_exit = (exit_price - entry_price) * sign;
    let mut mfe = move_exit.max(0.0);
    let mut mae = (-move_exit).max(0.0);

    for i in 0..count {
        let fav_ok = !(i == 0 && entry_mode == EntryMode::Limit)
            && !(i + 1 == count && mode != "bar");
        let adv_ok = !(i == 0 && entry_mode == EntryMode::Stop)
            && !(i + 1 == count && mode != "bar");
        if fav_ok || adv_ok {
            let (best, worst) = if sign > 0.0 {
                (high[i] - entry_price, entry_price - low[i])
            } else {
                (entry_price - (low[i] + spread), (high[i] + spread) - entry_price)
            };
            if fav_ok && best > mfe {
                mfe = best;
            }
            if adv_ok && worst > mae {
                mae = worst;
            }
        }
    }

    let mut ambiguous = false;
    // Check entry_mode unknown side on index 0
    if entry_mode == EntryMode::Limit {
        let best0 = if sign > 0.0 {
            high[0] - entry_price
        } else {
            entry_price - (low[0] + spread)
        };
        if best0 > mfe + CAPTURE_EPSILON {
            ambiguous = true;
        }
    } else if entry_mode == EntryMode::Stop {
        let worst0 = if sign > 0.0 {
            entry_price - low[0]
        } else {
            (high[0] + spread) - entry_price
        };
        if worst0 > mae + CAPTURE_EPSILON {
            ambiguous = true;
        }
    }
    // Check exit_mode == "level" unknown side on last bar
    if !ambiguous && mode == "level" {
        let last = count - 1;
        if reason == "tp" {
            let worst_last = if sign > 0.0 {
                entry_price - low[last]
            } else {
                (high[last] + spread) - entry_price
            };
            if worst_last > mae + CAPTURE_EPSILON {
                ambiguous = true;
            }
        } else {
            let best_last = if sign > 0.0 {
                high[last] - entry_price
            } else {
                entry_price - (low[last] + spread)
            };
            if best_last > mfe + CAPTURE_EPSILON {
                ambiguous = true;
            }
        }
    }
    (mfe, mae, ambiguous)
}

pub struct Broker {
    pub config: BrokerConfig,
    pub symbol: String,
    pub fx_series: Option<OwnedFxSeries>,
    pub nights: Option<Vec<i64>>,
    pub balance: f64,
    pub position: Option<Position>,
    pub trades: Vec<TradeRecord>,
    pub skipped: usize,
    pub skip_reasons: HashMap<&'static str, usize>,
    pub fixed: usize,
    pub stop_outs: Vec<StopOutRecord>,
    pub swap_total: f64,
    pub resizes: usize,
    pub index: usize,
    pub orders: Vec<OrderRecord>,
    pub active: Option<Pending>,
    pub positions_seq: usize,
    pub slip: f64,
    pub position_dirty: bool,
    pub pending_dirty: bool,
}

impl Broker {
    pub fn new(
        config: BrokerConfig,
        symbol: String,
        fx_series: Option<OwnedFxSeries>,
        base_times: &[i64],
        day_tz: &str,
        day_hour: i32,
    ) -> Result<Self, String> {
        let has_swaps = config.swap_long != 0.0 || config.swap_short != 0.0;
        let nights = if has_swaps {
            Some(rollover_nights(
                base_times,
                day_tz,
                day_hour,
                config.swap_triple_day,
            )?)
        } else {
            None
        };
        let broker = Self {
            balance: config.capital,
            config,
            symbol,
            fx_series,
            nights,
            position: None,
            trades: Vec::new(),
            skipped: 0,
            skip_reasons: HashMap::new(),
            fixed: 0,
            stop_outs: Vec::new(),
            swap_total: 0.0,
            resizes: 0,
            index: 0,
            orders: Vec::new(),
            active: None,
            positions_seq: 0,
            slip: 0.0,
            position_dirty: true,
            pending_dirty: true,
        };
        if let Some(&t0) = base_times.first() {
            broker.rate(1.0, Some(t0))?; // fail closed before running
        }
        Ok(broker)
    }

    #[inline]
    fn skip(&mut self, reason: &'static str) {
        self.skipped += 1;
        *self.skip_reasons.entry(reason).or_insert(0) += 1;
    }

    #[inline]
    pub fn rate(&self, price: f64, time: Option<i64>) -> Result<f64, String> {
        let fx_ref = self.fx_series.as_ref().map(|s| s.as_ref());
        quote_to_account_rate(
            &self.symbol,
            &self.config.account_currency,
            Some(price),
            time,
            Some(self.config.fx_rate),
            fx_ref.as_ref(),
        )
    }

    #[inline]
    fn value(&self, lots: f64, move_px: f64, price: f64, time: Option<i64>) -> Result<f64, String> {
        Ok(move_px * lots * self.config.contract_size * self.rate(price, time)?)
    }

    #[inline]
    fn margin_for(&self, lots: f64, price: f64, time: Option<i64>) -> Result<f64, String> {
        if self.config.leverage <= 0.0 {
            return Ok(0.0);
        }
        Ok(lots * self.config.contract_size * price * self.rate(price, time)?
            / self.config.leverage)
    }

    #[inline]
    pub fn unrealized(&self, bid: f64) -> Result<f64, String> {
        let Some(pos) = &self.position else {
            return Ok(0.0);
        };
        let price = if pos.side == Side::Long {
            bid
        } else {
            bid + self.config.spread
        };
        self.value(
            pos.lots,
            (price - pos.entry_price) * pos.side.direction(),
            price,
            None,
        )
    }

    pub fn move_stop(&mut self, now: i64, price: f64) {
        if let Some(pos) = &mut self.position {
            if pos.sl != Some(price) {
                pos.sl = Some(price);
                pos.stops.push((now, price));
                self.position_dirty = true;
            }
        }
    }

    fn rollover(&mut self, index: usize) {
        let (Some(nights), Some(pos)) = (&self.nights, &mut self.position) else {
            return;
        };
        if pos.entry_index >= index {
            return;
        }
        let n = nights[index];
        if n == 0 {
            return;
        }
        let rate = if pos.side == Side::Long {
            self.config.swap_long
        } else {
            self.config.swap_short
        };
        let swap = pos.lots * rate * (n as f64);
        pos.swap += swap;
        self.balance += swap;
        self.swap_total += swap;
        self.position_dirty = true;
    }

    fn exit(
        &mut self,
        time: i64,
        price: f64,
        reason: &'static str,
        lots: Option<f64>,
        friction: Option<(f64, f64)>,
        base: &BaseBars<'_>,
    ) -> Result<(), String> {
        let pos = self.position.as_ref().expect("exit without position");
        let closed = match lots {
            Some(l) if l < pos.lots - 1e-9 => l,
            _ => pos.lots,
        };
        let whole = closed == pos.lots;
        let dir = pos.side.direction();
        let commission = self.config.commission * closed;
        let gross = self.value(closed, (price - pos.entry_price) * dir, price, Some(time))?;
        let swap = if whole {
            pos.swap
        } else {
            pos.swap * closed / pos.lots
        };
        self.balance += gross - commission;
        let risked = pos.initial_sl.map(|s| (pos.entry_price - s) * dir);
        let r_multiple = risked.and_then(|r| {
            if r > 0.0 {
                Some((price - pos.entry_price) * dir / r)
            } else {
                None
            }
        });
        let final_reason = if reason == "sl" && !pos.stops.is_empty() {
            "trail"
        } else {
            reason
        };

        let capture = if self.config.capture_enabled {
            let unit = closed * self.config.contract_size;
            let share = if whole { 1.0 } else { closed / pos.lots };
            let (spread_units, slip_units) = friction.unwrap_or((0.0, 0.0));
            let exit_rate = self.rate(price, Some(time))?;
            let spread_cost = pos.spread_paid * share + spread_units * unit * exit_rate;
            let slippage_cost = pos.slip_paid * share + slip_units * unit * exit_rate;
            let risk = risked.and_then(|r| if r > 0.0 { Some(r) } else { None });
            let mut flags = Vec::new();
            if risk.is_none() {
                flags.push("no_risk");
            }
            let first = pos.entry_index;
            let last = first
                .max(base.time.partition_point(|&t| t < time))
                .min(base.time.len() - 1);
            let (mfe, mae, ambiguous) = capture_excursions(
                pos.side,
                pos.entry_price,
                self.config.spread,
                &base.open[first..=last],
                &base.high[first..=last],
                &base.low[first..=last],
                price,
                final_reason,
                pos.entry_mode,
                pos.sl,
                pos.tp,
            );
            if ambiguous {
                flags.push("intrabar_ambiguous");
            }
            if pos.resized {
                flags.push("resized");
            }
            if !whole {
                flags.push("partial_exit");
            }
            let risk_money = match risk {
                Some(r) => Some(r * unit * self.rate(pos.entry_price, Some(pos.entry_time))?),
                None => None,
            };
            Some(CaptureFields {
                id: self.trades.len() + 1,
                position_id: pos.id,
                direction: pos.side.direction_i32(),
                entry_index: first,
                exit_index: last,
                risk_price: risk,
                risk_money,
                spread_cost,
                slippage_cost,
                costs_total: spread_cost + slippage_cost + commission - swap,
                mfe_price: mfe,
                mae_price: mae,
                mfe_r: risk.map(|r| mfe / r),
                mae_r: risk.map(|r| mae / r),
                flags,
            })
        } else {
            None
        };

        let trade = TradeRecord {
            side: pos.side,
            lots: closed,
            entry_time: pos.entry_time,
            entry_price: pos.entry_price,
            exit_time: time,
            exit_price: price,
            sl: pos.sl,
            tp: pos.tp,
            reason: final_reason,
            commission,
            swap,
            pnl: gross - commission + swap,
            initial_sl: pos.initial_sl,
            stops: pos.stops.clone(),
            r_multiple,
            capture,
        };
        self.trades.push(trade);
        if whole {
            self.position = None;
        } else {
            let pos = self.position.as_mut().unwrap();
            pos.margin *= (pos.lots - closed) / pos.lots;
            pos.swap -= swap;
            pos.lots = round2(pos.lots - closed);
        }
        self.position_dirty = true;
        Ok(())
    }

    pub fn exit_at_market(
        &mut self,
        time: i64,
        bid: f64,
        reason: &'static str,
        lots: Option<f64>,
        base: &BaseBars<'_>,
    ) -> Result<(), String> {
        let is_long = self.position.as_ref().unwrap().side == Side::Long;
        let slip = self.config.slippage;
        let price = if is_long {
            bid - slip
        } else {
            bid + self.config.spread + slip
        };
        let friction = (if is_long { 0.0 } else { self.config.spread }, slip);
        self.exit(time, price, reason, lots, Some(friction), base)
    }

    fn weighted(&self, price: f64, weight: f64, equity: f64, time: Option<i64>) -> Result<f64, String> {
        let raw = equity.max(0.0) * weight.abs()
            / (price * self.config.contract_size * self.rate(price, time)?);
        Ok(round2((raw / LOT_STEP + 1e-9).floor() * LOT_STEP))
    }

    fn size(
        &mut self,
        side: Side,
        price: f64,
        sl: Option<f64>,
        risk: Option<f64>,
        time: Option<i64>,
    ) -> Result<f64, String> {
        let r = risk.unwrap_or(self.config.risk_percent);
        if r == 0.0 {
            return Ok(self.config.lots);
        }
        let Some(sl_val) = sl else {
            self.fixed += 1;
            return Ok(self.config.lots);
        };
        let distance = if side == Side::Long {
            price - sl_val
        } else {
            sl_val - price
        };
        if distance <= 0.0 {
            return Ok(0.0);
        }
        let raw = self.balance * r / 100.0
            / (distance * self.config.contract_size * self.rate(price, time)?);
        Ok(round2((raw / LOT_STEP + 1e-9).floor() * LOT_STEP))
    }

    fn resize(
        &mut self,
        price: f64,
        bid: f64,
        time: i64,
        sl: Option<f64>,
        tp: Option<f64>,
        weight: f64,
        base: &BaseBars<'_>,
    ) -> Result<(), String> {
        let cur_lots = self.position.as_ref().unwrap().lots;
        let eq = self.balance + self.unrealized(bid)?;
        let lots = self.weighted(price, weight, eq, Some(time))?;
        if lots == cur_lots {
            return Ok(());
        }
        self.resizes += 1;
        self.position.as_mut().unwrap().resized = true;
        if lots <= 0.0 {
            self.exit_at_market(time, bid, "resize", None, base)?;
            self.skip("zero_size");
            return Ok(());
        }
        let delta = round2(lots - cur_lots);
        if delta < 0.0 {
            self.exit_at_market(time, bid, "resize", Some(-delta), base)?;
        } else {
            let equity = self.balance + self.unrealized(bid)?;
            let margin = self.margin_for(delta, price, Some(time))?;
            let pos_margin = self.position.as_ref().unwrap().margin;
            if equity <= 0.0 {
                self.skip("insolvent");
                return Ok(());
            }
            if margin > equity - pos_margin {
                self.skip("insufficient_margin");
                return Ok(());
            }
            let rate = if self.config.capture_enabled {
                self.rate(price, Some(time))?
            } else {
                0.0
            };
            let pos = self.position.as_mut().unwrap();
            if self.config.capture_enabled {
                let unit = delta * self.config.contract_size * rate;
                pos.spread_paid +=
                    (if pos.side == Side::Long { self.config.spread } else { 0.0 }) * unit;
                pos.slip_paid += self.slip * unit;
            }
            pos.entry_price = (pos.entry_price * pos.lots + price * delta) / (pos.lots + delta);
            pos.lots = round2(pos.lots + delta);
            pos.margin += margin;
            self.position_dirty = true;
        }
        if let Some(pos) = &mut self.position {
            if let Some(s) = sl {
                if pos.sl != Some(s) {
                    pos.sl = Some(s);
                    pos.stops.push((time, s));
                    self.position_dirty = true;
                }
            }
            if let Some(t) = tp {
                pos.tp = Some(t);
                self.position_dirty = true;
            }
        }
        Ok(())
    }

    fn execute(
        &mut self,
        order: &MarketOrder,
        time: i64,
        bid: f64,
        slippage_override: Option<f64>,
        base: &BaseBars<'_>,
    ) -> Result<&'static str, String> {
        let slip = slippage_override.unwrap_or(self.config.slippage);
        let price = if order.side == OrderSide::Long {
            bid + self.config.spread + slip
        } else {
            bid - slip
        };
        self.slip = slip;

        if let Some(pos) = &self.position {
            let same_side = match (pos.side, order.side) {
                (Side::Long, OrderSide::Long) | (Side::Short, OrderSide::Short) => true,
                _ => false,
            };
            if !same_side {
                self.exit_at_market(time, bid, "signal", None, base)?;
            }
        }
        let side = match order.side {
            OrderSide::Flat => return Ok("flat"),
            OrderSide::Long => Side::Long,
            OrderSide::Short => Side::Short,
        };
        let sl = order.sl;
        let mut tp = order.tp;
        let dir = side.direction();
        if let Some(s) = sl {
            if (price - s) * dir <= 0.0 {
                self.skip("breached_sl");
                return Ok("breached_sl");
            }
        }
        if let (Some(tr), Some(s)) = (order.target_r, sl) {
            if tr != 0.0 {
                tp = Some(price + tr * (price - s));
            }
        }
        if self.position.is_some() {
            if let Some(w) = order.weight {
                self.resize(price, bid, time, sl, tp, w, base)?;
                return Ok("resized");
            }
            return Ok("position_open");
        }
        let lots = if let Some(w) = order.weight {
            self.weighted(price, w, self.balance, Some(time))?
        } else {
            self.size(side, price, sl, order.risk, Some(time))?
        };
        if lots <= 0.0 {
            self.skip("zero_size");
            return Ok("zero_size");
        }
        if self.balance <= 0.0 {
            self.skip("insolvent");
            return Ok("insolvent");
        }
        let margin = self.margin_for(lots, price, Some(time))?;
        if margin > self.balance {
            self.skip("insufficient_margin");
            return Ok("insufficient_margin");
        }
        let mut pos = Position {
            side,
            lots,
            entry_time: time,
            entry_price: price,
            sl,
            tp,
            initial_sl: sl,
            stops: Vec::new(),
            entry_index: self.index,
            margin,
            swap: 0.0,
            id: 0,
            spread_paid: 0.0,
            slip_paid: 0.0,
            resized: false,
            entry_mode: EntryMode::Open,
        };
        if self.config.capture_enabled {
            self.positions_seq += 1;
            pos.id = self.positions_seq;
            let unit = lots * self.config.contract_size * self.rate(price, Some(time))?;
            pos.spread_paid =
                (if side == Side::Long { self.config.spread } else { 0.0 }) * unit;
            pos.slip_paid = slip * unit;
        }
        self.position = Some(pos);
        self.position_dirty = true;
        Ok("filled")
    }

    fn stopped_out(&mut self, time: i64, mark: f64, base: &BaseBars<'_>) -> Result<bool, String> {
        let pos = self.position.as_ref().unwrap();
        if self.config.stop_out_level <= 0.0 || self.config.leverage <= 0.0 || pos.margin <= 0.0 {
            return Ok(false);
        }
        let dir = pos.side.direction();
        let equity =
            self.balance + self.value(pos.lots, (mark - pos.entry_price) * dir, mark, Some(time))?;
        let level = equity / pos.margin;
        if level > self.config.stop_out_level {
            return Ok(false);
        }
        let spread = if pos.side == Side::Long {
            0.0
        } else {
            self.config.spread
        };
        self.stop_outs.push(StopOutRecord {
            time,
            side: pos.side,
            equity,
            margin: pos.margin,
            level,
        });
        let slip = self.config.slippage;
        self.exit(
            time,
            mark - dir * slip,
            "stop_out",
            None,
            Some((spread, slip)),
            base,
        )?;
        Ok(true)
    }

    fn check_levels(
        &mut self,
        time: i64,
        open_raw: f64,
        high: f64,
        low: f64,
        allow_target: bool,
        base: &BaseBars<'_>,
    ) -> Result<(), String> {
        let pos = self.position.as_ref().unwrap();
        let sl = pos.sl;
        let tp = if allow_target { pos.tp } else { None };
        let slip = self.config.slippage;
        let spread = if pos.side == Side::Long {
            0.0
        } else {
            self.config.spread
        };
        let sign = pos.side.direction();
        let open_ = open_raw + spread;
        let worst = (if sign > 0.0 { low } else { high }) + spread;
        let best = (if sign > 0.0 { high } else { low }) + spread;

        if let Some(s) = sl {
            if (open_ - s) * sign <= 0.0 {
                return self.exit(time, open_ - sign * slip, "sl", None, Some((spread, slip)), base);
            }
        }
        if let Some(t) = tp {
            if (open_ - t) * sign >= 0.0 {
                return self.exit(time, open_, "tp", None, Some((spread, 0.0)), base);
            }
        }
        let mark = match sl {
            Some(s) if (worst - s) * sign <= 0.0 => s,
            _ => worst,
        };
        if self.stopped_out(time, mark, base)? {
            return Ok(());
        }
        if let Some(s) = sl {
            if (worst - s) * sign <= 0.0 {
                return self.exit(time, s - sign * slip, "sl", None, Some((spread, slip)), base);
            }
        }
        if let Some(t) = tp {
            if (best - t) * sign >= 0.0 {
                return self.exit(time, t, "tp", None, Some((spread, 0.0)), base);
            }
        }
        Ok(())
    }

    pub fn finish_pending(
        &mut self,
        time: Option<i64>,
        status: &'static str,
        reason: Option<&'static str>,
        fill_price: Option<f64>,
    ) {
        let Some(pending) = self.active.take() else {
            return;
        };
        let rec = &mut self.orders[pending.id];
        rec.status = status;
        rec.status_time = time;
        rec.reason = reason;
        rec.fill_price = fill_price;
        self.pending_dirty = true;
    }

    pub fn apply_requests(&mut self, requests: &[PendingRequest]) {
        for req in requests {
            match req {
                PendingRequest::Cancel { time } => {
                    self.finish_pending(Some(*time), "cancelled", Some("cancelled"), None);
                }
                PendingRequest::Place {
                    side,
                    kind,
                    price,
                    sl,
                    tp,
                    risk,
                    target_r,
                    weight,
                    placed_at,
                    expires_at,
                } => {
                    self.finish_pending(Some(*placed_at), "cancelled", Some("replaced"), None);
                    let id = self.orders.len();
                    self.orders.push(OrderRecord {
                        id,
                        side: *side,
                        kind: *kind,
                        price: *price,
                        sl: *sl,
                        tp: *tp,
                        risk: *risk,
                        target_r: *target_r,
                        weight: *weight,
                        placed_at: *placed_at,
                        expires_at: *expires_at,
                        status: "open",
                        status_time: None,
                        fill_price: None,
                        reason: None,
                    });
                    self.active = Some(Pending {
                        id,
                        side: *side,
                        kind: *kind,
                        price: *price,
                        sl: *sl,
                        tp: *tp,
                        risk: *risk,
                        target_r: *target_r,
                        weight: *weight,
                        placed_at: *placed_at,
                        expires_at: *expires_at,
                    });
                    self.pending_dirty = true;
                }
            }
        }
    }

    fn pending_bar(
        &mut self,
        time: i64,
        open_: f64,
        high: f64,
        low: f64,
        base: &BaseBars<'_>,
    ) -> Result<bool, String> {
        let pending = self.active.clone().unwrap();
        if time >= pending.expires_at {
            self.finish_pending(Some(pending.expires_at), "expired", Some("expired"), None);
            return Ok(false);
        }
        let is_long = pending.side == Side::Long;
        let level = pending.price - if is_long { self.config.spread } else { 0.0 };
        let (touched, gap, fill) = match pending.kind {
            PendingKind::Limit => {
                if is_long {
                    (low <= level, open_ <= level, open_.min(level))
                } else {
                    (high >= level, open_ >= level, open_.max(level))
                }
            }
            PendingKind::Stop => {
                if is_long {
                    (high >= level, open_ >= level, open_.max(level))
                } else {
                    (low <= level, open_ <= level, open_.min(level))
                }
            }
        };
        if !touched {
            return Ok(false);
        }
        let order = MarketOrder {
            side: match pending.side {
                Side::Long => OrderSide::Long,
                Side::Short => OrderSide::Short,
            },
            sl: pending.sl,
            tp: pending.tp,
            risk: pending.risk,
            target_r: pending.target_r,
            weight: pending.weight,
        };
        let slip_override = match pending.kind {
            PendingKind::Limit => Some(0.0),
            PendingKind::Stop => None,
        };
        let outcome = self.execute(&order, time, fill, slip_override, base)?;
        if outcome == "position_open" {
            self.skip(outcome);
        }
        if outcome == "filled" || outcome == "resized" {
            let fp = if outcome == "filled" {
                self.position.as_ref().unwrap().entry_price
            } else {
                fill
            };
            self.finish_pending(Some(time), "filled", None, Some(fp));
            if outcome == "filled" {
                if let Some(pos) = &mut self.position {
                    pos.entry_mode = if gap {
                        EntryMode::Open
                    } else {
                        match pending.kind {
                            PendingKind::Limit => EntryMode::Limit,
                            PendingKind::Stop => EntryMode::Stop,
                        }
                    };
                }
            }
            if self.position.is_some() {
                self.check_levels(time, if gap { open_ } else { fill }, high, low, gap, base)?;
            }
        } else {
            self.finish_pending(Some(time), "rejected", Some(outcome), None);
        }
        Ok(true)
    }

    /// Execute one strategy candle's M1 span `[start..end)` completely in pure Rust.
    pub fn step_bar(
        &mut self,
        start: usize,
        end: usize,
        close: f64,
        market_order: Option<&MarketOrder>,
        base: &BaseBars<'_>,
    ) -> Result<(f64, f64, Option<(&'static str, f64)>), String> {
        let mut executed = None;
        let margined = self.config.stop_out_level > 0.0 && self.config.leverage > 0.0;
        self.index = start;
        self.rollover(start);
        if let Some(order) = market_order {
            let outcome = self.execute(order, base.time[start], base.open[start], None, base)?;
            let price = match (&self.position, outcome) {
                (Some(position), "filled") => position.entry_price,
                _ => f64::NAN,
            };
            executed = Some((outcome, price));
        }
        let waiting = self.active.is_some();
        let need_inner = waiting
            || self
                .position
                .as_ref()
                .map(|p| margined || p.sl.is_some() || p.tp.is_some())
                .unwrap_or(false);
        if need_inner {
            for i in start..end {
                if i > start {
                    self.rollover(i);
                }
                self.index = i;
                let (t, o, h, l) = (base.time[i], base.open[i], base.high[i], base.low[i]);
                if self.position.is_some() {
                    self.check_levels(t, o, h, l, true, base)?;
                }
                if self.active.is_some() {
                    self.pending_bar(t, o, h, l, base)?;
                } else if self.position.is_none() {
                    break;
                }
            }
        } else if self.position.is_some() && self.nights.is_some() {
            for i in (start + 1)..end {
                self.rollover(i);
            }
        }
        let equity = self.balance + self.unrealized(close)?;
        Ok((self.balance, equity, executed))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::time_tz::MINUTE_MS;

    #[test]
    fn broker_executes_market_order_and_hits_sl_before_tp() {
        let t0 = 1704189600000_i64;
        let time = [t0, t0 + MINUTE_MS, t0 + 2 * MINUTE_MS];
        let open = [100.0, 100.0, 100.0];
        let high = [101.0, 105.0, 101.0]; // hits both TP (104) and SL (98) in bar 1
        let low = [99.0, 97.0, 99.0];
        let close = [100.0, 100.0, 100.0];
        let volume = [1.0, 1.0, 1.0];
        let base = BaseBars {
            time: &time,
            open: &open,
            high: &high,
            low: &low,
            close: &close,
            volume: &volume,
        };
        let cfg = BrokerConfig {
            capital: 10000.0,
            lots: 1.0,
            contract_size: 1.0,
            leverage: 0.0,
            stop_out_level: 0.0,
            capture_enabled: true,
            ..Default::default()
        };
        let mut broker = Broker::new(cfg, "".into(), None, &time, "America/New_York", 17).unwrap();
        let order = MarketOrder {
            side: OrderSide::Long,
            sl: Some(98.0),
            tp: Some(104.0),
            risk: None,
            target_r: None,
            weight: None,
        };
        broker.step_bar(1, 2, close[1], Some(&order), &base).unwrap();
        assert!(broker.position.is_none());
        assert_eq!(broker.trades.len(), 1);
        assert_eq!(broker.trades[0].reason, "sl");
        assert_eq!(broker.trades[0].exit_price, 98.0);
        let cap = broker.trades[0].capture.as_ref().unwrap();
        assert!(cap.flags.contains(&"intrabar_ambiguous"));
    }
}
