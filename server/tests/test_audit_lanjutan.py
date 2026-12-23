"""Follow-up audit of 173db6b. Synthetic data only; a database is edited only to imitate records of older code.

A seal may appear while a request is running (P0): the slow part is held on an event, the freeze goes through the API,
and only then does the request continue."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest

from app import storage
from app.lab import assistant, service, studies
from app.storage import Store

from test_audit_pascamerge import DAY, catalog_of, drafted, entry, quality_ok, seal, seen
from test_audit_premerge import in_new_database
from test_audit_reaudit import plant, set_p, strong
from test_lab_api import attempt, draft, frozen, ok, synthetic

NUMBERS = ("claims", "diff", "change", "reason", "input_sha256", "evidence_ids", "model", "reviewer", "p_withheld")


@contextmanager
def held(monkeypatch, owner, name, after=False):
    """The first call of `owner.name` from here waits (before or after it did its work) until `resume` is set."""
    entered, resume, original, first = threading.Event(), threading.Event(), getattr(owner, name), [True]

    def wrapper(*args, **kwargs):
        mine = first and first.pop()
        out = original(*args, **kwargs) if after else None
        if mine:
            entered.set()
            assert resume.wait(30)
        return out if after else original(*args, **kwargs)

    monkeypatch.setattr(owner, name, wrapper)
    try:
        yield entered, resume
    finally:
        resume.set()


def overlapped(client, monkeypatch, pool, owner, name, request, freeze, after=False):
    """(response, did the freeze finish while the request was still held)."""
    with held(monkeypatch, owner, name, after) as (entered, resume):
        asked = pool.submit(request)
        assert entered.wait(10), "the request never reached %s" % name
        sealing = pool.submit(freeze)
        try:
            sealing.result(timeout=2)
            first = True
        except TimeoutError:
            first = False
        except Exception as error:  # concurrent.futures.TimeoutError is its own class before 3.11
            if type(error).__name__ != "TimeoutError":
                raise
            first = False
        resume.set()
        out = asked.result(30)
        ok(sealing.result(30))
    return out, first


def narrower(client, dataset):
    """A second protocol whose freeze seals half of the data, the first one's attempts included."""
    new = ok(client.post("/api/lab/protocols", json=draft(dataset["id"], holdout_fraction=.5)))
    return lambda: client.post("/api/lab/protocols/%s/freeze" % new["id"])


def wide(client):
    dataset, protocol = frozen(client, synthetic(days=880), folds=dict(n_folds=1, train_ratio=.1),
                               criteria=dict(block_days=5, min_fills=1, replicates=300))
    done = attempt(client, protocol)["attempt"]["id"]
    return dataset, protocol, done


def body(protocol, rows, **extra):
    return dict(parent_id=protocol["id"], intent="shorter_wait", evidence_ids=[r["id"] for r in rows], **extra)


def assert_no_outcome(record):
    assert record["action"] == "withheld" and record["withheld"] is True
    assert not set(NUMBERS) & set(record)


# ---- P0: the answer of a draft is authorised when it is ready, not when it was asked


@pytest.mark.parametrize("engine", ["rules", "local-model"])
def test_a_seal_made_while_the_engine_runs_censors_the_answer(client, monkeypatch, engine):
    dataset, protocol, done = wide(client)
    rows = catalog_of(client, protocol)
    if engine == "local-model":
        monkeypatch.setenv(assistant.URL_ENV, "http://127.0.0.1:9/api/generate")
        rules = assistant.rules_engine
        monkeypatch.setattr(assistant, "call_local_model", lambda url, context: rules(
            context["intent"], context["parent"], {e["id"]: e for e in context["evidence"]}))
        slow = "call_local_model"
    else:
        slow = "rules_engine"
    freeze = narrower(client, dataset)
    with ThreadPoolExecutor(2) as pool:
        response, first = overlapped(client, monkeypatch, pool, assistant, slow, lambda: client.post(
            "/api/lab/drafts", json=body(protocol, rows, engine=engine)), freeze)
    assert first and client.get("/api/lab/attempts/%s" % done).status_code == 403
    out = ok(response)
    assert_no_outcome(out)
    assert out == entry(client, out["id"])


