import runpy
from pathlib import Path

import numpy as np
import pytest

from app import decisions, rust_bridge
from app.aggregate import aggregate
from app.backtest import run_backtest

STRATEGY = runpy.run_path(str(Path(__file__).resolve().parents[2] / "strategies" / "mtf_trend_pullback.py"))
DAY = ("America/New_York", 17)
T0 = 1704189600000
MIN = 60_000


def make_base(count=40_000, seed=7, step=0.6):
    rng = np.random.default_rng(seed)
    close = 2000.0 + np.cumsum(rng.normal(0.0, step, count))
    open_ = np.r_[2000.0, close[:-1]]
    wick = np.abs(rng.normal(0.0, 0.3, (2, count)))
    return {"time": T0 + np.arange(count, dtype="int64") * MIN, "open": open_,
            "high": np.maximum(open_, close) + wick[0], "low": np.minimum(open_, close) - wick[1],
            "close": close, "volume": np.ones(count)}


@pytest.fixture(params=["0", "1"], ids=["python", "rust"])
def engine(request, monkeypatch):
    if request.param == "1" and not rust_bridge.is_available():
        pytest.skip("native engine not built")
    monkeypatch.setenv(rust_bridge.GLOBAL_ENV, request.param)
    return request.param


def run(base, log, config=None, params=None, timeframe="M5", on_bar=None):
    bars = aggregate(base, timeframe, *DAY)
    merged = dict(STRATEGY["PARAMS"], htf="H1", **(params or {}))
    return run_backtest(base, bars, on_bar or STRATEGY["on_bar"], merged, config or {}, "XAUUSD", timeframe, DAY,
                        decision_log=log)


def rows(result):
    return decisions.decode(result["decision_log"]["data"])


def codes(table):
    return [decisions.CODES[c] for c in table["code"]]


def statuses(table):
    return [decisions.STATUSES[s] for s in table["status"]]


def test_log_off_adds_nothing_and_log_on_changes_no_result(engine):
    base = make_base()
    off, on = run(base, False), run(base, True)
    assert "decision_log" not in off
    on.pop("decision_log")
    assert on == off
    assert off["trades"]


def test_every_bar_is_classified_and_signals_match_orders(engine):
    base = make_base()
    result = run(base, True)
    table = rows(result)
    assert len(table) == len(aggregate(base, "M5", *DAY)["time"])
    assert "none" not in codes(table)
    assert {"warmup_htf", "position_hold", "no_touch", "no_reclaim", "signal"} <= set(codes(table))
    signal = table["code"] == decisions.CODES.index("signal")
    assert set(np.array(statuses(table))[~signal]) == {""}
    assert "" not in np.array(statuses(table))[signal]
    filled = table[np.array(statuses(table)) == "filled"]
    assert [int(t) for t in filled["outcome_time"]] == [t["entry_time"] for t in result["trades"]]
    assert [float(p) for p in filled["fill_price"]] == [t["entry_price"] for t in result["trades"]]


def test_reason_matches_recorded_evidence(engine):
    table = rows(run(make_base(), True))
    for row in table[table["code"] == decisions.CODES.index("no_reclaim")]:
        if row["side"] == 1:
            assert row["prev_close"] <= row["ma_prev"] and row["close"] <= row["ma_now"]
        else:
            assert row["prev_close"] >= row["ma_prev"] and row["close"] >= row["ma_now"]
    for row in table[table["code"] == decisions.CODES.index("signal")]:
        assert row["htf_end"] <= row["decision"]
        assert (row["fast"] - row["slow"]) * row["side"] > 0


def test_python_and_rust_logs_are_identical(monkeypatch):
    if not rust_bridge.is_available():
        pytest.skip("native engine not built")
    base = make_base()
    tables = {}
    for mode in ("0", "1"):
        monkeypatch.setenv(rust_bridge.GLOBAL_ENV, mode)
        tables[mode] = rows(run(base, True, {"spread": 0.3, "slippage": 0.05, "commission": 2.0}))
    assert tables["0"].tobytes() == tables["1"].tobytes()


def test_rejected_order_is_logged(engine):
    result = run(make_base(), True, {"lots": 1000.0, "leverage": 1.0})
    assert not result["trades"]
    table = rows(result)
    signal = np.array(statuses(table))[table["code"] == decisions.CODES.index("signal")]
    assert len(signal) and set(signal) <= {"insufficient_margin", "censored_end"}
    assert "insufficient_margin" in signal


