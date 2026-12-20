"""DIAGNOSIS 04 (K4.1-K4.3): entry timing and variants, SL/TP efficiency, gross to net costs."""
import math

import numpy as np
import pytest

from app import entry_exit
from app.aggregate import aggregate
from app.backtest import run_backtest
from diag_scenarios import result_of
from helpers import ms

MIN = 60_000
T0 = ms("2024-01-02 10:00")


def make(quads, side="buy", sl=98.0, tp=104.0, config=None, close_at=None, place=None, last=None):
    arr = np.array(quads, dtype="float64")
    base = {"time": T0 + np.arange(len(quads), dtype="int64") * MIN, "open": arr[:, 0], "high": arr[:, 1],
            "low": arr[:, 2], "close": arr[:, 3], "volume": np.ones(len(quads))}

    def on_bar(ctx):
        if ctx.index == 0:
            (place or (lambda c: getattr(c, side)(sl=sl, tp=tp)))(ctx)
        if close_at is not None and ctx.index == close_at:
            ctx.close()
    result = run_backtest(base, aggregate(base, "M1"), on_bar, {}, dict({"leverage": 0, "lots": 1.0}, **(config or {})),
                          "XAUUSD", "M1")
    run = dict(result, id="r", timeframe="M1", symbol="XAUUSD", last=int(base["time"][-1 if last is None else last]),
               day_tz="America/New_York", day_hour=17)
    return base, run


WIN = [(100, 100, 100, 100), (100, 101, 99.5, 100.5), (101, 102, 100.5, 101.5), (101.5, 103, 101, 102.5),
       (102.5, 105, 102, 104.5), (104.5, 104.5, 104.5, 104.5)] + [(104.5, 104.5, 104.5, 104.5)] * 120
LOSS = [(100, 100, 100, 100), (100, 100.5, 99, 99.5), (99.5, 99.6, 97, 97.5), (97.5, 97.5, 97.5, 97.5)] + [(97.5,) * 4] * 120


def by_variant(report, name):
    return next(v for v in report["variants"] if v["name"] == name)


def case(report, name, trade_id=1):
    return next(c for c in by_variant(report, name)["cases"] if c["trade_id"] == trade_id)


# ---- K4.2 efficiency by hand

def synthetic(entry, exit_, mfe, mae, risk, tp, direction=1, **extra):
    return dict({"id": 1, "direction": direction, "entry_price": entry, "exit_price": exit_, "mfe_price": mfe, "mae_price": mae,
                 "risk_price": risk, "tp": tp, "pnl": (exit_ - entry) * direction, "flags": []}, **extra)


def test_efficiency_of_a_winner_and_a_loser():
    winner = synthetic(100, 103, mfe=5, mae=1, risk=2, tp=106)
    loser = synthetic(100, 98, mfe=1, mae=2.5, risk=2, tp=106, id=2)
    metrics = entry_exit.trade_efficiency(winner), entry_exit.trade_efficiency(loser)
    assert metrics[0] == pytest.approx({"exit_efficiency": 0.6, "sl_usage": 0.5, "tp_reach": 5 / 6, "unrealized_r": 1.0})
    assert metrics[1] == pytest.approx({"exit_efficiency": -2.0, "sl_usage": 1.25, "tp_reach": 1 / 6, "unrealized_r": 0.5})


def test_short_efficiency_and_missing_denominators():
    short = synthetic(100, 96, mfe=6, mae=0.5, risk=2, tp=94, direction=-1)
    assert entry_exit.trade_efficiency(short) == pytest.approx({"exit_efficiency": 4 / 6, "sl_usage": 0.25, "tp_reach": 1.0, "unrealized_r": 1.0})
    none = entry_exit.trade_efficiency(synthetic(100, 100, mfe=0, mae=0, risk=None, tp=None))
    assert none == {"exit_efficiency": None, "sl_usage": None, "tp_reach": None, "unrealized_r": None}


