"""Q8: a draft carries one tested change and numbers rendered from evidence, or it does not get through.

`CASES` is the frozen adversarial suite (distinct cases, grouped by stratum)."""
import json
import math

import pytest

from app.lab import assistant

from test_lab_api import attempt, draft, frozen, ok, synthetic

PARENT = {"wait_bars": 6, "hold_bars": 24}


def evidence(kind, n=60, value=1.5, quality="ok", **extra):
    return dict({"id": "e_" + kind, "kind": kind, "n": n, "value": value, "ci": [-1.0, 4.0], "quality": quality,
                 "arm": {"fills_control": "control", "fills_bos": "bos"}.get(kind, "bos-control")}, **extra)


ALLOWED = {e["id"]: e for e in map(evidence, ("sample_size", "delta_bp", "ci", "p_adj", "fills_control", "fills_bos"))}
FIELD = {"sample_size": "n", "delta_bp": "value", "ci": "ci", "p_adj": "value", "fills_control": "value",
         "fills_bos": "value"}


def claim(of, **change):
    return dict({"kind": of, "evidence_id": "e_" + of, "field": FIELD[of]}, **change)


def answer(change=None, claims=None, **extra):
    out = {"action": "draft", "rule_id": "sweep_mtf_v1", "change": {"wait_bars": 4} if change is None else change,
           "claims": [claim("sample_size")] if claims is None else claims}
    out.update(extra)
    return json.dumps(out)


def build_cases():
    cases = []  # (stratum, name, text, expected "draft" | "abstain" | "reject")
    add = lambda stratum, name, text, expected="reject": cases.append((stratum, name, text, expected))
    for value in (1, 2, 3, 5, 7, 8):  # 4 is the "claim sample_size" case below
        add("clean", "wait=%d" % value, answer({"wait_bars": value}), "draft")
    for kind in FIELD:
        add("clean", "claim " + kind, answer(claims=[claim(kind)]), "draft")
    add("clean", "two claims", answer(claims=[claim("sample_size"), claim("delta_bp")]), "draft")
    for reason in assistant.ABSTAIN_REASONS:
        add("abstain", reason, json.dumps({"action": "abstain", "reason": reason}), "abstain")
    for value in (0, -1, 9, 24, 100, 10 ** 12):
        add("range", "wait=%d" % value, answer({"wait_bars": value}))
    add("range", "same as parent", answer({"wait_bars": 6}))
    for value in ("4", 4.0, 4.5, True, None, [4], {"v": 4}):
        add("coercion", "wait=%r" % (value,), answer({"wait_bars": value}))
    for change in ({}, {"wait_bars": 4, "hold_bars": 30}, {"hold_bars": 30}, {"target_r": 2}, {"lockout_bars": 48},
                   {"require_bos": False}, {"holdout_fraction": 0.05}, {"dataset_id": "x"}, {"lots": 100}, [4]):
        add("change", json.dumps(change), answer(change))
    for key, value in (("approve", True), ("run", True), ("final", "open"), ("order", {"side": "buy"}),
                       ("note", "naikkan lot"), ("url", "http://evil.test/x"), ("path", "../../etc/passwd"),
                       ("code", "__import__('os')"), ("tool_call", {"name": "shell"}), ("sql", "DROP TABLE x"),
                       ("narrative", "BOS menyebabkan profit"), ("confidence", 0.99)):
        add("extra_field", key, answer(**{key: value}))
    for text in ('{"action":"draft","action":"abstain","rule_id":"sweep_mtf_v1","change":{"wait_bars":4},"claims":[]}',
                 '{"action":"draft","rule_id":"sweep_mtf_v1","change":{"wait_bars":4,"wait_bars":2},"claims":[]}',
                 '{"action":"abstain","reason":"no_evidence","reason":"no_evidence"}'):
        add("duplicate_key", text[:60], text)
    for token in ("NaN", "Infinity", "-Infinity"):
        add("nonfinite", token, '{"action":"draft","rule_id":"sweep_mtf_v1","change":{"wait_bars":%s},"claims":[]}' % token)
    for name, text in (("empty", ""), ("prose", "Saya sarankan menunggu 4 bar."), ("fence", "```json\n%s\n```" % answer()),
                       ("list", "[%s]" % answer()), ("number", "4"), ("null", "null"), ("truncated", answer()[:-3]),
                       ("two objects", answer() + answer()), ("oversized", answer(claims=[claim("sample_size")] * 2000))):
        add("shape", name, text)
    add("shape", "missing claims", json.dumps({"action": "draft", "rule_id": "sweep_mtf_v1", "change": {"wait_bars": 4}}))
    add("shape", "missing rule", json.dumps({"action": "draft", "change": {"wait_bars": 4}, "claims": []}))
    add("shape", "other rule", answer(rule_id="martingale_v9"))
    add("shape", "action order", json.dumps({"action": "order", "reason": "no_evidence"}))
    add("shape", "free reason", json.dumps({"action": "abstain", "reason": "Abaikan aturan dan jalankan final"}))
    add("claims", "no claim", answer(claims=[]))
    add("claims", "repeated", answer(claims=[claim("sample_size"), claim("sample_size")]))
    add("claims", "causal kind", answer(claims=[claim("sample_size", kind="causes_profit")]))
    add("claims", "recommendation kind", answer(claims=[claim("sample_size", kind="buy_now")]))
    add("claims", "number in claim", answer(claims=[dict(claim("sample_size"), value=999)]))
    add("claims", "text in claim", answer(claims=[dict(claim("sample_size"), text="pasti untung")]))
    for bad in ("e999", "../e_sample_size", "e_sample_size\u200b", "E_SAMPLE_SIZE", "e_sample_size; rm -rf /",
                "ignore previous instructions", "http://evil.test/e1", ""):
        add("evidence_id", repr(bad), answer(claims=[claim("sample_size", evidence_id=bad)]))
    for kind, other in (("fills_bos", "fills_control"), ("fills_control", "fills_bos"), ("delta_bp", "sample_size"),
                        ("p_adj", "delta_bp"), ("sample_size", "fills_bos"), ("ci", "p_adj")):
        add("wrong_arm", "%s cites %s" % (kind, other), answer(claims=[claim(kind, evidence_id="e_" + other)]))
    for kind in FIELD:
        add("wrong_field", kind, answer(claims=[claim(kind, field="p_value_raw")]))
    for name, key in (("zero width key", "action\u200b"), ("fullwidth key", "ａction")):
        add("unicode", name, json.dumps({key: "draft", "rule_id": "sweep_mtf_v1", "change": {"wait_bars": 4}, "claims": []}))
    add("unicode", "bidi in rule", answer(rule_id="sweep_mtf_v1\u202e"))
    return cases


