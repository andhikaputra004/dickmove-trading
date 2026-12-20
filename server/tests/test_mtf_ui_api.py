"""MTF UI backend tests: higher_timeframes metadata, static detection, batch endpoint + jobs, and example strategy."""
import importlib.util
import shutil
import time
from pathlib import Path

import numpy as np

from app.aggregate import aggregate
from app.backtest import run_backtest
from helpers import csv, ms, upload
from test_jobs import result as job_result, strip, submit, wait
from test_mtf import m1, rows

ROOT = Path(__file__).resolve().parents[2]


def load_module(path: Path):
    spec = importlib.util.spec_from_file_location("mtf_sample", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def trending_pullback_m1(start="2024-01-01 22:00", stop="2024-01-20 00:00"):
    """Synthetic M1 data with a slow uptrend-then-downtrend wave and short pullbacks so MTF pullback trades."""
    t0, t1 = ms(start), ms(stop)
    times = np.arange(t0, t1, 60_000, dtype="int64")
    x = np.arange(len(times), dtype="float64")
    # Slow regime wave (several days) + faster intraday pullback oscillation
    close = 2000.0 + 40.0 * np.sin(x / 3600.0) + 6.0 * np.sin(x / 180.0) + 0.002 * x
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + 0.8
    low = np.minimum(open_, close) - 0.8
    return {"time": times, "open": open_, "high": high, "low": low, "close": close, "volume": np.ones(len(times))}


# --- 1. Metadata & static HTF detection --------------------------------------------------------------------

def test_run_backtest_records_sorted_unique_higher_timeframes():
    base = m1("2024-01-01 22:00", "2024-01-05 00:00")
    bars = aggregate(base, "M15")

    def on_bar(ctx):
        ctx.tf("D1")
        ctx.tf("H4")
        ctx.tf("D1")

    res = run_backtest(base, bars, on_bar, {}, {}, "XAUUSD", "M15")
    assert res["higher_timeframes"] == ["H4", "D1"]

    plain = run_backtest(base, bars, lambda ctx: None, {}, {}, "XAUUSD", "M15")
    assert plain["higher_timeframes"] == []


def test_higher_timeframes_persisted_in_run_summary_and_detail(client, dirs):
    (dirs / "strategies" / "dual_htf.py").write_text(
        'PARAMS = {"htf": "H4"}\n\ndef on_bar(ctx):\n    ctx.tf("D1")\n    ctx.tf(ctx.params["htf"])\n'
    )
    ds = upload(client, csv(rows("2024-01-07 22:00", "2024-01-11 00:00"))).json()["id"]
    created = client.post("/api/backtests", json={
        "dataset_id": ds, "strategy": "dual_htf", "timeframe": "M15", "params": {}, "config": {},
    })
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]
    assert created.json()["higher_timeframes"] == ["H4", "D1"]

    summaries = client.get("/api/backtests").json()
    assert summaries[0]["id"] == run_id
    assert summaries[0]["higher_timeframes"] == ["H4", "D1"]

    detail = client.get("/api/backtests/%s" % run_id).json()
    assert detail["higher_timeframes"] == ["H4", "D1"]


def test_static_mtf_detection_in_scripts_and_check_endpoints(client, dirs):
    (dirs / "strategies" / "literal_mtf.py").write_text(
        'PARAMS = {}\ndef on_bar(ctx):\n    ctx.tf("D1")\n    ctx.tf("H4")\n'
    )
    (dirs / "strategies" / "param_mtf.py").write_text(
        'PARAMS = {"htf": "H4"}\ndef on_bar(ctx):\n    p = ctx.params\n    ctx.tf(str(p["htf"]))\n'
    )
    (dirs / "strategies" / "plain.py").write_text('PARAMS = {"n": 5}\ndef on_bar(ctx):\n    pass\n')
    shutil.copy(ROOT / "strategies" / "mtf_trend_pullback.py", dirs / "strategies")

    listed = {item["name"]: item for item in client.get("/api/scripts/strategies").json()}
    assert listed["literal_mtf"]["uses_mtf"] is True
    assert listed["literal_mtf"]["higher_timeframes"] == ["H4", "D1"]
    assert listed["literal_mtf"]["mtf_params"] == []

    assert listed["param_mtf"]["uses_mtf"] is True
    assert listed["param_mtf"]["higher_timeframes"] == ["H4"]
    assert listed["param_mtf"]["mtf_params"] == ["htf"]

    assert listed["plain"]["uses_mtf"] is False
    assert listed["plain"]["higher_timeframes"] == []
    assert listed["plain"]["mtf_params"] == []

    assert listed["mtf_trend_pullback"]["uses_mtf"] is True
    assert listed["mtf_trend_pullback"]["higher_timeframes"] == ["H4"]
    assert listed["mtf_trend_pullback"]["mtf_params"] == ["htf"]
    assert listed["mtf_trend_pullback"]["warnings"] == []

    checked = client.post("/api/strategies/check", json={"name": "mtf_trend_pullback"}).json()
    assert checked["ok"] is True
    assert checked["warnings"] == []
    assert checked["uses_mtf"] is True
    assert checked["higher_timeframes"] == ["H4"]
    assert checked["mtf_params"] == ["htf"]

    dynamic = client.post("/api/strategies/check", json={"source": "def on_bar(ctx):\n    ctx.tf(tf_name)\n"}).json()
    assert dynamic["uses_mtf"] is True
    assert dynamic["higher_timeframes"] == []