def test_efficiency_summary_names_its_denominators():
    trades = [synthetic(100, 103, 5, 1, 2, 106), synthetic(100, 98, 1, 2.5, 2, 106, id=2),
              synthetic(100, 101, 0, 0, None, None, id=3, flags=["no_risk", "intrabar_ambiguous"])]
    summary = entry_exit.efficiency(trades)
    exit_eff = summary["metrics"]["exit_efficiency"]
    assert exit_eff["n"] == 2 and exit_eff["mean"] == pytest.approx((0.6 - 2.0) / 2) and "MFE" in exit_eff["denominator"]
    assert summary["metrics"]["sl_usage"]["n"] == 2 and "risiko awal" in summary["metrics"]["sl_usage"]["denominator"]
    assert summary["metrics"]["tp_reach"]["n"] == 2 and summary["n_ambiguous"] == 1 and summary["trades"] == 3
    assert summary["by_outcome"]["win"]["exit_efficiency"]["mean"] == pytest.approx(0.6)
    assert summary["by_outcome"]["loss"]["exit_efficiency"]["mean"] == pytest.approx(-2.0)


def test_efficiency_of_no_trades():
    assert entry_exit.efficiency([])["trades"] == 0


# ---- K4.3 bridge

@pytest.mark.parametrize("name", ["bracket_m1", "bracket_m5_swap", "no_stop_m1", "weighted_m1", "stop_out_m1"])
def test_bridge_reconciles_for_real_runs(name):
    run = result_of(name)
    bridge = entry_exit.cost_bridge(run)
    assert bridge["reconciliation"] == 0.0
    assert bridge["net"] == pytest.approx(sum(t["pnl"] for t in run["trades"]))
    assert bridge["gross"] - bridge["spread"] - bridge["slippage"] - bridge["commission"] - bridge["swap_cost"] == pytest.approx(bridge["net"])
    assert bridge["costs_total"] == pytest.approx(bridge["spread"] + bridge["slippage"] + bridge["commission"] + bridge["swap_cost"])


def test_bridge_by_hand():
    trades = [{"id": 1, "pnl": 50.0, "spread_cost": 5.0, "slippage_cost": 2.0, "commission": 2.0, "swap": 0.0, "costs_total": 9.0},
              {"id": 2, "pnl": -30.0, "spread_cost": 5.0, "slippage_cost": 2.0, "commission": 2.0, "swap": -3.0, "costs_total": 12.0}]
    bridge = entry_exit.cost_bridge({"trades": trades})
    assert (bridge["gross"], bridge["net"], bridge["costs_total"], bridge["swap_cost"]) == (41.0, 20.0, 21.0, 3.0)
    assert bridge["cost_share_pct"] == pytest.approx(21 / 41 * 100)


def test_bridge_refuses_to_guess_for_old_runs():
    with pytest.raises(entry_exit.MissingCapture):
        entry_exit.cost_bridge({"trades": [{"pnl": 1.0}]})


# ---- K4.1 timing

def test_market_entry_is_compared_with_the_signal_close():
    quads = [(100, 100, 100, 100), (100.6, 101, 99.5, 100.5)] + [(100.5,) * 4] * 5
    base, run = make(quads, sl=98, tp=110, config={"spread": 0.4})
    timing, = entry_exit.entry_timing(run, base)
    assert timing["source"] == "market" and timing["signal_close"] == 100.0 and timing["delay_minutes"] == 0
    assert timing["entry_vs_signal_r"] == pytest.approx((101.0 - 100.0) / 3.0)  # filled at 100.6 + 0.4 spread; risk 3.0


def test_pending_entry_reports_the_delay():
    quads = [(100, 100, 100, 100), (100.5, 100.8, 100.2, 100.4), (100.4, 100.5, 98.9, 99.2), (99.2, 99.5, 99.0, 99.4)] + [(99.4,) * 4] * 5
    base, run = make(quads, place=lambda c: c.buy_limit(99.0, sl=97.0, tp=105.0, expires_minutes=30))
    timing, = entry_exit.entry_timing(run, base)
    assert timing["source"] == "pending" and timing["delay_minutes"] == 1    # placed at bar 0 close (= bar 1 open), filled on bar 2
    assert timing["entry_vs_signal_r"] == pytest.approx((99.0 - 100.0) / 2.0)


