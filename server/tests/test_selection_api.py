"""DIAGNOSIS 06 (K6.1-K6.6): study flow, criteria before trials, one final evaluation, and the sealed final period."""
import threading
from datetime import datetime, timedelta, timezone

import pytest

from app import scripts
from app.storage import Store
from backtest_helpers import run, write
from helpers import csv as to_csv, upload
from test_diagnosis import STRATEGY
from diag_scenarios import walk

CONFIG = {"spread": 0.1, "commission": 1.0, "contract_size": 100.0, "lots": 0.1, "leverage": 0}
STRATEGY_PARAM = STRATEGY.replace('PARAMS = {"every": 7}', 'PARAMS = {"every": 7}')


def data(seed=21, days=25, symbol="XAUUSD"):
    base = walk(seed, 24 * 60 * days, step=0.4)
    start = datetime(2024, 1, 2, 0, 0, tzinfo=timezone.utc)
    return [((start + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M"), round(float(o), 4), round(float(h), 4),
             round(float(l), 4), round(float(c), 4), 1)
            for i, (o, h, l, c) in enumerate(zip(base["open"], base["high"], base["low"], base["close"]))]


def seed(client, dirs, symbol="XAUUSD", days=25, seed_=21):
    write(dirs, "diag", STRATEGY)
    response = upload(client, to_csv(data(seed_, days)), symbol=symbol)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def study_body(ds, **extra):
    body = {"dataset_id": ds, "strategy": "diag", "timeframe": "M15", "config": CONFIG,
            "axes": [{"param": "every", "values": [5, 7, 9]}], "n_folds": 2, "train_ratio": 0.7, "embargo_bars": 4,
            "final_fraction": 0.2, "criteria": {"min_test_trades": 5}}
    body.update(extra)
    return body


def create(client, ds, **extra):
    response = client.post("/api/selection", json=study_body(ds, **extra))
    assert response.status_code == 200, response.text
    return response.json()


def ranked(client, dirs):
    ds = seed(client, dirs)
    study = create(client, ds)
    response = client.post("/api/selection/%s/run" % study["id"])
    assert response.status_code == 200, response.text
    return ds, response.json()


@pytest.fixture
def executed(monkeypatch):
    """Every job the worker was asked to run (kind, start, end), in order."""
    seen, original = [], scripts.execute

    def spy(job, *args, **kwargs):
        seen.append({key: job.get(key) for key in ("kind", "start", "end", "params")})
        return original(job, *args, **kwargs)

    monkeypatch.setattr(scripts, "execute", spy)
    return seen


# ---- K6.2: criteria first

def test_criteria_are_mandatory_and_saved_before_any_trial(client, dirs):
    ds = seed(client, dirs)
    body = study_body(ds)
    del body["criteria"]
    assert client.post("/api/selection", json=body).status_code == 422
    assert client.post("/api/selection", json=study_body(ds, criteria={"weights": {"cost": -1}})).status_code == 400
    assert client.get("/api/selection").json() == []     # nothing was created by the refusals
    study = create(client, ds)
    assert study["status"] == "created" and study["criteria"]["saved_at"] <= study["created"]
    assert study["criteria"]["cost_multiplier"] == 1.5 and study["criteria"]["min_test_trades"] == 5
    client.post("/api/selection/%s/run" % study["id"])
    audit = client.get("/api/selection/%s/audit" % study["id"]).json()
    saved = next(row for row in audit if row["action"] == "criteria_saved")
    trials = [row for row in audit if row["action"] in ("window_run", "ranked")]
    assert trials and all(row["ts"] * 1000 >= study["criteria"]["saved_at"] - 1 and row["seq"] > saved["seq"] for row in trials)
    assert [row["action"] for row in audit][:2] == ["created", "criteria_saved"]


def test_criteria_cannot_be_changed(client, dirs):
    ds, study = ranked(client, dirs)
    url = "/api/selection/%s" % study["id"]
    assert client.put(url, json={"criteria": {}}).status_code == 405
    assert client.patch(url, json={"criteria": {}}).status_code == 405
    assert client.delete(url).status_code == 405
    assert client.post(url + "/criteria", json={}).status_code in (404, 405)
    assert client.get("/api/selection/%s" % study["id"]).json()["criteria"] == study["criteria"]


# ---- K6.1: development windows only

def test_no_validation_or_final_data_reaches_a_training_window(client, dirs, executed):
    ds = seed(client, dirs)
    study = create(client, ds)
    final_start = study["final_period"]["start"]
    client.post("/api/selection/%s/run" % study["id"])
    windows = [job for job in executed if job["kind"] == "backtest"]
    assert len(windows) == 3 * 3 * 2
    assert all(job["end"] < final_start for job in windows)
    folds = study["folds"]
    for fold in folds:
        trains = [j for j in windows if j["start"] == fold["train_start_time"]]
        tests = [j for j in windows if j["start"] == fold["test_start_time"]]
        assert len(trains) == 3 and len(tests) == 6          # test twice: normal and stressed cost
        assert all(j["end"] <= fold["train_end_time"] + 15 * 60_000 for j in trains)
        assert all(fold["train_end_time"] < j["start"] for j in tests)
    assert folds[0]["test_end_time"] < folds[1]["train_start_time"]


def test_ranked_study_has_ranking_and_overfitting_and_no_final(client, dirs):
    ds, study = ranked(client, dirs)
    assert study["status"] == "ranked" and len(study["ranking"]) == 3
    assert sorted(r["index"] for r in study["ranking"]) == [0, 1, 2]
    over = study["overfitting"]
    assert over["n_candidates"] == 3 and over["n_backtests"] == 18 and len(over["folds"]) == 2
    assert "final" not in study and study["final_period"]["sealed"] is True
    assert client.post("/api/selection/%s/run" % study["id"]).status_code == 409   # no second round of trials


# ---- K6.4: lock and the single final evaluation

def test_lock_rules(client, dirs):
    ds = seed(client, dirs)
    study = create(client, ds)
    sid = study["id"]
    assert client.post("/api/selection/%s/lock" % sid, json={"candidate": 0}).status_code == 409      # not ranked yet
    assert client.post("/api/selection/%s/evaluate-final" % sid).status_code == 409
    client.post("/api/selection/%s/run" % sid)
    assert client.post("/api/selection/%s/lock" % sid, json={"candidate": 9}).status_code == 400
    ok = client.post("/api/selection/%s/lock" % sid, json={"candidate": 1})
    assert ok.status_code == 200 and ok.json()["status"] == "locked" and ok.json()["locked"]["params"]["every"] == 7
    assert client.post("/api/selection/%s/lock" % sid, json={"candidate": 0}).status_code == 409      # cannot change it


def test_final_is_evaluated_once_and_shown_separately(client, dirs):
    ds, study = ranked(client, dirs)
    sid = study["id"]
    client.post("/api/selection/%s/lock" % sid, json={"candidate": 1})
    assert "final" not in client.get("/api/selection/%s" % sid).json()
    done = client.post("/api/selection/%s/evaluate-final" % sid)
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["status"] == "final_evaluated" and body["final"]["status"] == "ok"
    assert body["final"]["start"] == study["final_period"]["start"] and body["ranking"] == study["ranking"]
    stored = client.get("/api/backtests/%s" % body["final"]["run_id"]).json()
    assert stored["start"] >= study["final_period"]["start"] and stored["params"]["every"] == 7
    assert client.post("/api/selection/%s/evaluate-final" % sid).status_code == 409
    actions = [row["action"] for row in client.get("/api/selection/%s/audit" % sid).json()]
    assert actions.count("final_claimed") == 1 and actions[-1] == "final_evaluated"
    assert {"created", "criteria_saved", "window_run", "ranked", "locked"} <= set(actions)


def test_two_simultaneous_final_requests_give_one_evaluation(client, dirs):
    ds, study = ranked(client, dirs)
    sid = study["id"]
    client.post("/api/selection/%s/lock" % sid, json={"candidate": 0})
    codes = []

    def go():
        codes.append(client.post("/api/selection/%s/evaluate-final" % sid).status_code)

    threads = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200, 409]
    actions = [row["action"] for row in client.get("/api/selection/%s/audit" % sid).json()]
    assert actions.count("final_claimed") == 1 and actions.count("final_evaluated") == 1