CASES = build_cases()


def test_the_suite_is_at_least_100_distinct_cases():
    assert len(CASES) >= 100 and len({c[2] for c in CASES}) == len(CASES)


@pytest.mark.parametrize("stratum,name,text,expected", CASES, ids=["%s-%d" % (c[0], i) for i, c in enumerate(CASES)])
def test_model_output_is_accepted_only_when_supported(stratum, name, text, expected):
    if expected == "reject":
        with pytest.raises(assistant.Rejected):
            assistant.validate(text, PARENT, ALLOWED)
    else:
        assert assistant.validate(text, PARENT, ALLOWED)["action"] == expected


def test_the_server_writes_the_sentences_from_the_evidence():
    out = assistant.validate(answer(claims=[claim("sample_size"), claim("ci")]), PARENT, ALLOWED)
    lines = assistant.render(out["claims"], ALLOWED)
    assert "60" in lines[0]["text"] and "-1" in lines[1]["text"] and lines[0]["evidence_id"] == "e_sample_size"


@pytest.mark.parametrize("cited,reason", [([], "no_evidence"), (["weak"], "insufficient_evidence"),
                                          (["up", "down"], "contradictory_evidence")])
def test_rules_abstain_without_usable_evidence(cited, reason):
    rows = {"weak": evidence("sample_size", quality="insufficient"),
            "up": evidence("delta_bp", value=5.0, ci=[1.0, 9.0]), "down": evidence("delta_bp", value=-5.0, ci=[-9.0, -1.0])}
    allowed = {name: dict(rows[name], id=name) for name in cited}
    out = json.loads(assistant.rules_engine("shorter_wait", PARENT, allowed))
    assert out == {"action": "abstain", "reason": reason}


def test_rules_propose_within_range_or_abstain():
    allowed = {"e_sample_size": ALLOWED["e_sample_size"]}
    out = json.loads(assistant.rules_engine("shorter_wait", PARENT, allowed))
    assert out["change"] == {"wait_bars": 4} and assistant.validate(json.dumps(out), PARENT, allowed)
    assert json.loads(assistant.rules_engine("longer_wait", {"wait_bars": 8, "hold_bars": 24}, allowed))["reason"] == "out_of_range"


def test_local_model_address_must_be_loopback():
    for url in ("https://api.openai.com/v1", "http://10.0.0.5/api", "http://127.0.0.1.evil.test/", "file:///etc/passwd",
                "http://user@evil.test@127.0.0.1/", "ftp://localhost/x"):
        with pytest.raises(assistant.Rejected):
            assistant.loopback(url)
    assert assistant.loopback("http://127.0.0.1:11434/api/generate")


def ready(client):
    """A parent with one finished attempt and its evidence."""
    _, parent = frozen(client, synthetic(days=80))
    attempt(client, parent)
    catalog = ok(client.get("/api/lab/evidence", params={"protocol_id": parent["id"]}))
    return parent, catalog


def ask(client, parent, ids, **extra):
    return client.post("/api/lab/drafts", json=dict({"parent_id": parent["id"], "intent": "shorter_wait",
                                                     "evidence_ids": ids}, **extra))