# ---- K4.1 variants

def test_baseline_reproduces_the_original_trade():
    base, run = make(WIN)
    report = entry_exit.entry_variants(run, base)
    baseline = case(report, "baseline")
    assert baseline["status"] == "filled" and baseline["matches_original"] is True
    assert baseline["pnl"] == pytest.approx(run["trades"][0]["pnl"]) == pytest.approx(4.0)
    assert by_variant(report, "baseline")["summary"]["matches_original"] == 1


def test_winner_delayed_and_limit_variants():
    base, run = make(WIN)
    report = entry_exit.entry_variants(run, base)
    assert case(report, "delay_1")["pnl"] == pytest.approx(3.0)       # filled at 101, target 104
    assert case(report, "delay_2")["pnl"] == pytest.approx(2.5)       # filled at 101.5
    better = case(report, "limit_0.25R")                              # limit 99.5: touched on the very next bar
    assert better["status"] == "filled" and better["entry_price"] == pytest.approx(99.5) and better["pnl"] == pytest.approx(4.5)
    missed = case(report, "limit_0.5R")                               # limit 99 never touched: the winner is missed
    assert missed["status"] == "not_filled" and missed["original_pnl"] == pytest.approx(4.0) and missed["pnl"] is None
    summary = by_variant(report, "limit_0.5R")["summary"]
    assert summary["not_filled"] == 1 and summary["missed_winners"] == 1 and summary["avoided_losers"] == 0
    assert summary["missed_winners_pnl"] == pytest.approx(4.0) and summary["delta_pnl"] == pytest.approx(-4.0)


def test_loser_variants():
    base, run = make(LOSS)
    assert run["trades"][0]["pnl"] == pytest.approx(-2.0)
    report = entry_exit.entry_variants(run, base)
    assert case(report, "delay_1")["pnl"] == pytest.approx(-1.5)      # filled at 99.5, stopped at 98
    assert case(report, "limit_0.25R")["pnl"] == pytest.approx(-1.5)  # limit 99.5, touched on bar 1
    assert case(report, "limit_0.5R")["pnl"] == pytest.approx(-1.0)   # limit 99, touched on bar 1
    assert by_variant(report, "limit_0.5R")["summary"]["delta_pnl"] == pytest.approx(1.0)


def test_loser_that_would_not_have_been_filled_is_avoided():
    quads = [(100, 100, 100, 100), (100, 100.2, 99.8, 99.9), (99.9, 100.1, 99.7, 99.8)] + [(99.8,) * 4] * 120
    base, run = make(quads, sl=90, tp=None, close_at=2)               # a small loss by time exit; the stop is far (risk 10)
    assert run["trades"][0]["reason"] == "signal" and run["trades"][0]["pnl"] == pytest.approx(-0.2)
    report = entry_exit.entry_variants(run, base)
    avoided = case(report, "limit_0.25R")                             # limit 97.5 is never touched
    assert avoided["status"] == "not_filled"
    summary = by_variant(report, "limit_0.25R")["summary"]
    assert summary["avoided_losers"] == 1 and summary["avoided_losers_pnl"] == pytest.approx(-0.2)
    assert summary["delta_pnl"] == pytest.approx(0.2)


def test_short_trade_variants_mirror_the_long():
    quads = [(100, 100, 100, 100), (100, 100.5, 99.0, 99.5), (99.0, 99.2, 97.0, 97.2), (97.2, 97.5, 95.5, 96), (96,) * 4] + [(96,) * 4] * 120
    base, run = make(quads, side="sell", sl=102, tp=96)
    assert run["trades"][0]["reason"] == "tp"
    report = entry_exit.entry_variants(run, base)
    assert case(report, "baseline")["matches_original"] is True
    assert case(report, "delay_1")["pnl"] == pytest.approx(3.0)       # sold at 99.0, target 96
    better = case(report, "limit_0.25R")                              # a short limit sells higher: 100 + 0.25 * 2 = 100.5
    assert better["status"] == "filled" and better["entry_price"] == pytest.approx(100.5) and better["pnl"] == pytest.approx(4.5)


