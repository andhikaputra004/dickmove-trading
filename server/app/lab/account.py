"""Q10: one balance for several markets, minute by minute.

With one market this is the reference broker (`backtest.Broker`) for market entries with a stop, an R target and a
time exit: same fills, swaps, stop-out and daily equity. With several, each minute runs in this order: swaps, time
exits, gaps through a level at the open, then the batch of new entries (which sees opens only, never the high or low of
the minute that is just starting), then, with two or more positions, the stop-out on all opens together (largest loss
first), then stops, targets and the stop-out inside the minute. Entries that do not fit the free
margin together are scaled down pro rata and rounded down to the lot step, so no market has priority.

This is the reference; `dickmove_core::lab_account` is the same algorithm (compared in the tests)."""
import math

import numpy as np

from .. import rust_bridge

LOT_STEP = 0.01
REASONS = ("signal", "sl", "tp", "stop_out", "end")
EVENTS = ("breached_sl", "zero_size", "insolvent", "insufficient_margin", "scaled", "position_open")


def native():
    module = rust_bridge.get_native()
    return module if module is not None and hasattr(module, "lab_account") else None


def lots_down(raw: float) -> float:
    return round(math.floor(raw / LOT_STEP + 1e-9) * LOT_STEP, 2)


def simulate(sleeves: list, account: dict, day_of=None, backend=None) -> dict:
    """`sleeves`: one dict per market (see `portfolio.sleeve`); `account`: capital, stop_out_level (margin level as a
    fraction, 0 = none), sizing "fixed" | "risk", risk_percent. -> trades, events, one row per trading day."""
    from .portfolio import session_day
    sleeves = sorted(sleeves, key=lambda s: s["symbol"])
    if len({s["symbol"] for s in sleeves}) != len(sleeves):
        raise ValueError("Satu simbol hanya boleh sekali dalam satu rekening.")
    times = np.unique(np.concatenate([np.asarray(s["time"], dtype=np.int64) for s in sleeves]))
    days = (day_of or session_day)(times)
    if backend is None:
        backend = "rust" if native() is not None else "python"
    run = _simulate_rust if backend == "rust" else _simulate_python
    out = run(sleeves, {"capital": float(account["capital"]),
                        "stop_out_level": float(account.get("stop_out_level", 0.5)),
                        "risk": account.get("sizing", "fixed") == "risk",
                        "risk_percent": float(account.get("risk_percent", 0.0))}, times, days)
    symbols = [s["symbol"] for s in sleeves]
    for row in out["trades"] + out["events"]:
        row["symbol"] = symbols[row["symbol"]]
    for row in out["days"]:
        row["session_date"] = str(np.datetime64(int(row.pop("day")), "D"))
        row["contribution"] = dict(zip(symbols, row["contribution"]))
        row["notional"] = dict(zip(symbols, row["notional"]))
        row["residual"] = row["equity_close"] - account["capital"] - sum(row["contribution"].values())
    return out


class _Position:
    __slots__ = ("side", "lots", "entry_time", "entry", "sl", "tp", "margin", "swap", "entry_index", "tag")


