"""Pre-merge audit of 434cceb. Synthetic data only; a database is edited only to plant numbers, to imitate records of
older code or to add a seal.

Two histories are built *before* any draft exists, each in its own database, with `uuid4` and the clock frozen. So the
answers after the seal can be compared as they are: nothing is normalised afterwards."""
import hashlib
import itertools
import json
import math
import time
import uuid
import zlib

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.lab import assistant, portfolio, runner, stats
from app.lab.robustness import resample
from app.main import create_app
from app.storage import Store

from test_audit_pascamerge import DAY, catalog_of, entry, quality_ok, seal, seen
from test_audit_reaudit import plant, robustness, set_p, strong
from test_lab_api import attempt, draft, frozen, ok, synthetic
from test_lab_portfolio import run as portfolio_study, two_protocols

# ---- two histories


def frozen_world(monkeypatch):
    count = itertools.count()
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID(bytes=hashlib.sha256(b"%d" % next(count)).digest()[:16]))
    monkeypatch.setattr(time, "time", lambda: 1_800_000_000.0)


def in_new_database(tmp_path, monkeypatch, name, story):
    root = tmp_path / name
    for part in ("data", "strategies", "indicators"):
        (root / part).mkdir(parents=True)
    with monkeypatch.context() as patch:
        frozen_world(patch)
        app = create_app(root / "data", root / "strategies", root / "indicators", script_timeout=60)
        with TestClient(app) as client:
            return story(client, root, patch)


def ask(client, protocol, rows, **extra):
    body = dict(parent_id=protocol["id"], intent="shorter_wait", evidence_ids=[r["id"] for r in rows])
    return ok(client.post("/api/lab/drafts", json=dict(body, **extra)))


def projections(client, protocols, drafts):
    """Everything outside the database that speaks of these drafts."""
    audit = [[{k: v for k, v in row.items() if k in ("action", "detail")}
              for row in ok(client.get("/api/lab/protocols/%s/audit" % p["id"]))
              if row["action"].startswith("assist")] for p in protocols]
    saves = [(r.status_code, r.json()) for r in
             (client.post("/api/lab/drafts/%s/save" % d["id"]) for d in drafts)]
    return {"drafts": ok(client.get("/api/lab/drafts")), "audit": audit, "save": saves,
            "after_save": ok(client.get("/api/lab/drafts"))}


def natural(a_text):
    """The auditor's test_api.py / test_pair.py: A, then B (the same in both histories), then a seal over A only."""
    cut = "\n".join(line for line in synthetic(days=880).splitlines()
                    if not "2025-08-01" <= line[:10] < "2026-01-01") + "\n"

    def story(client, root, patch):
        made = []
        for text in (a_text, cut):
            dataset, protocol = frozen(client, text, folds=dict(n_folds=1, train_ratio=.1),
                                       criteria=dict(block_days=5, min_fills=1, replicates=300))
            done = attempt(client, protocol)
            out = ask(client, protocol, catalog_of(client, protocol))
            made.append((dataset, protocol, done, out))
        narrow = ok(client.post("/api/lab/protocols", json=draft(dataset["id"], holdout_fraction=.32)))
        ok(client.post("/api/lab/protocols/%s/freeze" % narrow["id"]))
        assert client.get("/api/lab/attempts/%s" % made[0][2]["attempt"]["id"]).status_code == 403
        assert client.get("/api/lab/attempts/%s" % made[1][2]["attempt"]["id"]).status_code == 200
        p = [(d["evidence"]["primary"]["p"], d["evidence"]["p_adj"]) for _, _, d, _ in made]
        return projections(client, [m[1] for m in made], [m[3] for m in made]), p

    return story


def suffixed():
    return "\n".join(a if a[:10] < "2025-09-01" else b for a, b in
                     zip(synthetic(days=880).splitlines(), synthetic(days=880, seed=6).splitlines())) + "\n"


def assert_b_keeps_only_what_is_independent(shown):
    by_action = {r["action"]: r for r in shown["drafts"]}
    hidden, kept = by_action["withheld"], by_action["draft"]
    assert hidden["withheld"] and not {"claims", "evidence_ids", "input_sha256", "model", "reviewer"} & set(hidden)
    text = json.dumps(kept["claims"])
    assert "Selisih" in text and "Fill BOS" in text and "p Holm" not in text
    assert kept["p_withheld"] and "input_sha256" not in kept
    assert len(kept["evidence_ids"]) == len(kept["claims"])  # no id of a p is left


