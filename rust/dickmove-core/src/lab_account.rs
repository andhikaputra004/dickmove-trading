//! Q10 shared account. Twin of `server/app/lab/account.py` (same order of operations, so the same floats).

pub const SIGNAL: u8 = 0;
pub const SL: u8 = 1;
pub const TP: u8 = 2;
pub const STOP_OUT: u8 = 3;
pub const END: u8 = 4;

pub const BREACHED_SL: u8 = 0;
pub const ZERO_SIZE: u8 = 1;
pub const INSOLVENT: u8 = 2;
pub const INSUFFICIENT_MARGIN: u8 = 3;
pub const SCALED: u8 = 4;
pub const POSITION_OPEN: u8 = 5;

const LOT_STEP: f64 = 0.01;

pub struct Intent {
    pub at: usize,
    pub exit: bool,
    pub direction: i64,
    pub stop: f64,
    pub target_r: f64,
    pub tag: i64,
}

pub struct Sleeve<'a> {
    pub time: &'a [i64],
    pub open: &'a [f64],
    pub high: &'a [f64],
    pub low: &'a [f64],
    pub close: &'a [f64],
    pub nights: &'a [i64],
    pub spread: f64,
    pub slippage: f64,
    pub commission: f64,
    pub swap_long: f64,
    pub swap_short: f64,
    pub contract_size: f64,
    pub leverage: f64,
    pub lots: f64,
    pub rate: f64,
    pub weight: f64,
    pub inverse: bool,
    /// Sorted by `at`.
    pub intents: Vec<Intent>,
}

#[derive(Clone, Copy)]
pub struct Account {
    pub capital: f64,
    pub stop_out_level: f64,
    pub risk: bool,
    pub risk_percent: f64,
}

pub struct Trade {
    pub symbol: usize,
    pub side: i64,
    pub lots: f64,
    pub entry_time: i64,
    pub entry_price: f64,
    pub exit_time: i64,
    pub exit_price: f64,
    pub commission: f64,
    pub swap: f64,
    pub pnl: f64,
    pub reason: u8,
    pub tag: i64,
    pub entry_notional: f64,
    pub exit_notional: f64,
}

pub struct Event {
    pub symbol: usize,
    pub time: i64,
    pub wanted: f64,
    pub lots: f64,
    pub reason: u8,
}

pub struct Day {
    pub day: i64,
    pub equity_close: f64,
    pub margin: f64,
    pub min_level: Option<f64>,
    pub contribution: Vec<f64>,
    pub notional: Vec<f64>,
}

#[derive(Default)]
pub struct Output {
    pub trades: Vec<Trade>,
    pub events: Vec<Event>,
    pub days: Vec<Day>,
}

#[derive(Clone, Copy)]
struct Position {
    side: i64,
    lots: f64,
    entry_time: i64,
    entry: f64,
    sl: f64,
    tp: Option<f64>,
    margin: f64,
    swap: f64,
    entry_index: usize,
    tag: i64,
}

fn lots_down(raw: f64) -> f64 {
    let steps = (raw / LOT_STEP + 1e-9).floor() * LOT_STEP;
    (steps * 100.0).round_ties_even() / 100.0
}

struct State<'a, 'b> {
    sleeves: &'b [Sleeve<'a>],
    balance: f64,
    positions: Vec<Option<Position>>,
    realized: Vec<f64>,
    last: Vec<f64>,
    out: Output,
    lowest: Option<f64>,
}

impl State<'_, '_> {
    fn rate(&self, j: usize, price: f64) -> f64 {
        let s = &self.sleeves[j];
        if s.inverse {
            1.0 / price
        } else {
            s.rate
        }
    }

    fn value(&self, j: usize, lots: f64, mv: f64, price: f64) -> f64 {
        mv * lots * self.sleeves[j].contract_size * self.rate(j, price)
    }

    fn mark_price(&self, j: usize, p: &Position, bid: f64) -> f64 {
        if p.side == 1 {
            bid
        } else {
            bid + self.sleeves[j].spread
        }
    }

    fn unrealized(&self, j: usize, p: &Position, bid: f64) -> f64 {
        let price = self.mark_price(j, p, bid);
        self.value(j, p.lots, (price - p.entry) * p.side as f64, price)
    }

    fn used_margin(&self) -> f64 {
        self.positions
            .iter()
            .flatten()
            .fold(0.0, |total, p| total + p.margin)
    }