def test_a_freeze_cannot_slip_between_the_last_check_and_the_answer(client, monkeypatch):
    dataset, protocol, done = wide(client)
    rows = catalog_of(client, protocol)
    freeze = narrower(client, dataset)
    with ThreadPoolExecutor(2) as pool:
        response, first = overlapped(client, monkeypatch, pool, assistant.Assistant, "_access", lambda: client.post(
            "/api/lab/drafts", json=body(protocol, rows)), freeze, after=True)
    assert not first  # it waited for the answer, so the answer was made of open sources
    assert ok(response)["claims"]
    assert_no_outcome(entry(client, ok(response)["id"]))


@pytest.mark.parametrize("owner, name, after", [(service.Lab, "duplicate", False), (assistant.Assistant, "catalog", True)],
                         ids=["making-the-child", "after-the-catalog"])
def test_save_and_freeze_that_overlap_are_ordered(client, dirs, monkeypatch, owner, name, after):
    protocol, done, out = drafted(client, dirs, monkeypatch)
    freeze = narrower(client, {"id": protocol["draft"]["dataset_id"]})
    with ThreadPoolExecutor(2) as pool:
        response, first = overlapped(client, monkeypatch, pool, owner, name,
                                     lambda: client.post("/api/lab/drafts/%s/save" % out["id"]), freeze, after)
    if first:  # sealed before the child was made: nothing of the draft may become a child
        assert response.status_code in (403, 409)
    else:
        assert ok(response)["parent_id"] == protocol["id"]


def test_a_model_that_fails_after_a_seal_says_no_more_than_an_abstention(client, dirs, monkeypatch):
    quality_ok(monkeypatch)
    dataset, protocol, done = wide(client)
    rows = catalog_of(client, protocol)
    monkeypatch.setenv(assistant.URL_ENV, "http://127.0.0.1:9/api/generate")

    def broken(url, context):
        raise assistant.BadRequest("Model lokal tidak menjawab dengan benar: URLError")

    monkeypatch.setattr(assistant, "call_local_model", broken)
    freeze = narrower(client, dataset)
    with ThreadPoolExecutor(2) as pool:
        response, _ = overlapped(client, monkeypatch, pool, assistant, "call_local_model", lambda: client.post(
            "/api/lab/drafts", json=body(protocol, rows, engine="local-model")), freeze)
    assert_no_outcome(ok(response))


@pytest.mark.parametrize("path, slow, after", [
    ("/api/lab/evidence?protocol_id=%s", "view", True), ("/api/lab/drafts", "_access", True),
    ("/api/lab/protocols/%s/audit", "_access", True)], ids=["evidence", "drafts", "audit"])
def test_the_other_reads_of_the_assistant_are_ordered_with_a_freeze(client, monkeypatch, path, slow, after):
    dataset, protocol, done = wide(client)
    ok(client.post("/api/lab/drafts", json=body(protocol, catalog_of(client, protocol))))
    freeze = narrower(client, dataset)
    owner = service.Lab if slow == "view" else assistant.Assistant
    with ThreadPoolExecutor(2) as pool:
        response, first = overlapped(client, monkeypatch, pool, owner, slow,
                                     lambda: client.get(path.replace("%s", protocol["id"])), freeze, after)
    assert not first and response.status_code == 200


def test_a_seal_over_another_member_of_the_holm_family_takes_the_p_out_of_the_answer(client, dirs, monkeypatch):
    quality_ok(monkeypatch)
    made = []
    for days, p in ((80, .001), (70, .021)):
        _, protocol = frozen(client, synthetic(days=days))
        with Store(dirs / "data")._db() as db:  # only the seal added below may close a source
            db.execute("DELETE FROM lab_seals WHERE protocol_id=?", (protocol["id"],))
        done = attempt(client, protocol)["attempt"]["id"]
        plant(dirs, done, strong)
        set_p(dirs, done, p)
        made.append((protocol, done))
    protocol, rows = made[1][0], catalog_of(client, made[1][0])
    start, end = seen(client, made[1][1])["end"] + 1, seen(client, made[0][1])["end"]
    with ThreadPoolExecutor(2) as pool:
        response, _ = overlapped(client, monkeypatch, pool, assistant, "rules_engine",
                                 lambda: client.post("/api/lab/drafts", json=body(protocol, rows)),
                                 lambda: seal(dirs, start, end) or client.get("/api/lab/studies"))
    out = ok(response)
    assert out["p_withheld"] and "input_sha256" not in out and "p Holm" not in json.dumps(out["claims"])
    assert len(out["evidence_ids"]) == len(out["claims"])


