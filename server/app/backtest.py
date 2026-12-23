"""Event driven, single position backtest. Prices in the data are treated as bid prices.

Conservative rules: market orders fill at the next candle open; stop and target are checked on base bars;
if both are hit inside one base bar the stop wins; a gap through a level fills at the open.

Pending orders (limit / stop) wait for a price on the base bars that follow the candle that placed them. They need an
explicit calendar expiry (absolute time, calendar minutes, whole candles or New York days; never a count of available
bars), fill at their price or at the open when the bar gaps through it, and every outcome (filled, expired, cancelled,
rejected, still open at the end) is listed in `result["orders"]`.
"""
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

import numpy as np

import pandas as pd

from . import capture, decisions, rust_bridge
from .aggregate import FIELDS, TIMEFRAMES, aggregate
from .instruments import LOT_STEP, UnsupportedConversion, quote_to_account_rate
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
MINUTE_MS = 60_000
ORDER_STATUSES = ("filled", "expired", "cancelled", "rejected", "open_at_end")
PENDING_KINDS = {("long", "limit"), ("long", "stop"), ("short", "limit"), ("short", "stop")}


@dataclass
class Pending:
    """A pending order waiting for its price. `id` is its index in the list of order records."""
    id: int
    side: str
    kind: str
    price: float
    sl: Optional[float]
    tp: Optional[float]
    risk: Optional[float]
    target_r: Optional[float]
    weight: Optional[float]
    placed_at: int
    expires_at: int


