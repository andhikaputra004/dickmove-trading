"""One attempt: control and BOS on every test fold and cost case, from the development partition only.

Runs as a child process (`python -m app.lab.runner job.json out.json`) that is handed the partition path and its
hash, never the dataset. Orders go through the normal engine (`run_backtest`); the opportunities they come from are
those of `detector.detect`."""
import hashlib
import json
import sys
import time
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np

from ..aggregate import FIELDS, aggregate
from ..backtest import MINUTE_MS, run_backtest
from ..snapshot import file_sha256
from ..validation import purged_walk_forward_splits
from ..worker import load_base
from . import detector, stats
from .data import DAY_HOUR, DAY_TZ

ARMS = ("control", "bos")
COST_CASES = (("base", 1.0), ("x1.5", 1.5), ("x2", 2.0))
SENSITIVITY_BATCHES = (10, 40)  # days per batch, beside the pre-registered stats.BATCH_DAYS
MAX_GAP_MS = 75 * MINUTE_MS  # longer breaks (other than the weekend) end an unbroken stretch of data


def segments(time_ms) -> np.ndarray:
    """A number per M15 bar that goes up after every unscheduled gap."""
    out = np.zeros(len(time_ms), dtype=np.int64)
    zone = ZoneInfo(DAY_TZ)
    gaps = np.flatnonzero(np.diff(time_ms) > MAX_GAP_MS) + 1
    for i in gaps.tolist():
        before = datetime.fromtimestamp(int(time_ms[i - 1]) / 1000, zone)
        after = datetime.fromtimestamp(int(time_ms[i]) / 1000, zone)
        weekend = (before.weekday() == 4 and before.hour >= 15 and after.weekday() == 6
                   and int(time_ms[i]) - int(time_ms[i - 1]) < 60 * 60 * MINUTE_MS)
        if not weekend:
            out[i:] += 1
    return out


class Market:
    def __init__(self, base):
        self.base = base
        self.m15, self.h1, self.h4, days = (aggregate(base, tf, DAY_TZ, DAY_HOUR) for tf in ("M15", "H1", "H4", "D1"))
        self.segment = segments(self.m15["time"])
        self.day = np.searchsorted(days["first"], self.m15["first"], side="right") - 1
        zone = ZoneInfo(DAY_TZ)
        self.day_names = [datetime.fromtimestamp(int(e) / 1000, zone).date().isoformat() for e in days["end"]]

    def __len__(self):
        return len(self.m15["time"])

    def day_start(self, index, forward):
        """The nearest bar at or after (or before) `index` that opens a trading day."""
        while 0 < index < len(self) and self.day[index] == self.day[index - 1]:
            index += 1 if forward else -1
        return index

    def folds(self, settings) -> list:
        """Chronological folds cut on whole trading days; the embargo only grows by the rounding."""
        out = []
        for split in purged_walk_forward_splits(len(self), settings["n_folds"], settings["train_ratio"],
                                                settings["embargo_bars"]):
            fold = {"fold": split["fold"],
                    "train_start": self.day_start(split["train_start"], True),
                    "train_end": self.day_start(split["train_end"], False),
                    "test_start": self.day_start(split["test_start"], True),
                    "test_end": len(self) if split["test_end"] >= len(self) else self.day_start(split["test_end"], False)}
            if not fold["train_start"] < fold["train_end"] <= fold["test_start"] < fold["test_end"]:
                raise ValueError("Data terlalu pendek untuk %d fold pada hari utuh." % settings["n_folds"])
            out.append(fold)
        return out

    def detect(self, rule, first, last, backend=None):
        params = detector.Params(**{k: rule[k] for k in ("lookback_h1", "pivot_wing", "pivot_window", "wait_bars",
                                                         "lockout_bars")})
        return detector.detect(self.m15, self.h1, self.h4, self.segment, params, first, last, backend=backend)


def setup_id(symbol, sweep_end, direction) -> str:
    text = "%s|%d|%d|v%d" % (symbol, sweep_end, direction, detector.VERSION)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