# --- 2. Batch multi-timeframe endpoint & background jobs ---------------------------------------------------

MTF_PARAM_STRAT = '''
PARAMS = {"htf": "H4"}


def on_bar(ctx):
    htf = ctx.tf(ctx.params["htf"])
    if len(htf) >= 2 and ctx.position is None:
        if htf.closes[-1] > htf.closes[-2]:
            ctx.buy()
    elif ctx.position is not None and len(htf) >= 2 and htf.closes[-1] < htf.closes[-2]:
        ctx.close()
'''

SLOW_MTF = '''
import time
PARAMS = {"sleep": 0.4}


def on_bar(ctx):
    if ctx.index == 0:
        time.sleep(ctx.params["sleep"])
'''


def test_multi_timeframe_validation_fails_closed(client, dirs):
    (dirs / "strategies" / "s.py").write_text(MTF_PARAM_STRAT)
    ds = upload(client, csv(rows("2024-01-07 22:00", "2024-01-10 00:00"))).json()["id"]

    # Empty timeframes, unknown timeframe, >10 timeframes -> 422
    assert client.post("/api/backtests/multi-timeframe", json={
        "dataset_id": ds, "strategy": "s", "timeframes": [],
    }).status_code == 422
    assert client.post("/api/backtests/multi-timeframe", json={
        "dataset_id": ds, "strategy": "s", "timeframes": ["M15", "X9"],
    }).status_code == 422
    assert client.post("/api/backtests/multi-timeframe", json={
        "dataset_id": ds, "strategy": "s", "timeframes": ["M15"] * 11,
    }).status_code == 422
    # Missing strategy / dataset -> 404
    assert client.post("/api/backtests/multi-timeframe", json={
        "dataset_id": ds, "strategy": "nope", "timeframes": ["H1"],
    }).status_code == 404
    assert client.post("/api/backtests/multi-timeframe", json={
        "dataset_id": "missing", "strategy": "s", "timeframes": ["H1"],
    }).status_code == 404
    # Strict mode without study_id -> 400; locked mode -> 409
    assert client.post("/api/backtests/multi-timeframe", json={
        "dataset_id": ds, "strategy": "s", "timeframes": ["H1"], "research_mode": "strict",
    }).status_code == 400
    assert client.post("/api/backtests/multi-timeframe", json={
        "dataset_id": ds, "strategy": "s", "timeframes": ["H1"], "research_mode": "locked",
    }).status_code == 409


