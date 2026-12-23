import base64
import zlib

import numpy as np

VERSION = 1
CODES = ("none", "warmup_htf", "warmup_active", "position_hold", "close_requested", "trend_neutral",
         "short_disabled", "no_touch", "no_reclaim", "signal")
STATUSES = ("", "filled", "breached_sl", "zero_size", "insolvent", "insufficient_margin", "censored_end",
            "position_open", "resized")
CODE_IDS = {name: index for index, name in enumerate(CODES)}
STATUS_IDS = {name: index for index, name in enumerate(STATUSES)}
NAN = float("nan")

ROW = np.dtype([
    ("open", "<i8"), ("decision", "<i8"), ("observed", "<i8"), ("htf_open", "<i8"), ("htf_end", "<i8"),
    ("fill_time", "<i8"), ("fill_price", "<f8"), ("fast", "<f8"), ("slow", "<f8"), ("ma_prev", "<f8"),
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
        row["status"] = STATUS_IDS[status]
        if status == "filled":
            row["fill_time"], row["fill_price"] = time, price

    def export(self, base_times, bar_times):
        if not self.noted:
            return None
        pending = (self.rows["code"] == CODE_IDS["signal"]) & (self.rows["status"] == 0)
        self.rows["status"][pending] = STATUS_IDS["censored_end"]
        first = int(bar_times[0])
        if self.evidence_from is not None:
            first = min(first, self.evidence_from)
        return {"version": VERSION, "rows": len(self.rows), "evidence_from": int(first),
                "evidence_to": int(base_times[-1]), "data": encode(self.rows)}


def encode(rows):
    return base64.b64encode(zlib.compress(rows.tobytes(), 1)).decode("ascii")


def decode(data):
    return np.frombuffer(zlib.decompress(base64.b64decode(data)), dtype=ROW)
