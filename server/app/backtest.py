"""Event driven, single position backtest. Prices in the data are treated as bid prices.

Conservative rules: market orders fill at the next candle open; stop and target are checked on base bars;
if both are hit inside one base bar the stop wins; a gap through a level fills at the open.
"""
import math
from datetime import datetime, timezone
from typing import Optional

import numpy as np

import pandas as pd

from .aggregate import FIELDS, TIMEFRAMES, aggregate
from .instruments import LOT_STEP, quote_to_account_rate
from .validation import daily_mtm_metrics

ENGINE_VERSION = "3"
# leverage 0 = no margin limit; stop_out_level 0 = no forced close; fx_rate 0 = none given (quote -> account currency).
# swap_long / swap_short: account currency per lot per night (negative = cost); swap_triple_day: 0 = Monday ... 2 = Wednesday.
DEFAULT_CONFIG = {"spread": 0.0, "slippage": 0.0, "commission": 0.0, "contract_size": 1.0,
                  "capital": 10000.0, "lots": 1.0, "risk_percent": 0.0,
                  "leverage": 30.0, "stop_out_level": 0.5, "account_currency": "USD", "fx_rate": 0.0,
                  "swap_long": 0.0, "swap_short": 0.0, "swap_triple_day": 2}
TEXT_CONFIG = ("account_currency",)
MAX_EQUITY_POINTS = 2000
YEAR_MS = 365.25 * 86400_000


class Position:
    __slots__ = ("side", "lots", "entry_time", "entry_price", "sl", "tp", "initial_sl", "stops",
                 "entry_index", "margin", "swap")

    def __init__(self, side, lots, entry_time, entry_price, sl, tp):
        self.side, self.lots, self.entry_time, self.entry_price, self.sl, self.tp = (
            side, lots, entry_time, entry_price, sl, tp)
        self.initial_sl = sl
        self.stops = []  # [time, stop] for every move of the stop
        self.entry_index = -1  # base bar the position was filled on
        self.margin = 0.0  # margin held, in the account currency
        self.swap = 0.0  # swap booked so far, in the account currency

    @property
    def direction(self):
        return 1 if self.side == "long" else -1


class HigherTimeframe:
    """Candles of a higher timeframe that were fully closed when the active bar closed (read-only series)."""

    def __init__(self, name, data, count):
        self.name = name
        self._count = count
        self._data = data

    def _series(self, field):
        return self._data[field][: self._count]  # a view of a read-only array: it cannot be made writable

    times = property(lambda self: self._series("time"))
    opens = property(lambda self: self._series("open"))
    highs = property(lambda self: self._series("high"))
    lows = property(lambda self: self._series("low"))
    closes = property(lambda self: self._series("close"))
    volumes = property(lambda self: self._series("volume"))
    ends = property(lambda self: self._series("end"))  # when each candle closed (exclusive)

    def __len__(self):
        return self._count