def test_changed_strategy_refuses_the_final_without_using_the_claim(client, dirs):
    ds, study = ranked(client, dirs)
    sid = study["id"]
    client.post("/api/selection/%s/lock" % sid, json={"candidate": 1})
    path = dirs / "strategies" / "diag.py"
    original = path.read_text()
    path.write_text(original + "\n# tweaked after locking\n")
    assert client.post("/api/selection/%s/evaluate-final" % sid).status_code == 409
    path.write_text(original)
    assert client.post("/api/selection/%s/evaluate-final" % sid).status_code == 200


def test_a_failed_final_run_still_burns_the_claim(client, dirs, monkeypatch):
    ds, study = ranked(client, dirs)
    sid = study["id"]
    client.post("/api/selection/%s/lock" % sid, json={"candidate": 1})
    original = scripts.execute

    def broken(job, *args, **kwargs):
        raise __import__("app.aggregate", fromlist=["BadRequest"]).BadRequest("strategi error")

    monkeypatch.setattr(scripts, "execute", broken)
    body = client.post("/api/selection/%s/evaluate-final" % sid).json()
    monkeypatch.setattr(scripts, "execute", original)
    assert body["status"] == "final_evaluated" and body["final"]["status"] == "failed"
    assert client.post("/api/selection/%s/evaluate-final" % sid).status_code == 409