# ---- the same race on the other Lab answers that carry numbers (found by the review of this fix)


@pytest.mark.parametrize("path", ["/api/lab/attempts/%s", "/api/lab/attempts/%s/events",
                                  "/api/lab/attempts/%s/daily.csv", "/api/lab/attempts/%s/manifest.json"])
def test_a_read_of_an_attempt_is_ordered_with_a_freeze(client, monkeypatch, path):
    dataset, _, done = wide(client)
    freeze = narrower(client, dataset)
    with ThreadPoolExecutor(2) as pool:
        response, first = overlapped(client, monkeypatch, pool, service.Lab, "_readable",
                                     lambda: client.get(path % done), freeze, after=True)
    assert not first and response.status_code == 200
    assert client.get(path % done).status_code == 403


def test_a_run_whose_holdout_is_narrowed_while_it_answers_gives_no_numbers(client, monkeypatch):
    dataset, protocol = frozen(client, synthetic(days=880), folds=dict(n_folds=1, train_ratio=.1),
                               criteria=dict(block_days=5, min_fills=1, replicates=300))
    freeze = narrower(client, dataset)
    with ThreadPoolExecutor(2) as pool:  # the seal arrives after the result was built, before it left the server
        response, first = overlapped(client, monkeypatch, pool, service.Lab, "run", lambda: client.post(
            "/api/lab/protocols/%s/attempts" % protocol["id"], json={"idempotency_key": "k1"}), freeze, after=True)
    assert first and response.status_code == 403


def test_a_study_answer_is_read_again_when_it_is_ready(client, monkeypatch):
    dataset, protocol, _ = wide(client)
    freeze = narrower(client, dataset)
    with ThreadPoolExecutor(2) as pool:
        response, first = overlapped(client, monkeypatch, pool, studies.Studies, "run", lambda: client.post(
            "/api/lab/factors", json={"protocol_id": protocol["id"], "idempotency_key": "f1", "replicates": 200}),
            freeze, after=True)
    assert first and response.status_code == 403


def test_waiters_for_the_seal_lock_are_served_in_turn(dirs):
    store, order = Store(dirs / "data"), []

    def busy(n):
        for _ in range(3):
            with store.seal_lock():
                order.append(n)
                time.sleep(.05)

    with ThreadPoolExecutor(4) as pool:
        readers = [pool.submit(busy, n) for n in range(3)]
        time.sleep(.02)
        with store.seal_lock():
            before = len(order)
        [r.result(30) for r in readers]
    assert before <= 3  # it waited for those that were there first, not for all their later turns


def test_a_seal_lock_that_cannot_be_had_is_a_503_not_a_crash(client, dirs, monkeypatch):
    _, protocol = frozen(client)
    monkeypatch.setattr(storage, "SEAL_WAIT_SECONDS", .2)
    with Store(dirs / "data").seal_lock():
        assert client.get("/api/lab/drafts").status_code == 503


def test_a_selection_study_seals_under_the_same_lock(dirs):
    store = Store(dirs / "data")
    with ThreadPoolExecutor(1) as pool:
        with store.seal_lock():
            added = pool.submit(store.add_study, {"id": "s1", "created": 0.0},
                                {"symbol": "XAUUSD", "final_start": 0, "final_end": 1})
            time.sleep(.5)
            assert not added.done() and not store.seals("XAUUSD")
        assert added.result(30) and store.seals("XAUUSD")


# ---- P1: a reservation left by 434cceb says nothing about where it came from


def legacy_reservation(root, parent_id, engine="local-model"):
    """Exactly what 434cceb wrote for a model call that failed: a row without sources and no audit entry."""
    with Store(root / "data")._db() as db:
        row = {"id": "0123456789ab", "parent_id": parent_id, "action": "failed", "created": int(time.time() * 1000)}
        db.execute("INSERT INTO lab_drafts VALUES (?,?,?,?,NULL)", (row["id"], parent_id, time.time(), json.dumps(row)))


def outside(client, protocol):
    """Everything outside the database that speaks of the assistant's requests of one protocol."""
    audit = ok(client.get("/api/lab/protocols/%s/audit" % protocol["id"]))
    return {"drafts": ok(client.get("/api/lab/drafts")),
            "audit": [r for r in audit if r["action"].startswith("assist")]}