class Position:
    __slots__ = ("side", "lots", "entry_time", "entry_price", "sl", "tp", "initial_sl", "stops",
                 "entry_index", "margin", "swap", "id", "spread_paid", "slip_paid", "resized", "entry_mode")

    def __init__(self, side, lots, entry_time, entry_price, sl, tp):
        self.side, self.lots, self.entry_time, self.entry_price, self.sl, self.tp = (
            side, lots, entry_time, entry_price, sl, tp)
        self.initial_sl = sl
        self.stops = []  # [time, stop] for every move of the stop
        self.entry_index = -1  # base bar the position was filled on
        self.margin = 0.0  # margin held, in the account currency
        self.swap = 0.0  # swap booked so far, in the account currency
        self.id = 0  # DIAGNOSIS capture: the position's number
        self.spread_paid = self.slip_paid = 0.0  # entry-side friction of the lots held, account currency (capture)
        self.resized = False
        self.entry_mode = "open"  # "open", or "limit" / "stop" for a pending order filled inside its bar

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
        self._requests = []  # pending order requests of this candle, applied in call order when it has been handled
        self.pending = None  # the pending order waiting right now (a copy as a dict), or None
        self._recorder = None
        self.logging = False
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

    def note(self, code, htf=None, used=0, side=0, fast=decisions.NAN, slow=decisions.NAN, ma_prev=decisions.NAN,
             ma_now=decisions.NAN, prev_close=decisions.NAN, close=decisions.NAN, atr=decisions.NAN):
        if not self.logging:
            return
        index = self.index
        self._recorder.note(index, self._source["time"][index], self._decision, self._now, code, htf, used, side, fast, slow, ma_prev, ma_now, prev_close, close, atr)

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

    def _decision_time(self):
        """The moment the active candle closed: pending orders exist from then on."""
        if self._decision is not None:
            return int(self._decision)
        return int(self._now) + MINUTE_MS

    def _deadline(self, expires_at, expires_minutes, expires_bars, expires_days):
        """The earliest of the given expiries as an absolute time (ms). Always calendar time: a missing minute in
        the data never stretches an order's life (audit F09)."""
        decision, limits = self._decision_time(), []
        for name, value in (("expires_at", expires_at), ("expires_minutes", expires_minutes),
                            ("expires_bars", expires_bars), ("expires_days", expires_days)):
            if value is None:
                continue
            value = float(value)
            if not math.isfinite(value) or value <= 0:
                raise ValueError("%s harus lebih besar dari 0 (expiry order pending)." % name)
            if name == "expires_at":
                limits.append(int(value))
            elif name == "expires_minutes":
                limits.append(decision + int(round(value * MINUTE_MS)))
            elif name == "expires_bars":
                if self.timeframe not in TIMEFRAMES:
                    raise ValueError("expires_bars butuh timeframe strategi yang dikenal.")
                limits.append(decision + int(round(value * TIMEFRAMES[self.timeframe] * 1000)))
            else:
                limits.append(self._day_deadline(decision, int(value)))
        if not limits:
            raise ValueError("Order pending wajib punya expiry eksplisit: isi expires_at, expires_minutes, "
                             "expires_bars atau expires_days.")
        deadline = min(limits)
        if deadline <= decision:
            raise ValueError("expiry order pending sudah lewat saat order dibuat.")
        return deadline

    def _day_deadline(self, decision, days):
        """The `days`-th New York day boundary (17:00 local, follows DST) after `decision`."""
        zone, hour = self._day
        native = rust_bridge.get_native("aggregate")
        if native is not None:
            return int(native.day_deadline(int(decision), int(days), zone, int(hour)))
        local = pd.Timestamp(decision, unit="ms", tz="UTC").tz_convert(zone).tz_localize(None)
        boundary = (local - pd.Timedelta(hours=hour)).normalize() + pd.Timedelta(days=days, hours=hour)
        stamp = boundary.tz_localize(zone, ambiguous=True, nonexistent="shift_forward").tz_convert("UTC")
        return int(stamp.value // 1_000_000)

    def _pend(self, side, kind, price, sl, tp, risk, target_r, weight, expires):
        price = float(price)
        if not math.isfinite(price) or price <= 0:
            raise ValueError("Harga order pending tidak valid: %r." % price)
        sl = None if sl is None else float(sl)
        tp = None if tp is None else float(tp)
        direction = 1 if side == "long" else -1
        if sl is not None and (price - sl) * direction <= 0:
            raise ValueError("sl (%s) harus berada di sisi rugi dari harga order pending %s." % (sl, price))
        if tp is not None and (tp - price) * direction <= 0:
            raise ValueError("tp (%s) harus berada di sisi untung dari harga order pending %s." % (tp, price))
        deadline = self._deadline(*expires)
        self._requests.append(("place", {
            "side": side, "kind": kind, "price": price, "sl": sl, "tp": tp, "risk": risk, "target_r": target_r,
            "weight": weight, "placed_at": self._decision_time(), "expires_at": deadline}))

    def buy_limit(self, price, sl=None, tp=None, risk=None, target_r=None, weight=None, *, expires_at=None,
                  expires_minutes=None, expires_bars=None, expires_days=None):
        """Buy when the (ask) price falls to `price`. Needs an expiry: `expires_at` (ms, absolute),
        `expires_minutes` (calendar minutes), `expires_bars` (this many candles of calendar time) or `expires_days`
        (New York trading days, 17:00 boundary); with several, the earliest counts. One pending order at a time:
        a new one replaces the old. Filled on the bars after this candle, never on this one."""
        self._pend("long", "limit", price, sl, tp, risk, target_r, weight,
                   (expires_at, expires_minutes, expires_bars, expires_days))

    def buy_stop(self, price, sl=None, tp=None, risk=None, target_r=None, weight=None, *, expires_at=None,
                 expires_minutes=None, expires_bars=None, expires_days=None):
        """Buy when the (ask) price rises to `price` (breakout). Same expiry rules as `buy_limit`."""
        self._pend("long", "stop", price, sl, tp, risk, target_r, weight,
                   (expires_at, expires_minutes, expires_bars, expires_days))

    def sell_limit(self, price, sl=None, tp=None, risk=None, target_r=None, weight=None, *, expires_at=None,
                   expires_minutes=None, expires_bars=None, expires_days=None):
        """Sell when the price rises to `price`. Same expiry rules as `buy_limit`."""
        self._pend("short", "limit", price, sl, tp, risk, target_r, weight,
                   (expires_at, expires_minutes, expires_bars, expires_days))

    def sell_stop(self, price, sl=None, tp=None, risk=None, target_r=None, weight=None, *, expires_at=None,
                  expires_minutes=None, expires_bars=None, expires_days=None):
        """Sell when the price falls to `price`. Same expiry rules as `buy_limit`."""
        self._pend("short", "stop", price, sl, tp, risk, target_r, weight,
                   (expires_at, expires_minutes, expires_bars, expires_days))

    def cancel_orders(self):
        """Cancel the pending order (if any) when this candle has been handled."""
        self._requests.append(("cancel", self._decision_time()))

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
        self.orders = []  # one record per pending order, with how it ended
        self.active = None  # the pending order waiting for its price (one at a time)
        self.capture = capture.enabled()
        self.positions = 0
        self.slip = 0.0  # slippage of the order being carried out (capture only)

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

    def exit(self, time, price, reason, lots=None, friction=None):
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
        trade = {
            "side": position.side, "lots": float(closed) if not whole else position.lots,
            "entry_time": int(position.entry_time),
            "entry_price": float(position.entry_price), "exit_time": int(time), "exit_price": float(price),
            "sl": position.sl, "tp": position.tp, "reason": reason, "commission": commission,
            "swap": float(swap), "pnl": float(gross - commission + swap),
            "initial_sl": position.initial_sl, "stops": list(position.stops) if not whole else position.stops,
            "r_multiple": None if r_multiple is None else float(r_multiple),
        }
        if self.capture:
            trade.update(self.captured(position, trade, closed, whole, friction))
        self.trades.append(trade)
        if whole:
            self.context.position = None
        else:
            position.margin *= (position.lots - closed) / position.lots
            position.swap -= swap
            position.lots = round(position.lots - closed, 2)

    def captured(self, position, trade, closed, whole, friction):
        """DIAGNOSIS 01: the extra fields of one trade (cost split, initial risk, MFE/MAE, flags)."""
        config, time, price = self.config, trade["exit_time"], trade["exit_price"]
        unit = closed * config["contract_size"]
        share = 1.0 if whole else closed / position.lots
        spread_units, slip_units = friction if friction is not None else (0.0, 0.0)
        exit_rate = self.rate(price, time)
        spread_cost = position.spread_paid * share + spread_units * unit * exit_rate
        slippage_cost = position.slip_paid * share + slip_units * unit * exit_rate
        sl = position.initial_sl
        risk = None if sl is None else (position.entry_price - sl) * position.direction
        risk = risk if risk is not None and risk > 0 else None
        flags = []
        if risk is None:
            flags.append("no_risk")
        base = self.context._base
        first = position.entry_index
        last = max(first, int(np.searchsorted(base["time"], time)))
        window = slice(first, last + 1)
        mfe, mae, ambiguous = capture.excursions(
            position.side, position.entry_price, config["spread"],
            (base["open"][window], base["high"][window], base["low"][window]), price, trade["reason"],
            position.entry_mode, position.sl, position.tp)
        if ambiguous:
            flags.append("intrabar_ambiguous")
        if position.resized:
            flags.append("resized")
        if not whole:
            flags.append("partial_exit")
        return {
            "id": len(self.trades) + 1, "position_id": position.id, "direction": position.direction,
            "entry_index": int(first), "exit_index": int(last),
            "risk_price": None if risk is None else float(risk),
            "risk_money": None if risk is None else float(risk * unit * self.rate(position.entry_price, position.entry_time)),
            "spread_cost": float(spread_cost), "slippage_cost": float(slippage_cost),
            "costs_total": float(spread_cost + slippage_cost + trade["commission"] - trade["swap"]),
            "mfe_price": mfe, "mae_price": mae,
            "mfe_r": None if risk is None else float(mfe / risk), "mae_r": None if risk is None else float(mae / risk),
            "flags": flags}

    def exit_price(self, bid):
        long = self.context.position.side == "long"
        slip = self.config["slippage"]
        return bid - slip if long else bid + self.config["spread"] + slip

    def exit_at_market(self, time, bid, reason, lots=None):
        long = self.context.position.side == "long"
        self.exit(time, self.exit_price(bid), reason, lots,
                  (0.0 if long else self.config["spread"], self.config["slippage"]))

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

    def execute(self, order, time, bid, slippage=None):
        """Carry the order out at `bid` (plus spread and slippage). Returns "filled", "resized", "flat", or why it did
        not happen ("breached_sl", "zero_size", "insolvent", "insufficient_margin", "position_open")."""
        side, sl, tp, risk, target_r, weight = order
        position = self.context.position
        slip = self.config["slippage"] if slippage is None else slippage
        price = bid + self.config["spread"] + slip if side == "long" else bid - slip
        self.slip = slip
        if position and position.side != side:
            self.exit_at_market(time, bid, "signal")  # costs are booked before the new size is worked out
            position = None
        if side == "flat":
            return "flat"
        sl = None if sl is None else float(sl)
        tp = None if tp is None else float(tp)
        direction = 1 if side == "long" else -1
        if sl is not None and (price - sl) * direction <= 0:
            self.skip("breached_sl")  # the stop is already behind the fill price, in every sizing mode
            return "breached_sl"
        if target_r and sl is not None:
            tp = price + float(target_r) * (price - sl)
        if position:
            if weight is not None:
                self.resize(position, price, bid, time, sl, tp, weight)
                return "resized"
            return "position_open"
        if weight is not None:
            lots = self.weighted(price, weight, self.balance, time)
        else:
            lots = self.size(side, price, sl, risk, time)
        if lots <= 0:
            self.skip("zero_size")
            return "zero_size"
        if self.balance <= 0:
            self.skip("insolvent")
            return "insolvent"
        margin = self.margin_for(lots, price, time)
        if margin > self.balance:
            self.skip("insufficient_margin")
            return "insufficient_margin"
        position = Position(side, lots, time, price, sl, tp)
        position.entry_index, position.margin = self.index, margin
        if self.capture:
            self.positions += 1
            position.id = self.positions
            unit = lots * self.config["contract_size"] * self.rate(price, time)
            position.spread_paid = (self.config["spread"] if side == "long" else 0.0) * unit
            position.slip_paid = slip * unit
        self.context.position = position
        return "filled"

    def resize(self, position, price, bid, time, sl, tp, weight):
        lots = self.weighted(price, weight, self.balance + self.unrealized(bid), time)
        if lots == position.lots:
            return
        self.resizes += 1
        position.resized = True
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
            if self.capture:
                unit = delta * self.config["contract_size"] * self.rate(price, time)
                position.spread_paid += (self.config["spread"] if position.side == "long" else 0.0) * unit
                position.slip_paid += self.slip * unit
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
        spread = 0.0 if position.side == "long" else config["spread"]
        self.exit(time, mark - position.direction * config["slippage"], "stop_out", None, (spread, config["slippage"]))
        return True

    def check_levels(self, time, open_, high, low, target=True):
        """Apply stop/target (and the stop-out) to one base bar. `target=False` leaves the target out: used on the
        bar where a pending order filled inside the bar, where the order of the high and the low is not known."""
        position = self.context.position
        sl, tp, slip = position.sl, position.tp if target else None, self.config["slippage"]
        # An exit of a long sells at the bid; an exit of a short buys at the ask.
        spread = 0.0 if position.side == "long" else self.config["spread"]
        sign = position.direction
        open_, worst, best = open_ + spread, (low if sign > 0 else high) + spread, (high if sign > 0 else low) + spread
        stop = lambda price: self.exit(time, price - sign * slip, "sl", None, (spread, slip))
        target = lambda price: self.exit(time, price, "tp", None, (spread, 0.0))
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

    # --- pending orders ---------------------------------------------------------------------------------------

    def apply_requests(self):
        """Handle the pending order requests the strategy made on the candle that just closed, in call order."""
        context = self.context
        requests, context._requests = context._requests, []
        for kind, payload in requests:
            if kind == "cancel":
                self.finish(payload, "cancelled", "cancelled")
                continue
            self.finish(payload["placed_at"], "cancelled", "replaced")
            record = dict(payload, id=len(self.orders), status="open", status_time=None, fill_price=None, reason=None)
            self.orders.append(record)
            self.active = Pending(record["id"], payload["side"], payload["kind"], payload["price"], payload["sl"],
                                  payload["tp"], payload["risk"], payload["target_r"], payload["weight"],
                                  payload["placed_at"], payload["expires_at"])
        pending = self.active
        context.pending = None if pending is None else {
            "side": pending.side, "kind": pending.kind, "price": pending.price, "sl": pending.sl, "tp": pending.tp,
            "placed_at": pending.placed_at, "expires_at": pending.expires_at}

    def finish(self, time, status, reason=None, fill_price=None):
        """Close the pending order out with its outcome (a no-op without one)."""
        pending = self.active
        if pending is None:
            return
        record = self.orders[pending.id]
        record.update(status=status, status_time=None if time is None else int(time), reason=reason,
                      fill_price=None if fill_price is None else float(fill_price))
        self.active = None

    def pending_bar(self, time, open_, high, low):
        """Expire or fill the pending order on one base bar; True when it filled (the bar is then fully handled).

        The bar is checked for the order only from the moment the order exists (the base bars after the candle that
        placed it). A bar at or after the deadline is too late. Prices are bid prices: a buy level is an ask level, so
        it is compared as `price - spread`. A bar that opens through the level fills at its open, otherwise the order
        fills at its own price; a limit pays no slippage, a stop does."""
        pending = self.active
        if time >= pending.expires_at:
            self.finish(pending.expires_at, "expired", "expired")
            return False
        long = pending.side == "long"
        level = pending.price - (self.config["spread"] if long else 0.0)
        if pending.kind == "limit":
            touched = low <= level if long else high >= level
            gap = open_ <= level if long else open_ >= level
            fill = min(open_, level) if long else max(open_, level)
        else:
            touched = high >= level if long else low <= level
            gap = open_ >= level if long else open_ <= level
            fill = max(open_, level) if long else min(open_, level)
        if not touched:
            return False
        order = (pending.side, pending.sl, pending.tp, pending.risk, pending.target_r, pending.weight)
        slippage = 0.0 if pending.kind == "limit" else None
        outcome = self.execute(order, time, fill, slippage)
        if outcome == "position_open":
            self.skip(outcome)
        if outcome in ("filled", "resized"):
            self.finish(time, "filled", None, self.context.position.entry_price if outcome == "filled" else fill)
            if outcome == "filled":
                self.context.position.entry_mode = "open" if gap else pending.kind
            if self.context.position:
                # Audit F05: a fill and a stop in the same bar. A gap fill is at the open, so the whole bar counts;
                # inside the bar the target is left out (the order of high and low is unknown) but the stop is not.
                self.check_levels(time, open_ if gap else fill, high, low, target=gap)
        else:
            self.finish(time, "rejected", outcome)
        return True

    def unrealized(self, bid):
        position = self.context.position
        if not position:
            return 0.0
        price = bid if position.side == "long" else bid + self.config["spread"]
        return self.value(position.lots, (price - position.entry_price) * position.direction, price, None)


def rollover_nights(times, day_tz, day_hour, triple_day):
    """Swap nights charged on the base bar that opens a new trading day (rollover at `day_hour` local time).

    Only Monday to Friday rollovers are charged; the one of `triple_day` counts three (it carries the weekend)."""
    native = rust_bridge.get_native("aggregate")
    if native is not None:
        return native.rollover_nights(np.ascontiguousarray(times, dtype=np.int64), day_tz, int(day_hour), int(triple_day))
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
                 day=("America/New_York", 17), fx_series=None, decision_log=False) -> dict:
    """`bars` are the strategy candles (with `first` indices into `base`)."""
    config = dict(DEFAULT_CONFIG, **{k: (str(v).upper() if k in TEXT_CONFIG else float(v))
                                     for k, v in config.items() if k in DEFAULT_CONFIG})
    native = rust_bridge.get_native("backtest")
    recorder = decisions.Recorder(len(bars["time"])) if decision_log else None
    if recorder is not None and native is not None and not hasattr(native, "DECISION_LOG"):
        if "1" in (rust_bridge.global_mode(), rust_bridge.module_mode("backtest")):
            raise rust_bridge.RustEngineUnavailable(
                "Modul _dickmove_rs terlalu lama untuk catatan keputusan; build ulang dengan `maturin develop`.")
        native = None
    if native is not None:
        result = _run_backtest_rust(native, base, bars, on_bar, params, config, symbol, timeframe, day, fx_series,
                                    recorder)
    else:
        result = _run_backtest_python(base, bars, on_bar, params, config, symbol, timeframe, day, fx_series, recorder)
    if recorder is not None:
        result["decision_log"] = recorder.export(base["time"], bars["time"])
    return result