class Context:
    """Everything a strategy may see. Series only ever contain closed candles."""

    def __init__(self, bars, params, symbol="", timeframe="", base=None, day=("America/New_York", 17)):
        self._source = bars
        self._base = base
        self._day = day
        self._htf = {}
        self._decision = None  # when the active candle closed (ms)
        self._end_index = 0  # base bars before this index belong to the closed candles
        # Separate buffers filled one candle at a time: even `series.base` never contains the future.
        self._buffers = {field: np.zeros_like(bars[field]) for field in FIELDS}
        self.params = params
        self.symbol = symbol
        self.timeframe = timeframe
        self.warnings = []
        self.state = {}
        self.index = -1
        self.position: Optional[Position] = None
        self.balance = 0.0
        self.equity = 0.0
        self._order = None
        self._now = None  # time of the last base bar of the candle that just closed

    def _advance(self, index, end_index=None):
        for field in FIELDS:
            self._buffers[field][index] = self._source[field][index]
        self.index = index
        self._end_index = end_index
        if "end" in self._source:
            self._decision = int(self._source["end"][index])
        elif self.timeframe in TIMEFRAMES:
            self._decision = int(self._source["time"][index]) + TIMEFRAMES[self.timeframe] * 1000

    def tf(self, name):
        """Candles of the higher timeframe `name` ("H4", "D1", "W1", ...), aggregated lazily from the base bars.

        Only candles whose period is over and whose minutes all lie in the data already seen are returned, so a
        running H4/D1/W1 candle never shows up. Day (and week) boundaries follow the run's day boundary (NY 17:00)."""
        name = str(name)
        if name not in TIMEFRAMES:
            raise ValueError("Timeframe %r tidak dikenal; pilih salah satu dari %s." % (name, ", ".join(TIMEFRAMES)))
        if self.timeframe in TIMEFRAMES and TIMEFRAMES[name] < TIMEFRAMES[self.timeframe]:
            raise ValueError("Timeframe %s lebih rendah daripada timeframe strategi (%s); ctx.tf hanya untuk "
                             "timeframe yang sama atau lebih tinggi." % (name, self.timeframe))
        if self._base is None or self._decision is None or self._end_index is None:
            raise ValueError("ctx.tf tidak tersedia pada backtest ini.")
        data = self._htf.get(name)
        if data is None:
            data = aggregate(self._base, name, *self._day)
            data["last"] = np.r_[data["first"][1:], len(self._base["time"])] - 1
            for array in data.values():
                array.flags.writeable = False
            self._htf[name] = data
        closed = int(np.searchsorted(data["end"], self._decision, side="right"))
        seen = int(np.searchsorted(data["last"], self._end_index, side="left"))
        return HigherTimeframe(name, data, min(closed, seen))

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

    def buy(self, sl=None, tp=None, risk=None, target_r=None, weight=None):
        """`risk`: percent of the balance for this order; `target_r`: target at that many R from the fill price;
        `weight`: notional as a multiple of the equity (1.0 = the whole equity). An order with a weight on the side
        already held re-sizes the position when the lots differ (only the difference in lots is traded at the next open)."""
        self._order = ("long", sl, tp, risk, target_r, weight)

    def sell(self, sl=None, tp=None, risk=None, target_r=None, weight=None):
        self._order = ("short", sl, tp, risk, target_r, weight)

    def close(self):
        self._order = ("flat", None, None, None, None, None)

    def move_stop(self, price):
        """Move the stop of the open position. It applies from the next candle on."""
        position = self.position
        if position is None or price is None:
            return
        price = float(price)
        if price != position.sl:
            position.sl = price
            position.stops.append([int(self._now), price])

    def warn(self, text):
        """A note shown with the report (each text once)."""
        if str(text) not in self.warnings:
            self.warnings.append(str(text))


