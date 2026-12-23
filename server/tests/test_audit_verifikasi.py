"""Verification of 15ed63f (Elli). Synthetic data only.

P0: a seal may appear after the data of an answer was taken but before its body exists. The builder of the body is held
on an event, the freeze goes through the API, and the answer must then either not have been overtaken (the freeze had
to wait) or be refused / cut again.  P1: free error text.  P2: a migration that timed out."""
import csv
import json
import sqlite3
import types
from concurrent.futures import ThreadPoolExecutor

import pytest
from starlette.responses import JSONResponse, Response

from app import export, main, storage
from app.lab import api, service, studies
from app.storage import Store

from test_audit_lanjutan import narrower, overlapped
from test_audit_pascamerge import DAY, seal
from test_lab_api import attempt, frozen, ok, synthetic
from test_projects_core import run_bt, setup_run_env

MARK = "synthetic-marker-731"


def cut(client):
    return min(p["frozen"]["plan"]["holdout_start"] for p in ok(client.get("/api/lab/protocols")) if p.get("frozen"))


def held_at(client, monkeypatch, dataset, owner, name, request, after):
    freeze = narrower(client, dataset)
    with ThreadPoolExecutor(2) as pool:
        return overlapped(client, monkeypatch, pool, owner, name, request, freeze, after)


@pytest.fixture
def small(client):
    dataset, protocol = frozen(client, synthetic(days=80))
    return dataset, protocol, attempt(client, protocol)["attempt"]["id"]


# ---- P0


@pytest.mark.parametrize("after", [False, True], ids=["before-the-body", "after-the-body"])
@pytest.mark.parametrize("name, column", [("events.csv", "observed_at"), ("daily.csv", "session_date")])
def test_a_csv_of_an_attempt_never_outlives_a_freeze(client, monkeypatch, small, name, column, after):
    dataset, _, done = small
    url = "/api/lab/attempts/%s/%s" % (done, name)
    response, first = held_at(client, monkeypatch, dataset, api, "_table", lambda: client.get(url), after)
    assert client.get(url).status_code == 403
    if first:
        assert response.status_code in (403, 409) and column not in response.text
    else:
        assert response.status_code == 200 and list(csv.DictReader(response.text.splitlines()))


def test_the_manifest_is_serialised_before_a_freeze_can_finish(client, monkeypatch, small):
    dataset, _, done = small
    url = "/api/lab/attempts/%s/manifest.json" % done
    own = types.SimpleNamespace(dumps=json.dumps)  # only the route's own serialisation is held, not every dumps
    monkeypatch.setattr(api, "json", own)
    response, first = held_at(client, monkeypatch, dataset, own, "dumps", lambda: client.get(url), False)
    assert response.status_code in ((403, 409) if first else (200,))


@pytest.mark.parametrize("path", ["", "/events", "/daily.csv", "/events.csv", "/manifest.json"])
def test_the_body_of_a_lab_answer_is_built_under_the_seal_lock(client, dirs, monkeypatch, small, path):
    """Also against a freeze of another process: nothing can seal between the check and the last byte of the body."""
    done, held = small[2], []
    for owner in (JSONResponse, Response):
        original = owner.__dict__.get("render")

        def render(self, content, original=original):
            if content is None:  # FastAPI builds an empty response object for every request
                return original(self, content)
            with monkeypatch.context() as patch:
                patch.setattr(storage, "SEAL_WAIT_SECONDS", .05)
                try:
                    with Store(dirs / "data").seal_lock():
                        held.append(False)
                except storage.SealBusy:
                    held.append(True)
            return original(self, content)

        monkeypatch.setattr(owner, "render", render)
    assert client.get("/api/lab/attempts/%s%s" % (done, path)).status_code == 200
    assert held == [True]


@pytest.mark.parametrize("after", [False, True], ids=["before-materialise", "after-materialise"])
def test_candles_are_cut_again_or_refused(client, monkeypatch, small, after):
    dataset, _, _ = small
    url = "/api/datasets/%s/candles?timeframe=H1" % dataset["id"]
    response, first = held_at(client, monkeypatch, dataset, main, "to_candles", lambda: client.get(url), after)
    boundary = cut(client)
    assert ok(client.get(url))["candles"][-1]["timestamp"] < boundary
    if first and response.status_code == 200:
        assert response.json()["candles"][-1]["timestamp"] < boundary
    elif first:
        assert response.status_code == 409 and "candles" not in response.json()


def test_a_seal_that_arrives_while_the_json_is_written_refuses_the_answer(client, dirs, monkeypatch, small):
    """Serialisation runs on the event loop, so only another process can seal during it: the row is written directly."""
    dataset, _, _ = small
    original, once = JSONResponse.render, [True]

    def render(self, content):
        out = original(self, content)
        if once and once.pop():
            seal(dirs, dataset["end"] - DAY, dataset["end"])
        return out

    monkeypatch.setattr(JSONResponse, "render", render)
    url = "/api/datasets/%s/candles?timeframe=H1" % dataset["id"]
    response = client.get(url)
    assert response.status_code == 409 and "candles" not in response.json()
    assert ok(client.get(url))["candles"][-1]["timestamp"] < dataset["end"] - DAY


