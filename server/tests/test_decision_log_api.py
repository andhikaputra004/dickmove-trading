import shutil
import sqlite3
from pathlib import Path

import numpy as np
import pytest

from app import decisions
from helpers import csv, upload
from test_decision_log import make_base

ROOT = Path(__file__).resolve().parents[2]


def candle_rows(base):
    stamps = np.datetime_as_string(base["time"].astype("datetime64[ms]"), unit="s")
    return [(stamp.replace("T", " "), o, h, l, c, 1) for stamp, o, h, l, c in
            zip(stamps, base["open"], base["high"], base["low"], base["close"])]


@pytest.fixture
def setup(client, dirs):
    shutil.copy(ROOT / "strategies" / "mtf_trend_pullback.py", dirs / "strategies" / "mtf_trend_pullback.py")
    (dirs / "strategies" / "other.py").write_text("PARAMS = {}\n\ndef on_bar(ctx):\n    pass\n")
    base = make_base(12_000)
    dataset = upload(client, csv(candle_rows(base))).json()["id"]
    body = {"dataset_id": dataset, "strategy": "mtf_trend_pullback", "timeframe": "M5", "params": {"htf": "H1"},
            "config": {}, "decision_log": True}
    return client, body, base, dirs


def created(client, body):
    response = client.post("/api/backtests", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def seal(dirs, start, end):
    with sqlite3.connect(dirs / "data" / "app.db") as db:
        db.execute("INSERT INTO seals VALUES ('s1','XAUUSD',?,?,0)", (int(start), int(end)))


def every_item(client, run_id, **query):
    items, after = [], -1
    while after is not None:
        page = client.get("/api/runs/%s/decisions" % run_id, params=dict(query, after=after, limit=500)).json()
        items += page["items"]
        after = page["next_after"]
    return items


@pytest.mark.parametrize("change", [
    {"strategy": "other", "params": {}}, {"part": "train"}, {"research_mode": "strict", "study_id": "a"},
    {"research_mode": "locked"}, {"study_id": "a"}, {"overlay": {"dimension": "direction", "values": ["long"]}},
])
def test_unsupported_combinations_are_refused_before_running(setup, change):
    client, body, _, _ = setup
    response = client.post("/api/backtests", json=dict(body, **change))
    assert response.status_code == 422, response.text
    assert client.get("/api/backtests").json() == []


def test_kill_switch_refuses_new_logs(setup, monkeypatch):
    client, body, _, _ = setup
    monkeypatch.setenv("DICKMOVE_DECISION_LOG", "0")
    assert client.post("/api/backtests", json=body).status_code == 422
    assert client.post("/api/backtests", json=dict(body, decision_log=False)).status_code == 200


def test_log_does_not_change_the_run_or_its_trial_identity(setup):
    client, body, _, _ = setup
    off = created(client, dict(body, decision_log=False))
    on = created(client, body)
    for key in ("trades", "equity", "metrics", "orders", "fills_report"):
        assert on[key] == off[key]
    assert on["snapshot"] == off["snapshot"]
    assert "decision_log" not in off
    assert on["decision_log"] == {"rows": on["candles"]}


def test_summary_counts_each_pullback_once(setup):
    client, body, _, _ = setup
    run = created(client, body)
    summary = client.get("/api/runs/%s/decisions/summary" % run["id"]).json()
    assert summary["bars"] == run["candles"] == sum(summary["reasons"].values())
    assert summary["setups"] == summary["signal"] + summary["cancelled_trend"] + summary["running"]
    assert summary["signal"] == sum(summary["outcomes"].values())
    assert summary["outcomes"]["filled"] == len(run["trades"])
    assert summary["setups"] < summary["reasons"]["no_reclaim"] + summary["reasons"]["signal"]
    items = every_item(client, run["id"])
    assert [item["bar"] for item in items] == list(range(run["candles"]))
    assert len({item["setup"] for item in items if item["setup"] is not None}) == summary["setups"]


def test_items_link_trades_and_filters_work(setup):
    client, body, _, _ = setup
    run = created(client, body)
    filled = [item for item in every_item(client, run["id"], code="signal") if item["status"] == "filled"]
    assert [item["trade"] for item in filled] == list(range(len(run["trades"])))
    shorts = every_item(client, run["id"], side="short")
    assert shorts and {item["side"] for item in shorts} == {"short"}
    assert client.get("/api/runs/%s/decisions" % run["id"], params={"limit": 501}).status_code == 422
    assert client.get("/api/runs/%s/decisions" % run["id"], params={"code": "nope"}).status_code == 422


def test_as_of_hides_what_had_not_happened_yet(setup):
    client, body, _, _ = setup
    run = created(client, body)
    signal = next(item for item in every_item(client, run["id"], code="signal") if item["status"] == "filled")
    seen = every_item(client, run["id"], as_of_ms=signal["observed_ms"])
    assert seen[-1]["bar"] == signal["bar"]
    assert seen[-1]["status"] is None and seen[-1]["fill_price"] is None and seen[-1]["trade"] is None
    summary = client.get("/api/runs/%s/decisions/summary" % run["id"],
                         params={"as_of_ms": signal["observed_ms"]}).json()
    assert summary["bars"] == signal["bar"] + 1
    assert summary["outcomes"]["pending"] == 1


def test_missing_and_unavailable_logs(setup):
    client, body, _, _ = setup
    plain = created(client, dict(body, decision_log=False))
    assert client.get("/api/runs/%s/decisions" % plain["id"]).status_code == 409
    assert client.get("/api/runs/%s/decisions/summary" % plain["id"]).status_code == 409
    assert client.get("/api/runs/nope/decisions").status_code == 404


def test_deleting_the_run_deletes_the_log(setup):
    client, body, _, dirs = setup
    run = created(client, body)
    assert client.delete("/api/backtests/%s" % run["id"]).status_code == 200
    with sqlite3.connect(dirs / "data" / "app.db") as db:
        assert db.execute("SELECT COUNT(*) FROM decision_logs").fetchone()[0] == 0


def test_a_seal_that_appears_later_blocks_every_read(setup):
    client, body, base, dirs = setup
    run = created(client, body)
    seal(dirs, base["time"][100], base["time"][200])
    for path in ("decisions", "decisions/summary"):
        response = client.get("/api/runs/%s/%s" % (run["id"], path))
        assert response.status_code == 403, response.text
        assert "items" not in response.text and "setups" not in response.text


def test_evidence_before_the_start_is_guarded_too(setup):
    client, body, base, dirs = setup
    start = int(base["time"][8000])
    seal(dirs, base["time"][7000], base["time"][7999])
    assert client.post("/api/backtests", json=dict(body, start=start, decision_log=False)).status_code == 200
    response = client.post("/api/backtests", json=dict(body, start=start))
    assert response.status_code == 403, response.text
    assert len(client.get("/api/backtests").json()) == 1


def test_too_many_candles_is_refused(setup, monkeypatch):
    client, body, _, _ = setup
    monkeypatch.setattr(decisions, "MAX_ROWS", 100)
    response = client.post("/api/backtests", json=body)
    assert response.status_code == 400, response.text
    assert "100" in response.json()["detail"]
    assert client.get("/api/backtests").json() == []


@pytest.mark.parametrize("change", [{"part": "train"}, {"strategy": "other", "params": {}}, {"research_mode": "strict"}])
def test_unsupported_background_job_is_refused_before_it_exists(setup, change):
    client, body, _, _ = setup
    response = client.post("/api/jobs", json={"kind": "backtest", "request": dict(body, **change)})
    assert response.status_code == 422, response.text
    assert client.get("/api/jobs").json() == []
    assert client.post("/api/backtests", json=dict(body, **change)).status_code == 422