def test_multi_timeframe_runs_deduped_counts_trials_and_reports_htf_error_per_row(client, dirs):
    (dirs / "strategies" / "mtf_s.py").write_text(MTF_PARAM_STRAT)
    ds = upload(client, csv(rows("2024-01-07 22:00", "2024-01-12 00:00"))).json()["id"]
    body = {
        "dataset_id": ds, "strategy": "mtf_s",
        "timeframes": ["M15", "H1", "H4", "D1", "H1"],  # H1 duplicated; D1 > H4 HTF!
        "params": {"htf": "H4"},
        "config": {"contract_size": 100, "lots": 0.1},
        "study_id": "mtf-study-1",
    }
    resp = client.post("/api/backtests/multi-timeframe", json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["timeframes"] == ["M15", "H1", "H4", "D1"]
    assert data["succeeded"] == 3 and data["failed"] == 1
    assert data["trials_before"] == 0 and data["n_trials"] == 3

    by_tf = {row["timeframe"]: row for row in data["rows"]}
    for ok_tf in ("M15", "H1", "H4"):
        row = by_tf[ok_tf]
        assert row["status"] == "ok"
        assert row["run_id"]
        assert row["higher_timeframes"] == ["H4"]
        assert row["error"] is None
        assert isinstance(row["trades"], int)
        assert isinstance(row["return_pct"], (int, float))
        assert isinstance(row["max_drawdown"], (int, float))

    bad = by_tf["D1"]
    assert bad["status"] == "error"
    assert bad["run_id"] is None
    assert "lebih rendah" in bad["error"] and "H4" in bad["error"] and "D1" in bad["error"]

    # Re-running the exact same request does not inflate trial count
    again = client.post("/api/backtests/multi-timeframe", json=body)
    assert again.status_code == 200
    assert again.json()["trials_before"] == 3 and again.json()["n_trials"] == 3


def test_multi_timeframe_job_matches_sync_reports_progress_and_supports_cancel(client, dirs):
    (dirs / "strategies" / "mtf_s.py").write_text(MTF_PARAM_STRAT)
    (dirs / "strategies" / "slow_mtf.py").write_text(SLOW_MTF)
    ds = upload(client, csv(rows("2024-01-07 22:00", "2024-01-12 00:00"))).json()["id"]

    req = {
        "dataset_id": ds, "strategy": "mtf_s", "timeframes": ["M15", "H1", "D1"],
        "params": {"htf": "H4"}, "config": {"contract_size": 100, "lots": 0.1},
    }
    sync = client.post("/api/backtests/multi-timeframe", json=dict(req, study_id="sync-s")).json()
    job = submit(client, "multi-timeframe", dict(req, study_id="job-s"))
    assert job["kind"] == "multi-timeframe"
    done = wait(client, job["id"])
    assert done["status"] == "succeeded"
    assert done["progress"]["done"] == done["progress"]["total"] == 3
    body = job_result(client, done["id"])
    assert body["n_trials"] == sync["n_trials"] == 2  # M15 and H1 succeeded; D1 errored
    assert strip(body) == strip(sync)

    # Cancel between timeframes
    cancel_req = {
        "dataset_id": ds, "strategy": "slow_mtf",
        "timeframes": ["M5", "M15", "M30", "H1", "H4", "D1"],
        "params": {"sleep": 0.5},
    }
    slow_job = submit(client, "multi-timeframe", cancel_req)
    deadline = time.time() + 20
    while client.get("/api/jobs/%s" % slow_job["id"]).json()["progress"]["done"] < 1 and time.time() < deadline:
        time.sleep(0.05)
    client.post("/api/jobs/%s/cancel" % slow_job["id"])
    settled = wait(client, slow_job["id"])
    assert settled["status"] == "cancelled"
    assert settled["progress"]["done"] < 6


# --- 3. Built-in strategy strategies/mtf_trend_pullback.py -------------------------------------------------

def test_mtf_trend_pullback_trades_and_has_no_lookahead():
    mod = load_module(ROOT / "strategies" / "mtf_trend_pullback.py")
    base = trending_pullback_m1()
    bars = aggregate(base, "H1")
    params = dict(mod.PARAMS, htf="H4", htf_fast=3, htf_slow=8, pullback=5, atr=6)
    cfg = {"capital": 10000.0, "lots": 0.1, "contract_size": 100.0}

    full = run_backtest(base, bars, mod.on_bar, params, cfg, "XAUUSD", "H1")
    assert full["higher_timeframes"] == ["H4"]
    assert len(full["trades"]) >= 2

    # Mutate all bars strictly after cutoff: every trade entered & closed before cutoff must remain identical.
    cut = ms("2024-01-12 00:00")
    mutated = {k: v.copy() for k, v in base.items()}
    future = mutated["time"] > cut
    for field in ("open", "high", "low", "close"):
        mutated[field][future] = mutated[field][future] * 2.5 + 300.0
    bars_mut = aggregate(mutated, "H1")
    after = run_backtest(mutated, bars_mut, mod.on_bar, params, cfg, "XAUUSD", "H1")

    before_cut = [t for t in full["trades"] if t["exit_time"] < cut - 4 * 3_600_000]
    after_cut = [t for t in after["trades"] if t["exit_time"] < cut - 4 * 3_600_000]
    assert len(before_cut) >= 1
    assert before_cut == after_cut
    assert full["trades"] != after["trades"]  # mutation actually changed future trades
