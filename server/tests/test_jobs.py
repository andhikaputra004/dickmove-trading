"""Background jobs: same result as the synchronous endpoints, progress, cooperative cancel, no silent failures."""
import time

import pytest

from backtest_helpers import SCRIPTED, flat, load, run, write
from helpers import csv, upload
from test_sweep import hourly_walk

SLOW = '''
import time
PARAMS = {"sleep": 0.0, "enter_at": 0, "close_at": -1}


def on_bar(ctx):
    if ctx.index == 0 and ctx.params["sleep"]:
        time.sleep(ctx.params["sleep"])
    if ctx.index == ctx.params["enter_at"]:
        ctx.buy()
    if ctx.index == ctx.params["close_at"]:
        ctx.close()
'''
BOOM = '''
def on_bar(ctx):
    raise RuntimeError("kaboom")
'''


def seed(client, dirs):
    write(dirs, "scripted", SCRIPTED)
    write(dirs, "slow", SLOW)
    write(dirs, "boom", BOOM)
    response = upload(client, csv(hourly_walk(10)), symbol="XAUUSD")
    assert response.status_code == 200, response.text
    return response.json()["id"]


def submit(client, kind, request):
    response = client.post("/api/jobs", json={"kind": kind, "request": request})
    assert response.status_code == 202, response.text
    return response.json()


