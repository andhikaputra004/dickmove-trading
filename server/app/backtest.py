"""Event driven, single position backtest. Prices in the data are treated as bid prices.

Conservative rules: market orders fill at the next candle open; stop and target are checked on base bars;
if both are hit inside one base bar the stop wins; a gap through a level fills at the open.
"""
import math
from typing import Optional

import numpy as np

from .aggregate import FIELDS

DEFAULT_CONFIG = {"spread": 0.0, "slippage": 0.0, "commission": 0.0, "contract_size": 1.0,
                  "capital": 10000.0, "lots": 1.0, "risk_percent": 0.0}
LOT_STEP = 0.01
MAX_EQUITY_POINTS = 2000


class Position:
    __slots__ = ("side", "lots", "entry_time", "entry_price", "sl", "tp")

    def __init__(self, side, lots, entry_time, entry_price, sl, tp):
        self.side, self.lots, self.entry_time, self.entry_price, self.sl, self.tp = (
            side, lots, entry_time, entry_price, sl, tp)

    @property
    def direction(self):
        return 1 if self.side == "long" else -1


class Context:
    """Everything a strategy may see. Series only ever contain closed candles."""

    def __init__(self, bars, params):
        self._source = bars
        # Separate buffers filled one candle at a time: even `series.base` never contains the future.
        self._buffers = {field: np.zeros_like(bars[field]) for field in FIELDS}
        self.params = params
        self.state = {}
        self.index = -1
        self.position: Optional[Position] = None
        self.balance = 0.0
        self.equity = 0.0
        self._order = None

    def _advance(self, index):
        for field in FIELDS:
            self._buffers[field][index] = self._source[field][index]
        self.index = index

    def _series(self, field):
        view = self._buffers[field][: self.index + 1]
        view.flags.writeable = False
        return view

    times = property(lambda self: self._series("time"))
    opens = property(lambda self: self._series("open"))
    highs = property(lambda self: self._series("high"))
    lows = property(lambda self: self._series("low"))
    closes = property(lambda self: self._series("close"))
    volumes = property(lambda self: self._series("volume"))

    def buy(self, sl=None, tp=None):
        self._order = ("long", sl, tp)

    def sell(self, sl=None, tp=None):
        self._order = ("short", sl, tp)

    def close(self):
        self._order = ("flat", None, None)


class Broker:
    def __init__(self, context, config):
        self.context = context
        self.config = config
        self.balance = float(config["capital"])
        self.trades = []
        self.skipped = 0
        self.fixed = 0

    def exit(self, time, price, reason):
        position = self.context.position
        commission = self.config["commission"] * position.lots
        pnl = (price - position.entry_price) * position.direction * position.lots * self.config["contract_size"] - commission
        self.balance += pnl
        self.trades.append({
            "side": position.side, "lots": position.lots, "entry_time": int(position.entry_time),
            "entry_price": float(position.entry_price), "exit_time": int(time), "exit_price": float(price),
            "sl": position.sl, "tp": position.tp, "reason": reason, "commission": commission, "pnl": float(pnl),
        })
        self.context.position = None

    def exit_at_market(self, time, bid, reason):
        long = self.context.position.side == "long"
        slip = self.config["slippage"]
        self.exit(time, bid - slip if long else bid + self.config["spread"] + slip, reason)

    def execute(self, order, time, bid):
        side, sl, tp = order
        position = self.context.position
        if position and position.side != side:
            self.exit_at_market(time, bid, "signal")
        if side == "flat" or self.context.position:
            return
        slip = self.config["slippage"]
        price = bid + self.config["spread"] + slip if side == "long" else bid - slip
        sl = None if sl is None else float(sl)
        tp = None if tp is None else float(tp)
        lots = self.size(side, price, sl)
        if lots <= 0:
            self.skipped += 1
            return
        self.context.position = Position(side, lots, time, price, sl, tp)

    def size(self, side, price, sl):
        risk = self.config["risk_percent"]
        if not risk:
            return float(self.config["lots"])
        if sl is None:
            self.fixed += 1
            return float(self.config["lots"])
        distance = (price - sl) if side == "long" else (sl - price)
        if distance <= 0:
            return 0.0
        raw = self.balance * risk / 100 / (distance * self.config["contract_size"])
        return round(math.floor(raw / LOT_STEP + 1e-9) * LOT_STEP, 2)

    def check_levels(self, time, open_, high, low):
        """Apply stop/target to one base bar."""
        position = self.context.position
        sl, tp, slip = position.sl, position.tp, self.config["slippage"]
        # An exit of a long sells at the bid; an exit of a short buys at the ask.
        spread = 0.0 if position.side == "long" else self.config["spread"]
        sign = position.direction
        open_, worst, best = open_ + spread, (low if sign > 0 else high) + spread, (high if sign > 0 else low) + spread
        stop = lambda price: self.exit(time, price - sign * slip, "sl")
        target = lambda price: self.exit(time, price, "tp")
        if sl is not None and (open_ - sl) * sign <= 0:
            stop(open_)
        elif tp is not None and (open_ - tp) * sign >= 0:
            target(open_)
        elif sl is not None and (worst - sl) * sign <= 0:
            stop(sl)
        elif tp is not None and (best - tp) * sign >= 0:
            target(tp)

    def unrealized(self, bid):
        position = self.context.position
        if not position:
            return 0.0
        price = bid if position.side == "long" else bid + self.config["spread"]
        return (price - position.entry_price) * position.direction * position.lots * self.config["contract_size"]


