"""DIAGNOSIS 02 (K2.1-K2.6): grouping of a run's trades by the conditions known at entry."""
import csv
import io
import math

import numpy as np
import pytest

from app import diagnosis
from app.aggregate import aggregate
from app.backtest import run_backtest
from diag_scenarios import walk
from helpers import ms

DAY = ("America/New_York", 17)


# ---- K2.2 sessions, DST, day, hour

@pytest.mark.parametrize("stamp, label, overlap", [
    ("2024-03-28 07:30", "asia", False),             # London is still on GMT: 07:30 is before its 08:00 open
    ("2024-04-02 07:30", "asia+london", True),       # London on BST: 08:30 local
    ("2024-04-02 07:00", "asia+london", True),       # the open itself belongs to the session
    ("2024-04-02 12:30", "london+newyork", True),    # both open (BST / EDT)
    ("2024-01-09 12:30", "london", False),           # same clock time in winter: New York (EST) is not open yet
    ("2024-04-02 17:00", "newyork", False),
    ("2024-04-02 22:00", "off", False),              # NY closed at 17:00 local (end is exclusive), Tokyo not open yet
    ("2024-04-02 16:00", "newyork", False),          # London closed at 17:00 BST = 16:00 UTC (end exclusive)
])
def test_session_labels_follow_dst(stamp, label, overlap):
    (got,), (flag,) = diagnosis.session_labels([ms(stamp)])
    assert (got, flag) == (label, overlap)


def test_trading_day_and_hour_follow_the_day_boundary():
    days, hours = diagnosis.day_and_hour([ms("2024-01-07 22:30"), ms("2024-01-12 21:59"), ms("2024-01-08 12:00")], *DAY)
    assert days == ["mon", "fri", "mon"]  # Sunday 17:30 New York already belongs to Monday
    assert hours == [17, 16, 7]


# ---- K2.4 group statistics by hand

def trade(i, pnl, risk=50.0, direction=1, **extra):
    return dict({"id": i, "pnl": pnl, "risk_money": risk, "direction": direction, "side": "long"}, **extra)


def test_group_stats_by_hand():
    stats = diagnosis.group_stats([trade(1, 100), trade(2, -50), trade(3, -50), trade(4, 200, risk=100)], min_sample=3)
    assert stats["n"] == 4 and stats["wins"] == 2 and stats["win_rate"] == 50.0
    assert stats["avg_r"] == pytest.approx(0.5) and stats["n_r"] == 4        # (2 - 1 - 1 + 2) / 4
    assert stats["profit_factor"] == pytest.approx(3.0) and stats["net_pnl"] == 200.0
    assert stats["trade_ids"] == [1, 2, 3, 4] and stats["small_sample"] is False


def test_trades_without_risk_stay_out_of_r_but_inside_the_money_totals():
    stats = diagnosis.group_stats([trade(1, 100), trade(2, -40, risk=None)], min_sample=1)
    assert stats["n"] == 2 and stats["n_r"] == 1 and stats["avg_r"] == pytest.approx(2.0)
    assert stats["net_pnl"] == 60.0 and stats["n_without_r"] == 1


def test_small_sample_and_no_losses():
    stats = diagnosis.group_stats([trade(1, 10), trade(2, 20)], min_sample=10)
    assert stats["small_sample"] is True and stats["profit_factor"] is None


# ---- full run on synthetic data