def test_the_history_of_a_sealed_source_cannot_be_told_apart_natural_data(tmp_path, monkeypatch):
    plain, p_plain = in_new_database(tmp_path, monkeypatch, "plain", natural(synthetic(days=880)))
    pair, p_pair = in_new_database(tmp_path, monkeypatch, "pair", natural(suffixed()))
    # the histories did differ: A's p lies on the other side of B's, so B's Holm number was another one
    assert p_plain[0][0] > p_plain[1][0] > p_pair[0][0] and p_plain[1][0] == p_pair[1][0]
    assert p_plain[1][1] != p_pair[1][1]
    assert plain == pair
    assert_b_keeps_only_what_is_independent(plain)


def planted(a_p):
    """test_probe.py::test_hash: the same attempts, another p of the source that is sealed later."""
    def story(client, root, patch):
        quality_ok(patch)
        made = []
        for days, p in ((80, a_p), (70, .021)):
            _, protocol = frozen(client, synthetic(days=days))
            with Store(root / "data")._db() as db:  # only the seal added below may close a source
                db.execute("DELETE FROM lab_seals WHERE protocol_id=?", (protocol["id"],))
            done = attempt(client, protocol)["attempt"]["id"]
            plant(root, done, strong)
            set_p(root, done, p)
            made.append((protocol, done))
        drafts = [ask(client, p, catalog_of(client, p)) for p, _ in made]
        start, end = seen(client, made[1][1])["end"] + 1, seen(client, made[0][1])["end"]
        seal(root, start, end)
        before = next(c["text"] for c in drafts[1]["claims"] if "p Holm" in c["text"])
        return projections(client, [m[0] for m in made], drafts), before

    return story


def test_the_history_of_a_sealed_source_cannot_be_told_apart_planted_p(tmp_path, monkeypatch):
    low, p_low = in_new_database(tmp_path, monkeypatch, "low", planted(.0001))
    high, p_high = in_new_database(tmp_path, monkeypatch, "high", planted(.999))
    assert p_low != p_high
    assert low == high
    assert_b_keeps_only_what_is_independent(low)


def status(quality, engine="rules"):
    """test_probe.py::test_meta: one history abstains, the other drafts; both are sealed afterwards."""
    def story(client, root, patch):
        if engine == "local-model":
            patch.setenv(assistant.URL_ENV, "http://127.0.0.1:9/api/generate")
            patch.setattr(assistant, "call_local_model", lambda url, context: assistant.rules_engine(
                context["intent"], context["parent"], {e["id"]: e for e in context["evidence"]}))
        _, protocol = frozen(client, synthetic(days=80))
        done = attempt(client, protocol)["attempt"]["id"]
        if quality == "strong":
            plant(root, done, strong)
        out = ask(client, protocol, catalog_of(client, protocol), engine=engine)
        if out["action"] == "draft":  # the person saved it: the child and the reviewer exist
            ok(client.post("/api/lab/drafts/%s/save" % out["id"]))
        end = seen(client, done)["end"]
        seal(root, end - DAY, end, "XAUUSD.m")
        with Store(root / "data")._db() as db:
            internal = [r[0] for r in db.execute("SELECT action FROM lab_audit WHERE action LIKE 'assist%'")]
        return projections(client, [protocol], [out]), (out["action"], internal)

    return story


@pytest.mark.parametrize("engine", ["rules", "local-model"])
def test_abstain_and_draft_have_one_neutral_status_once_withheld(tmp_path, monkeypatch, engine):
    weak, was_weak = in_new_database(tmp_path, monkeypatch, "weak", status("weak", engine))
    good, was_good = in_new_database(tmp_path, monkeypatch, "strong", status("strong", engine))
    assert was_weak == ("abstain", ["assist_abstain"]) and was_good == ("draft", ["assist_draft"])  # internal audit
    assert weak == good
    record = good["drafts"][0]
    assert record["action"] == "withheld" and record["withheld"] is True
    assert not {"model", "reviewer", "saved_protocol_id", "reason", "claims", "evidence_ids"} & set(record)
    assert [r["action"] for r in good["audit"][0]] == ["assist_withheld"]


def test_a_p_whose_family_was_never_recorded_is_not_repeated(client, dirs, monkeypatch):
    quality_ok(monkeypatch)
    _, protocol = frozen(client, synthetic(days=80))
    plant(dirs, attempt(client, protocol)["attempt"]["id"], strong)
    out = ask(client, protocol, catalog_of(client, protocol))
    assert "p Holm" in json.dumps(entry(client, out["id"]))
    with Store(dirs / "data")._db() as db:  # what 434cceb and everything before it stored
        for row_id, data in db.execute("SELECT id, data FROM lab_evidence").fetchall():
            row = json.loads(data)
            row.pop("depends_on", None)
            db.execute("UPDATE lab_evidence SET data=? WHERE id=?", (json.dumps(row), row_id))
    shown = entry(client, out["id"])
    assert "p Holm" not in json.dumps(shown) and "input_sha256" not in shown and shown["p_withheld"]
    assert len(shown["evidence_ids"]) == len(shown["claims"]) > 0