class Broker:
    def __init__(self, context, config, symbol="", fx_series=None, nights=None):
        self.context = context
        self.config = config
        self.symbol = symbol
        self.fx_series = fx_series
        self.nights = nights  # base bar index -> number of swap nights charged when the bar opens a new trading day
        self.balance = float(config["capital"])
        self.trades = []
        self.skipped = 0
        self.skip_reasons = {}
        self.fixed = 0
        self.stop_outs = []
        self.swap_total = 0.0
        self.resizes = 0
        self.index = 0  # base bar being processed

    def skip(self, reason):
        self.skipped += 1
        self.skip_reasons[reason] = self.skip_reasons.get(reason, 0) + 1

    def rate(self, price, time):
        """Account currency per unit of the quote currency (fails closed for crosses without a rate)."""
        return quote_to_account_rate(self.symbol, self.config["account_currency"], price, time,
                                     self.config["fx_rate"], self.fx_series)

    def value(self, lots, move, price, time):
        """Profit in the account currency of `move` price units on `lots`."""
        return move * lots * self.config["contract_size"] * self.rate(price, time)

    def margin_for(self, lots, price, time):
        leverage = self.config["leverage"]
        if leverage <= 0:
            return 0.0
        return lots * self.config["contract_size"] * price * self.rate(price, time) / leverage

    def exit(self, time, price, reason, lots=None):
        """Close the whole position, or `lots` of it (the rest stays open with its entry and stops)."""
        position = self.context.position
        closed = position.lots if lots is None or lots >= position.lots - 1e-9 else lots
        whole = closed == position.lots
        commission = self.config["commission"] * closed
        gross = self.value(closed, (price - position.entry_price) * position.direction, price, time)
        swap = position.swap if whole else position.swap * closed / position.lots
        self.balance += gross - commission  # swap was booked to the balance night by night
        risked = None if position.initial_sl is None else (position.entry_price - position.initial_sl) * position.direction
        r_multiple = (price - position.entry_price) * position.direction / risked if risked and risked > 0 else None
        if reason == "sl" and position.stops:
            reason = "trail"
        self.trades.append({
            "side": position.side, "lots": float(closed) if not whole else position.lots,
            "entry_time": int(position.entry_time),
            "entry_price": float(position.entry_price), "exit_time": int(time), "exit_price": float(price),
            "sl": position.sl, "tp": position.tp, "reason": reason, "commission": commission,
            "swap": float(swap), "pnl": float(gross - commission + swap),
            "initial_sl": position.initial_sl, "stops": list(position.stops) if not whole else position.stops,
            "r_multiple": None if r_multiple is None else float(r_multiple),
        })
        if whole:
            self.context.position = None
        else:
            position.margin *= (position.lots - closed) / position.lots
            position.swap -= swap
            position.lots = round(position.lots - closed, 2)

    def exit_price(self, bid):
        long = self.context.position.side == "long"
        slip = self.config["slippage"]
        return bid - slip if long else bid + self.config["spread"] + slip

    def exit_at_market(self, time, bid, reason, lots=None):
        self.exit(time, self.exit_price(bid), reason, lots)

    def rollover(self, index):
        """Book the swap when the position is held across the rollover that opens base bar `index`."""
        position = self.context.position
        if self.nights is None or not position or position.entry_index >= index:
            return
        nights = self.nights[index]
        if not nights:
            return
        rate = self.config["swap_long"] if position.side == "long" else self.config["swap_short"]
        swap = position.lots * rate * nights
        position.swap += swap
        self.balance += swap
        self.swap_total += swap

    def execute(self, order, time, bid):
        side, sl, tp, risk, target_r, weight = order
        position = self.context.position
        slip = self.config["slippage"]
        price = bid + self.config["spread"] + slip if side == "long" else bid - slip
        if position and position.side != side:
            self.exit_at_market(time, bid, "signal")  # costs are booked before the new size is worked out
            position = None
        if side == "flat":
            return
        sl = None if sl is None else float(sl)
        tp = None if tp is None else float(tp)
        direction = 1 if side == "long" else -1
        if sl is not None and (price - sl) * direction <= 0:
            self.skip("breached_sl")  # the stop is already behind the fill price, in every sizing mode
            return
        if target_r and sl is not None:
            tp = price + float(target_r) * (price - sl)
        if position:
            if weight is not None:
                self.resize(position, price, bid, time, sl, tp, weight)
            return
        if weight is not None:
            lots = self.weighted(price, weight, self.balance, time)
        else:
            lots = self.size(side, price, sl, risk, time)
        if lots <= 0:
            self.skip("zero_size")
            return
        if self.balance <= 0:
            self.skip("insolvent")
            return
        margin = self.margin_for(lots, price, time)
        if margin > self.balance:
            self.skip("insufficient_margin")
            return
        position = Position(side, lots, time, price, sl, tp)
        position.entry_index, position.margin = self.index, margin
        self.context.position = position

    def resize(self, position, price, bid, time, sl, tp, weight):
        lots = self.weighted(price, weight, self.balance + self.unrealized(bid), time)
        if lots == position.lots:
            return
        self.resizes += 1
        if lots <= 0:
            self.exit_at_market(time, bid, "resize")
            self.skip("zero_size")
            return
        delta = round(lots - position.lots, 2)
        if delta < 0:
            self.exit_at_market(time, bid, "resize", -delta)  # friction only on the lots that go
        else:
            equity = self.balance + self.unrealized(bid)
            margin = self.margin_for(delta, price, time)
            if equity <= 0:
                self.skip("insolvent")
                return
            if margin > equity - position.margin:
                self.skip("insufficient_margin")
                return
            position.entry_price = (position.entry_price * position.lots + price * delta) / (position.lots + delta)
            position.lots = round(position.lots + delta, 2)
            position.margin += margin
        position = self.context.position
        if position:
            if sl is not None and sl != position.sl:
                position.sl = sl
                position.stops.append([int(time), sl])
            if tp is not None:
                position.tp = tp

    def weighted(self, price, weight, equity, time=None):
        raw = max(equity, 0.0) * abs(float(weight)) / (price * self.config["contract_size"] * self.rate(price, time))
        return round(math.floor(raw / LOT_STEP + 1e-9) * LOT_STEP, 2)

    def size(self, side, price, sl, risk=None, time=None):
        risk = self.config["risk_percent"] if risk is None else float(risk)
        if not risk:
            return float(self.config["lots"])
        if sl is None:
            self.fixed += 1
            return float(self.config["lots"])
        distance = (price - sl) if side == "long" else (sl - price)
        if distance <= 0:
            return 0.0
        raw = self.balance * risk / 100 / (distance * self.config["contract_size"] * self.rate(price, time))
        return round(math.floor(raw / LOT_STEP + 1e-9) * LOT_STEP, 2)

    def stopped_out(self, time, mark):
        """Force the position closed when equity / margin at the adverse mark falls to the stop-out level."""
        position, config = self.context.position, self.config
        if config["stop_out_level"] <= 0 or config["leverage"] <= 0 or position.margin <= 0:
            return False
        equity = self.balance + self.value(position.lots, (mark - position.entry_price) * position.direction, mark, time)
        level = equity / position.margin
        if level > config["stop_out_level"]:
            return False
        self.stop_outs.append({"time": int(time), "side": position.side, "equity": float(equity),
                               "margin": float(position.margin), "level": float(level)})
        self.exit(time, mark - position.direction * config["slippage"], "stop_out")
        return True

    def check_levels(self, time, open_, high, low):
        """Apply stop/target (and the stop-out) to one base bar."""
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
        elif self.stopped_out(time, sl if sl is not None and (worst - sl) * sign <= 0 else worst):
            pass
        elif sl is not None and (worst - sl) * sign <= 0:
            stop(sl)
        elif tp is not None and (best - tp) * sign >= 0:
            target(tp)

    def unrealized(self, bid):
        position = self.context.position
        if not position:
            return 0.0
        price = bid if position.side == "long" else bid + self.config["spread"]
        return self.value(position.lots, (price - position.entry_price) * position.direction, price, None)