def _run_backtest_rust(native, base, bars, on_bar, params, config, symbol, timeframe, day, fx_series,
                       recorder=None) -> dict:
    base_time = np.ascontiguousarray(base["time"], dtype=np.int64)
    base_open = np.ascontiguousarray(base["open"], dtype=np.float64)
    base_high = np.ascontiguousarray(base["high"], dtype=np.float64)
    base_low = np.ascontiguousarray(base["low"], dtype=np.float64)
    base_close = np.ascontiguousarray(base["close"], dtype=np.float64)
    base_vol = np.ascontiguousarray(base["volume"], dtype=np.float64)
    clean_base = {"time": base_time, "open": base_open, "high": base_high,
                  "low": base_low, "close": base_close, "volume": base_vol}

    bars_time = np.ascontiguousarray(bars["time"], dtype=np.int64)
    bars_open = np.ascontiguousarray(bars["open"], dtype=np.float64)
    bars_high = np.ascontiguousarray(bars["high"], dtype=np.float64)
    bars_low = np.ascontiguousarray(bars["low"], dtype=np.float64)
    bars_close = np.ascontiguousarray(bars["close"], dtype=np.float64)
    bars_vol = np.ascontiguousarray(bars["volume"], dtype=np.float64)
    bars_first = np.ascontiguousarray(bars["first"], dtype=np.int64)
    bars_end = np.ascontiguousarray(bars["end"], dtype=np.int64) if "end" in bars else None
    clean_bars = {"time": bars_time, "open": bars_open, "high": bars_high, "low": bars_low,
                  "close": bars_close, "volume": bars_vol, "first": bars_first}
    if bars_end is not None:
        clean_bars["end"] = bars_end

    context = Context(clean_bars, params, symbol, timeframe, clean_base, day)
    context._recorder, context.logging = recorder, recorder is not None
    fx_pair = fx_times = fx_closes = None
    if fx_series is not None:
        fx_pair = str(fx_series["pair"])
        fx_times = np.ascontiguousarray(fx_series["time"], dtype=np.int64)
        fx_closes = np.ascontiguousarray(fx_series["close"], dtype=np.float64)
    if len(base_time):
        # Preserve exact UnsupportedConversion exception type on fail-closed FX checks
        quote_to_account_rate(symbol, config["account_currency"], 1.0, int(base_time[0]),
                              config["fx_rate"], fx_series)

    bufs = context._buffers
    result = native.run_backtest_rust(
        base_time, base_open, base_high, base_low, base_close, base_vol,
        bars_time, bars_open, bars_high, bars_low, bars_close, bars_vol, bars_first, bars_end,
        bufs["time"], bufs["open"], bufs["high"], bufs["low"], bufs["close"], bufs["volume"],
        context, Position, on_bar, config, str(symbol or ""), str(timeframe or ""),
        str(day[0]), int(day[1]), capture.enabled(),
        fx_pair, fx_times, fx_closes,
    )
    result["higher_timeframes"] = sorted(context._htf, key=TIMEFRAMES.__getitem__)
    result["warnings"] = context.warnings
    result["config"] = config
    return result