def history(kind, legacy):
    """weak: the evidence is not enough and the model is not asked. strong: it is, and the call fails.
    `legacy` writes what 434cceb left behind for the strong one instead of what today's code writes."""
    def story(client, root, patch):
        patch.delenv(assistant.URL_ENV, raising=False)
        if kind == "strong":
            quality_ok(patch)
        _, protocol = frozen(client, synthetic(days=80))
        done = attempt(client, protocol)["attempt"]["id"]
        if kind == "strong":
            plant(root, done, strong)
        rows = catalog_of(client, protocol)
        if legacy and kind == "strong":
            legacy_reservation(root, protocol["id"])
        else:
            response = client.post("/api/lab/drafts", json=body(protocol, rows, engine="local-model"))
            assert response.status_code == (409 if kind == "strong" else 200)
        end = seen(client, done)["end"]
        seal(root, end - DAY, end)
        return outside(client, protocol)

    return story


@pytest.mark.parametrize("legacy", [True, False], ids=["434cceb-archive", "head-to-head"])
def test_after_a_seal_a_failed_call_looks_like_an_abstention(tmp_path, monkeypatch, legacy):
    weak = in_new_database(tmp_path, monkeypatch, "weak", history("weak", legacy))
    hard = in_new_database(tmp_path, monkeypatch, "strong", history("strong", legacy))
    def shape(view):
        return ([sorted(r) for r in view["drafts"]], [(r["action"], sorted(r), sorted(r["detail"])) for r in view["audit"]],
                [r["action"] for r in view["drafts"]], [r["seq"] for r in view["audit"]])
    assert shape(weak) == shape(hard)
    assert [r["action"] for r in weak["audit"]] == ["assist_withheld"]
    assert_no_outcome(weak["drafts"][0])


def test_an_unprovable_reservation_is_censored_and_kept_in_the_database(client, dirs):
    _, protocol = frozen(client)
    legacy_reservation(dirs, protocol["id"])
    assert_no_outcome(entry(client, "0123456789ab"))
    assert [r["action"] for r in outside(client, protocol)["audit"]] == ["assist_withheld"]
    assert client.post("/api/lab/drafts/0123456789ab/save").status_code == 409
    with Store(dirs / "data")._db() as db:  # nothing was rewritten
        assert json.loads(db.execute("SELECT data FROM lab_drafts").fetchone()[0])["action"] == "failed"
        assert not db.execute("SELECT 1 FROM lab_audit WHERE action LIKE 'assist%'").fetchall()


def test_an_abstention_over_no_evidence_stays_readable(client, dirs):
    _, protocol = frozen(client, synthetic(days=80))
    out = ok(client.post("/api/lab/drafts", json=body(protocol, [])))
    done = attempt(client, protocol)["attempt"]["id"]
    end = seen(client, done)["end"]
    seal(dirs, end - DAY, end)
    assert entry(client, out["id"])["action"] == "abstain" and entry(client, out["id"])["reason"] == "no_evidence"
    assert [r["action"] for r in outside(client, protocol)["audit"]] == ["assist_abstain"]


# ---- P2: what a saved child keeps after a seal (docs/quant-lab/keputusan.md)


def test_a_saved_child_keeps_its_place_in_the_registry_and_nothing_of_the_assistant(client, dirs, monkeypatch):
    protocol, done, out = drafted(client, dirs, monkeypatch)
    child = ok(client.post("/api/lab/drafts/%s/save" % out["id"]))
    end = seen(client, done)["end"]
    seal(dirs, end - DAY, end)
    assert_no_outcome(entry(client, out["id"]))
    listed = next(p for p in ok(client.get("/api/lab/protocols")) if p["id"] == child["id"])
    # kept: the owner's own draft, its parent (the family that multiplicity is counted over) and what it changes
    assert listed["parent_id"] == protocol["id"] and listed["draft"]["rule"]["wait_bars"] == out["change"]["wait_bars"]
    # not kept: that the assistant proposed it, from which draft, from which evidence
    said = json.dumps([listed, ok(client.get("/api/lab/protocols/%s/audit" % child["id"])),
                       ok(client.get("/api/lab/drafts"))])
    assert not [s for s in [out["input_sha256"]] + out["evidence_ids"] if s in said]
    assert out["id"] not in json.dumps([listed, ok(client.get("/api/lab/protocols/%s/audit" % child["id"]))])
    assert child["id"] not in json.dumps(ok(client.get("/api/lab/drafts")))