def test_time_exit_trades_keep_their_exit_time():
    base, run = make(WIN, sl=90, tp=None, close_at=3)
    assert run["trades"][0]["reason"] == "signal"
    report = entry_exit.entry_variants(run, base)
    assert case(report, "baseline")["matches_original"] is True
    assert case(report, "baseline")["pnl"] == pytest.approx(2.5)
    assert case(report, "delay_1")["pnl"] == pytest.approx(1.5)       # held from bar 2 open (101) to the same exit time (102.5)


def test_unsupported_trades_are_listed_not_simulated():
    base, run = make(WIN)
    run["trades"][0] = dict(run["trades"][0], reason="trail")
    report = entry_exit.entry_variants(run, base)
    assert report["unsupported"] == [{"trade_id": 1, "reason": "exit_trail"}]
    assert all(v["summary"]["trades"] == 0 for v in report["variants"])


def test_variants_leave_the_run_and_data_untouched():
    import copy
    base, run = make(WIN)
    frozen_run, frozen_base = copy.deepcopy(run), {k: v.copy() for k, v in base.items()}
    entry_exit.entry_variants(run, base)
    assert run == frozen_run and all(np.array_equal(base[k], frozen_base[k]) for k in base)


def test_max_trades_limits_the_work_and_says_so():
    base, run = make(WIN)
    run["trades"] = run["trades"] * 3
    report = entry_exit.entry_variants(run, base, max_trades=2)
    assert report["limited"] is True and report["trades_considered"] == 2


# ---- API

def test_endpoints(client, dirs):
    from test_diagnosis import api_run
    result = api_run(client, dirs)
    body = client.get("/api/runs/%s/entry-exit" % result["id"])
    assert body.status_code == 200, body.text
    report = body.json()
    assert report["cost_bridge"]["reconciliation"] == 0.0
    assert report["cost_bridge"]["net"] == pytest.approx(sum(t["pnl"] for t in result["trades"]))
    assert report["efficiency"]["trades"] == len(result["trades"]) and len(report["timing"]) == len(result["trades"])
    stress = client.get("/api/runs/%s/entry-exit?stress=true" % result["id"]).json()["stress"]
    assert {s["multiplier"] for s in stress["scenarios"]} == {0.0, 1.0}
    fully_gross = [s for s in stress["scenarios"] if s["multiplier"] == 0][-1]
    assert stress["engine_gross"] == pytest.approx(fully_gross["metrics"]["net_profit"])
    assert "difference" in stress and "efek jalur" in stress["note"]


def test_variants_endpoint_and_job_give_the_same_result(client, dirs):
    import time
    from test_diagnosis import api_run
    result = api_run(client, dirs)
    direct = client.post("/api/runs/%s/entry-variants" % result["id"], json={"max_trades": 15}).json()
    assert direct["trades_considered"] == 15 and by_variant(direct, "baseline")["summary"]["trades"] > 0
    job = client.post("/api/jobs", json={"kind": "entry-variants", "request": {"run_id": result["id"], "max_trades": 15}}).json()
    for _ in range(300):
        status = client.get("/api/jobs/%s" % job["id"]).json()
        if status["status"] in ("succeeded", "failed", "cancelled"):
            break
        time.sleep(0.1)
    assert status["status"] == "succeeded", status
    assert client.get("/api/jobs/%s/result" % job["id"]).json() == direct
    assert client.get("/api/backtests/%s" % result["id"]).json()["trades"] == result["trades"]


def test_switch_off(client, dirs, monkeypatch):
    from test_diagnosis import api_run
    result = api_run(client, dirs)
    monkeypatch.setenv("DICKMOVE_DIAG_ENTRYEXIT", "0")
    assert client.get("/api/runs/%s/entry-exit" % result["id"]).status_code == 404
    assert client.post("/api/runs/%s/entry-variants" % result["id"], json={}).status_code == 404