def run_backtest(base, bars, on_bar, params, config) -> dict:
    """`bars` are the strategy candles (with `first` indices into `base`)."""
    config = dict(DEFAULT_CONFIG, **{k: float(v) for k, v in config.items() if k in DEFAULT_CONFIG})
    context = Context(bars, params)
    broker = Broker(context, config)
    count = len(bars["time"])
    ends = np.r_[bars["first"][1:], len(base["time"])] if count else []
    equity = np.zeros(count)
    base_time, base_open, base_high, base_low = base["time"], base["open"], base["high"], base["low"]

    for index in range(count):
        start, end = int(bars["first"][index]), int(ends[index])
        order, context._order = context._order, None
        if order:
            broker.execute(order, base_time[start], float(base_open[start]))
        position = context.position
        if position and (position.sl is not None or position.tp is not None):
            for i in range(start, end):
                broker.check_levels(base_time[i], float(base_open[i]), float(base_high[i]), float(base_low[i]))
                if not context.position:
                    break
        close = float(bars["close"][index])
        context.balance = broker.balance
        context.equity = broker.balance + broker.unrealized(close)
        context._advance(index)
        on_bar(context)
        equity[index] = context.equity

    if context.position:
        broker.exit_at_market(base_time[int(ends[-1]) - 1], float(bars["close"][-1]), "end")
        equity[-1] = broker.balance

    peaks = np.maximum.accumulate(np.r_[config["capital"], equity])[1:]
    drawdown = peaks - equity
    return {
        "trades": broker.trades,
        "skipped_orders": broker.skipped,
        "fixed_lot_orders": broker.fixed,
        "metrics": metrics(broker.trades, drawdown, peaks),
        "equity": equity_points(bars["time"], equity, drawdown),
        "config": config,
    }


def metrics(trades, drawdown, peaks) -> dict:
    results = [t["pnl"] for t in trades]
    gains = sum(r for r in results if r > 0)
    losses = -sum(r for r in results if r < 0)
    total = len(results)
    worst = int(np.argmax(drawdown)) if len(drawdown) else 0
    return {
        "trades": total,
        "net_profit": float(sum(results)),
        "win_rate": 100.0 * sum(r > 0 for r in results) / total if total else None,
        "profit_factor": float(gains / losses) if losses else None,
        "expectancy": float(sum(results) / total) if total else None,
        "max_drawdown": float(drawdown[worst]) if len(drawdown) else 0.0,
        "max_drawdown_percent": float(np.max(drawdown / peaks) * 100) if len(drawdown) else 0.0,
    }


def equity_points(times, equity, drawdown) -> list:
    """At most MAX_EQUITY_POINTS points; each keeps the worst drawdown of the stretch it stands for."""
    count = len(times)
    if not count:
        return []
    stride = -(-count // MAX_EQUITY_POINTS)
    starts = np.arange(0, count, stride)
    ends = np.minimum(starts + stride, count) - 1
    worst = np.maximum.reduceat(drawdown, starts)
    return [{"timestamp": int(times[e]), "equity": float(equity[e]), "drawdown": float(d)} for e, d in zip(ends, worst)]