def wait(client, job_id, until=("succeeded", "failed", "cancelled"), timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        body = client.get("/api/jobs/%s" % job_id).json()
        if body["status"] in until:
            return body
        time.sleep(0.05)
    raise AssertionError("job did not settle: %s" % body)


def result(client, job_id):
    response = client.get("/api/jobs/%s/result" % job_id)
    assert response.status_code == 200, response.text
    return response.json()


def strip(value, drop=("id", "created", "run_id", "study_id")):
    """Run ids and timestamps differ between two executions of the same request; everything else must not."""
    if isinstance(value, dict):
        return {k: strip(v, drop) for k, v in value.items() if k not in drop}
    if isinstance(value, list):
        return [strip(v, drop) for v in value]
    return value


BODY = {"strategy": "scripted", "timeframe": "H1", "params": {"close_at": 40}}


def test_backtest_job_matches_the_synchronous_endpoint(client, dirs):
    ds = seed(client, dirs)
    request = dict(BODY, dataset_id=ds)
    sync = client.post("/api/backtests", json=request).json()
    job = submit(client, "backtest", request)
    assert job["status"] in ("queued", "running", "succeeded") and job["kind"] == "backtest"
    done = wait(client, job["id"])
    assert done["status"] == "succeeded" and done["progress"]["done"] == done["progress"]["total"] == 1
    assert strip(result(client, job["id"])) == strip(sync)


def test_walk_forward_job_matches_and_reports_progress(client, dirs):
    ds = seed(client, dirs)
    request = dict(BODY, dataset_id=ds, n_folds=3, train_ratio=0.6, embargo_bars=2)
    sync = client.post("/api/backtests/walk-forward", json=request).json()
    done = wait(client, submit(client, "walk-forward", request)["id"])
    assert done["status"] == "succeeded"
    assert done["progress"] == dict(done["progress"], done=6, total=6)
    assert strip(result(client, done["id"])) == strip(sync)


def test_sweep_job_matches_and_counts_trials_like_the_sync_path(client, dirs):
    ds = seed(client, dirs)
    axes = [{"param": "enter_at", "values": [0, 5, 10]}, {"param": "sl", "values": [0, 0.5]}]
    request = dict(BODY, dataset_id=ds, axes=axes)
    sync = client.post("/api/backtests/sweep", json=dict(request, study_id="a")).json()
    done = wait(client, submit(client, "sweep", dict(request, study_id="b"))["id"])
    assert done["status"] == "succeeded" and done["progress"]["total"] == 6
    body = result(client, done["id"])
    assert body["n_trials"] == sync["n_trials"] == 6
    assert strip(body, drop=("run_id", "id", "created", "study_id")) == strip(sync, drop=("run_id", "id", "created", "study_id"))


def test_cost_sensitivity_job_matches(client, dirs):
    ds = seed(client, dirs)
    stored = run(client, ds, strategy="scripted", timeframe="H1", params={"close_at": 40},
                 config={"spread": 0.1, "commission": 0.5})
    request = {"run_id": stored["id"], "multipliers": [0, 1, 2]}
    sync = client.post("/api/research/cost-sensitivity", json=request).json()
    done = wait(client, submit(client, "cost-sensitivity", request)["id"])
    assert done["status"] == "succeeded" and done["progress"]["total"] == len(sync["scenarios"])
    assert result(client, done["id"]) == sync


def test_job_errors_are_visible_not_silent(client, dirs):
    ds = seed(client, dirs)
    done = wait(client, submit(client, "backtest", dict(BODY, dataset_id=ds, strategy="boom"))["id"])
    assert done["status"] == "failed" and "kaboom" in done["error"]["message"]
    assert client.get("/api/jobs/%s/result" % done["id"]).status_code == 409
    missing = wait(client, submit(client, "backtest", dict(BODY, dataset_id=ds, strategy="nope"))["id"])
    assert missing["status"] == "failed" and missing["error"]["status"] == 404
    locked = wait(client, submit(client, "sweep", dict(BODY, dataset_id=ds, research_mode="locked", study_id="s",
                                                       axes=[{"param": "sl", "values": [0]}]))["id"])
    assert locked["status"] == "failed" and locked["error"]["status"] == 409


def test_invalid_requests_are_refused_up_front(client, dirs):
    seed(client, dirs)
    assert client.post("/api/jobs", json={"kind": "nonsense", "request": {}}).status_code == 422
    assert client.post("/api/jobs", json={"kind": "backtest", "request": {"strategy": "x"}}).status_code == 422
    assert client.get("/api/jobs/missing").status_code == 404
    assert client.post("/api/jobs/missing/cancel").status_code == 404


def test_cancel_kills_the_running_script_quickly(client, dirs):
    ds = seed(client, dirs)
    job = submit(client, "backtest", dict(BODY, dataset_id=ds, strategy="slow", params={"sleep": 30}))
    wait(client, job["id"], until=("running",))
    time.sleep(0.5)  # let the child process start
    started = time.time()
    assert client.post("/api/jobs/%s/cancel" % job["id"]).status_code == 200
    done = wait(client, job["id"])
    assert done["status"] == "cancelled" and time.time() - started < 10
    assert client.get("/api/jobs/%s/result" % job["id"]).status_code == 409
    assert client.get("/api/backtests").json() == []  # a cancelled run is not stored


def test_cancel_stops_a_sweep_between_cells(client, dirs):
    ds = seed(client, dirs)
    axes = [{"param": "sleep", "values": [0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1]}]
    job = submit(client, "sweep", dict(BODY, dataset_id=ds, strategy="slow", study_id="c", axes=axes))
    end = time.time() + 30
    while client.get("/api/jobs/%s" % job["id"]).json()["progress"]["done"] < 1 and time.time() < end:
        time.sleep(0.05)
    client.post("/api/jobs/%s/cancel" % job["id"])
    done = wait(client, job["id"])
    assert done["status"] == "cancelled" and done["progress"]["done"] < 8


def test_cancel_after_finish_is_a_harmless_noop(client, dirs):
    ds = seed(client, dirs)
    done = wait(client, submit(client, "backtest", dict(BODY, dataset_id=ds))["id"])
    response = client.post("/api/jobs/%s/cancel" % done["id"])
    assert response.status_code == 200 and response.json()["status"] == "succeeded"


def test_jobs_are_listed_and_survive_a_restart_as_failed_when_unfinished(dirs):
    from fastapi.testclient import TestClient
    from app.main import create_app

    def make():
        return create_app(dirs / "data", dirs / "strategies", dirs / "indicators", script_timeout=20)

    with TestClient(make()) as client:
        ds = seed(client, dirs)
        finished = wait(client, submit(client, "backtest", dict(BODY, dataset_id=ds))["id"])
        running = submit(client, "backtest", dict(BODY, dataset_id=ds, strategy="slow", params={"sleep": 30}))
        wait(client, running["id"], until=("running",))
        assert {j["id"] for j in client.get("/api/jobs").json()} >= {finished["id"], running["id"]}
    with TestClient(make()) as client:
        after = {j["id"]: j for j in client.get("/api/jobs").json()}
        assert after[finished["id"]]["status"] == "succeeded"
        assert after[running["id"]]["status"] in ("failed", "cancelled")
        if after[running["id"]]["status"] == "failed":
            assert "dihentikan" in after[running["id"]]["error"]["message"]
