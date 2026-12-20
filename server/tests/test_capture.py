"""DIAGNOSIS 01 (K1.1-K1.4): per-trade capture; the original engine output must not change at all."""
import json
import math

import numpy as np
import pytest

from app import capture
from app.aggregate import aggregate
from app.backtest import run_backtest
from diag_scenarios import GOLDEN, result_of, scenarios
from helpers import ms

MIN = 60_000
T0 = ms("2024-01-02 10:00")
GOLDEN_DATA = json.loads(GOLDEN.read_text())
NEW_TRADE_KEYS = {"id", "position_id", "direction", "entry_index", "exit_index", "risk_price", "risk_money",
                  "spread_cost", "slippage_cost", "costs_total", "mfe_price", "mae_price", "mfe_r", "mae_r", "flags"}


def run(quads, on_bar, config=None):
    arr = np.array(quads, dtype="float64")
    base = {"time": T0 + np.arange(len(quads), dtype="int64") * MIN, "open": arr[:, 0], "high": arr[:, 1],
            "low": arr[:, 2], "close": arr[:, 3], "volume": np.ones(len(quads))}
    return run_backtest(base, aggregate(base, "M1"), on_bar, {}, dict({"leverage": 0, "lots": 1.0}, **(config or {})),
                        "XAUUSD", "M1")


def at(index, call, close_at=None):
    def on_bar(ctx):
        if ctx.index == index:
            call(ctx)
        if close_at is not None and ctx.index == close_at:
            ctx.close()
    return on_bar


# ---- K1.4: regression against the engine of main 636b5ce

@pytest.mark.parametrize("name", list(scenarios()))
def test_original_fields_are_identical(name):
    new, old = result_of(name), GOLDEN_DATA[name]
    assert [{k: v for k, v in t.items() if k in old["trades"][0]} for t in new["trades"]] == old["trades"] if old["trades"] else True
    for key, value in old.items():
        if key == "trades":
            continue
        assert new[key] == value, key
    for trade, original in zip(new["trades"], old["trades"]):
        assert {k: v for k, v in trade.items() if k not in NEW_TRADE_KEYS} == original
    assert len(new["trades"]) == len(old["trades"])


@pytest.mark.parametrize("name", list(scenarios()))
def test_switch_off_gives_the_old_result_exactly(name, monkeypatch):
    monkeypatch.setenv("DICKMOVE_DIAG_CAPTURE", "0")
    new = result_of(name)
    assert {k: v for k, v in new.items()} == GOLDEN_DATA[name]


def test_scenarios_cover_the_main_exit_reasons():
    reasons = {t["reason"] for name in GOLDEN_DATA for t in GOLDEN_DATA[name]["trades"]}
    assert {"sl", "tp", "signal", "trail", "end", "resize", "stop_out"} <= reasons


# ---- K1.1: fields

@pytest.mark.parametrize("name", list(scenarios()))
def test_every_trade_has_all_fields(name):
    trades = result_of(name)["trades"]
    for number, trade in enumerate(trades, 1):
        assert NEW_TRADE_KEYS <= set(trade)
        assert trade["id"] == number
        assert trade["direction"] == (1 if trade["side"] == "long" else -1)
        assert trade["entry_index"] <= trade["exit_index"]
        assert trade["entry_time"] <= trade["exit_time"]
        assert isinstance(trade["flags"], list)
        assert math.isclose(trade["costs_total"], trade["spread_cost"] + trade["slippage_cost"] + trade["commission"]
                            - trade["swap"], abs_tol=1e-9)
        if trade["initial_sl"] is None:
            assert trade["risk_price"] is None and "no_risk" in trade["flags"]
        else:
            assert math.isclose(trade["risk_price"], (trade["entry_price"] - trade["initial_sl"]) * trade["direction"])


def test_fields_match_the_trade_by_hand():
    quads = [(100, 100, 100, 100), (100, 103, 99, 101), (101, 105, 100, 104), (104, 106, 104, 105), (105, 105, 105, 105)]
    cfg = {"spread": 0.5, "slippage": 0.1, "commission": 2.0, "contract_size": 10.0}
    result = run(quads, at(0, lambda c: c.buy(sl=98), close_at=3), cfg)
    trade, = result["trades"]
    assert trade["id"] == 1 and trade["position_id"] == 1 and trade["direction"] == 1
    assert trade["entry_price"] == pytest.approx(100.6) and trade["entry_index"] == 1
    assert trade["exit_price"] == pytest.approx(104.9) and trade["exit_index"] == 4  # signal exit at next open (bid 105 - slip)
    assert trade["risk_price"] == pytest.approx(2.6) and trade["risk_money"] == pytest.approx(26.0)
    assert trade["spread_cost"] == pytest.approx(5.0) and trade["slippage_cost"] == pytest.approx(2.0)
    assert trade["costs_total"] == pytest.approx(5.0 + 2.0 + 2.0)
    # costs reconcile with the frictionless result: (105 - 100) * 1 lot * 10
    assert trade["pnl"] + trade["costs_total"] == pytest.approx(50.0)


