"""Q9: an approved, fixed list of frozen experiments runs once, within budget, with every failure visible."""
import subprocess
import threading
import time

import pytest

from app.lab import child, loop

from test_lab_api import draft, frozen, ok, synthetic


def variants(client, count=2):
    dataset, first = frozen(client)
    out = [first]
    for n in range(1, count):
        protocol = ok(client.post("/api/lab/protocols", json=draft(dataset["id"], rule={"wait_bars": 8 - n})))
        out.append(ok(client.post("/api/lab/protocols/%s/freeze" % protocol["id"])))
    return dataset, out


def preview(client, protocols, **budget):
    body = {"protocol_ids": [p["id"] for p in protocols]}
    if budget:
        body["budget"] = budget
    return body, ok(client.post("/api/lab/plans/preview", json=body))


def submit(client, body, digest, key="plan-1"):
    return client.post("/api/lab/plans", json=dict(body, approval_digest=digest), headers={"Idempotency-Key": key})


def approved(client, protocols, key="plan-1", **budget):
    body, shown = preview(client, protocols, **budget)
    return ok(submit(client, body, shown["approval_digest"], key))


def execute(client, plan):
    return ok(client.post("/api/lab/plans/%s/run" % plan["id"]))


def states(plan):
    return [item["status"] for item in plan["items"]]


def test_only_the_exact_approved_manifest_is_accepted_and_the_key_is_idempotent(client):
    _, protocols = variants(client)
    body, shown = preview(client, protocols)
    assert shown["manifest"]["items"][0]["jobs"] == 2 * 2 * 4
    assert submit(client, body, "0" * 64).status_code == 409
    plan = ok(submit(client, body, shown["approval_digest"]))
    assert states(plan) == ["reserved", "reserved"] and plan["reserved_jobs"] == 32
    assert ok(submit(client, body, shown["approval_digest"]))["id"] == plan["id"]
    other, changed = preview(client, protocols[:1])
    assert submit(client, other, changed["approval_digest"]).status_code == 409