def test_a_replay_step_is_refused_when_the_seal_overtakes_it(client, monkeypatch, small):
    dataset, _, _ = small
    boundary_cursor = (dataset["start"] + 2 * dataset["end"]) // 3  # open now, sealed by the narrower freeze
    url = "/api/datasets/%s/replay/step?cursor=%d&timeframe=H1&interval=H1" % (dataset["id"], boundary_cursor)
    response, first = held_at(client, monkeypatch, dataset, main, "to_candles", lambda: client.get(url), False)
    assert first and response.status_code == 409 and "candles" not in response.json()
    assert client.get(url).status_code == 403


def test_a_run_export_outside_the_lab_is_refused_when_the_seal_overtakes_it(client, dirs, monkeypatch):
    dataset_id = setup_run_env(client, dirs)
    run = run_bt(client, dataset_id)
    frozen_dataset = {"id": dataset_id}
    url = "/api/runs/%s/trades.csv" % run["id"]
    response, first = held_at(client, monkeypatch, frozen_dataset, export, "trades_csv", lambda: client.get(url), True)
    assert first and response.status_code == 409


def test_the_request_that_makes_a_seal_is_not_refused_by_it(client, small):
    dataset, _, _ = small
    assert ok(narrower(client, dataset)())["status"] == "frozen"


# ---- P1: free error text of a sealed source


def said(client, protocol, done=None):
    """Every outside view of a protocol that could repeat an error."""
    paths = ["/api/lab/protocols/%s/audit" % protocol["id"], "/api/lab/protocols", "/api/lab/studies",
             "/api/lab/plans", "/api/jobs"] + (["/api/lab/attempts/%s" % done] if done else [])
    return {p: client.get(p).text for p in paths}


def internal(dirs, action):
    with Store(dirs / "data")._db() as db:
        return [r[0] for r in db.execute("SELECT detail FROM lab_audit WHERE action=?", (action,))]


def broken(*args, **kwargs):
    raise service.BadRequest(MARK)


def test_the_error_of_a_failed_study_is_hidden_after_a_seal(client, dirs, monkeypatch, small):
    dataset, protocol, _ = small
    monkeypatch.setattr(studies, "spawn", broken)
    assert client.post("/api/lab/factors", json=dict(protocol_id=protocol["id"], replicates=200,
                                                     idempotency_key="f")).status_code == 400
    assert MARK in said(client, protocol)["/api/lab/protocols/%s/audit" % protocol["id"]]
    ok(narrower(client, dataset)())
    assert not [p for p, text in said(client, protocol).items() if MARK in text]
    assert MARK in internal(dirs, "study_failed")[0]


def test_the_error_of_a_study_whose_record_is_gone_is_hidden(client, dirs, monkeypatch, small):
    dataset, protocol, _ = small
    monkeypatch.setattr(studies, "spawn", broken)
    client.post("/api/lab/factors", json=dict(protocol_id=protocol["id"], replicates=200, idempotency_key="f"))
    with Store(dirs / "data")._db() as db:
        db.execute("DELETE FROM lab_studies")
    assert MARK not in said(client, protocol)["/api/lab/protocols/%s/audit" % protocol["id"]]


def test_the_error_of_a_failed_attempt_is_hidden_after_a_seal(client, dirs, monkeypatch):
    dataset, protocol = frozen(client, synthetic(days=80))
    monkeypatch.setattr(service, "spawn", broken)
    assert client.post("/api/lab/protocols/%s/attempts" % protocol["id"],
                       json={"idempotency_key": "k1"}).status_code == 400
    done = ok(client.get("/api/lab/protocols"))[0]["attempts"][0]["id"]
    before = said(client, protocol, done)
    assert MARK in before["/api/lab/protocols/%s/audit" % protocol["id"]] and MARK in before["/api/lab/attempts/%s" % done]
    ok(narrower(client, dataset)())
    assert not [p for p, text in said(client, protocol, done).items() if MARK in text]
    assert MARK in internal(dirs, "attempt_failed")[0]