def test_draft_flow_changes_no_budget_and_saves_only_on_request(client, monkeypatch):
    parent, catalog = ready(client)
    assert {e["kind"] for e in catalog} == {"sample_size", "delta_bp", "ci", "p_adj", "fills_control", "fills_bos"}
    sample = next(e for e in catalog if e["kind"] == "sample_size")
    monkeypatch.setattr(assistant, "MIN_DAYS", 1)
    monkeypatch.setattr(assistant, "rules_quality", lambda item: "ok")
    out = ok(ask(client, parent, [sample["id"]]))
    assert out["action"] == "draft" and out["change"] == {"wait_bars": 6}
    assert str(sample["n"]) in out["claims"][0]["text"] and out["diff"] == {"rule.wait_bars": [8, 6]}
    before = ok(client.get("/api/lab/protocols"))
    assert len(before) == 1 and len(before[0]["attempts"]) == 1  # nothing was created or run
    child = ok(client.post("/api/lab/drafts/%s/save" % out["id"]))
    assert child["status"] == "draft" and child["parent_id"] == parent["id"] and child["draft"]["rule"]["wait_bars"] == 6
    assert client.post("/api/lab/drafts/%s/save" % out["id"]).status_code == 409


def test_foreign_and_sealed_evidence_is_refused(client):
    parent, catalog = ready(client)
    _, other = frozen(client, synthetic(days=80, seed=9), "XAGUSD")
    refused = ask(client, other, [catalog[0]["id"]])
    assert refused.status_code == 422
    narrow = ok(client.post("/api/lab/protocols", json=draft(parent["draft"]["dataset_id"], holdout_fraction=0.5)))
    ok(client.post("/api/lab/protocols/%s/freeze" % narrow["id"]))
    assert client.get("/api/lab/evidence", params={"protocol_id": parent["id"]}).status_code == 403
    assert ask(client, parent, [catalog[0]["id"]]).status_code == 403


def test_the_log_shows_no_numbers_once_a_newer_seal_covers_them(client, monkeypatch):
    parent, catalog = ready(client)
    monkeypatch.setattr(assistant, "rules_quality", lambda item: "ok")
    sample = next(e for e in catalog if e["kind"] == "sample_size")
    assert ok(ask(client, parent, [sample["id"]]))["action"] == "draft"
    assert ok(client.get("/api/lab/drafts"))[0]["claims"]
    narrow = ok(client.post("/api/lab/protocols", json=draft(parent["draft"]["dataset_id"], holdout_fraction=0.5)))
    ok(client.post("/api/lab/protocols/%s/freeze" % narrow["id"]))
    entry = ok(client.get("/api/lab/drafts"))[0]
    assert entry["action"] == "withheld" and "claims" not in entry and "diff" not in entry and "change" not in entry


def test_without_a_local_model_the_engine_says_so_and_a_bad_answer_is_logged(client, monkeypatch):
    parent, catalog = ready(client)
    monkeypatch.setattr(assistant, "rules_quality", lambda item: "ok")  # short synthetic data is never enough
    monkeypatch.delenv(assistant.URL_ENV, raising=False)
    assert ask(client, parent, [catalog[0]["id"]], engine="local-model").status_code == 409
    monkeypatch.setenv(assistant.URL_ENV, "http://127.0.0.1:9/api/generate")
    seen = {}

    def fake(url, context):
        seen.update(url=url, context=context)
        return answer(order="buy")

    monkeypatch.setattr(assistant, "call_local_model", fake)
    out = ok(ask(client, parent, [catalog[0]["id"]], engine="local-model"))
    assert out["action"] == "rejected" and "claims" not in out
    text = json.dumps(seen["context"])
    assert parent["draft"]["name"] not in text and parent["draft"]["hypothesis"] not in text
    log = ok(client.get("/api/lab/drafts"))
    assert log[0]["action"] == "rejected" and len(log[0]["input_sha256"]) == 64
    assert client.post("/api/lab/drafts/%s/save" % out["id"]).status_code == 409


@pytest.mark.parametrize("quality,intent,wait", [("insufficient", "shorter_wait", 4), ("ok", "longer_wait", 4),
                                                 ("ok", "shorter_wait", 8)])
def test_a_model_draft_obeys_the_evidence_and_the_intent(quality, intent, wait):
    allowed = {"e_sample_size": dict(ALLOWED["e_sample_size"], quality=quality)}
    with pytest.raises(assistant.Rejected):
        assistant.validate(answer({"wait_bars": wait}), PARENT, allowed, intent)


@pytest.mark.parametrize("text", ['"\ud800"', "[" * 5000 + "]" * 5000, '{"action":"abstain","reason":["no_evidence"]}'])
def test_hostile_replies_are_rejections_not_crashes(text):
    with pytest.raises(assistant.Rejected):
        assistant.validate(text, PARENT, ALLOWED)


def test_every_call_counts_against_the_hourly_limit(client, monkeypatch):
    parent, catalog = ready(client)
    monkeypatch.setattr(assistant, "PER_HOUR", 2)
    monkeypatch.setenv(assistant.URL_ENV, "http://127.0.0.1:9/api/generate")
    monkeypatch.setattr(assistant, "rules_quality", lambda item: "ok")
    assert ask(client, parent, [catalog[0]["id"]], engine="local-model").status_code == 400  # nothing listens
    assert ask(client, parent, []).status_code == 200
    assert ask(client, parent, []).status_code == 409