def test_short_costs_pay_the_spread_on_the_way_out():
    quads = [(100, 100, 100, 100)] * 4
    cfg = {"spread": 0.5, "slippage": 0.1, "commission": 1.0, "contract_size": 10.0}
    trade, = run(quads, at(0, lambda c: c.sell(), close_at=2), cfg)["trades"]
    assert trade["entry_price"] == pytest.approx(99.9) and trade["exit_price"] == pytest.approx(100.6)
    assert trade["spread_cost"] == pytest.approx(5.0) and trade["slippage_cost"] == pytest.approx(2.0)
    assert trade["pnl"] + trade["costs_total"] == pytest.approx(0.0)


def test_swap_enters_the_total_cost():
    config = {"swap_long": -3.0, "contract_size": 1.0}
    quads = [(100, 100, 100, 100)] * 3000  # crosses several 17:00 NY rollovers
    result = run(quads, at(0, lambda c: c.buy(), close_at=2500), config)
    trade, = result["trades"]
    assert trade["swap"] < 0
    assert trade["costs_total"] == pytest.approx(-trade["swap"])
    assert trade["pnl"] + trade["costs_total"] == pytest.approx(0.0)


# ---- K1.2: MFE / MAE by hand

def test_long_stopped_out():
    quads = [(100, 100, 100, 100), (100, 103, 99, 101), (101, 105, 100, 104), (104, 106, 97, 98), (98, 98, 98, 98)]
    trade, = run(quads, at(0, lambda c: c.buy(sl=98)))["trades"]
    assert trade["reason"] == "sl" and trade["exit_price"] == 98
    assert trade["mfe_price"] == pytest.approx(5.0) and trade["mae_price"] == pytest.approx(2.0)
    assert trade["mfe_r"] == pytest.approx(2.5) and trade["mae_r"] == pytest.approx(1.0)
    assert "intrabar_ambiguous" in trade["flags"]  # the exit bar's high (106) may have come before the stop


def test_short_hits_target_asks_include_spread():
    quads = [(100, 100, 100, 100), (100, 101, 98, 99), (99, 100, 96, 97), (97, 98, 94, 95), (95, 95, 95, 95)]
    trade, = run(quads, at(0, lambda c: c.sell(sl=102, tp=95)), {"spread": 0.2})["trades"]
    assert trade["reason"] == "tp" and trade["exit_price"] == 95
    assert trade["mfe_price"] == pytest.approx(5.0) and trade["mae_price"] == pytest.approx(1.2)
    assert trade["mfe_r"] == pytest.approx(2.5) and trade["mae_r"] == pytest.approx(0.6)
    assert "intrabar_ambiguous" not in trade["flags"]


def test_gap_through_the_stop():
    quads = [(100, 100, 100, 100), (100, 103, 99, 101), (101, 102, 100, 101), (96, 97, 95, 96), (96, 96, 96, 96)]
    trade, = run(quads, at(0, lambda c: c.buy(sl=98)))["trades"]
    assert trade["exit_price"] == 96 and trade["reason"] == "sl"
    assert trade["mfe_price"] == pytest.approx(3.0) and trade["mae_price"] == pytest.approx(4.0)
    assert trade["mae_r"] == pytest.approx(2.0)
    assert "intrabar_ambiguous" not in trade["flags"]  # the gap bar opens through the level: nothing before it


def test_entry_and_exit_in_the_same_candle():
    quads = [(100, 100, 100, 100), (100, 102, 97, 99), (99, 99, 99, 99)]
    trade, = run(quads, at(0, lambda c: c.buy(sl=98, tp=101)))["trades"]
    assert trade["reason"] == "sl" and trade["entry_index"] == trade["exit_index"] == 1
    assert trade["mfe_price"] == 0 and trade["mae_price"] == pytest.approx(2.0)
    assert "intrabar_ambiguous" in trade["flags"]  # both levels were inside the bar: the engine let the stop win


def test_target_hit_long():
    quads = [(100, 100, 100, 100), (100, 101, 99.5, 100.5), (100.5, 106, 100, 105), (105, 105, 105, 105)]
    trade, = run(quads, at(0, lambda c: c.buy(sl=98, tp=104)))["trades"]
    assert trade["reason"] == "tp"
    assert trade["mfe_price"] == pytest.approx(4.0) and trade["mae_price"] == pytest.approx(0.5)
    assert "intrabar_ambiguous" not in trade["flags"]


def test_end_exit_counts_the_last_bar_fully():
    quads = [(100, 100, 100, 100), (100, 103, 99, 101), (101, 108, 100, 104)]
    trade, = run(quads, at(0, lambda c: c.buy(sl=90)))["trades"]
    assert trade["reason"] == "end"
    assert trade["mfe_price"] == pytest.approx(8.0) and trade["mae_price"] == pytest.approx(1.0)
    assert "intrabar_ambiguous" not in trade["flags"]