def _simulate_python(sleeves, account, times, days):
    n = len(sleeves)
    capital, stop_level = account["capital"], account["stop_out_level"]
    at = []  # per market: timeline position -> index of its bar, or -1
    for s in sleeves:
        if not len(s["time"]):
            at.append(np.full(len(times), -1))
            continue
        found = np.searchsorted(s["time"], times)
        found = np.minimum(found, len(s["time"]) - 1)
        at.append(np.where(np.asarray(s["time"])[found] == times, found, -1))
    intents = [{} for _ in range(n)]
    busy = set()
    for j, s in enumerate(sleeves):
        for intent in s["intents"]:
            intents[j].setdefault(int(intent["at"]), []).append(intent)
            busy.add(int(np.searchsorted(times, s["time"][int(intent["at"])])))
    busy = sorted(busy)
    day_end = np.flatnonzero(np.r_[days[1:] != days[:-1], True]).tolist()
    balance, positions = capital, [None] * n
    realized, last = [0.0] * n, [None] * n
    trades, events, rows = [], [], []
    lowest = None

    def rate(j, price):
        s = sleeves[j]
        return 1.0 / price if s["inverse"] else s["rate"]

    def value(j, lots, move, price):
        return move * lots * sleeves[j]["contract_size"] * rate(j, price)

    def mark_price(j, bid):
        return bid if positions[j].side == 1 else bid + sleeves[j]["spread"]

    def unrealized(j, bid):
        p, price = positions[j], mark_price(j, bid)
        return value(j, p.lots, (price - p.entry) * p.side, price)

    def used_margin():
        return sum(p.margin for p in positions if p is not None)

    def close(j, time, price, reason):
        nonlocal balance
        p, s = positions[j], sleeves[j]
        commission = s["commission"] * p.lots
        gross = value(j, p.lots, (price - p.entry) * p.side, price)
        balance += gross - commission
        pnl = gross - commission + p.swap
        realized[j] += pnl
        trades.append({"symbol": j, "side": "long" if p.side == 1 else "short", "lots": p.lots,
                       "entry_time": p.entry_time, "entry_price": p.entry, "exit_time": int(time),
                       "exit_price": float(price), "commission": commission, "swap": p.swap, "pnl": pnl,
                       "reason": reason, "tag": p.tag,
                       "entry_notional": p.lots * s["contract_size"] * p.entry * rate(j, p.entry),
                       "exit_notional": p.lots * s["contract_size"] * float(price) * rate(j, float(price))})
        positions[j] = None

    def market_exit(j, time, bid, reason):
        p, slip = positions[j], sleeves[j]["slippage"]
        close(j, time, bid - slip if p.side == 1 else bid + sleeves[j]["spread"] + slip, reason)

    def record(k):
        nonlocal lowest
        contribution, notional = [], []
        equity = balance
        for j in range(n):
            p = positions[j]
            open_part = 0.0
            notion = 0.0
            if p is not None:
                floating = unrealized(j, last[j])
                equity += floating
                open_part = floating + p.swap
                price = mark_price(j, last[j])
                notion = p.lots * sleeves[j]["contract_size"] * price * rate(j, price)
            contribution.append(realized[j] + open_part)
            notional.append(notion)
        rows.append({"day": int(days[k]), "equity_close": equity, "margin": used_margin(), "min_level": lowest,
                     "contribution": contribution, "notional": notional})
        lowest = None

    k, next_day, next_busy, total = 0, 0, 0, len(times)
    while k < total:
        if all(p is None for p in positions):  # nothing can happen before the next intent
            while next_busy < len(busy) and busy[next_busy] < k:
                next_busy += 1
            target = busy[next_busy] if next_busy < len(busy) else total
            while next_day < len(day_end) and day_end[next_day] < target:
                record(day_end[next_day])
                next_day += 1
            if target >= total:
                break
            k = target
        time = int(times[k])
        here = [j for j in range(n) if at[j][k] >= 0]
        index = {j: int(at[j][k]) for j in here}
        opening = {j: float(sleeves[j]["open"][index[j]]) for j in here}
        for j in range(n):  # the last close before this minute, also for markets that were skipped while flat
            found = index[j] if j in index else int(np.searchsorted(sleeves[j]["time"], time))
            last[j] = float(sleeves[j]["close"][found - 1]) if found > 0 else None
        for j in here:  # swaps of the rollover this bar opens
            p, s = positions[j], sleeves[j]
            if p is not None and p.entry_index < index[j]:
                nights = int(s["nights"][index[j]])
                if nights:
                    swap = p.lots * s["swap_long" if p.side == 1 else "swap_short"] * nights
                    p.swap += swap
                    balance += swap
        wanted = []
        for j in here:  # what the strategy decided on the candle that just closed
            for intent in intents[j].get(index[j], ()):
                if intent["kind"] == "exit":
                    if positions[j] is not None:
                        market_exit(j, time, opening[j], "signal")
                else:
                    wanted.append((j, intent))
        held = [None if p is None else p.side for p in positions]  # what an order of this minute meets
        opposite = {j for j, intent in wanted if held[j] is not None and int(intent["direction"]) != held[j]}
        for j in here:  # gaps through a level are known at the open
            p, s = positions[j], sleeves[j]
            if p is None or j in opposite:  # an opposite order closes it first, as in the reference
                continue
            spread = 0.0 if p.side == 1 else s["spread"]
            price = opening[j] + spread
            if (price - p.sl) * p.side <= 0:
                close(j, time, price - p.side * s["slippage"], "sl")
            elif p.tp is not None and (price - p.tp) * p.side >= 0:
                close(j, time, price, "tp")
        if wanted:
            batch = []
            for j, intent in wanted:
                s, side = sleeves[j], int(intent["direction"])
                price = opening[j] + s["spread"] + s["slippage"] if side == 1 else opening[j] - s["slippage"]
                if positions[j] is not None and positions[j].side != side:
                    market_exit(j, time, opening[j], "signal")
                stop = float(intent["stop"])
                note = {"symbol": j, "time": time, "wanted": 0.0, "lots": 0.0}
                if (price - stop) * side <= 0:
                    events.append(dict(note, reason="breached_sl"))
                    continue
                if held[j] == side:
                    events.append(dict(note, reason="position_open"))
                    continue
                batch.append((j, side, price, stop, float(intent.get("target_r") or 0.0), int(intent.get("tag", 0))))
            equity = balance
            for j in range(n):
                if positions[j] is not None:
                    equity += unrealized(j, opening.get(j, last[j]))
            free = equity - used_margin()
            sized = []
            for j, side, price, stop, target_r, tag in batch:
                s = sleeves[j]
                if account["risk"]:
                    loss = ((price - stop) * side + s["slippage"]) * s["contract_size"] * rate(j, price) + s["commission"]
                    lots = lots_down(max(equity, 0.0) * account["risk_percent"] / 100 * s["weight"] / loss)
                else:
                    lots = float(s["lots"])
                note = {"symbol": j, "time": time, "wanted": lots, "lots": 0.0}
                if lots <= 0:
                    events.append(dict(note, reason="zero_size"))
                elif balance <= 0:
                    events.append(dict(note, reason="insolvent"))
                else:
                    margin = 0.0 if s["leverage"] <= 0 else lots * s["contract_size"] * price * rate(j, price) / s["leverage"]
                    sized.append((j, side, price, stop, target_r, tag, lots, margin + s["commission"] * lots))
            need = 0.0
            for item in sized:
                need += item[7]
            alone = len(sized) == 1 and all(p is None for p in positions)
            if alone:  # one order in an empty account: the reference rule, refused whole when margin > balance
                margin = sized[0][7] - sleeves[sized[0][0]]["commission"] * sized[0][6]
                factor = 1.0 if margin <= balance else 0.0
            else:
                factor = 1.0 if need <= free or need <= 0 else max(free, 0.0) / need
            for j, side, price, stop, target_r, tag, wanted_lots, _ in sized:
                s = sleeves[j]
                lots = wanted_lots if factor >= 1.0 else lots_down(wanted_lots * factor)
                if factor < 1.0:
                    events.append({"symbol": j, "time": time, "wanted": wanted_lots, "lots": max(lots, 0.0),
                                   "reason": "scaled" if lots > 0 else "insufficient_margin"})
                if lots <= 0:
                    continue
                p = _Position()
                p.side, p.lots, p.entry_time, p.entry, p.sl, p.tag = side, lots, time, price, stop, tag
                p.tp = price + target_r * (price - stop) if target_r else None
                p.margin = 0.0 if s["leverage"] <= 0 else lots * s["contract_size"] * price * rate(j, price) / s["leverage"]
                p.swap, p.entry_index = 0.0, index[j]
                positions[j] = p
        # audit H: the opens of one minute are known together, so the account is judged on all of them before any
        # position is liquidated. With one open position the per bar rule below is the reference broker's.
        if stop_level > 0 and sum(p is not None for p in positions) > 1:
            while True:
                margin = used_margin()
                if margin <= 0:
                    break
                equity = balance
                for j in range(n):
                    if positions[j] is not None:
                        equity += unrealized(j, opening.get(j, last[j]))
                level = equity / margin
                lowest = level if lowest is None or level < lowest else lowest
                quoted = [j for j in here if positions[j] is not None and sleeves[j]["leverage"] > 0]
                if level > stop_level or not quoted:
                    break
                worst = min(quoted, key=lambda j: (unrealized(j, opening[j]), j))  # largest loss, then symbol
                p = positions[worst]
                close(worst, time, mark_price(worst, opening[worst]) - p.side * sleeves[worst]["slippage"],
                      "stop_out")
        for j in here:  # stops, targets and the stop-out on this minute
            p, s = positions[j], sleeves[j]
            if p is None:
                continue
            side, slip = p.side, s["slippage"]
            spread = 0.0 if side == 1 else s["spread"]
            high, low = float(s["high"][index[j]]), float(s["low"][index[j]])
            start = opening[j] + spread
            worst = (low if side == 1 else high) + spread
            best = (high if side == 1 else low) + spread
            breached = (worst - p.sl) * side <= 0
            if (start - p.sl) * side <= 0:
                close(j, time, start - side * slip, "sl")
                continue
            if p.tp is not None and (start - p.tp) * side >= 0:
                close(j, time, start, "tp")
                continue
            margin = used_margin()
            if stop_level > 0 and s["leverage"] > 0 and margin > 0:
                mark = p.sl if breached else worst
                equity = balance + value(j, p.lots, (mark - p.entry) * side, mark)
                for other in range(n):
                    if other != j and positions[other] is not None:
                        equity += unrealized(other, opening.get(other, last[other]))
                level = equity / margin
                lowest = level if lowest is None or level < lowest else lowest
                if level <= stop_level:
                    close(j, time, mark - side * slip, "stop_out")
                    continue
            if breached:
                close(j, time, p.sl - side * slip, "sl")
            elif p.tp is not None and (best - p.tp) * side >= 0:
                close(j, time, p.tp, "tp")
        for j in here:
            last[j] = float(sleeves[j]["close"][index[j]])
        if next_day < len(day_end) and k == day_end[next_day]:
            record(k)
            next_day += 1
        k += 1
    if any(p is not None for p in positions):
        for j in range(n):
            if positions[j] is not None:
                market_exit(j, int(sleeves[j]["time"][-1]), float(sleeves[j]["close"][-1]), "end")
        rows[-1].update(equity_close=balance, margin=0.0, contribution=list(realized), notional=[0.0] * n)
    return {"trades": trades, "events": events, "days": rows}