class Events:
    def __init__(self, rows, market, fold, arm, symbol):
        self.rows, self.market, self.fold, self.arm, self.symbol = rows, market, fold, arm, symbol
        self.seq = {}

    def add(self, opp, kind, available_at, reason=None, order_id=None, trade_id=None, decision_at=None, **extra):
        sweep_end = int(self.market.h1["end"][opp["h1_index"]])
        key = setup_id(self.symbol, sweep_end, opp["direction"])
        self.seq[key] = self.seq.get(key, -1) + 1
        self.rows.append(dict(extra, fold=self.fold, arm=self.arm, setup_id=key, seq=self.seq[key], type=kind,
                              observed_at=sweep_end, available_at=int(available_at),
                              decision_at=None if decision_at is None else int(decision_at),
                              htf_end=None if opp["htf_end"] < 0 else opp["htf_end"], reason=reason,
                              order_id=order_id, trade_id=trade_id))


def schedule(market, opportunities, arm, rule, tick, last):
    """{decision bar: order} and {bar: time exit} of one arm, plus how every opportunity stands."""
    entries, exits, status = {}, {}, []
    for opp in opportunities:
        if opp["status"] != "accepted":
            status.append((opp, opp["status"], None))
            continue
        if opp["i0"] + rule["hold_bars"] >= last - 1:  # the holding time would cross the end of the fold
            status.append((opp, "horizon", None))
            continue
        at = opp["i0"]
        if arm == "bos":
            if opp["bos"] != "bos":
                status.append((opp, opp["bos"], None))
                continue
            at = opp["bos_index"]
        side = "long" if opp["direction"] == 1 else "short"
        entries[at] = (side, opp["wick"] - opp["direction"] * tick, opp)
        exits[opp["i0"] + rule["hold_bars"]] = opp
        status.append((opp, "order", at))
    return entries, exits, status


def run_arm(market, fold, entries, exits, config, rule, symbol):
    """The engine over one test window; also returns equity and exposure at every M15 close."""
    low, high = fold["test_start"], fold["test_end"]
    m15, base = market.m15, market.base
    stop = int(m15["first"][high]) if high < len(market) else len(base["time"])
    bars = {key: value[low:high] for key, value in m15.items()}
    sliced = {field: base[field][:stop] for field in FIELDS}
    equity, open_bars = np.zeros(high - low), np.zeros(high - low, dtype=bool)

    def on_bar(ctx):
        at = low + ctx.index
        equity[ctx.index], open_bars[ctx.index] = ctx.equity, ctx.position is not None
        if at in exits and ctx.position is not None:
            ctx.close()
        if at in entries:
            side, sl, _ = entries[at]
            getattr(ctx, "buy" if side == "long" else "sell")(sl=sl, target_r=rule["target_r"])

    result = run_backtest(sliced, bars, on_bar, {}, config, symbol, "M15", (DAY_TZ, DAY_HOUR))
    equity[-1] = result["equity"][-1]["equity"]  # includes a close at the end of the data
    return result, equity, open_bars


def daily_rows(market, fold, arm, case, equity, open_bars, trades, capital):
    low, high = fold["test_start"], fold["test_end"]
    day = market.day[low:high]
    ends = np.flatnonzero(np.r_[day[1:] != day[:-1], True])
    costs, rows, start, before = {}, [], 0, capital
    for trade in trades:
        bar = int(np.searchsorted(market.m15["time"], trade["exit_time"], side="right")) - 1
        key = int(market.day[bar])
        costs[key] = costs.get(key, 0.0) + (trade.get("costs_total") or 0.0)
    segment = market.segment
    for stop in ends.tolist():
        key = int(day[stop])
        first = low + start
        broken = bool(np.any(segment[first:low + stop + 1] != segment[max(first - 1, 0)]))
        rows.append({"fold": fold["fold"], "arm": arm, "cost_case": case, "session_date": market.day_names[key],
                     "equity_close": float(equity[stop]), "net_delta": float(equity[stop] - before),
                     "costs": costs.get(key, 0.0), "exposure": float(open_bars[start:stop + 1].mean()),
                     "quality": "gap" if broken else "ok"})
        before, start = float(equity[stop]), stop + 1
    return rows