    fn close(&mut self, j: usize, time: i64, price: f64, reason: u8) {
        let Some(p) = self.positions[j] else { return };
        let s = &self.sleeves[j];
        let commission = s.commission * p.lots;
        let gross = self.value(j, p.lots, (price - p.entry) * p.side as f64, price);
        self.balance += gross - commission;
        let pnl = gross - commission + p.swap;
        self.realized[j] += pnl;
        self.out.trades.push(Trade {
            symbol: j,
            side: p.side,
            lots: p.lots,
            entry_time: p.entry_time,
            entry_price: p.entry,
            exit_time: time,
            exit_price: price,
            commission,
            swap: p.swap,
            pnl,
            reason,
            tag: p.tag,
            entry_notional: p.lots * s.contract_size * p.entry * self.rate(j, p.entry),
            exit_notional: p.lots * s.contract_size * price * self.rate(j, price),
        });
        self.positions[j] = None;
    }

    fn market_exit(&mut self, j: usize, time: i64, bid: f64, reason: u8) {
        let Some(p) = self.positions[j] else { return };
        let s = &self.sleeves[j];
        let price = if p.side == 1 {
            bid - s.slippage
        } else {
            bid + s.spread + s.slippage
        };
        self.close(j, time, price, reason);
    }

    fn record(&mut self, day: i64) {
        let n = self.sleeves.len();
        let (mut contribution, mut notional) = (Vec::with_capacity(n), Vec::with_capacity(n));
        let mut equity = self.balance;
        for j in 0..n {
            let (mut open_part, mut notion) = (0.0, 0.0);
            if let Some(p) = self.positions[j] {
                let floating = self.unrealized(j, &p, self.last[j]);
                equity += floating;
                open_part = floating + p.swap;
                let price = self.mark_price(j, &p, self.last[j]);
                notion = p.lots * self.sleeves[j].contract_size * price * self.rate(j, price);
            }
            contribution.push(self.realized[j] + open_part);
            notional.push(notion);
        }
        let margin = self.used_margin();
        self.out.days.push(Day {
            day,
            equity_close: equity,
            margin,
            min_level: self.lowest.take(),
            contribution,
            notional,
        });
    }
}