# ---- K6.5: the sealed final period

def denied(response, client=None):
    assert response.status_code == 403, response.text
    return response


def test_every_path_to_the_final_period_is_closed(client, dirs):
    ds = seed(client, dirs)
    old = run(client, ds, strategy="diag", timeframe="M15", config=CONFIG)     # an older run over everything
    study = create(client, ds)
    final = study["final_period"]
    assert study["contamination"] == [old["id"]]
    inside = {"start": final["start"], "end": final["end"]}
    before = {"end": final["start"] - 60_000}
    post = client.post

    denied(post("/api/backtests", json={"dataset_id": ds, "strategy": "diag", "timeframe": "M15"}))      # open range
    denied(post("/api/backtests", json={"dataset_id": ds, "strategy": "diag", "timeframe": "M15", **inside}))
    denied(post("/api/backtests", json={"dataset_id": ds, "strategy": "diag", "timeframe": "M15", "end": final["start"] + 1}))
    assert post("/api/backtests", json={"dataset_id": ds, "strategy": "diag", "timeframe": "M15", "config": CONFIG, **before}).status_code == 200
    denied(post("/api/backtests/sweep", json={"dataset_id": ds, "strategy": "diag", "timeframe": "M15", "study_id": "s",
                                              "axes": [{"param": "every", "values": [5, 7]}]}))
    denied(post("/api/backtests/walk-forward", json={"dataset_id": ds, "strategy": "diag", "timeframe": "M15"}))
    denied(post("/api/backtests/multi-timeframe", json={"dataset_id": ds, "strategy": "diag", "timeframes": ["M15", "H1"]}))
    denied(post("/api/research/cost-sensitivity", json={"run_id": old["id"], "multipliers": [1, 2]}))
    denied(post("/api/experiments", json={"run_id": old["id"], "change": {"type": "param", "name": "every", "value": 9}}))
    for path in ("replay-sl", "diagnosis", "entry-exit", "findings", "trades.csv", "export.json", "report.html", "replay-sl.csv"):
        denied(client.get("/api/runs/%s/%s" % (old["id"], path)))
    denied(post("/api/runs/%s/entry-variants" % old["id"]))
    denied(client.get("/api/backtests/%s" % old["id"]))
    # a backtest through the job queue goes through the same door
    queued = post("/api/jobs", json={"kind": "backtest", "request": {"dataset_id": ds, "strategy": "diag", "timeframe": "M15"}})
    job = client.get("/api/jobs/%s" % queued.json()["id"])
    for _ in range(100):
        job = client.get("/api/jobs/%s" % queued.json()["id"])
        if job.json()["status"] in ("failed", "succeeded"):
            break
        threading.Event().wait(0.1)
    assert job.json()["status"] == "failed" and job.json()["error"]["status"] == 403
    actions = [row for row in client.get("/api/selection/%s/audit" % study["id"]).json() if row["action"] == "access_denied"]
    assert len(actions) >= 10 and {"backtest", "sweep", "walk-forward"} <= {row["detail"]["path"] for row in actions}


def test_indicators_candles_and_chart_replay(client, dirs):
    ds = seed(client, dirs)
    write(dirs, "double", "PANE = 'sub'\n\n\ndef compute(data, params):\n    return {'scaled': data['close'] * 2}\n", folder="indicators")
    study = create(client, ds)
    cut = study["final_period"]["start"]
    explicit = client.post("/api/indicators/double", json={"dataset_id": ds, "timeframe": "M15", "end": cut + 3_600_000})
    denied(explicit)
    denied(client.post("/api/indicators/double", json={"dataset_id": ds, "timeframe": "M15", "until": cut + 3_600_000}))
    allowed = client.post("/api/indicators/double", json={"dataset_id": ds, "timeframe": "M15"})   # open: clipped before the seal
    assert allowed.status_code == 200 and max(allowed.json()["timestamps"]) < cut
    for timeframe in ("M15", "H4", "D1", "W1"):
        candles = client.get("/api/datasets/%s/candles" % ds, params={"timeframe": timeframe, "limit": 5000}).json()["candles"]
        assert candles and all(c["timestamp"] < cut for c in candles)
    assert client.get("/api/datasets/%s/candles" % ds, params={"timeframe": "M15", "limit": 5000, "after": cut - 86400_000 * 2}
                      ).json()["has_newer"] is False
    step = client.get("/api/datasets/%s/replay/step" % ds, params={"cursor": cut - 60_000, "timeframe": "M15", "interval": "M15"})
    denied(step)
    early = client.get("/api/datasets/%s/replay/step" % ds, params={"cursor": cut - 5 * 86400_000, "timeframe": "M15", "interval": "M15"})
    assert early.status_code == 200