def test_pending_fill_inside_the_bar_only_counts_the_side_after_the_fill():
    quads = [(100, 100, 100, 100), (101, 103, 98, 99), (99, 99, 99, 99), (99, 99, 99, 99)]
    result = run(quads, at(0, lambda c: c.buy_limit(100, sl=90, expires_minutes=30)))
    trade, = result["trades"]
    assert trade["entry_price"] == 100 and trade["reason"] == "end"
    # the high of 103 may have come before the limit was reached; the low of 98 can only come after
    assert trade["mfe_price"] == 0 and trade["mae_price"] == pytest.approx(2.0)
    assert "intrabar_ambiguous" in trade["flags"]


# ---- K1.3: flags

def test_no_stop_is_flagged_not_counted_as_zero_risk():
    quads = [(100, 100, 100, 100), (100, 102, 99, 101), (101, 101, 101, 101), (101, 101, 101, 101)]
    trade, = run(quads, at(0, lambda c: c.buy(), close_at=1))["trades"]
    assert "no_risk" in trade["flags"]
    assert trade["risk_price"] is None and trade["risk_money"] is None
    assert trade["mfe_r"] is None and trade["mae_r"] is None and trade["mfe_price"] == pytest.approx(2.0)


def test_partial_exit_is_flagged():
    quads = [(100, 100, 100, 100)] * 4
    state = {}

    def on_bar(ctx):
        if ctx.index == 0:
            ctx.buy(weight=1.0)
        if ctx.index == 1:
            ctx.buy(weight=0.5)
    trades = run(quads, on_bar, {"contract_size": 1.0})["trades"]
    assert trades[0]["flags"].count("partial_exit") == 1 and "resized" in trades[0]["flags"]


def test_legacy_run_is_marked_not_computed():
    old = {"trades": [{"side": "long", "pnl": 1.0, "entry_time": 1, "exit_time": 2}], "metrics": {}}
    summary = capture.summary(old)
    assert summary["legacy"] is True and summary["version"] == 0 and summary["flagged"] == {}
    assert "dihitung ulang" in summary["note"].lower() or "tanpa data capture" in summary["note"].lower()


def test_new_run_summary_counts_flags():
    quads = [(100, 100, 100, 100), (100, 102, 99, 101), (101, 101, 101, 101), (101, 101, 101, 101)]
    result = run(quads, at(0, lambda c: c.buy(), close_at=1))
    assert result["capture"]["version"] == 1 and result["capture"]["legacy"] is False
    assert result["capture"]["flagged"] == {"no_risk": 1} and result["capture"]["trades"] == 1


def test_empty_run_summary():
    assert capture.summary({"trades": []})["legacy"] is False


# ---- API / export / stored runs

def test_api_run_carries_capture_and_the_csv_has_the_columns(client, dirs):
    from backtest_helpers import SCRIPTED, flat, load, run as api_run, write
    write(dirs, "scripted", SCRIPTED)
    dataset = load(client, flat(100, 100, 101, 102, 103, 104, 105, 106))
    result = api_run(client, dataset, params={"enter_at": 0, "close_at": 4})
    assert result["capture"]["version"] == 1 and result["capture"]["flagged"] == {"no_risk": 1}
    fetched = client.get("/api/backtests/%s" % result["id"]).json()
    assert fetched["trades"] == result["trades"] and fetched["capture"] == result["capture"]
    header, *rows = client.get("/api/runs/%s/trades.csv" % result["id"]).text.splitlines()
    assert header.split(",")[-12:] == ["trade_id", "position_id", "risk_price", "risk_money", "mfe_price", "mae_price",
                                       "mfe_r", "mae_r", "spread_cost", "slippage_cost", "costs_total", "flags"]
    assert rows[0].split(",")[-1] == "no_risk"
    assert "mfe_price" in client.get("/api/runs/%s/export.json" % result["id"]).text


def test_a_run_stored_before_capture_is_marked_legacy(client, dirs):
    import sqlite3, json
    from backtest_helpers import SCRIPTED, flat, load, run as api_run, write
    write(dirs, "scripted", SCRIPTED)
    dataset = load(client, flat(100, 100, 101, 102, 103, 104))
    result = api_run(client, dataset, params={"enter_at": 0, "close_at": 3})
    db = sqlite3.connect(str(dirs / "data" / "app.db"))
    (stored,) = db.execute("SELECT result FROM runs WHERE id=?", (result["id"],)).fetchone()
    old = json.loads(stored)
    old.pop("capture")
    old["trades"] = [{k: v for k, v in t.items() if k in GOLDEN_DATA["bracket_m1"]["trades"][0]} for t in old["trades"]]
    db.execute("UPDATE runs SET result=? WHERE id=?", (json.dumps(old), result["id"]))
    db.commit()
    fetched = client.get("/api/backtests/%s" % result["id"]).json()
    assert fetched["capture"]["legacy"] is True and fetched["capture"]["version"] == 0
    assert fetched["trades"] == old["trades"]  # untouched, nothing filled in silently
    assert client.get("/api/runs/%s/trades.csv" % result["id"]).status_code == 200  # old runs still export