def cost_bridge(trades) -> dict:
    """Net profit and what was taken from the gross on the way (spread and slippage are already inside the fills)."""
    total = {key: float(sum(t.get(key) or 0.0 for t in trades))
             for key in ("pnl", "spread_cost", "slippage_cost", "commission", "swap")}
    total["gross"] = total["pnl"] + total["spread_cost"] + total["slippage_cost"] + total["commission"] - total["swap"]
    return total


def trade_events(events, market, schedule_status, entries, trades, config, rule):
    """Write the life of every opportunity of one arm."""
    m15, base = market.m15, market.base
    by_entry = {t["entry_time"]: (number, t) for number, t in enumerate(trades, 1)}
    wait = rule["wait_bars"]
    for opp, state, at in schedule_status:
        i0 = opp["i0"]
        sweep_end = int(market.h1["end"][opp["h1_index"]])
        events.add(opp, "sweep", sweep_end, direction=opp["direction"], level=opp["level"], wick=opp["wick"],
                   htf_high=opp["htf_high"], htf_low=opp["htf_low"], pivot_price=opp["pivot_price"],
                   pivot_at=None if opp["pivot_index"] < 0 else int(m15["time"][opp["pivot_index"]]))
        if opp["status"] != "accepted" or state == "horizon":
            events.add(opp, "rejected", sweep_end, reason=state)
            continue
        if events.arm == "bos":
            known = {"bos": opp["bos_index"], "no_bos": i0 + wait}.get(opp["bos"])
            if known is None:  # cancelled, data gap or end of data: known when the waiting stopped
                known = next((i for i in range(i0 + 1, min(i0 + wait + 1, len(market)))
                              if market.segment[i] != market.segment[i0]
                              or (m15["close"][i] - opp["wick"]) * opp["direction"] < 0), len(market) - 1)
            events.add(opp, "bos" if opp["bos"] == "bos" else opp["bos"], m15["end"][min(known, len(market) - 1)],
                       reason=None if opp["bos"] == "bos" else opp["bos"])
            if state != "order":
                continue
        side, sl, _ = entries[at]
        order = "%d-%s" % (at, side)
        decided = int(m15["end"][at])
        events.add(opp, "order", decided, order_id=order, decision_at=decided, stop=sl)
        following = int(base["time"][m15["first"][at + 1]])
        if following in by_entry:
            number, trade = by_entry[following]
            events.add(opp, "fill", following, order_id=order, trade_id=number, price=trade["entry_price"])
            events.add(opp, "exit", trade["exit_time"] + MINUTE_MS, order_id=order, trade_id=number,
                       reason=trade["reason"], price=trade["exit_price"], pnl=trade["pnl"])
        else:
            bid = float(base["open"][m15["first"][at + 1]])
            price = bid + config["spread"] + config["slippage"] if side == "long" else bid - config["slippage"]
            breached = (price - sl) * (1 if side == "long" else -1) <= 0
            events.add(opp, "order_rejected", following, order_id=order,
                       reason="breached_sl" if breached else "size_or_margin")


def evidence(daily, spec, capital, backend=None) -> dict:
    criteria = spec["criteria"]

    def pairs(case):
        arm = lambda name: [r for r in daily if r["arm"] == name and r["cost_case"] == case]
        return stats.daily_pairs(arm("control"), arm("bos"), capital)

    base = pairs("base")
    run = lambda batch: stats.estimate(base["values"], base["domains"], criteria["delta_bp"], criteria["block_days"],
                                       criteria["replicates"], criteria["seed"], backend, base["folds"], batch)
    read = stats.read_days(base["domains"], base["folds"])  # the stress gate reads the days the estimate reads
    out = {"primary": run(None),
           "sensitivity": {str(batch): run(batch) for batch in SENSITIVITY_BATCHES},
           "stress": {case: float(np.mean(np.asarray(pairs(case)["values"])[read])) for case, _ in COST_CASES[1:]},
           "daily_diff": [dict(date, bp=value) for date, value in zip(base["dates"], base["values"])],
           "autocorrelation": stats.autocorrelation(base["values"], base["domains"]),
           "method": "studentized batch means over paired test days (%s, descriptive)" % stats.METHOD}
    low = criteria["delta_bp"]
    out["fragile"] = len({e["ci_low"] is not None and e["ci_low"] > low
                          for e in [out["primary"], *out["sensitivity"].values()]}) > 1
    return out