def test_the_seal_follows_the_symbol_not_the_dataset(client, dirs):
    ds = seed(client, dirs)
    study = create(client, ds)
    again = upload(client, to_csv(data(21, 25)), symbol="XAUUSD").json()["id"]
    denied(client.post("/api/backtests", json={"dataset_id": again, "strategy": "diag", "timeframe": "M15"}))
    other = upload(client, to_csv(data(22, 25)), symbol="EURUSD").json()["id"]
    assert client.post("/api/backtests", json={"dataset_id": other, "strategy": "diag", "timeframe": "M15", "config": CONFIG}).status_code == 200
    assert client.post("/api/selection", json=study_body(again)).status_code == 409          # one active seal per symbol


def test_a_study_created_during_a_run_stops_it_from_being_stored(client, dirs, monkeypatch):
    ds = seed(client, dirs)
    original = scripts.execute

    def late(job, *args, **kwargs):
        result = original(job, *args, **kwargs)
        client2 = Store(dirs / "data")
        client2.add_study({"id": "late", "created": 1, "status": "created"},
                          {"symbol": "XAUUSD", "final_start": job["start"] or 0, "final_end": 10 ** 15})
        return result

    monkeypatch.setattr(scripts, "execute", late)
    denied(client.post("/api/backtests", json={"dataset_id": ds, "strategy": "diag", "timeframe": "M15", "config": CONFIG}))
    assert client.get("/api/backtests").json() == []


def test_seal_opens_after_the_final_evaluation(client, dirs):
    ds, study = ranked(client, dirs)
    sid = study["id"]
    client.post("/api/selection/%s/lock" % sid, json={"candidate": 1})
    denied(client.post("/api/backtests", json={"dataset_id": ds, "strategy": "diag", "timeframe": "M15"}))
    client.post("/api/selection/%s/evaluate-final" % sid)
    assert client.post("/api/backtests", json={"dataset_id": ds, "strategy": "diag", "timeframe": "M15", "config": CONFIG}).status_code == 200
    assert client.post("/api/selection", json=study_body(ds)).status_code == 200     # a new study may seal the symbol again


# ---- jobs, switch

def test_selection_runs_as_a_job(client, dirs):
    ds = seed(client, dirs)
    study = create(client, ds)
    queued = client.post("/api/jobs", json={"kind": "selection", "request": {"study_id": study["id"]}})
    assert queued.status_code == 202
    for _ in range(300):
        state = client.get("/api/jobs/%s" % queued.json()["id"]).json()
        if state["status"] in ("succeeded", "failed"):
            break
        threading.Event().wait(0.1)
    assert state["status"] == "succeeded", state
    assert client.get("/api/jobs/%s/result" % queued.json()["id"]).json()["status"] == "ranked"


def test_switch_off_closes_the_study_endpoints_but_keeps_active_seals(client, dirs, monkeypatch):
    ds = seed(client, dirs)
    study = create(client, ds)
    monkeypatch.setenv("DICKMOVE_DIAG_SELECTION", "0")
    assert client.post("/api/selection", json=study_body(ds)).status_code == 404
    assert client.get("/api/selection").status_code == 404
    assert client.post("/api/selection/%s/run" % study["id"]).status_code == 404
    assert client.get("/api/selection/%s/audit" % study["id"]).status_code == 404
    denied(client.post("/api/backtests", json={"dataset_id": ds, "strategy": "diag", "timeframe": "M15"}))   # still sealed


def test_without_a_study_nothing_changes(client, dirs):
    ds = seed(client, dirs)
    assert run(client, ds, strategy="diag", timeframe="M15", config=CONFIG)["metrics"]["trades"] > 0
    assert client.get("/api/datasets/%s/candles" % ds, params={"timeframe": "D1"}).status_code == 200
