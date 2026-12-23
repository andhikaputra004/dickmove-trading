"""P1: the incremental reducer against the batch lab detector and the existing bar engine."""
import functools

import numpy as np
import pytest

from app.aggregate import aggregate
from app.backtest import run_backtest
from app.lab import detector
from app.paper import protocol, reducer
from paper_helpers import MIN, TICK, bar, draft, ms, walk

WEEKS = 20 * 1440


@functools.lru_cache(maxsize=None)
def market(seed=7, minutes=WEEKS):
    return walk(minutes=minutes, seed=seed)


def cfg(**over):
    over["rule"] = dict({"lookback_h1": 5}, **over.get("rule", {}))  # enough sweeps on a random walk
    return protocol.freeze(draft(**over), now_ms=0)["manifest"]


def run(rows, manifest, **kw):
    engine, events = reducer.Reducer(manifest, **kw), []
    for row in rows:
        events += engine.apply(["bar"] + list(row))
    return engine, events


def base_arrays(rows):
    out = {"time": np.array([r[0] for r in rows], dtype="int64"), "volume": np.ones(len(rows))}
    for i, name in enumerate(("open", "high", "low", "close"), 1):
        out[name] = np.array([r[i] for r in rows], dtype="float64")
    return out


def test_setups_and_bos_equal_the_batch_lab_detector():
    rows = market()
    _, events = run(rows, cfg())
    base = base_arrays(rows)
    m15, h1, h4 = (aggregate(base, tf, "America/New_York", 17) for tf in ("M15", "H1", "H4"))
    batch = detector.detect(m15, h1, h4, np.zeros(len(m15["time"]), dtype="int64"), detector.Params(lookback_h1=5),
                            backend="python")
    expected = [(int(h1["end"][o["h1_index"]]), o["direction"], o["status"],
                 o["bos"] if o["status"] == "accepted" else None) for o in batch]
    bos = {e["setup"]: e["state"] for e in events if e["kind"] == "bos"}
    seen = [(e["sweep_end"], e["direction"], e["status"],
             bos.get(e["setup"], "censored") if e["status"] == "accepted" else None)
            for e in events if e["kind"] == "setup"]
    assert seen == expected
    assert {"accepted", "against_h4", "locked_out"} <= {row[2] for row in seen}
    assert {"bos", "no_bos"} <= {row[3] for row in seen}


@pytest.mark.parametrize("seed", [7, 11])
def test_control_arm_equals_the_existing_bar_engine(seed):
    rows = market(seed)
    manifest = cfg(latency_ms=0, rule={"target_r": 20.0}, costs={"slippage_ticks": 1, "commission_micro_per_1000": 0},
                   window={"start_ms": rows[0][0], "end_ms": rows[-1][0] + 30 * 86_400_000})
    _, events = run(rows, manifest)
    orders = [e for e in events if e["kind"] == "order" and e["arm"] == "control"]
    fills = [e for e in events if e["kind"] == "fill" and e["arm"] == "control"]
    exits = [e for e in events if e["kind"] == "exit" and e["arm"] == "control"]
    assert len(fills) >= 5

    base = base_arrays(rows)
    for name in ("open", "high", "low", "close"):
        base[name] = base[name] * TICK
    bars = aggregate(base, "M15", "America/New_York", 17)
    at = {int(end): i for i, end in enumerate(bars["end"])}
    entries = {at[o["decision_at"]]: o for o in orders}
    closes = {i + manifest["rule"]["hold_bars"] for i in entries}

    def on_bar(ctx):
        if ctx.index in closes and ctx.position is not None:
            ctx.close()
        if ctx.index in entries:
            o = entries[ctx.index]
            (ctx.buy if o["side"] > 0 else ctx.sell)(sl=o["sl"] * TICK, target_r=20.0)

    result = run_backtest(base, bars, on_bar, {}, {"spread": 8 * TICK, "slippage": TICK, "lots": 1000,
                                                   "contract_size": 1, "capital": 10_000, "leverage": 30},
                          "EURUSD", "M15", ("America/New_York", 17))
    done = result["trades"][:len(exits)]
    assert [(t["entry_time"], round(t["entry_price"] / TICK), t["exit_time"], round(t["exit_price"] / TICK))
            for t in done] == [(f["time"], f["price"], x["time"], x["price"]) for f, x in zip(fills, exits)]