def test_two_submits_at_once_reserve_once(client):
    _, protocols = variants(client, 1)
    body, shown = preview(client, protocols)
    answers = []
    threads = [threading.Thread(target=lambda k=k: answers.append(ok(submit(client, body, shown["approval_digest"], k))))
               for k in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(states(p)[0] for p in answers) == ["duplicate", "reserved"]


def test_duplicates_drafts_and_an_exhausted_budget_are_recorded_not_run(client):
    dataset, protocols = variants(client, 2)
    twin = ok(client.post("/api/lab/protocols", json=draft(dataset["id"], name="nama lain")))
    twin = ok(client.post("/api/lab/protocols/%s/freeze" % twin["id"]))
    loose = ok(client.post("/api/lab/protocols", json=draft(dataset["id"])))
    plan = approved(client, [protocols[0], twin, loose, protocols[1]], jobs=20)
    assert states(plan) == ["reserved", "duplicate", "rejected", "rejected"]
    assert plan["items"][2]["reason"] == "belum dibekukan" and "budget" in plan["items"][3]["reason"]
    assert plan["counts"]["proposed"] == 4 and plan["counts"]["unique_hypotheses"] == 2
    events = [e["event"] for e in plan["events"] if e["position"] == 1]
    assert events == ["proposed", "duplicate"]


def test_a_plan_with_refused_items_does_not_read_as_succeeded(client):
    _, protocols = variants(client, 1)
    plan = execute(client, approved(client, protocols, jobs=1))
    assert states(plan) == ["rejected"] and plan["status"] == "incomplete" and not plan["complete"]


def test_a_run_completes_every_item_once_and_nothing_twice(client):
    _, protocols = variants(client)
    plan = execute(client, approved(client, protocols))
    assert plan["status"] == "succeeded" and states(plan) == ["succeeded", "succeeded"]
    assert plan["complete"] and not plan["promotable"] and plan["counts"]["physical_attempts"] == 2 and plan["spent"]["jobs"] == 32
    assert client.post("/api/lab/plans/%s/run" % plan["id"]).status_code == 409
    again = approved(client, protocols, "plan-2")
    assert states(again) == ["duplicate", "duplicate"] and again["items"][0]["dedup_of"]
    attempts = [a for p in ok(client.get("/api/lab/protocols")) for a in p["attempts"]]
    assert len(attempts) == 2 and {a["origin"] for a in attempts} == {"plan"}


def test_one_retry_after_an_infrastructure_error_and_one_published_result(client, monkeypatch):
    _, protocols = variants(client, 1)
    plan = approved(client, protocols)
    real, calls = child.subprocess.Popen, []

    def flaky(args, **kwargs):
        calls.append(1)
        return real([args[0], "-c", "raise SystemExit(3)"] if len(calls) == 1 else args, **kwargs)

    monkeypatch.setattr(child.subprocess, "Popen", flaky)
    plan = execute(client, plan)
    assert plan["status"] == "succeeded" and plan["spent"]["jobs"] == 32 and len(calls) == 2
    attempts = ok(client.get("/api/lab/protocols"))[0]["attempts"]
    assert [a["status"] for a in attempts] == ["failed", "succeeded"]


def test_three_infrastructure_errors_in_a_row_stop_the_queue(client, monkeypatch):
    _, protocols = variants(client, 3)
    plan = approved(client, protocols)
    real = child.subprocess.Popen
    monkeypatch.setattr(child.subprocess, "Popen", lambda a, **k: real([a[0], "-c", "raise SystemExit(3)"], **k))
    plan = execute(client, plan)
    assert plan["status"] == "stopped" and states(plan) == ["failed", "expired", "expired"]  # retries count
    assert not plan["promotable"] and "beruntun" in plan["stopped_because"]


def test_cancel_refuses_the_late_result(client, monkeypatch):
    _, protocols = variants(client, 2)
    plan = approved(client, protocols)
    real = child.subprocess.Popen
    monkeypatch.setattr(child.subprocess, "Popen",
                        lambda a, **k: real([a[0], "-c", "import time; time.sleep(30)"], **k))
    job = ok_job(client, plan)
    for _ in range(200):
        if ok(client.get("/api/lab/plans/%s" % plan["id"]))["items"][0]["status"] == "running":
            break
        time.sleep(0.05)
    ok(client.post("/api/lab/plans/%s/cancel" % plan["id"]))
    for _ in range(600):
        if ok(client.get("/api/jobs/%s" % job))["status"] in ("succeeded", "failed", "cancelled"):
            break
        time.sleep(0.05)
    plan = ok(client.get("/api/lab/plans/%s" % plan["id"]))
    assert plan["status"] == "cancelled" and states(plan) == ["cancelled", "cancelled"]
    assert [a["status"] for p in ok(client.get("/api/lab/protocols")) for a in p["attempts"]] == ["cancelled"]


def ok_job(client, plan):
    response = client.post("/api/jobs", json={"kind": "lab-plan", "request": {"plan_id": plan["id"]}})
    assert response.status_code == 202, response.text
    return response.json()["id"]


def test_a_seal_that_appears_after_approval_stops_before_any_child(client, monkeypatch):
    dataset, protocols = variants(client, 2)
    plan = approved(client, protocols)
    narrow = ok(client.post("/api/lab/protocols", json=draft(dataset["id"], holdout_fraction=0.5)))
    ok(client.post("/api/lab/protocols/%s/freeze" % narrow["id"]))
    monkeypatch.setattr(child.subprocess, "Popen", lambda *a, **k: pytest.fail("child must not start"))
    plan = execute(client, plan)
    assert plan["status"] == "stopped" and states(plan) == ["failed", "expired"]
    assert "akses" in plan["stopped_because"]


def test_a_changed_manifest_voids_the_approval(client, monkeypatch):
    _, protocols = variants(client, 1)
    plan = approved(client, protocols)
    monkeypatch.setattr(loop, "code_sha256", lambda: "f" * 64)
    plan = execute(client, plan)
    assert plan["status"] == "stopped" and "manifest" in plan["stopped_because"] and states(plan) == ["expired"]


def test_a_stale_worker_cannot_publish(client):
    _, protocols = variants(client, 1)
    plan = approved(client, protocols)
    from app.storage import Store
    plans = client.app.state.plans
    token = plans.claim_item(plan["id"], 0)
    assert not plans.commit_item(plan["id"], 0, "other-token", "succeeded", {})
    assert plans.commit_item(plan["id"], 0, token, "succeeded", {})
    assert not plans.commit_item(plan["id"], 0, token, "failed", {})


def test_there_is_no_final_action(client):
    routes = [r.path for r in client.app.routes if r.path.startswith("/api/lab")]
    assert routes and not [r for r in routes if "final" in r or "unseal" in r or "release" in r]


def test_a_crash_keeps_the_count_of_tries_and_the_spend(client, dirs):
    _, protocols = variants(client, 1)
    plan = approved(client, protocols)
    plans = client.app.state.plans
    assert plans._save(plans._plan(plan["id"]), "running", ("approved",))
    assert plans.claim_item(plan["id"], 0)  # ... and the server dies here
    from app.lab import loop as module
    again = module.Plans(plans.lab)
    view = again.view(plan["id"])
    assert view["status"] == "interrupted" and view["items"][0]["tries"] == 1 and view["spent"]["jobs"] == 16
    done = execute(client, view)
    assert done["status"] == "succeeded" and done["spent"]["jobs"] == 32 and done["items"][0]["tries"] == 2


def test_a_duplicate_of_an_unrun_item_is_not_promotable(client):
    _, protocols = variants(client, 1)
    approved(client, protocols, "a")
    other = execute(client, approved(client, protocols, "b"))
    assert states(other) == ["duplicate"] and not other["complete"] and not other["promotable"]


def test_running_out_of_time_is_not_success(client, monkeypatch):
    _, protocols = variants(client, 1)
    plan = approved(client, protocols, elapsed_seconds=0.5)
    real = child.subprocess.Popen
    monkeypatch.setattr(child.subprocess, "Popen",
                        lambda a, **k: real([a[0], "-c", "import time; time.sleep(30)"], **k))
    plan = execute(client, plan)
    assert plan["status"] == "stopped" and states(plan) == ["expired"] and "waktu" in plan["stopped_because"]
    assert not plan["promotable"]


def test_a_cancel_between_claim_and_start_still_stops_the_child(client, monkeypatch):
    _, protocols = variants(client, 1)
    plan = approved(client, protocols)
    plans = client.app.state.plans
    real = plans.claim_item

    def claim_then_cancel(plan_id, position):
        token = real(plan_id, position)
        plans.cancel(plan_id)
        return token

    monkeypatch.setattr(plans, "claim_item", claim_then_cancel)
    monkeypatch.setattr(child.subprocess, "Popen", lambda *a, **k: pytest.fail("child must not start"))
    plan = execute(client, plan)
    assert plan["status"] == "cancelled" and states(plan) == ["cancelled"]


def test_a_busy_protocol_leaves_the_item_for_later_and_charges_nothing(client):
    _, protocols = variants(client, 1)
    plan = approved(client, protocols)
    ledger = client.app.state.plans.lab.ledger
    assert ledger.set_status(protocols[0]["id"], ("frozen",), "running")
    view = execute(client, plan)
    assert view["status"] == "interrupted" and states(view) == ["reserved"] and view["spent"]["jobs"] == 0
    assert ledger.set_status(protocols[0]["id"], ("running",), "frozen")
    assert execute(client, view)["status"] == "succeeded"