# ---- check.py: the tail at the far end and an independent batch t


def test_the_tail_at_the_end_of_the_floats():
    import sys
    for z in (1e100, 1e155, 1e200, 1e308, sys.float_info.max):
        assert stats.t_tail(z, 1) == pytest.approx(math.atan(1 / z) / math.pi, rel=1e-12, abs=0)


def test_batch_t_agrees_with_an_independent_implementation():
    rng = np.random.default_rng(31001)
    for case in range(400):
        folds = [100] * 5
        cuts = rng.choice(np.arange(1, 500), int(rng.integers(0, 9)), replace=False)
        domains = np.diff(np.union1d(cuts, [0, 100, 200, 300, 400, 500])).tolist()
        x = rng.standard_normal(500) * (1 + case % 3)
        found = stats.estimate(x, domains, 0.0, 5, 1, 1, folds=folds)
        edges = np.union1d(np.cumsum([0] + domains), np.cumsum(folds))
        parts = [x[a:b] for a, b in zip(edges, edges[1:]) if b - a >= 20]
        y = np.concatenate(parts)
        assert found["estimate"] == pytest.approx(y.mean(), abs=1e-12)
        assert found["excluded_days"] == 500 - len(y)
        z = [(c - y.mean()).sum() for b in parts for c in np.array_split(b, len(b) // 20)]
        if found["ci_low"] is None:
            continue
        se = np.linalg.norm(z) * math.sqrt(len(z) / (len(z) - 1)) / len(y)
        half = stats.t_quantile(0.025, len(z) - 1) * se
        assert (found["ci_low"], found["ci_high"]) == pytest.approx((y.mean() - half, y.mean() + half), abs=1e-12)


# ---- q7.py: the population of the estimate is said everywhere it is shown


def reversal():
    return np.r_[np.random.default_rng(7).normal(1, .5, 80), [-10] * 19]


def assert_reversal(population, estimate):
    x = reversal()
    assert population == {"days_total": 99, "days_used": 80, "days_excluded": 19, "fallback": False,
                          "mean_all_bp": pytest.approx(x.mean()), "mean_used_bp": pytest.approx(x[:80].mean())}
    assert x.mean() < -1 < 0 < estimate == pytest.approx(population["mean_used_bp"])


def test_the_population_of_a_sign_reversal_and_of_the_fallback():
    out = stats.estimate(reversal(), [80, 19], 0, 5, 999, 1)
    assert_reversal(out["population"], out["estimate"])
    none = stats.estimate(reversal(), [9] * 11, 0, 5, 999, 1)
    assert none["population"] == {"days_total": 99, "days_used": 0, "days_excluded": 99, "fallback": True,
                                  "mean_all_bp": pytest.approx(reversal().mean()), "mean_used_bp": None}
    assert none["estimate"] == pytest.approx(reversal().mean()) and none["p"] == 1.0


def test_q7_resampling_reports_the_population():
    data = dict(domains=[80, 19], fold_days=[99], fold_ids=[1], values=np.c_[np.zeros(99), reversal()])
    found = resample(data, 10_000.0, 0, 5, 999, 1)["delta_bp"]
    assert_reversal(found["population"], found["estimate"])


class Book:
    gap_days = {"d080"}


def test_q10_pairs_report_the_population_and_stress_the_same_days():
    def report(values):
        equity = 10_000.0 + np.cumsum(values)
        return {"days": [{"fold": 1, "session_date": "d%03d" % i, "equity_close": float(v)}
                         for i, v in enumerate(equity)]}

    out = portfolio.paired(Book(), report(np.zeros(99)), report(reversal()), 10_000.0,
                           {"delta_bp": 0, "block_days": 5}, {"replicates": 100, "seed": 1})
    assert_reversal(out["population"], out["estimate"])
    assert out["mean_read_bp"] == pytest.approx(out["estimate"])


def reversed_attempt(client, dirs):
    """A real attempt whose daily rows are replaced: the treatment gains every day but the last 19, after a gap."""
    _, protocol = frozen(client, synthetic(days=400), folds=dict(n_folds=1, train_ratio=.1),
                         criteria=dict(block_days=5, min_fills=1, replicates=300))
    done = attempt(client, protocol)["attempt"]["id"]

    def edit(result):
        days = len([r for r in result["daily"] if r["arm"] == "control" and r["cost_case"] == "base"])
        values = np.r_[np.random.default_rng(7).normal(1, .5, days - 19), [-100] * 19]
        equity, position = {}, {}
        for row in result["daily"]:
            key = (row["arm"], row["cost_case"])
            at = position[key] = position.get(key, -1) + 1
            net = float(values[at]) if row["arm"] == "bos" else 0.0
            equity[key] = equity.get(key, 10_000.0) + net
            row.update(net_delta=net, equity_close=equity[key], quality="gap" if at == days - 19 else "ok")
        result["evidence"] = runner.evidence(result["daily"], protocol["draft"], 10_000.0)

    plant(dirs, done, edit)
    return protocol, done


def test_a_sign_reversal_is_visible_in_api_export_and_claims(client, dirs, monkeypatch):
    quality_ok(monkeypatch)
    protocol, done = reversed_attempt(client, dirs)
    view = ok(client.get("/api/lab/attempts/%s" % done))["evidence"]
    population = view["primary"]["population"]
    assert population["days_excluded"] == 19 and population["mean_all_bp"] < 0 < population["mean_used_bp"]
    manifest = ok(client.get("/api/lab/attempts/%s/manifest.json" % done))["evidence"]
    assert manifest["primary"]["population"] == population
    rows = catalog_of(client, protocol)
    assert all(r["population"] == population and r["n"] == population["days_used"] for r in rows)
    claims = " | ".join(c["text"] for c in ask(client, protocol, rows)["claims"])
    for words in ("total %d" % population["days_total"], "dipakai %d" % population["days_used"], "dikecualikan 19",
                  "rerata semua hari %.4g" % population["mean_all_bp"],
                  "rerata hari dipakai %.4g" % population["mean_used_bp"]):
        assert words in claims
    study = robustness(client, protocol, done)
    row = study["evidence"][0]
    assert row["population"] == pytest.approx(population) and row["n"] == population["days_used"]
    for cases in study["result"]["lengths"].values():
        assert cases["base"]["delta_bp"]["population"] == pytest.approx(population)
    assert any("Lintasan" in w and "semua hari" in w for w in study["result"]["warnings"])


def test_q10_study_and_its_evidence_carry_the_population(client):
    study = portfolio_study(client, two_protocols(client))
    population = study["result"]["paired"]["population"]
    assert study["evidence"][0]["population"] == population
    assert study["evidence"][0]["n"] == (population["days_used"] or population["days_total"])


# ---- found by the fresh review of this diff


def studied(a_p):
    """The study list may not keep a hash of a series that is sealed by now."""
    def story(client, root, patch):
        _, protocol = frozen(client, synthetic(days=80))
        done = attempt(client, protocol)["attempt"]["id"]

        def edit(result):
            for row in result["daily"]:
                if row["arm"] == "bos" and row["cost_case"] == "base":
                    row["net_delta"] += a_p

        plant(root, done, edit)
        study = robustness(client, protocol, done)["study"]
        before = ok(client.get("/api/lab/studies"))[0]["sources"]
        end = seen(client, done)["end"]
        seal(root, end - DAY, end)
        assert client.get("/api/lab/studies/%s" % study["id"]).status_code == 403
        return ok(client.get("/api/lab/studies")), before

    return story


def test_the_study_list_keeps_no_hash_of_a_sealed_series(tmp_path, monkeypatch):
    one, hash_one = in_new_database(tmp_path, monkeypatch, "one", studied(1.0))
    two, hash_two = in_new_database(tmp_path, monkeypatch, "two", studied(2.0))
    assert hash_one["daily_sha256"] != hash_two["daily_sha256"]  # open: it says which series was read
    assert one == two and "sources" not in one[0] and one[0]["sealed"] is True


def failing_model(quality):
    """Weak evidence never reaches the model and is stored as an abstention; good evidence reaches it, and it fails."""
    def story(client, root, patch):
        patch.delenv(assistant.URL_ENV, raising=False)
        _, protocol = frozen(client, synthetic(days=80))
        done = attempt(client, protocol)["attempt"]["id"]
        if quality == "strong":
            plant(root, done, strong)
        rows = catalog_of(client, protocol)
        answered = client.post("/api/lab/drafts", json=dict(parent_id=protocol["id"], intent="shorter_wait",
                                                            engine="local-model",
                                                            evidence_ids=[r["id"] for r in rows]))
        end = seen(client, done)["end"]
        seal(root, end - DAY, end)
        stored = ok(client.get("/api/lab/drafts"))
        return projections(client, [protocol], stored), answered.status_code

    return story


def test_a_failed_model_call_and_a_skipped_one_look_the_same_once_withheld(tmp_path, monkeypatch):
    weak, asked_weak = in_new_database(tmp_path, monkeypatch, "weak", failing_model("weak"))
    good, asked_good = in_new_database(tmp_path, monkeypatch, "strong", failing_model("strong"))
    assert (asked_weak, asked_good) == (200, 409)  # both said while everything was open
    assert weak == good and weak["drafts"][0]["action"] == "withheld"
    assert [r["action"] for r in weak["audit"][0]] == ["assist_withheld"]