def test_treatment_waits_for_bos_and_both_arms_share_the_opportunity():
    _, events = run(market(), cfg())
    by_arm = {arm: {e["setup"]: e for e in events if e["kind"] == "order" and e["arm"] == arm}
              for arm in ("control", "bos")}
    assert by_arm["bos"] and set(by_arm["bos"]) < set(by_arm["control"])
    for setup, order in by_arm["bos"].items():
        assert order["decision_at"] > by_arm["control"][setup]["decision_at"]
        assert order["sl"] == by_arm["control"][setup]["sl"]


def test_changing_everything_after_t_leaves_the_prefix_identical():
    rows = market()
    cut = len(rows) // 2
    changed = rows[:cut] + [bar(r[0], 90_000 + i % 50) for i, r in enumerate(rows[cut:])]
    a, _ = run(rows[:cut], cfg())
    b, _ = run(changed[:cut], cfg())
    assert a.digest == b.digest and a.dump() == b.dump()


def test_state_round_trip_continues_identically_and_native_detector_is_bit_equal():
    rows = market()
    whole, _ = run(rows, cfg(), backend="python")
    half, _ = run(rows[:9000], cfg(), backend="python")
    resumed = reducer.Reducer(cfg(), backend="python")
    resumed.load(half.dump())
    for row in rows[9000:]:
        resumed.apply(["bar"] + list(row))
    assert resumed.digest == whole.digest
    if detector.native() is not None:
        assert run(rows, cfg(), backend="rust")[0].digest == whole.digest


def test_unscheduled_gap_degrades_until_resume_and_weekend_does_not():
    rows = market()
    weekend = next(i for i in range(1, len(rows)) if rows[i][0] - rows[i - 1][0] > 3_600_000)
    _, events = run(rows[:weekend + 10], cfg())
    assert not [e for e in events if e["kind"] == "gap"]
    engine, events = run(rows[:3000] + rows[3060:3100], cfg())
    assert [e["minutes"] for e in events if e["kind"] == "gap"] == [60] and engine.status() == "DEGRADED"
    engine.apply(["cmd", "resume", "diperiksa", rows[3100][0]])
    assert engine.status() == "WARMING"  # 48 unbroken hours are needed again


def position_open(manifest=None):
    """Feed bars until the control arm holds a position."""
    engine, rows = reducer.Reducer(manifest or cfg()), market()
    for i, row in enumerate(rows):
        engine.apply(["bar"] + list(row))
        if engine.arms["control"].position and engine.status() == "RUNNING":
            return engine, rows[i + 1:]
    raise AssertionError("no position")


def test_pause_keeps_protection_and_stop_waits_for_a_price():
    engine, rest = position_open()
    engine.apply(["cmd", "pause", "jeda", rest[0][0]])
    assert engine.status() == "PAUSED" and engine.arms["control"].position["sl"]
    events = engine.apply(["cmd", "stop", "selesai", rest[0][0]])
    assert engine.status() == "STOP_PENDING" and engine.arms["control"].position
    events = engine.apply(["bar"] + list(rest[0]))
    assert [e["reason"] for e in events if e["kind"] == "exit" and e["arm"] == "control"]
    assert engine.status() == "SEALED"
    assert engine.apply(["bar"] + list(rest[1])) == []


def test_administrative_seal_records_a_censored_position_without_a_fill():
    engine, rest = position_open()
    events = engine.apply(["cmd", "seal", "data habis", rest[0][0]])
    assert [e["kind"] for e in events if e["kind"] in ("censored", "fill", "exit")][0] == "censored"
    assert engine.status() == "SEALED"


def test_daily_rows_are_paired_on_one_cutoff_and_money_is_conserved():
    engine, events = run(market(), cfg())
    days = [e for e in events if e["kind"] == "daily"]
    assert len(days) >= 10 and len({d["date"] for d in days}) == len(days)
    assert {d["quality"] for d in days} >= {"warmup", "ok"}
    for name, arm in engine.arms.items():
        postings = sum(e["amount"] for e in events if e["kind"] == "posting" and e["arm"] == name)
        assert arm.cash == 10_000_000_000 + postings
        units = sum(e["units"] * e["side"] for e in events if e["kind"] == "fill" and e["arm"] == name)
        closed = sum(e["units"] for e in events if e["kind"] == "exit" and e["arm"] == name)
        assert len([e for e in events if e["kind"] == "fill" and e["arm"] == name]) * 1000 - closed == (
            arm.position["units"] if arm.position else 0), units