def _run_backtest_python(base, bars, on_bar, params, config, symbol="", timeframe="",
                         day=("America/New_York", 17), fx_series=None, recorder=None) -> dict:
    """Python reference implementation of `run_backtest`."""
    context = Context(bars, params, symbol, timeframe, base, day)
    context._recorder, context.logging = recorder, recorder is not None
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
            outcome = broker.execute(order, base_time[start], float(base_open[start]))
            if recorder is not None:
                price = context.position.entry_price if outcome == "filled" else decisions.NAN
                recorder.executed(index - 1, outcome, base_time[start], price)
        position = context.position
        waiting = broker.active is not None
        if waiting or (position and (margined or position.sl is not None or position.tp is not None)):
            for i in range(start, end):
                if i > start:
                    broker.rollover(i)
                broker.index = i
                bar = (base_time[i], float(base_open[i]), float(base_high[i]), float(base_low[i]))
                if context.position:
                    broker.check_levels(*bar)
                if broker.active is not None:
                    broker.pending_bar(*bar)
                elif not context.position:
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
        broker.apply_requests()
        equity[index] = context.equity

    if context.position:
        broker.exit_at_market(base_time[int(ends[-1]) - 1], float(bars["close"][-1]), "end")
        equity[-1] = broker.balance

    broker.finish(None, "open_at_end")  # the data ended first: no time of its own
    peaks = np.maximum.accumulate(np.r_[config["capital"], equity])[1:]
    drawdown = peaks - equity
    higher_timeframes = sorted(context._htf, key=TIMEFRAMES.__getitem__)
    return {
        "engine_version": ENGINE_VERSION,
        "higher_timeframes": higher_timeframes,
        "trades": broker.trades,
        "skipped_orders": broker.skipped,
        "fixed_lot_orders": broker.fixed,
        "stop_outs": broker.stop_outs,
        "fills_report": {"swap": float(broker.swap_total), "stop_outs": len(broker.stop_outs),
                         "skipped": broker.skip_reasons, "resizes": broker.resizes,
                         "orders": {status: sum(o["status"] == status for o in broker.orders) for status in ORDER_STATUSES}},
        "orders": broker.orders,
        "metrics": metrics(broker.trades, drawdown, peaks, bars["time"], equity, config["capital"]),
        "warnings": context.warnings,
        "equity": equity_points(bars["time"], equity, drawdown),
        "config": config,
        **({"capture": capture.summary({"trades": broker.trades})} if broker.capture else {}),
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
