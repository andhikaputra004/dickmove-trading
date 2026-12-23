"""Synthetic EURUSD M1 bid/ask for the paper tests. All prices are made up."""
from datetime import datetime, timezone

import numpy as np

from app.paper import calendar

MIN = 60_000
TICK = 0.00001


def ms(text: str) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp() * 1000)


def draft(**over):
    base = {"family": "sintetis", "hypothesis": "BOS menambah ekuitas bersih",
            "window": {"start_ms": ms("2027-01-11T00:00"), "end_ms": ms("2027-02-20T00:00")},
            "costs": {"slippage_ticks": 1, "commission_micro_per_1000": 50_000},
            "account": {"capital": 10_000, "units": 1000},
            "feed": {"source": "fixture sintetis", "rights": "buatan sendiri"}}
    for key, value in over.items():
        base[key] = dict(base.get(key, {}), **value) if isinstance(value, dict) else value
    return base


def bar(t, bid_o, bid_h=None, bid_l=None, bid_c=None, spread=12):
    """[t, bid o h l c, ask o h l c] in integer ticks."""
    bid_h = bid_o if bid_h is None else bid_h
    bid_l = bid_o if bid_l is None else bid_l
    bid_c = bid_o if bid_c is None else bid_c
    bid = [bid_o, bid_h, bid_l, bid_c]
    return [t] + bid + [v + spread for v in bid]


def walk(start="2027-01-11T00:00", minutes=5 * 1440, seed=7, price=110_000, step=9, spread=8):
    """A seeded random walk of `minutes` open-market minutes (weekends are skipped)."""
    rng = np.random.default_rng(seed)
    out, t, last = [], ms(start), price
    while len(out) < minutes:
        if not calendar.is_open(t):
            t += MIN
            continue
        path = last + np.cumsum(rng.integers(-step, step + 1, size=4))
        o, c = last, int(path[-1])
        h, low = int(max(o, path.max())), int(min(o, path.min()))
        out.append(bar(t, o, h, low, c, spread=spread))
        last, t = c, t + MIN
    return out


def csv_bytes(rows) -> bytes:
    head = "time,bid_open,bid_high,bid_low,bid_close,ask_open,ask_high,ask_low,ask_close"
    lines = [head]
    for row in rows:
        stamp = datetime.fromtimestamp(row[0] / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        lines.append(stamp + "," + ",".join("%.5f" % (v * TICK) for v in row[1:]))
    return ("\n".join(lines) + "\n").encode()