/// `sleeves` sorted by symbol; `times` the sorted union of their minutes; `days[k]` the trading day of `times[k]`.
pub fn simulate(sleeves: &[Sleeve], times: &[i64], days: &[i64], account: Account) -> Output {
    let n = sleeves.len();
    let mut state = State {
        sleeves,
        balance: account.capital,
        positions: vec![None; n],
        realized: vec![0.0; n],
        last: vec![f64::NAN; n],
        out: Output::default(),
        lowest: None,
    };
    let mut cursor = vec![0usize; n]; // next bar of each market
    let mut next_intent = vec![0usize; n];
    let total = times.len();
    for k in 0..total {
        let time = times[k];
        let mut here: Vec<(usize, usize)> = Vec::with_capacity(n);
        for j in 0..n {
            if cursor[j] < sleeves[j].time.len() && sleeves[j].time[cursor[j]] == time {
                here.push((j, cursor[j]));
                cursor[j] += 1;
            }
        }
        for &(j, i) in &here {
            let s = &sleeves[j];
            if let Some(p) = state.positions[j].as_mut() {
                if p.entry_index < i && s.nights[i] != 0 {
                    let rate = if p.side == 1 {
                        s.swap_long
                    } else {
                        s.swap_short
                    };
                    let swap = p.lots * rate * s.nights[i] as f64;
                    p.swap += swap;
                    state.balance += swap;
                }
            }
        }
        let mut wanted: Vec<(usize, usize)> = Vec::new(); // market, intent
        for &(j, i) in &here {
            let intents = &sleeves[j].intents;
            while next_intent[j] < intents.len() && intents[next_intent[j]].at <= i {
                let index = next_intent[j];
                next_intent[j] += 1;
                if intents[index].at != i {
                    continue;
                }
                if intents[index].exit {
                    state.market_exit(j, time, sleeves[j].open[i], SIGNAL);
                } else {
                    wanted.push((j, index));
                }
            }
        }
        let mut opening = vec![f64::NAN; n];
        let mut bar = vec![0usize; n];
        for &(j, i) in &here {
            opening[j] = sleeves[j].open[i];
            bar[j] = i;
        }
        // what an order of this minute meets
        let held: Vec<Option<i64>> = state.positions.iter().map(|p| p.map(|p| p.side)).collect();
        for &(j, i) in &here {
            let s = &sleeves[j];
            let Some(p) = state.positions[j] else {
                continue;
            };
            // an opposite order closes it first, as in the reference
            let opposite = wanted
                .iter()
                .any(|&(m, index)| m == j && sleeves[m].intents[index].direction != p.side);
            if opposite {
                continue;
            }
            let spread = if p.side == 1 { 0.0 } else { s.spread };
            let side = p.side as f64;
            let price = s.open[i] + spread;
            if (price - p.sl) * side <= 0.0 {
                state.close(j, time, price - side * s.slippage, SL);
            } else if p.tp.is_some_and(|tp| (price - tp) * side >= 0.0) {
                state.close(j, time, price, TP);
            }
        }
        if !wanted.is_empty() {
            let mut batch: Vec<(usize, i64, f64, f64, f64, i64)> = Vec::new();
            for &(j, index) in &wanted {
                let s = &sleeves[j];
                let intent = &s.intents[index];
                let side = intent.direction;
                let price = if side == 1 {
                    opening[j] + s.spread + s.slippage
                } else {
                    opening[j] - s.slippage
                };
                if state.positions[j].is_some_and(|p| p.side != side) {
                    state.market_exit(j, time, opening[j], SIGNAL);
                }
                let mut refuse = |reason| {
                    state.out.events.push(Event {
                        symbol: j,
                        time,
                        wanted: 0.0,
                        lots: 0.0,
                        reason,
                    })
                };
                if (price - intent.stop) * side as f64 <= 0.0 {
                    refuse(BREACHED_SL);
                } else if held[j] == Some(side) {
                    refuse(POSITION_OPEN);
                } else {
                    batch.push((j, side, price, intent.stop, intent.target_r, intent.tag));
                }
            }
            let mut equity = state.balance;
            for j in 0..n {
                if let Some(p) = state.positions[j] {
                    let bid = if opening[j].is_nan() {
                        state.last[j]
                    } else {
                        opening[j]
                    };
                    equity += state.unrealized(j, &p, bid);
                }
            }
            let free = equity - state.used_margin();
            let mut sized = Vec::new();
            for (j, side, price, stop, target_r, tag) in batch {
                let s = &sleeves[j];
                let lots = if account.risk {
                    let loss = ((price - stop) * side as f64 + s.slippage)
                        * s.contract_size
                        * state.rate(j, price)
                        + s.commission;
                    lots_down(equity.max(0.0) * account.risk_percent / 100.0 * s.weight / loss)
                } else {
                    s.lots
                };
                if lots <= 0.0 || state.balance <= 0.0 {
                    let reason = if lots <= 0.0 { ZERO_SIZE } else { INSOLVENT };
                    state.out.events.push(Event {
                        symbol: j,
                        time,
                        wanted: lots,
                        lots: 0.0,
                        reason,
                    });
                    continue;
                }
                let margin = if s.leverage <= 0.0 {
                    0.0
                } else {
                    lots * s.contract_size * price * state.rate(j, price) / s.leverage
                };
                sized.push((
                    j,
                    side,
                    price,
                    stop,
                    target_r,
                    tag,
                    lots,
                    margin + s.commission * lots,
                ));
            }
            let need = sized.iter().fold(0.0, |total, item| total + item.7);
            // one order in an empty account follows the reference: refused whole when margin > balance
            let alone = sized.len() == 1 && state.positions.iter().all(Option::is_none);
            let factor = if alone {
                let item = sized[0];
                let margin = item.7 - sleeves[item.0].commission * item.6;
                if margin <= state.balance {
                    1.0
                } else {
                    0.0
                }
            } else if need <= free || need <= 0.0 {
                1.0
            } else {
                free.max(0.0) / need
            };
            for (j, side, price, stop, target_r, tag, wanted_lots, _) in sized {
                let s = &sleeves[j];
                let lots = if factor >= 1.0 {
                    wanted_lots
                } else {
                    lots_down(wanted_lots * factor)
                };
                if factor < 1.0 {
                    state.out.events.push(Event {
                        symbol: j,
                        time,
                        wanted: wanted_lots,
                        lots: lots.max(0.0),
                        reason: if lots > 0.0 {
                            SCALED
                        } else {
                            INSUFFICIENT_MARGIN
                        },
                    });
                }
                if lots <= 0.0 {
                    continue;
                }
                let margin = if s.leverage <= 0.0 {
                    0.0
                } else {
                    lots * s.contract_size * price * state.rate(j, price) / s.leverage
                };
                state.positions[j] = Some(Position {
                    side,
                    lots,
                    entry_time: time,
                    entry: price,
                    sl: stop,
                    tp: (target_r != 0.0).then(|| price + target_r * (price - stop)),
                    margin,
                    swap: 0.0,
                    entry_index: bar[j],
                    tag,
                });
            }
        }
        // audit H: the opens of one minute are known together (see account.py)
        if account.stop_out_level > 0.0 && state.positions.iter().flatten().count() > 1 {
            loop {
                let margin = state.used_margin();
                if margin <= 0.0 {
                    break;
                }
                let mut equity = state.balance;
                for j in 0..n {
                    if let Some(p) = state.positions[j] {
                        let bid = if opening[j].is_nan() {
                            state.last[j]
                        } else {
                            opening[j]
                        };
                        equity += state.unrealized(j, &p, bid);
                    }
                }
                let level = equity / margin;
                state.lowest = Some(state.lowest.map_or(level, |low| low.min(level)));
                if level <= account.stop_out_level {
                    let worst = here
                        .iter()
                        .filter_map(|&(j, _)| {
                            let p = state.positions[j].filter(|_| sleeves[j].leverage > 0.0)?;
                            Some((state.unrealized(j, &p, opening[j]), j, p))
                        })
                        .min_by(|a, b| a.0.total_cmp(&b.0).then(a.1.cmp(&b.1)));
                    if let Some((_, j, p)) = worst {
                        let price = state.mark_price(j, &p, opening[j])
                            - p.side as f64 * sleeves[j].slippage;
                        state.close(j, time, price, STOP_OUT);
                        continue;
                    }
                }
                break;
            }
        }
        for &(j, i) in &here {
            let s = &sleeves[j];
            let Some(p) = state.positions[j] else {
                continue;
            };
            let (side, sign, slip) = (p.side, p.side as f64, s.slippage);
            let spread = if side == 1 { 0.0 } else { s.spread };
            let start = s.open[i] + spread;
            let worst = if side == 1 { s.low[i] } else { s.high[i] } + spread;
            let best = if side == 1 { s.high[i] } else { s.low[i] } + spread;
            let breached = (worst - p.sl) * sign <= 0.0;
            if (start - p.sl) * sign <= 0.0 {
                state.close(j, time, start - sign * slip, SL);
                continue;
            }
            if p.tp.is_some_and(|tp| (start - tp) * sign >= 0.0) {
                state.close(j, time, start, TP);
                continue;
            }
            let margin = state.used_margin();
            if account.stop_out_level > 0.0 && s.leverage > 0.0 && margin > 0.0 {
                let mark = if breached { p.sl } else { worst };
                let mut equity =
                    state.balance + state.value(j, p.lots, (mark - p.entry) * sign, mark);
                for other in 0..n {
                    if other != j {
                        if let Some(q) = state.positions[other] {
                            let bid = if opening[other].is_nan() {
                                state.last[other]
                            } else {
                                opening[other]
                            };
                            equity += state.unrealized(other, &q, bid);
                        }
                    }
                }
                let level = equity / margin;
                state.lowest = Some(state.lowest.map_or(level, |low| low.min(level)));
                if level <= account.stop_out_level {
                    state.close(j, time, mark - sign * slip, STOP_OUT);
                    continue;
                }
            }
            if breached {
                state.close(j, time, p.sl - sign * slip, SL);
            } else if let Some(tp) = p.tp.filter(|&tp| (best - tp) * sign >= 0.0) {
                state.close(j, time, tp, TP);
            }
        }
        for &(j, i) in &here {
            state.last[j] = sleeves[j].close[i];
        }
        if k + 1 == total || days[k + 1] != days[k] {
            state.record(days[k]);
        }
    }
    if state.positions.iter().any(Option::is_some) {
        for j in 0..n {
            if let (Some(&time), Some(&close)) = (sleeves[j].time.last(), sleeves[j].close.last()) {
                state.market_exit(j, time, close, END);
            }
        }
        let (balance, realized) = (state.balance, state.realized.clone());
        if let Some(day) = state.out.days.last_mut() {
            day.equity_close = balance;
            day.margin = 0.0;
            day.contribution = realized;
            day.notional = vec![0.0; n];
        }
    }
    state.out
}
