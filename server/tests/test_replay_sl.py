"""DIAGNOSIS 03 (K3.1-K3.3): what price did after a stop-loss, kept apart from the run itself."""
import copy
import csv
import io
import json

import numpy as np
import pytest

from app import replay_sl
from app.aggregate import aggregate
from app.backtest import run_backtest
from diag_scenarios import result_of, walk
from helpers import ms

MIN = 60_000
T0 = ms("2024-01-02 10:00")

LONG = [(100, 100, 100, 100), (100, 103, 99, 101), (101, 102, 100, 101), (101, 101, 97, 98),   # 3: the stop (98) is hit
        (98, 99, 97, 98), (98, 101, 98, 100), (100, 105, 99, 104), (104, 106, 103, 105), (105, 105, 104, 104),
        (104, 104, 104, 104), (104, 104, 104, 104)]


def make(quads, side="buy", sl=98.0, tp=104.0, config=None, last=None):
    arr = np.array(quads, dtype="float64")
    base = {"time": T0 + np.arange(len(quads), dtype="int64") * MIN, "open": arr[:, 0], "high": arr[:, 1],
            "low": arr[:, 2], "close": arr[:, 3], "volume": np.ones(len(quads))}

    def on_bar(ctx):
        if ctx.index == 0:
            getattr(ctx, side)(sl=sl, tp=tp)
    result = run_backtest(base, aggregate(base, "M1"), on_bar, {}, dict({"leverage": 0, "lots": 1.0}, **(config or {})),
                          "XAUUSD", "M1")
    run = dict(result, id="r", timeframe="M1", last=int(base["time"][-1] if last is None else base["time"][last]),
               day_tz="America/New_York", day_hour=17)
    return base, run


def only(report):
    case, = report["cases"]
    return case


# ---- K3.1: target reached, missed, further movement

def test_long_target_reached_after_the_stop():
    base, run = make(LONG)
    assert run["trades"][0]["reason"] == "sl"
    case = only(replay_sl.replay(run, base, n=5))
    assert case["status"] == "hit" and case["truncated"] is False and case["trade_id"] == 1
    assert case["minutes_to_target"] == 3                      # target bar (6) minus the stop bar (3)
    assert case["max_favorable_r"] == pytest.approx(4.0)       # high 106 - exit 98 = 8, risk 2
    assert case["max_adverse_r"] == pytest.approx(0.5)         # low 97 below the exit 98
    assert case["final_move_r"] == pytest.approx(3.0)          # close 104 of bar 8
    assert case["target_r"] == pytest.approx(2.0) and case["window_minutes"] == 5


def test_target_not_reached_inside_a_short_window():
    base, run = make(LONG)
    report = replay_sl.replay(run, base, n=2)                  # bars 4 and 5 only
    case = only(report)
    assert case["status"] == "miss" and case["minutes_to_target"] is None
    assert case["max_favorable_r"] == pytest.approx(1.5)       # high 101 - 98 = 3
    assert report["summary"]["evaluable"] == 1 and report["summary"]["hit_rate"] == 0.0


def test_short_side_uses_the_ask():
    quads = [(100, 100, 100, 100), (100, 101, 99, 100), (100, 102.5, 100, 102), (102, 102, 99, 100),
             (100, 100, 99, 99), (99, 99, 95.9, 96), (96, 96, 96, 96)]
    base, run = make(quads, side="sell", sl=102, tp=96, config={"spread": 0.2})
    assert run["trades"][0]["reason"] == "sl"
    case = only(replay_sl.replay(run, base, n=4))
    # low 95.9 + 0.2 spread = 96.1 > 96: not touched on the ask
    assert case["status"] == "miss"
    quads[5] = (99, 99, 95.7, 96)                              # 95.7 + 0.2 = 95.9 <= 96
    base, run = make(quads, side="sell", sl=102, tp=96, config={"spread": 0.2})
    case = only(replay_sl.replay(run, base, n=4))
    assert case["status"] == "hit" and case["minutes_to_target"] == 3


# ---- K3.2: separate categories, no crossing of the period

def test_window_cut_by_the_end_of_the_run_cannot_be_judged():
    base, run = make(LONG, last=5)                             # the run's data ends at bar 5
    case = only(replay_sl.replay(run, base, n=5))
    assert case["status"] == "truncated" and case["window_minutes"] == 2


def test_hit_inside_a_cut_window_still_counts_but_is_marked():
    base, run = make(LONG, last=6)
    case = only(replay_sl.replay(run, base, n=5))
    assert case["status"] == "hit" and case["truncated"] is True and case["minutes_to_target"] == 3


