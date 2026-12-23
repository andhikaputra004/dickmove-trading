"""One input at a time: M1 bars and operator commands in, events out. No clock, no file, no network.

M15 / H1 / H4 are built from the bid. The opportunity rule is `lab.detector.detect` on a rolling window, so the
control arm and the BOS arm read one population. Every input extends a digest over the events and the account state;
two runs agree on a prefix exactly when their digests agree."""
import hashlib

import numpy as np

from ..lab import detector
from ..lab.spec import canonical
from . import calendar
from .broker import Arm, UNIT_MICRO_EUR

ARMS = ("control", "bos")
WARMUP_M15 = 192  # 48 hours of unbroken M15 bars before the first order
SYMBOL = "EURUSD"


def setup_id(sweep_end: int, direction: int) -> str:
    text = "%s|%d|%d|v%d" % (SYMBOL, sweep_end, direction, detector.VERSION)  # same id as the lab
    return hashlib.sha256(text.encode()).hexdigest()[:16]


class Reducer:
    STATE = ("partial", "m15", "h1", "h4", "count", "segment", "run", "last_ts", "accepted", "setups", "paused",
             "degraded", "stopped", "sealed", "queued", "day", "digest")

    def __init__(self, manifest: dict, backend=None):
        self.manifest, self.backend = manifest, backend
        self.rule, self.window = manifest["rule"], manifest["window"]
        self.holidays = tuple(manifest["holidays"])
        self.params = detector.Params(**{k: self.rule[k] for k in ("lookback_h1", "pivot_wing", "pivot_window",
                                                                   "wait_bars", "lockout_bars")})
        self.keep = max((self.params.lookback_h1 + 2) * 4, self.params.pivot_window + 8, 64) + 16
        self.arms = {name: Arm(name, manifest) for name in ARMS}
        self.partial = {"M15": None, "H1": None, "H4": None}  # [open, end, high, low, close]
        self.m15, self.h1, self.h4 = [], [], []  # closed candles [open, end, high, low, close(, segment)]
        self.count, self.segment, self.run = 0, 0, 0  # M15 bars ever, gaps, M15 bars since the last gap
        self.last_ts, self.accepted, self.setups = None, None, {}
        self.paused = self.degraded = self.stopped = self.sealed = False
        self.queued = []  # commands [name, at, eligible_at, from] given for bars that have not arrived yet
        self.day, self.digest = None, ""

    def dump(self) -> dict:
        out = {key: getattr(self, key) for key in self.STATE}
        out["arms"] = {name: arm.dump() for name, arm in self.arms.items()}
        return out

    def load(self, state: dict):
        for key in self.STATE:
            setattr(self, key, state[key])
        for name, arm in self.arms.items():
            arm.load(state["arms"][name])

    def status(self) -> str:
        if self.sealed:
            return "SEALED"
        paused, degraded, stopped = self.paused, self.degraded, self.stopped
        for name, *_ in self.queued:  # what was asked already counts for the status
            stopped = stopped or name == "stop"
            paused = name == "pause" or (paused and name != "resume")
            degraded = degraded and name != "resume"
        if stopped:
            return "STOP_PENDING"
        if degraded:
            return "DEGRADED"
        if paused:
            return "PAUSED"
        warm = self.run >= WARMUP_M15 and self.last_ts is not None and self.last_ts >= self.window["start_ms"]
        return "RUNNING" if warm else "WARMING"

    def apply(self, item: list) -> list:
        """`["bar", t, bid o h l c, ask o h l c]` or `["cmd", name, reason, at, eligible_at, from]`: the command acts
        on bars from `from` on (default `at`), its exit fills from `eligible_at` on."""
        if self.sealed:
            return []
        events = []
        if item[0] == "bar":
            self._bar(item[1:], events)
        else:
            self._command(item, events)
        arms = [[a.cash, a.equity, a.position and a.position["id"], a.order and a.order["order_id"]]
                for a in self.arms.values()]
        summary = canonical([events, arms, self.status(), self.count, self.segment])
        self.digest = hashlib.sha256((self.digest + summary).encode()).hexdigest()
        return events

    # --- inputs ---

    def _bar(self, bar, events):
        t = bar[0]
        if self.last_ts is not None:
            if t <= self.last_ts:
                raise ValueError("Bar tidak berurutan.")
            missing = calendar.missing_minutes(self.last_ts, t, self.holidays)
            self._close_candles(t, events)  # candles that ended before this bar belong to the old stretch
            if missing > self.manifest["max_missing_minutes"]:
                lost = calendar.first_open(self.last_ts, t, self.holidays)
                if self.day and calendar.session_date(lost) == self.day["date"]:
                    self.day["gap"] = True
                self.segment += 1
                self.run = 0
                self.degraded = True
                self.partial = {key: None for key in self.partial}
                events.append({"kind": "gap", "from": self.last_ts, "to": t, "minutes": missing,
                               "exposure": [n for n, a in self.arms.items() if a.position]})
                self._cancel_entries("gap", events)
        self._new_day(t, events)
        self.last_ts = t
        due = [c for c in self.queued if c[3] <= t]
        self.queued = [c for c in self.queued if c[3] > t]
        for name, at, eligible_at, _ in due:
            self._act(name, at, eligible_at, events)
        for arm in self.arms.values():
            events += arm.on_bar(bar)
        self.day["bars"] += 1
        self.day["gap"] = self.day["gap"] or self.degraded
        for name, candle in self.partial.items():
            if candle is None:
                opened, end = calendar.bucket(t, name)
                self.partial[name] = [opened, end, bar[2], bar[3], bar[4]]
            else:
                candle[2], candle[3], candle[4] = max(candle[2], bar[2]), min(candle[3], bar[3]), bar[4]
        self._close_candles(t + calendar.MINUTE, events)
        if not any(a.position for a in self.arms.values()) and (self.stopped or t >= self.window["end_ms"]):
            self._seal(events)

    def _command(self, item, events):
        name, reason, at = item[1], item[2], item[3]
        eligible_at = item[4] if len(item) > 4 else at
        effective = item[5] if len(item) > 5 else at
        if name not in ("pause", "resume", "stop", "seal"):
            raise ValueError("Perintah tidak dikenal.")
        events.append({"kind": "command", "name": name, "reason": reason, "at": at})
        if name == "seal":  # administrative: nothing is filled, so nothing can act backwards
            self.queued = []
            self._cancel_entries("sealed", events)
            for arm_name, arm in self.arms.items():
                if arm.position:
                    events.append({"kind": "censored", "arm": arm_name, "position": arm.position["id"],
                                   "equity": arm.equity})
            self._seal(events)
        elif effective > (-1 if self.last_ts is None else self.last_ts) + calendar.MINUTE:
            self.queued.append([name, at, eligible_at, effective])
        else:
            self._act(name, at, eligible_at, events)
            if self.stopped and not any(a.position for a in self.arms.values()):
                self._seal(events)

    def _act(self, name, at, eligible_at, events):
        if name == "resume":
            self.paused = self.degraded = False
            return
        if name == "pause":
            self.paused = True
            self._cancel_entries("paused", events)
        else:
            self.stopped = True
            self._cancel_entries("stopped", events)
            for arm in self.arms.values():
                arm.exit_intent("stop", at, eligible_at)
        if self.day:
            self.day["paused"] = True

    def _cancel_entries(self, reason, events):
        for arm in self.arms.values():
            events += arm.cancel(reason)

    def _seal(self, events):
        self._flush_day(events, strict=True)
        self.sealed = True
        events.append({"kind": "sealed", "at": self.last_ts})

    # --- days ---

    def _new_day(self, t, events):
        date = calendar.session_date(t)
        if self.day and self.day["date"] == date:
            return
        self._flush_day(events)
        warm = self.run >= WARMUP_M15 and t >= self.window["start_ms"]
        self.day = {"date": date, "bars": 0, "gap": self.degraded, "paused": self.paused, "warm": warm,
                    "open": [a.equity for a in self.arms.values()]}

    def _cut(self, date, tolerance) -> bool:
        """More than `tolerance` open minutes of session `date` lie after the last bar."""
        t, count = self.last_ts + calendar.MINUTE, 0
        while count <= tolerance and calendar.session_date(t) == date:
            count += calendar.is_open(t, self.holidays)
            t += calendar.MINUTE
        return count > tolerance

    def _flush_day(self, events, strict=False):
        day, self.day = self.day, None
        if not day:
            return
        # a seal in mid-session cuts the day; at rollover only a loss beyond the gap tolerance does
        cut = self._cut(day["date"], 0 if strict else self.manifest["max_missing_minutes"])
        quality = "gap" if day["gap"] else "paused" if day["paused"] else "warmup" if not day["warm"] \
            else "partial" if cut else "ok"
        row = {"kind": "daily", "date": day["date"], "bars": day["bars"], "quality": quality}
        for (name, arm), opened in zip(self.arms.items(), day["open"]):
            row[name] = {"equity": arm.equity, "net": arm.equity - opened, "exposed": bool(arm.position)}
        capital = self.manifest["account"]["capital"] * UNIT_MICRO_EUR
        row["d_bp"] = (10_000 * (row["bos"]["net"] - row["control"]["net"]) / capital) if quality == "ok" else None
        events.append(row)

    # --- candles and the rule ---

    def _close_candles(self, now, events):
        done = {name: c for name, c in self.partial.items() if c is not None and c[1] <= now}
        for name in done:
            self.partial[name] = None
        if "H4" in done:
            self.h4 = (self.h4 + [done["H4"]])[-3:]
        if "H1" in done:
            self.h1 = (self.h1 + [done["H1"]])[-(self.params.lookback_h1 + 1):]
        if "M15" not in done:
            return
        self.m15.append(done["M15"] + [self.segment])
        del self.m15[:-self.keep]
        index, self.count = self.count, self.count + 1
        self.run += 1
        self._follow(index, events)
        if "H1" in done:
            self._detect(index, events)

    def _follow(self, index, events):
        """BOS and time exit of the setups that are still alive, at the close of M15 bar `index`."""
        bar = self.m15[-1]
        for key, s in list(self.setups.items()):
            age, side = index - s["i0"], s["direction"]
            if s["bos"] is None:
                state = None
                if bar[5] != s["segment"]:
                    state = "gap"
                elif (bar[4] - s["wick"]) * side < 0:
                    state = "invalidated"
                elif (bar[4] - s["pivot"]) * side > 0:
                    state = "bos"
                elif age >= self.params.wait_bars:
                    state = "no_bos"
                if state:
                    s["bos"] = state
                    events.append({"kind": "bos", "setup": key, "state": state, "at": bar[1]})
                    if state == "bos":
                        self._order("bos", key, s, bar[1], events)
            if age >= self.rule["hold_bars"]:
                for arm in self.arms.values():
                    if arm.order and arm.order["setup"] == key:
                        events += arm.cancel("expired")
                    if arm.position and arm.position["setup"] == key:
                        arm.exit_intent("time", bar[1], bar[1] + self.manifest["latency_ms"])
                        events.append({"kind": "exit_intent", "arm": arm.name, "setup": key, "decision_at": bar[1]})
                del self.setups[key]

    def _detect(self, index, events):
        if len(self.h1) <= self.params.lookback_h1 or len(self.h4) < 1:
            return

        def arrays(rows, *names):
            columns = list(zip(*rows))
            return {n: np.array(columns[i], dtype="int64" if n in ("time", "end") else "float64")
                    for i, n in enumerate(names)}

        fields = ("time", "end", "high", "low", "close")
        m15 = arrays(self.m15, *fields)
        segment = np.array([c[5] for c in self.m15], dtype="int64")
        offset = self.count - len(self.m15)
        found = detector.detect(m15, arrays(self.h1, *fields), arrays(self.h4, *fields), segment, self.params,
                                backend=self.backend)
        for opp in found:
            i0 = opp["i0"] + offset
            if i0 != index:
                continue
            status = opp["status"]
            # the window starts over at every call, so the lockout between calls is kept here
            if status in ("accepted", "no_pivot") and self.accepted is not None \
                    and i0 - self.accepted <= self.params.lockout_bars:
                status = "locked_out"
            sweep_end, side = self.h1[-1][1], opp["direction"]
            key = setup_id(sweep_end, side)
            wick = None if opp["wick"] is None else int(opp["wick"])
            pivot = int(opp["pivot_price"]) if status == "accepted" else None
            events.append({"kind": "setup", "setup": key, "status": status, "direction": side, "sweep_end": sweep_end,
                           "level": None if opp["level"] is None else int(opp["level"]), "wick": wick, "pivot": pivot,
                           "htf_end": None if opp["htf_end"] < 0 else int(opp["htf_end"])})
            if status == "accepted":
                self.accepted = i0
                s = {"i0": i0, "direction": side, "wick": wick, "pivot": pivot, "segment": self.segment, "bos": None}
                self.setups[key] = s
                self._order("control", key, s, self.m15[-1][1], events)

    def _order(self, name, key, s, decision_at, events):
        arm = self.arms[name]
        hold_end = calendar.add_open(decision_at, self.rule["hold_bars"] - (self.count - 1 - s["i0"]), self.holidays)
        reason = None
        if self.stopped:
            reason = "stopped"
        elif self.paused:
            reason = "paused"
        elif self.degraded:
            reason = "degraded"
        elif decision_at < self.window["start_ms"] or decision_at >= self.window["end_ms"]:
            reason = "outside_window"
        elif self.run < WARMUP_M15:
            reason = "warming"
        elif hold_end > self.window["end_ms"]:
            reason = "horizon"
        elif arm.position or arm.order:
            reason = "position_open"
        if reason:
            events.append({"kind": "skip", "arm": name, "setup": key, "reason": reason, "at": decision_at})
            return
        side = s["direction"]
        order = arm.submit({"order_id": "%s:%s:entry" % (key, name), "setup": key, "kind": "market", "side": side,
                            "units": self.manifest["account"]["units"], "price": None, "sl": s["wick"] - side,
                            "target_r": self.rule["target_r"], "tp": None, "decision_at": decision_at,
                            "eligible_at": decision_at + self.manifest["latency_ms"],
                            "expires_at": None})  # `_follow` cancels it after hold_bars M15 bars
        events.append(dict(order, kind="order", arm=name))