def test_the_error_of_a_plan_item_and_of_a_job_is_hidden_after_a_seal(client, monkeypatch, small):
    dataset, protocol, _ = small
    monkeypatch.setattr(service, "spawn", broken)
    other = ok(client.post("/api/lab/protocols/%s/duplicate" % protocol["id"]))
    ok(client.put("/api/lab/protocols/%s" % other["id"],
                  json=dict(other["draft"], rule=dict(other["draft"]["rule"], wait_bars=4))))
    other = ok(client.post("/api/lab/protocols/%s/freeze" % other["id"]))
    asked = {"protocol_ids": [other["id"]]}
    shown = ok(client.post("/api/lab/plans/preview", json=asked))
    plan = ok(client.post("/api/lab/plans", json=dict(asked, approval_digest=shown["approval_digest"]),
                          headers={"Idempotency-Key": "p1"}))
    ok(client.post("/api/lab/plans/%s/run" % plan["id"]))
    third = ok(client.post("/api/lab/protocols/%s/duplicate" % protocol["id"]))
    ok(client.put("/api/lab/protocols/%s" % third["id"],
                  json=dict(third["draft"], rule=dict(third["draft"]["rule"], wait_bars=3))))
    third = ok(client.post("/api/lab/protocols/%s/freeze" % third["id"]))
    job = client.post("/api/jobs", json={"kind": "lab", "request": {"protocol_id": third["id"],
                                                                    "idempotency_key": "j1"}}).json()
    for _ in range(200):
        if client.get("/api/jobs/%s" % job["id"]).json()["status"] == "failed":
            break
        __import__("time").sleep(.05)
    before = said(client, other)
    assert MARK in before["/api/lab/plans"] and MARK in before["/api/jobs"]
    ok(narrower(client, dataset)())
    assert not [p for p, text in said(client, other).items() if MARK in text]
    assert MARK not in client.get("/api/jobs/%s" % job["id"]).text
    assert MARK not in client.get("/api/lab/plans/%s" % plan["id"]).text


# ---- P2: a migration that could not have the seal lock leaves nothing behind


def test_a_migration_that_timed_out_can_be_repeated(client, dirs, monkeypatch):
    _, protocol = frozen(client)
    monkeypatch.setattr(service, "code_sha256", lambda: "1" * 64)
    monkeypatch.setattr(storage, "SEAL_WAIT_SECONDS", .15)
    url = "/api/lab/protocols/%s/migrate" % protocol["id"]
    partitions = lambda: sorted(p.name for p in (dirs / "data" / "lab" / "partitions").iterdir())
    listed = lambda: [p for p in ok(client.get("/api/lab/protocols")) if p["parent_id"] == protocol["id"]]
    before = partitions()
    with Store(dirs / "data").seal_lock():
        assert client.post(url).status_code == 503
    assert not listed() and partitions() == before
    child = ok(client.post(url))
    assert ok(client.post(url))["id"] == child["id"]
    assert [p["status"] for p in listed()] == ["frozen"] and len(partitions()) == len(before) + 1


def test_a_migration_that_fails_while_storing_leaves_no_partition(client, dirs, monkeypatch):
    _, protocol = frozen(client)
    monkeypatch.setattr(service, "code_sha256", lambda: "1" * 64)
    before = sorted((dirs / "data" / "lab" / "partitions").iterdir())

    def full(*args):
        raise service.BadRequest("disk penuh")

    monkeypatch.setattr(service.Ledger, "add_frozen", full)
    assert client.post("/api/lab/protocols/%s/migrate" % protocol["id"]).status_code == 400
    assert sorted((dirs / "data" / "lab" / "partitions").iterdir()) == before
    assert len(ok(client.get("/api/lab/protocols"))) == 1


@pytest.mark.parametrize("action", ["created", "migrated", "migrated_from"])
def test_a_migration_whose_child_is_stored_keeps_its_partition(client, dirs, monkeypatch, action):
    _, protocol = frozen(client)
    monkeypatch.setattr(service, "code_sha256", lambda: "1" * 64)
    original = service.Ledger.audit

    def audit(self, protocol_id, name, detail=None):
        if name == action:
            raise sqlite3.OperationalError("database is locked")
        return original(self, protocol_id, name, detail)

    url = "/api/lab/protocols/%s/migrate" % protocol["id"]
    with monkeypatch.context() as patch:
        patch.setattr(service.Ledger, "audit", audit)
        with pytest.raises(sqlite3.OperationalError):
            client.post(url)
    child = ok(client.post(url))
    assert child["status"] == "frozen"
    assert (dirs / "data" / "lab" / "partitions" / ("%s.parquet" % child["id"])).exists()


# ---- a write that was overtaken says what it stored; a write that carries no result is not refused


def sealing_at_render(dirs, monkeypatch, symbol="OTHERMARKET"):
    original, once = JSONResponse.render, [True]

    def render(self, content):
        out = original(self, content)
        if once and once.pop():
            seal(dirs, 0, 1, symbol)
        return out

    monkeypatch.setattr(JSONResponse, "render", render)


def test_a_backtest_overtaken_by_a_seal_names_the_stored_run(client, dirs, monkeypatch):
    dataset_id = setup_run_env(client, dirs)
    sealing_at_render(dirs, monkeypatch)
    response = client.post("/api/backtests", json={"dataset_id": dataset_id, "strategy": "rp_strat", "timeframe": "H1",
                                                   "params": {"step": 6}, "config": {}})
    body = response.json()
    assert response.status_code == 409 and set(body) == {"detail", "stored_id"} and "tersimpan" in body["detail"]
    assert [r["id"] for r in ok(client.get("/api/backtests"))] == [body["stored_id"]]


def test_a_write_without_results_is_not_refused(client, dirs, monkeypatch):
    sealing_at_render(dirs, monkeypatch)
    assert setup_run_env(client, dirs)  # the upload of a dataset