def run_attempt(job, progress=lambda done, total: None) -> dict:
    clock = {"load": 0.0, "detect": 0.0, "broker": 0.0, "bootstrap": 0.0}
    started = time.perf_counter()
    path = job["partition"]
    if file_sha256(path) != job["partition_sha256"]:
        raise ValueError("Hash partisi pengembangan berubah; percobaan diblokir.")
    spec, symbol = job["spec"], job["symbol"]
    rule, account = spec["rule"], spec["account"]
    market = Market(load_base(path))
    if int(market.base["time"][-1]) >= job["holdout_start"]:
        raise AssertionError("Partisi pengembangan menyentuh holdout.")
    folds = market.folds(spec["folds"])
    clock["load"] = time.perf_counter() - started
    config = dict(spec["costs"], **account)
    events, daily, per_fold = [], [], []
    total, done = len(folds) * len(ARMS) * len(COST_CASES), 0
    progress(done, total)
    for fold in folds:
        started = time.perf_counter()
        # train is only looked at for feasibility: how many setups, never what they earned
        train = market.detect(rule, fold["train_start"], fold["train_end"])
        opportunities = market.detect(rule, fold["test_start"], fold["test_end"])
        clock["detect"] += time.perf_counter() - started
        summary = {"fold": fold["fold"],
                   "train_start": int(market.m15["time"][fold["train_start"]]),
                   "train_end": int(market.m15["end"][fold["train_end"] - 1]),
                   "test_start": int(market.m15["time"][fold["test_start"]]),
                   "test_end": int(market.m15["end"][fold["test_end"] - 1]),
                   "train_accepted": sum(o["status"] == "accepted" for o in train), "arms": {}}
        for arm in ARMS:
            entries, exits, status = schedule(market, opportunities, arm, rule, job["tick"], fold["test_end"])
            summary["arms"][arm] = {}
            for case, factor in COST_CASES:
                stressed = dict(config, **{k: config[k] * factor for k in ("spread", "slippage", "commission")})
                started = time.perf_counter()
                result, equity, open_bars = run_arm(market, fold, entries, exits, stressed, rule, symbol)
                clock["broker"] += time.perf_counter() - started
                trades = result["trades"]
                daily.extend(daily_rows(market, fold, arm, case, equity, open_bars, trades, account["capital"]))
                summary["arms"][arm][case] = dict(
                    cost_bridge(trades), fills=len(trades), opportunities=sum(o["status"] == "accepted"
                                                                              for o in opportunities),
                    orders=len(entries), max_drawdown_percent=result["metrics"]["max_drawdown_percent"],
                    win_rate=result["metrics"]["win_rate"],
                    exposure=float(open_bars.mean()))
                if case == "base":
                    trade_events(Events(events, market, fold["fold"], arm, symbol), market, status, entries, trades,
                                 stressed, rule)
                done += 1
                progress(done, total)
        per_fold.append(summary)
    started = time.perf_counter()
    found = evidence(daily, spec, account["capital"])
    clock["bootstrap"] = time.perf_counter() - started
    return {"folds": per_fold, "events": events, "daily": daily, "evidence": found, "seconds": clock,
            "effective_range": {"start": int(market.base["time"][0]), "end": int(market.base["time"][-1])}}


def main(job_file, out_file):
    with open(job_file) as handle:
        job = json.load(handle)
    try:
        progress = lambda done, total: print("PROGRESS %d %d" % (done, total), flush=True)
        output = json.dumps({"result": run_attempt(job, progress)}, allow_nan=False)
    except BaseException:
        output = json.dumps({"error": traceback.format_exc(limit=-3)})
    with open(out_file, "w") as handle:
        handle.write(output)


if __name__ == "__main__":
    main(*sys.argv[1:3])