def _simulate_rust(sleeves, account, times, days):
    def floats(values):
        return np.ascontiguousarray(values, dtype=np.float64)

    def ints(values):
        return np.ascontiguousarray(values, dtype=np.int64)

    markets = []
    for s in sleeves:
        intents = sorted(s["intents"], key=lambda i: int(i["at"]))
        markets.append((ints(s["time"]), floats(s["open"]), floats(s["high"]), floats(s["low"]), floats(s["close"]),
                        ints(s["nights"]),
                        [float(s[k]) for k in ("spread", "slippage", "commission", "swap_long", "swap_short",
                                               "contract_size", "leverage", "lots", "rate", "weight")],
                        bool(s["inverse"]),
                        [(int(i["at"]), i["kind"] == "exit", int(i.get("direction", 0)), float(i.get("stop", 0.0)),
                          float(i.get("target_r") or 0.0), int(i.get("tag", 0))) for i in intents]))
    trades, events, rows = native().lab_account(markets, ints(times), ints(days), account["capital"],
                                                account["stop_out_level"], account["risk"], account["risk_percent"])
    keys = ("symbol", "side", "lots", "entry_time", "entry_price", "exit_time", "exit_price", "commission", "swap",
            "pnl", "reason", "tag", "entry_notional", "exit_notional")
    out = []
    for row in trades:
        trade = dict(zip(keys, row))
        trade["side"] = "long" if trade["side"] == 1 else "short"
        trade["reason"] = REASONS[trade["reason"]]
        out.append(trade)
    return {"trades": out,
            "events": [{"symbol": s, "time": t, "wanted": w, "lots": lots, "reason": EVENTS[r]}
                       for s, t, w, lots, r in events],
            "days": [{"day": d, "equity_close": e, "margin": m, "min_level": level, "contribution": c, "notional": v}
                     for d, e, m, level, c, v in rows]}