def test_stop_in_the_fill_minute_is_still_a_fill(engine):
    result = run(make_base(), True, params={"atr_stop": 0.05})
    same_minute = [t for t in result["trades"] if t["entry_time"] == t["exit_time"]]
    assert same_minute
    table = rows(result)
    filled = {int(t) for t in table["outcome_time"][np.array(statuses(table)) == "filled"]}
    assert {t["entry_time"] for t in same_minute} <= filled


def test_signal_on_last_bar_is_censored(engine):
    base = make_base()
    table = rows(run(base, True))
    index = int(np.flatnonzero(table["code"] == decisions.CODES.index("signal"))[0])
    stop = int(aggregate(base, "M5", *DAY)["first"][index + 1])
    cut = rows(run({k: v[:stop] for k, v in base.items()}, True))
    assert codes(cut)[-1] == "signal"
    assert statuses(cut)[-1] == "censored_end"


def test_past_rows_do_not_depend_on_the_future(engine):
    base = make_base()
    bars = aggregate(base, "M5", *DAY)
    cut_bar = len(bars["time"]) // 2
    stop = int(bars["first"][cut_bar])
    changed = {k: v.copy() for k, v in base.items()}
    for field in ("open", "high", "low", "close"):
        changed[field][stop:] += 500.0
    full, other = rows(run(base, True)), rows(run(changed, True))
    assert full[:cut_bar - 1].tobytes() == other[:cut_bar - 1].tobytes()
    short = rows(run({k: v[:stop] for k, v in base.items()}, True))
    assert full[:cut_bar - 1].tobytes() == short[:cut_bar - 1].tobytes()


def test_evidence_range_starts_at_the_oldest_candle_used(engine):
    base = make_base()
    result = run(base, True)
    log = result["decision_log"]
    assert base["time"][0] <= log["evidence_from"] <= log["evidence_to"] == int(base["time"][-1])


def test_strategy_without_notes_produces_no_log(engine):
    result = run(make_base(5000), True, on_bar=lambda ctx: None)
    assert result["decision_log"] is None


REJECTIONS = {
    "breached_sl": ({"slippage": -50.0}, {}),
    "zero_size": ({"capital": 1.0, "risk_percent": 0.001}, {}),
    "insolvent": ({"capital": 100.0, "commission": 1000000.0}, {}),
    "insufficient_margin": ({"lots": 1000.0, "leverage": 1.0}, {}),
    "filled": ({}, {"atr_stop": 0.05}),
}


@pytest.mark.parametrize("status", list(REJECTIONS))
def test_every_outcome_is_recorded_alike_by_both_engines(monkeypatch, status):
    if not rust_bridge.is_available():
        pytest.skip("native engine not built")
    config, params = REJECTIONS[status]
    base = make_base()
    tables = {}
    for mode in ("0", "1"):
        monkeypatch.setenv(rust_bridge.GLOBAL_ENV, mode)
        tables[mode] = rows(run(base, True, config, params))
    assert status in statuses(tables["0"])
    assert tables["0"].tobytes() == tables["1"].tobytes()
    decided = tables["0"][(tables["0"]["status"] != 0)]
    assert (decided["outcome_time"] >= decided["observed"]).all()


def test_neutral_short_disabled_and_close_reasons(engine):
    base = make_base()
    assert "close_requested" in codes(rows(run(base, True)))
    assert "short_disabled" in codes(rows(run(base, True, params={"allow_short": False})))
    flat = make_base(step=0.0)
    for field in ("open", "high", "low", "close"):
        flat[field][:] = 2000.0
    assert "trend_neutral" in codes(rows(run(flat, True)))


def test_an_old_native_module_falls_back_or_fails_closed(monkeypatch):
    monkeypatch.setattr(rust_bridge, "get_native", lambda name=None: object() if name == "backtest" else None)
    monkeypatch.setenv(rust_bridge.GLOBAL_ENV, "auto")
    assert run(make_base(5000), True)["decision_log"]["rows"]
    monkeypatch.setenv(rust_bridge.GLOBAL_ENV, "1")
    with pytest.raises(rust_bridge.RustEngineUnavailable):
        run(make_base(5000), True)