def rollover_nights(times, day_tz, day_hour, triple_day):
    """Swap nights charged on the base bar that opens a new trading day (rollover at `day_hour` local time).

    Only Monday to Friday rollovers are charged; the one of `triple_day` counts three (it carries the weekend)."""
    count = len(times)
    nights = np.zeros(count, dtype="int64")
    if count < 2:
        return nights
    local = pd.DatetimeIndex(np.asarray(times).astype("datetime64[ms]")).tz_localize("UTC").tz_convert(day_tz)
    days = (local.tz_localize(None) - pd.Timedelta(hours=day_hour)).values.astype("datetime64[D]").astype("int64")
    for i in np.flatnonzero(days[1:] != days[:-1]) + 1:
        for day in range(int(days[i - 1]) + 1, int(days[i]) + 1):
            weekday = (day + 3) % 7  # 1970-01-01 was a Thursday
            if weekday < 5:
                nights[i] += 3 if weekday == triple_day else 1
    return nights


def run_backtest(base, bars, on_bar, params, config, symbol="", timeframe="",
                 day=("America/New_York", 17), fx_series=None) -> dict:
    """`bars` are the strategy candles (with `first` indices into `base`)."""
    config = dict(DEFAULT_CONFIG, **{k: (str(v).upper() if k in TEXT_CONFIG else float(v))
                                     for k, v in config.items() if k in DEFAULT_CONFIG})
    context = Context(bars, params, symbol, timeframe, base, day)
    swaps = bool(config["swap_long"] or config["swap_short"])
    nights = rollover_nights(base["time"], day[0], day[1], int(config["swap_triple_day"])) if swaps else None
    broker = Broker(context, config, symbol, fx_series, nights)
    if len(base["time"]):
        broker.rate(1.0, int(base["time"][0]))  # fail closed before running: a cross pair needs a rate
    margined = config["stop_out_level"] > 0 and config["leverage"] > 0
    count = len(bars["time"])
    ends = np.r_[bars["first"][1:], len(base["time"])] if count else []
    equity = np.zeros(count)
    base_time, base_open, base_high, base_low = base["time"], base["open"], base["high"], base["low"]

    for index in range(count):
        start, end = int(bars["first"][index]), int(ends[index])
        broker.index = start
        broker.rollover(start)
        order, context._order = context._order, None
        if order:
            broker.execute(order, base_time[start], float(base_open[start]))
        position = context.position
        if position and (margined or position.sl is not None or position.tp is not None):
            for i in range(start, end):
                if i > start:
                    broker.rollover(i)
                broker.index = i
                broker.check_levels(base_time[i], float(base_open[i]), float(base_high[i]), float(base_low[i]))
                if not context.position:
                    break
        elif position and nights is not None:
            for i in range(start + 1, end):
                broker.rollover(i)
        close = float(bars["close"][index])
        context.balance = broker.balance
        context.equity = broker.balance + broker.unrealized(close)
        context._advance(index, end)
        context._now = base_time[end - 1]
        on_bar(context)
        equity[index] = context.equity

    if context.position:
        broker.exit_at_market(base_time[int(ends[-1]) - 1], float(bars["close"][-1]), "end")
        equity[-1] = broker.balance

    peaks = np.maximum.accumulate(np.r_[config["capital"], equity])[1:]
    drawdown = peaks - equity
    return {
        "engine_version": ENGINE_VERSION,
        "trades": broker.trades,
        "skipped_orders": broker.skipped,
        "fixed_lot_orders": broker.fixed,
        "stop_outs": broker.stop_outs,
        "fills_report": {"swap": float(broker.swap_total), "stop_outs": len(broker.stop_outs),
                         "skipped": broker.skip_reasons, "resizes": broker.resizes},
        "metrics": metrics(broker.trades, drawdown, peaks, bars["time"], equity, config["capital"]),
        "warnings": context.warnings,
        "equity": equity_points(bars["time"], equity, drawdown),
        "config": config,
    }