def test_data_after_the_period_is_never_read():
    base, run = make(LONG, last=5)
    changed = {k: v.copy() for k, v in base.items()}
    for field in ("open", "high", "low", "close"):
        changed[field][6:] = 500.0
    assert replay_sl.replay(run, changed, n=5) == replay_sl.replay(run, base, n=5)


def test_no_target_is_its_own_category():
    base, run = make(LONG, tp=None)
    case = only(replay_sl.replay(run, base, n=5))
    assert case["status"] == "no_target" and case["minutes_to_target"] is None


def test_target_inside_the_stop_bar_is_ambiguous():
    quads = [list(q) for q in LONG]
    quads[3] = (101, 105, 97, 98)                              # the stop bar also reached the target 104
    base, run = make([tuple(q) for q in quads])
    assert run["trades"][0]["reason"] == "sl"
    case = only(replay_sl.replay(run, base, n=5))
    assert case["status"] == "ambiguous_order"


def test_summary_counts_every_category_once():
    base, run = make(LONG)
    report = replay_sl.replay(run, base, n=5)
    summary = report["summary"]
    assert sum(summary["by_status"].values()) == summary["cases"] == len(report["cases"]) == 1
    assert set(summary["by_status"]) == {"hit", "miss", "truncated", "no_target", "ambiguous_order", "no_risk"}
    assert summary["evaluable"] == 1 and summary["small_sample"] is True and summary["median_minutes_to_target"] == 3


def test_only_stops_are_replayed_and_trails_on_request():
    base, run = make(LONG)
    run["trades"].append(dict(run["trades"][0], id=2, reason="tp"))
    run["trades"].append(dict(run["trades"][0], id=3, reason="trail"))
    assert [c["trade_id"] for c in replay_sl.replay(run, base, n=5)["cases"]] == [1]
    assert [c["trade_id"] for c in replay_sl.replay(run, base, n=5, include_trail=True)["cases"]] == [1, 3]


def test_n_is_validated():
    base, run = make(LONG)
    for bad in (0, -3, 1001):
        with pytest.raises(ValueError):
            replay_sl.replay(run, base, n=bad)


def test_no_trades_and_no_stops():
    base, run = make(LONG)
    run["trades"] = []
    report = replay_sl.replay(run, base, n=5)
    assert report["cases"] == [] and report["summary"]["cases"] == 0 and report["summary"]["hit_rate"] is None


# ---- K3.3: separate from the actual PnL and the signal input

def test_replay_changes_nothing_in_the_run_or_the_data():
    base, run = make(LONG)
    frozen_run, frozen_base = copy.deepcopy(run), {k: v.copy() for k, v in base.items()}
    replay_sl.replay(run, base, n=7, include_trail=True)
    assert run == frozen_run
    assert all(np.array_equal(base[k], frozen_base[k]) for k in base)


def test_engine_results_are_identical_before_and_after_a_replay():
    before = result_of("bracket_m1")
    base = walk(1, 1200)
    run = dict(before, id="x", timeframe="M1", last=int(base["time"][-1]), day_tz="America/New_York", day_hour=17)
    replay_sl.replay(run, base, n=30)
    assert result_of("bracket_m1") == before
    assert json.loads(json.dumps(run["trades"])) == before["trades"]  # the replay never wrote into the trades


# ---- API

def test_endpoint_matches_the_library_and_csv(client, dirs):
    from test_diagnosis import api_run
    result = api_run(client, dirs)
    response = client.get("/api/runs/%s/replay-sl?n=12" % result["id"])
    assert response.status_code == 200, response.text
    report = response.json()
    stops = [t for t in result["trades"] if t["reason"] == "sl"]
    assert report["n"] == 12 and report["summary"]["cases"] == len(stops) > 5
    assert sorted(c["trade_id"] for c in report["cases"]) == sorted(t["id"] for t in stops)
    assert sum(report["summary"]["by_status"].values()) == len(stops)
    rows = list(csv.DictReader(io.StringIO(client.get("/api/runs/%s/replay-sl.csv?n=12" % result["id"]).text)))
    assert [int(r["trade_id"]) for r in rows] == [c["trade_id"] for c in report["cases"]]
    assert [r["status"] for r in rows] == [c["status"] for c in report["cases"]]
    assert client.get("/api/runs/%s/replay-sl?n=0" % result["id"]).status_code == 400
    assert client.get("/api/backtests/%s" % result["id"]).json()["trades"] == result["trades"]  # still untouched


def test_endpoint_switch_off(client, dirs, monkeypatch):
    from test_diagnosis import api_run
    result = api_run(client, dirs)
    monkeypatch.setenv("DICKMOVE_DIAG_REPLAY", "0")
    assert client.get("/api/runs/%s/replay-sl" % result["id"]).status_code == 404
