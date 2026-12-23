import base64
import os
import zlib

import numpy as np

VERSION = 1
STRATEGY = "mtf_trend_pullback"
MAX_ROWS = 250_000
CODES = ("none", "warmup_htf", "warmup_active", "position_hold", "close_requested", "trend_neutral",
         "short_disabled", "no_touch", "no_reclaim", "signal")
STATUSES = ("", "filled", "breached_sl", "zero_size", "insolvent", "insufficient_margin", "censored_end",
            "position_open", "resized")
CODE_IDS = {name: index for index, name in enumerate(CODES)}
STATUS_IDS = {name: index for index, name in enumerate(STATUSES)}
NAN = float("nan")

ROW = np.dtype([
    ("open", "<i8"), ("decision", "<i8"), ("observed", "<i8"), ("htf_open", "<i8"), ("htf_end", "<i8"),
    ("outcome_time", "<i8"), ("fill_price", "<f8"), ("fast", "<f8"), ("slow", "<f8"), ("ma_prev", "<f8"),
    ("ma_now", "<f8"), ("prev_close", "<f8"), ("close", "<f8"), ("atr", "<f8"),
    ("code", "u1"), ("side", "i1"), ("status", "u1"),
])


class Recorder:
    def __init__(self, count):
        self.rows = np.zeros(count, dtype=ROW)
        self.evidence_from = None
        self.noted = False

    def note(self, index, open_, decision, observed, code, htf, used, side,
             fast, slow, ma_prev, ma_now, prev_close, close, atr):
        htf_open = htf_end = -1
        if htf is not None and htf._count:
            times, last = htf._data["time"], htf._count - 1
            htf_open, htf_end = times[last], htf._data["end"][last]
            if used:
                first = times[last + 1 - used]
                if self.evidence_from is None or first < self.evidence_from:
                    self.evidence_from = first
        self.rows[index] = (open_, decision, observed, htf_open, htf_end, -1, NAN, fast, slow, ma_prev, ma_now,
                            prev_close, close, atr, CODE_IDS[code], side, 0)
        self.noted = True

    def executed(self, index, status, time, price):
        row = self.rows[index]
        if row["code"] != CODE_IDS["signal"]:
            return
        row["status"], row["outcome_time"] = STATUS_IDS[status], time
        if status == "filled":
            row["fill_price"] = price

    def export(self, base_times, bar_times):
        if not self.noted:
            return None
        pending = (self.rows["code"] == CODE_IDS["signal"]) & (self.rows["status"] == 0)
        self.rows["status"][pending] = STATUS_IDS["censored_end"]
        self.rows["outcome_time"][pending] = base_times[-1]
        first = int(bar_times[0])
        if self.evidence_from is not None:
            first = min(first, self.evidence_from)
        return {"version": VERSION, "rows": len(self.rows), "evidence_from": int(first),
                "evidence_to": int(base_times[-1]), "data": encode(self.rows)}


def encode(rows):
    return base64.b64encode(zlib.compress(rows.tobytes(), 1)).decode("ascii")


def decode(data):
    return np.frombuffer(zlib.decompress(base64.b64decode(data)), dtype=ROW)


def enabled():
    return os.environ.get("DICKMOVE_DECISION_LOG", "1") != "0"


def view(rows, as_of=None):
    if as_of is None:
        return rows
    seen = rows[rows["observed"] <= as_of].copy()
    later = seen["outcome_time"] > as_of
    seen["status"][later] = 0
    seen["outcome_time"][later] = -1
    seen["fill_price"][later] = NAN
    return seen


def setups(rows):
    code, side = rows["code"], rows["side"]
    candidate = (code == CODE_IDS["no_reclaim"]) | (code == CODE_IDS["signal"])
    joined = np.zeros(len(rows), dtype=bool)
    joined[1:] = candidate[1:] & candidate[:-1] & (side[1:] == side[:-1]) & (code[:-1] != CODE_IDS["signal"])
    index = np.arange(len(rows))
    first = np.maximum.accumulate(np.where(candidate & ~joined, index, -1)) if len(rows) else index
    ends = candidate.copy()
    ends[:-1] &= ~joined[1:]
    return np.where(candidate, first, -1), ends


def summary(rows):
    reasons = np.bincount(rows["code"], minlength=len(CODES))
    _, ends = setups(rows)
    signal = rows["code"] == CODE_IDS["signal"]
    running = int(ends[-1] and not signal[-1]) if len(rows) else 0
    total, signals = int(ends.sum()), int(signal.sum())
    statuses = np.bincount(rows["status"][signal], minlength=len(STATUSES))
    outcomes = {name: int(statuses[i]) for i, name in enumerate(STATUSES) if name and statuses[i]}
    outcomes.setdefault("filled", 0)
    if statuses[0]:
        outcomes["pending"] = int(statuses[0])
    rejected = sum(value for name, value in outcomes.items() if name not in ("filled", "censored_end", "pending"))
    decided = outcomes["filled"] + rejected
    return {"bars": len(rows), "reasons": {name: int(reasons[i]) for i, name in enumerate(CODES) if reasons[i]},
            "setups": total, "signal": signals, "cancelled_trend": total - signals - running, "running": running,
            "outcomes": outcomes, "reclaim_rate": signals / total if total else None,
            "fill_rate": outcomes["filled"] / decided if decided else None}


def page(rows, trades, after=-1, limit=200, code=None, side=None):
    mask = np.ones(len(rows), dtype=bool)
    mask[:max(after + 1, 0)] = False
    if code is not None:
        mask &= rows["code"] == CODE_IDS[code]
    if side is not None:
        mask &= rows["side"] == (1 if side == "long" else -1)
    found = np.flatnonzero(mask)
    chosen = found[:limit]
    ids, _ = setups(rows)
    entries = {trade["entry_time"]: number for number, trade in enumerate(trades)}
    items = [_item(int(i), rows[i], int(ids[i]), entries) for i in chosen]
    return {"items": items, "next_after": int(chosen[-1]) if len(found) > limit else None}


def _item(bar, row, setup, entries):
    value = dict(zip(ROW.names, row.item()))
    number = lambda name: value[name] if np.isfinite(value[name]) else None
    stamp = lambda name: value[name] if value[name] >= 0 else None
    status = STATUSES[value["status"]] or None
    return {"bar": bar, "open_ms": value["open"], "decision_ms": value["decision"], "observed_ms": value["observed"],
            "code": CODES[value["code"]], "side": {1: "long", -1: "short"}.get(value["side"]),
            "htf_open_ms": stamp("htf_open"), "htf_end_ms": stamp("htf_end"),
            **{name: number(name) for name in ("fast", "slow", "ma_prev", "ma_now", "prev_close", "close", "atr",
                                               "fill_price")},
            "status": status, "outcome_ms": stamp("outcome_time"),
            "trade": entries.get(value["outcome_time"]) if status == "filled" else None,
            "setup": setup if setup >= 0 else None}