def metrics(trades, drawdown, peaks, times, equity, capital) -> dict:
    results = [t["pnl"] for t in trades]
    gains = sum(r for r in results if r > 0)
    losses = -sum(r for r in results if r < 0)
    total = len(results)
    worst = int(np.argmax(drawdown)) if len(drawdown) else 0
    final = float(equity[-1]) if len(equity) else capital
    total_return = (final / capital - 1) * 100
    drawdown_percent = float(np.max(drawdown / peaks) * 100) if len(drawdown) else 0.0
    return {
        "trades": total,
        "net_profit": float(sum(results)),
        "win_rate": 100.0 * sum(r > 0 for r in results) / total if total else None,
        "profit_factor": float(gains / losses) if losses else None,
        "expectancy": float(sum(results) / total) if total else None,
        "max_drawdown": float(drawdown[worst]) if len(drawdown) else 0.0,
        "max_drawdown_percent": drawdown_percent,
        "total_return_percent": total_return,
        "cagr": cagr(times, final, capital),
        "return_to_drawdown": total_return / drawdown_percent if drawdown_percent else None,
        "yearly": yearly(times, equity, capital),
        **daily_mtm_metrics(times, equity, capital),  # Sharpe, Sortino, Calmar, VaR/CVaR, drawdown episodes
    }


def cagr(times, final, capital):
    """Yearly growth rate in percent; left out for less than a month, where it means little."""
    if len(times) < 2 or final <= 0:
        return None
    years = (int(times[-1]) - int(times[0])) / YEAR_MS
    if years < 1 / 12:
        return None
    return float(((final / capital) ** (1 / years) - 1) * 100)


def yearly(times, equity, capital) -> list:
    """Return of every calendar year (UTC), from the equity at the end of the year before."""
    result, before = [], capital
    years = [datetime.fromtimestamp(int(t) / 1000, timezone.utc).year for t in times]
    for index, year in enumerate(years):
        if index + 1 == len(years) or years[index + 1] != year:
            after = float(equity[index])
            result.append({"year": year, "return_percent": (after / before - 1) * 100 if before > 0 else None})
            before = after
    return result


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
