"""One virtual account on M1 bid/ask bars. No network, no order client: fills are arithmetic.

Prices are integer ticks of 0.00001, money is integer millionths of the account currency, so two runs agree exactly.
A bar is `[t, bid open, high, low, close, ask open, high, low, close]`."""
from . import calendar

MICRO_PER_TICK_UNIT = 10  # one EUR moving one tick = USD 0.00001 = 10 millionths
UNIT_MICRO_EUR = 1_000_000


def _div(a: int, b: int) -> int:
    """a / b rounded half to even, exactly (b > 0)."""
    q, r = divmod(a, b)
    return q + (2 * r > b or (2 * r == b and q % 2))


def to_account(quote_micro: int, currency: str, bid: int, ask: int) -> int:
    """USD (quote) to the account currency: a profit is sold at the ask, a loss bought back at the bid."""
    if currency == "USD":
        return quote_micro
    return _div(quote_micro * 100_000, ask if quote_micro >= 0 else bid)


class Arm:
    def __init__(self, name: str, manifest: dict):
        self.name = name
        self.costs, self.account = manifest["costs"], manifest["account"]
        self.holidays = tuple(manifest["holidays"])
        self.currency = self.account["currency"]
        self.cash = self.equity = self.account["capital"] * UNIT_MICRO_EUR
        self.position, self.order, self.last, self.fills = None, None, None, 0

    def dump(self) -> dict:
        return {"cash": self.cash, "equity": self.equity, "position": self.position and dict(self.position),
                "order": self.order and dict(self.order), "last": self.last and list(self.last), "fills": self.fills}

    def load(self, state: dict):
        for key, value in state.items():
            setattr(self, key, dict(value) if isinstance(value, dict) else value)

    # --- instructions ---

    def submit(self, order: dict) -> dict:
        self.order = dict(order)
        return self.order

    def cancel(self, reason: str) -> list:
        if not self.order:
            return []
        order, self.order = self.order, None
        return [self._event("order_cancelled", reason=reason, order_id=order["order_id"], setup=order["setup"])]

    def exit_intent(self, reason: str, decision_at: int, eligible_at=None):
        eligible_at = decision_at if eligible_at is None else eligible_at
        if self.position and not (self.position.get("exit") and self.position["exit"][2] <= eligible_at):
            self.position["exit"] = [reason, decision_at, eligible_at]  # the earliest intent wins

    # --- one bar ---

    def on_bar(self, bar) -> list:
        events = []
        t = bar[0]
        if self.position and self.last:
            events += self._swap(self.last[0], t)
        self._at_open(bar, events)
        if self.position:
            self._protect(bar, events)
        elif self.order:
            self._pending(bar, events)
        if self.position:
            self._stop_out(bar, events)
        self.last = list(bar)
        self.equity = self.cash + self._floating(bar[4], bar[8])
        return events

    def _event(self, kind, **data) -> dict:
        return dict(data, kind=kind, arm=self.name)

    def _post(self, events, posting_id, component, amount, **extra):
        self.cash += amount
        events.append(self._event("posting", posting_id=posting_id, component=component, amount=amount, **extra))

    def _commission(self, units: int) -> int:
        return max(_div(units * self.costs["commission_micro_per_1000"], 1000), self.costs["commission_min_micro"])

    def _margin(self, units, bid, ask) -> int:
        """Notional of `units` EUR in the account currency, over the leverage."""
        notional = units * UNIT_MICRO_EUR if self.currency == "EUR" else units * ask * MICRO_PER_TICK_UNIT
        return _div(notional, self.account["leverage"])

    def _floating(self, bid, ask) -> int:
        p = self.position
        if not p:
            return 0
        move = bid - p["price"] if p["side"] > 0 else p["price"] - ask
        return to_account(move * p["units"] * MICRO_PER_TICK_UNIT, self.currency, bid, ask)

    def _swap(self, previous, t) -> list:
        p, events = self.position, []
        per_night = self.costs["swap_long_micro_per_1000" if p["side"] > 0 else "swap_short_micro_per_1000"]
        if not per_night:
            return events
        for day, nights in calendar.rollovers(previous, t, self.holidays, self.costs["swap_triple_day"]):
            self._post(events, "swap:%s:%s" % (p["id"], day), "swap", _div(p["units"] * per_night * nights, 1000),
                       date=day, position=p["id"])
        return events

    def _exit(self, events, bar, price, reason, **extra):
        p = self.position
        t, bid, ask = bar[0], bar[1], bar[5]
        gross = to_account((price - p["price"]) * p["side"] * p["units"] * MICRO_PER_TICK_UNIT, self.currency, bid, ask)
        events.append(self._event("exit", time=t, price=price, reason=reason, gross=gross, units=p["units"],
                                  position=p["id"], setup=p["setup"], **extra))
        self._post(events, "%s:exit:pnl" % p["id"], "pnl", gross, position=p["id"])
        commission = self._commission(p["units"])
        if commission:
            self._post(events, "%s:exit:commission" % p["id"], "commission", -commission, position=p["id"])
        self.position = None

    def _market_price(self, side_of_trade: int, bid: int, ask: int) -> int:
        slip = self.costs["slippage_ticks"]
        return ask + slip if side_of_trade > 0 else bid - slip

    def _at_open(self, bar, events):
        t, bid, ask = bar[0], bar[1], bar[5]
        p = self.position
        if p:
            mark = bid if p["side"] > 0 else ask
            sl, tp = p["sl"], p["tp"]
            if sl is not None and (mark - sl) * p["side"] <= 0:  # gapped to or through the stop
                self._exit(events, bar, self._market_price(-p["side"], bid, ask), "sl")
            elif tp is not None and (mark - tp) * p["side"] >= 1 and t >= p["tp_from"]:
                self._exit(events, bar, tp, "tp")
            elif p.get("exit") and t >= p["exit"][2]:
                reason, decided, _ = p["exit"]
                self._exit(events, bar, self._market_price(-p["side"], bid, ask), reason, decision_at=decided,
                           delay_ms=t - decided)
            return
        o = self.order
        if not o or t < o["eligible_at"]:
            return
        if o["expires_at"] is not None and t >= o["expires_at"]:
            events += self.cancel("expired")
        elif o["kind"] == "market":
            self._fill(events, bar, self._market_price(o["side"], bid, ask), intrabar=False)

    def _pending(self, bar, events):
        o = self.order
        if not o or o["kind"] == "market" or bar[0] < o["eligible_at"]:
            return
        side, level = o["side"], o["price"]
        ask_o, ask_h, ask_l, bid_o, bid_h, bid_l = bar[5], bar[6], bar[7], bar[1], bar[2], bar[3]
        if o["kind"] == "limit":
            through = ask_l <= level - 1 if side > 0 else bid_h >= level + 1
            price = level
        else:
            through = ask_h >= level if side > 0 else bid_l <= level
            slip = self.costs["slippage_ticks"]
            price = max(level, ask_o) + slip if side > 0 else min(level, bid_o) - slip
        if not through:
            return
        at_open = (ask_o if side > 0 else bid_o) == price if o["kind"] == "limit" else False
        self._fill(events, bar, price, intrabar=not at_open)
        if self.position:
            self._protect(bar, events)

    def _fill(self, events, bar, price, intrabar):
        o, t, bid, ask = self.order, bar[0], bar[1], bar[5]
        side, units, sl = o["side"], o["units"], o["sl"]
        exit_mark = bid if side > 0 else ask
        reason = None
        if ask - bid > self.costs["max_spread_ticks"]:
            reason = "spread"
        elif units > self.account["max_units"]:
            reason = "size"
        elif sl is not None and ((price - sl) * side <= 0 or (not intrabar and (exit_mark - sl) * side <= 0)):
            reason = "breached_sl"
        elif self._margin(units, bid, ask) > self.cash:
            reason = "margin"
        if reason:
            events += self.cancel(reason)
            return
        tp = o["tp"]
        if tp is None and o["target_r"] is not None and sl is not None:
            tp = price + side * int(round(o["target_r"] * abs(price - sl)))
        self.fills += 1
        identity = "%s:%s:%d" % (self.name, o["setup"], self.fills)
        self.order = None
        self.position = {"id": identity, "setup": o["setup"], "side": side, "units": units, "price": price, "sl": sl,
                         "tp": tp, "time": t, "tp_from": t + 60_000 if intrabar else t}
        events.append(self._event("fill", time=t, price=price, units=units, side=side, sl=sl, tp=tp,
                                  order_id=o["order_id"], position=identity, setup=o["setup"],
                                  decision_at=o["decision_at"], spread=ask - bid))
        commission = self._commission(units)
        if commission:
            self._post(events, "%s:entry:commission" % identity, "commission", -commission, position=identity)

    def _protect(self, bar, events):
        """Stop before target when one bar holds both; say so, with what the other order of events would give."""
        p = self.position
        side, sl, tp = p["side"], p["sl"], p["tp"]
        adverse = bar[3] if side > 0 else bar[6]
        favourable = bar[2] if side > 0 else bar[7]
        hit_sl = sl is not None and (adverse - sl) * side <= 0
        hit_tp = tp is not None and bar[0] >= p["tp_from"] and (favourable - tp) * side >= 1
        if hit_sl:
            slip = self.costs["slippage_ticks"]
            extra = {"ambiguous": True, "tp_first_price": tp} if hit_tp else {}
            self._exit(events, bar, sl - side * slip, "sl", **extra)
        elif hit_tp:
            self._exit(events, bar, tp, "tp")

    def _stop_out(self, bar, events):
        p, level = self.position, self.account["stop_out_percent"]
        worst_bid, worst_ask = bar[3], bar[6]
        equity = self.cash + self._floating(worst_bid, worst_ask)
        if level and equity * 100 < self._margin(p["units"], worst_bid, worst_ask) * level:
            price = self._market_price(-p["side"], worst_bid, worst_ask)
            self._exit(events, bar, price, "stop_out")