def synthetic_run(seed=11, count=3 * 24 * 60 * 9, timeframe="M15", tp=1.0):
    base = walk(seed, count, step=0.5)

    def on_bar(ctx):
        if ctx.position is None and ctx.index % 5 == 0:
            close = float(ctx.closes[-1])
            if (ctx.index // 5) % 3 == 0:
                ctx.sell(sl=close + 1.5, tp=close - tp)
            else:
                ctx.buy(sl=close - 1.5, tp=close + tp)
    bars = aggregate(base, timeframe)
    result = run_backtest(base, bars, on_bar, {}, {"spread": 0.1, "commission": 1.0, "contract_size": 100.0, "lots": 0.1,
                                                   "leverage": 0}, "XAUUSD", timeframe)
    run = dict(result, id="r1", day_tz=DAY[0], day_hour=DAY[1], timeframe=timeframe)
    return base, run


@pytest.fixture(scope="module")
def synthetic():
    return synthetic_run()


def test_reconciliation_is_exact_for_every_dimension(synthetic):
    base, run = synthetic
    report = diagnosis.diagnose(run, base)
    assert len(run["trades"]) > 100
    for name, dimension in report["dimensions"].items():
        assert dimension["reconciliation"] == {"n_diff": 0, "pnl_diff": 0.0}, name
        assert sum(g["n"] for g in dimension["groups"]) == len(run["trades"]), name
    assert report["reconciliation"]["ok"] is True
    assert set(report["dimensions"]) == {"session", "weekday", "hour", "direction", "regime", "volatility", "htf_trend"}


def test_groups_match_the_trades_by_hand(synthetic):
    base, run = synthetic
    report = diagnosis.diagnose(run, base)
    by_id = {t["id"]: t for t in run["trades"]}
    for group in report["dimensions"]["direction"]["groups"]:
        wanted = [t for t in run["trades"] if (t["side"] == group["key"])]
        assert group["n"] == len(wanted) and group["trade_ids"] == [t["id"] for t in wanted]
        assert group["net_pnl"] == pytest.approx(math.fsum(t["pnl"] for t in wanted))
        rs = [t["pnl"] / t["risk_money"] for t in wanted]
        assert group["avg_r"] == pytest.approx(sum(rs) / len(rs))
        gains = sum(t["pnl"] for t in wanted if t["pnl"] > 0)
        losses = -sum(t["pnl"] for t in wanted if t["pnl"] < 0)
        assert group["profit_factor"] == pytest.approx(gains / losses)
        assert group["win_rate"] == pytest.approx(100 * sum(t["pnl"] > 0 for t in wanted) / len(wanted))
    # every link opens the right trade
    for dimension in report["dimensions"].values():
        for group in dimension["groups"]:
            assert all(i in by_id for i in group["trade_ids"])


def test_the_conditions_exist_in_data_big_enough(synthetic):
    base, run = synthetic
    report = diagnosis.diagnose(run, base)
    keys = {name: {g["key"] for g in d["groups"]} for name, d in report["dimensions"].items()}
    assert {"trend", "range"} <= keys["regime"] and {"low", "high"} <= keys["volatility"]
    assert {"aligned", "counter"} <= keys["htf_trend"] and len(keys["hour"]) > 12
    overlapping = [g for g in report["dimensions"]["session"]["groups"] if g["overlap"]]
    assert overlapping and all("+" in g["key"] for g in overlapping)


# ---- K2.3 no look-ahead

def test_changing_data_after_an_entry_does_not_change_its_group(synthetic):
    base, run = synthetic
    before = diagnosis.entry_features(run, base)
    chosen = run["trades"][len(run["trades"]) // 2]["entry_index"]
    changed = {k: v.copy() for k, v in base.items()}
    rng = np.random.default_rng(5)
    for field in ("open", "high", "low", "close"):
        changed[field][chosen:] = changed[field][chosen:] + 1000 + rng.normal(0, 50, len(changed[field]) - chosen)
    after = diagnosis.entry_features(run, changed)
    kept = [i for i, t in enumerate(run["trades"]) if t["entry_index"] <= chosen]
    assert len(kept) > 20
    assert [before[i] for i in kept] == [after[i] for i in kept]
    assert any(before[i] != after[i] for i in range(len(before)) if i not in kept)  # the later trades do move


def test_a_still_open_htf_candle_is_not_used():
    base, run = synthetic_run(seed=3, count=3 * 24 * 60 * 9)
    trades = run["trades"]
    # an entry shortly after a NY 17:00 boundary: the D1 candle of that day has barely started
    feature = diagnosis.entry_features(run, base)
    shifted = {k: v.copy() for k, v in base.items()}
    index = trades[len(trades) // 3]["entry_index"]
    for field in ("open", "high", "low", "close"):
        shifted[field][index:] += 500.0
    assert diagnosis.entry_features(run, shifted)[len(trades) // 3] == feature[len(trades) // 3]


def test_dataset_that_changed_is_refused(synthetic):
    base, run = synthetic
    moved = {k: v.copy() for k, v in base.items()}
    moved["time"] = moved["time"] + 60_000
    with pytest.raises(diagnosis.DatasetChanged):
        diagnosis.diagnose(run, moved)


# ---- K2.5 documentation, small samples, empty data

def test_definitions_are_part_of_the_report(synthetic):
    base, run = synthetic
    report = diagnosis.diagnose(run, base, min_sample=25)
    text = " ".join(str(v) for v in report["definitions"].values())
    assert report["min_sample"] == 25 and "0.3" in text and "ATR" in text and "SMA" in text and "Tokyo" in text
    small = [g for d in report["dimensions"].values() for g in d["groups"] if g["n"] < 25]
    assert small and all(g["small_sample"] for g in small)
    assert not any(g["small_sample"] for d in report["dimensions"].values() for g in d["groups"] if g["n"] >= 25)


def test_empty_run():
    base = walk(1, 600)
    run = {"id": "e", "trades": [], "day_tz": DAY[0], "day_hour": DAY[1], "timeframe": "M5"}
    report = diagnosis.diagnose(run, base)
    assert report["empty"] is True and report["trades"] == 0
    assert all(d["groups"] == [] and d["reconciliation"] == {"n_diff": 0, "pnl_diff": 0.0} for d in report["dimensions"].values())


def test_young_history_is_unknown_not_guessed():
    base, run = synthetic_run(seed=4, count=2 * 24 * 60)
    report = diagnosis.diagnose(run, base)
    assert {g["key"] for g in report["dimensions"]["htf_trend"]["groups"]} == {"unknown"}
    assert {g["key"] for g in report["dimensions"]["volatility"]["groups"]} <= {"unknown", "low", "mid", "high"}


# ---- API

STRATEGY = '''
PARAMS = {"every": 7}


def on_bar(ctx):
    if ctx.position is None and ctx.index % ctx.params["every"] == 0:
        close = float(ctx.closes[-1])
        if (ctx.index // 7) % 3 == 0:
            ctx.sell(sl=close + 3.0, tp=close - 2.0)
        else:
            ctx.buy(sl=close - 3.0, tp=close + 2.0)
'''


def api_run(client, dirs):
    from backtest_helpers import run, write
    from helpers import csv as to_csv, upload
    from datetime import datetime, timedelta, timezone
    write(dirs, "diag", STRATEGY)
    base = walk(21, 24 * 60 * 25, step=0.4)
    start = datetime(2024, 1, 2, 0, 0, tzinfo=timezone.utc)
    rows = [((start + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M"), round(float(o), 4), round(float(h), 4),
             round(float(l), 4), round(float(c), 4), 1)
            for i, (o, h, l, c) in enumerate(zip(base["open"], base["high"], base["low"], base["close"]))]
    response = upload(client, to_csv(rows), symbol="XAUUSD")
    assert response.status_code == 200, response.text
    return run(client, response.json()["id"], strategy="diag", timeframe="M15",
               config={"spread": 0.1, "commission": 1.0, "contract_size": 100.0, "lots": 0.1, "leverage": 0})


def test_endpoint_and_csv_carry_the_same_data(client, dirs):
    result = api_run(client, dirs)
    body = client.get("/api/runs/%s/diagnosis" % result["id"])
    assert body.status_code == 200, body.text
    report = body.json()
    assert report["trades"] == len(result["trades"]) > 50 and report["reconciliation"]["ok"] is True
    text = client.get("/api/runs/%s/diagnosis.csv" % result["id"]).text
    rows = list(csv.DictReader(io.StringIO(text)))
    groups = [(name, g) for name, d in report["dimensions"].items() for g in d["groups"]]
    assert len(rows) == len(groups)
    for row, (name, g) in zip(rows, groups):
        assert row["dimension"] == name and row["group"] == str(g["key"]) and int(row["n"]) == g["n"]
        assert float(row["net_pnl"]) == pytest.approx(g["net_pnl"])
        assert [int(i) for i in row["trade_ids"].split(";")] == g["trade_ids"]
    ids = {t["id"] for t in result["trades"]}
    assert all(set(g["trade_ids"]) <= ids for _, g in groups)


def test_old_run_and_missing_run(client, dirs):
    import json, sqlite3
    result = api_run(client, dirs)
    db = sqlite3.connect(str(dirs / "data" / "app.db"))
    (stored,) = db.execute("SELECT result FROM runs WHERE id=?", (result["id"],)).fetchone()
    old = json.loads(stored)
    old.pop("capture")
    old["trades"] = [{k: v for k, v in t.items() if k in ("side", "lots", "entry_time", "entry_price", "exit_time",
                                                           "exit_price", "pnl", "reason")} for t in old["trades"]]
    db.execute("UPDATE runs SET result=? WHERE id=?", (json.dumps(old), result["id"]))
    db.commit()
    response = client.get("/api/runs/%s/diagnosis" % result["id"])
    assert response.status_code == 409 and "capture" in response.json()["detail"].lower()
    assert client.get("/api/runs/nope/diagnosis").status_code == 404


def test_switch_off(client, dirs, monkeypatch):
    result = api_run(client, dirs)
    monkeypatch.setenv("DICKMOVE_DIAG_TAB", "0")
    assert client.get("/api/runs/%s/diagnosis" % result["id"]).status_code == 404
    assert client.get("/api/runs/%s/diagnosis.csv" % result["id"]).status_code == 404
    assert client.get("/api/backtests/%s" % result["id"]).status_code == 200  # the run itself is unaffected


def test_walk_forward_runs_have_no_diagnosis(client, dirs):
    assert client.get("/api/runs/missing/diagnosis").status_code == 404
