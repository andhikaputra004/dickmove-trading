"""Post-merge audit of the Quant Lab (commit 2e87d14). Synthetic data only; a database is edited only to imitate
records of older code, to plant numbers or to add a seal."""
import json
import math
import zlib

import numpy as np
import pytest

from app.lab import assistant, runner, service, stats
from app.storage import Store

from test_audit_reaudit import MEASURABLE, numbers, plant, robustness, set_p, strong
from test_lab_api import attempt, draft, frozen, ok, synthetic
from test_lab_plans import approved, execute
from test_lab_portfolio import run as portfolio, two_protocols
from test_projects_core import run_bt, setup_run_env

DAY = 86_400_000
HIDDEN = ("claims", "diff", "change", "reason", "input_sha256", "evidence_ids")


def old_engine(monkeypatch):
    """What an upgrade looks like to the assistant: every stored attempt is of another engine."""
    monkeypatch.setattr(assistant, "code_sha256", lambda: "0" * 64)


def quality_ok(monkeypatch):
    monkeypatch.setattr(assistant, "rules_quality", lambda item: "ok")  # short synthetic data is never enough


def catalog_of(client, protocol):
    return ok(client.get("/api/lab/evidence", params={"protocol_id": protocol["id"]}))


def make_draft(client, protocol, rows):
    out = ok(client.post("/api/lab/drafts", json=dict(parent_id=protocol["id"], intent="shorter_wait",
                                                      evidence_ids=[r["id"] for r in rows])))
    assert out["action"] == "draft"
    return out


def entry(client, draft_id):
    return next(r for r in ok(client.get("/api/lab/drafts")) if r["id"] == draft_id)


def seal(dirs, start, end, symbol="XAUUSD", name="probe"):
    with Store(dirs / "data")._db() as db:
        db.execute("INSERT INTO lab_seals VALUES (?,?,?,?)", (name, symbol, start, end))


def seen(client, attempt_id):
    return ok(client.get("/api/lab/attempts/%s" % attempt_id))["attempt"]["effective_range"]


def drafted(client, dirs, monkeypatch, days=80, symbol="XAUUSD"):
    quality_ok(monkeypatch)
    _, protocol = frozen(client, synthetic(days=days), symbol)
    done = attempt(client, protocol)["attempt"]["id"]
    plant(dirs, done, strong)
    out = make_draft(client, protocol, catalog_of(client, protocol))
    return protocol, done, out


# ---- P0: the draft history authorises every source it quotes


def assert_withheld(record):
    assert record["withheld"] is True
    assert not set(HIDDEN) & set(record)


@pytest.mark.parametrize("upgraded", [False, True], ids=["same-engine", "older-engine"])
def test_a_sealed_source_is_withheld_whatever_engine_made_it(client, dirs, monkeypatch, upgraded):
    protocol, done, out = drafted(client, dirs, monkeypatch)
    end = seen(client, done)["end"]
    if upgraded:
        old_engine(monkeypatch)
    before = entry(client, out["id"])
    assert before["claims"] and before["diff"] and before["change"] and "withheld" not in before
    seal(dirs, end - DAY, end, "GOLD")  # an alias of the same market
    assert client.get("/api/lab/attempts/%s" % done).status_code == 403
    after = entry(client, out["id"])
    assert_withheld(after)
    assert client.post("/api/lab/drafts/%s/save" % out["id"]).status_code in (403, 409)


def test_an_open_source_of_an_older_engine_stays_readable_without_its_p_and_cannot_be_saved(client, dirs, monkeypatch):
    protocol, done, out = drafted(client, dirs, monkeypatch)
    assert "p Holm" in json.dumps(entry(client, out["id"]))
    old_engine(monkeypatch)
    shown = entry(client, out["id"])
    text = " ".join(c["text"] for c in shown["claims"])
    assert "p Holm" not in text and "Fill" in text and "deskriptif" in text and shown["change"]
    assert client.post("/api/lab/drafts/%s/save" % out["id"]).status_code == 409


def test_a_p_is_recognised_by_its_evidence_not_by_its_sentence(client, dirs, monkeypatch):
    _, done, out = drafted(client, dirs, monkeypatch)
    with Store(dirs / "data")._db() as db:
        record = json.loads(db.execute("SELECT data FROM lab_drafts").fetchone()[0])
        for claim in record["claims"]:
            claim["text"] = "lama: " + claim["text"]
        db.execute("UPDATE lab_drafts SET data=?", (json.dumps(record),))
    set_p(dirs, done, 0.04)
    assert "p Holm" not in json.dumps(entry(client, out["id"]))


def test_the_whole_answer_is_the_same_whatever_the_sealed_numbers_are(client, dirs, monkeypatch):
    protocol, done, out = drafted(client, dirs, monkeypatch)
    end = seen(client, done)["end"]
    old_engine(monkeypatch)
    seal(dirs, end - DAY, end)
    first = ok(client.get("/api/lab/drafts"))
    plant(dirs, done, lambda r: r["evidence"]["primary"].update(n=999, estimate=-7, ci_low=-9, ci_high=-5, p=.9))
    with Store(dirs / "data")._db() as db:  # even the stored record and its evidence
        record = json.loads(db.execute("SELECT data FROM lab_drafts").fetchone()[0])
        record.update(claims=[{"evidence_id": record["evidence_ids"][0], "text": "p Holm: 0.5"}],
                      change={"wait_bars": 8}, diff={"rule.wait_bars": [1, 8]}, reason="contradictory_evidence",
                      input_sha256="f" * 64)
        db.execute("UPDATE lab_drafts SET data=?", (json.dumps(record),))
        for row_id, data in db.execute("SELECT id, data FROM lab_evidence").fetchall():
            db.execute("UPDATE lab_evidence SET data=? WHERE id=?",
                       (json.dumps(dict(json.loads(data), value=123, n=999)), row_id))
    assert ok(client.get("/api/lab/drafts")) == first


@pytest.mark.parametrize("damage", ["DELETE FROM lab_evidence", "DELETE FROM lab_attempts",
                                    "UPDATE lab_attempts SET effective_range=NULL"])
def test_a_source_that_cannot_be_checked_is_withheld(client, dirs, monkeypatch, damage):
    _, _, out = drafted(client, dirs, monkeypatch)
    with Store(dirs / "data")._db() as db:
        if "effective_range" in damage:  # the range lives in the attempt's JSON
            for row_id, data in db.execute("SELECT id, data FROM lab_attempts").fetchall():
                db.execute("UPDATE lab_attempts SET data=? WHERE id=?",
                           (json.dumps(dict(json.loads(data), effective_range=None)), row_id))
        else:
            db.execute(damage)
    assert_withheld(entry(client, out["id"]))


def test_parent_and_migrated_child_are_both_authorised(client, dirs, monkeypatch):
    protocol, done, out = drafted(client, dirs, monkeypatch)
    newer = "1" * 64
    monkeypatch.setattr(service, "code_sha256", lambda: newer)
    monkeypatch.setattr(assistant, "code_sha256", lambda: newer)
    child = ok(client.post("/api/lab/protocols/%s/migrate" % protocol["id"]))
    migrated = attempt(client, child)["attempt"]["id"]
    plant(dirs, migrated, strong)
    mine = make_draft(client, child, [r for r in catalog_of(client, child) if r["source_id"] == migrated])
    assert entry(client, out["id"])["claims"] and entry(client, mine["id"])["claims"]
    end = seen(client, done)["end"]
    seal(dirs, end - DAY, end)
    assert_withheld(entry(client, out["id"]))
    assert_withheld(entry(client, mine["id"]))


def test_in_a_mixed_family_only_the_draft_on_the_sealed_source_is_withheld(client, dirs, monkeypatch):
    protocol, done, out = drafted(client, dirs, monkeypatch, days=200)
    body = dict(protocol["draft"], holdout_fraction=0.5)  # a variant that reads a shorter development period
    child = ok(client.post("/api/lab/protocols/%s/duplicate" % protocol["id"]))
    ok(client.put("/api/lab/protocols/%s" % child["id"], json=body))
    child = ok(client.post("/api/lab/protocols/%s/freeze" % child["id"]))
    with Store(dirs / "data")._db() as db:  # its own seal would close the parent at once; `seal` below does that
        db.execute("DELETE FROM lab_seals WHERE protocol_id=?", (child["id"],))
    short = attempt(client, child)["attempt"]["id"]
    plant(dirs, short, strong)
    rows = [r for r in catalog_of(client, child) if r["source_id"] == short]
    mine = make_draft(client, child, rows)
    both = make_draft(client, child, rows + [r for r in catalog_of(client, child) if r["source_id"] == done
                                             and r["kind"] == "sample_size"])
    start, end = seen(client, short)["end"] + 1, seen(client, done)["end"]
    seal(dirs, start, end)
    assert client.get("/api/lab/attempts/%s" % short).status_code == 200
    assert_withheld(entry(client, out["id"]))
    assert_withheld(entry(client, both["id"]))
    open_one = entry(client, mine["id"])
    assert open_one["claims"] and open_one["change"] and "p Holm" not in json.dumps(open_one["claims"])


# ---- batches stay inside one domain of one fold


@pytest.mark.parametrize("domains,folds", [([100] * 5, [100] * 5), ([4, 16] * 25, [100] * 5), ([500], [100] * 5),
                                           ([37, 63, 100, 19, 81, 200], [100] * 5), ([1] * 60 + [440], [100] * 5)])
def test_a_batch_never_crosses_a_domain_or_a_fold(domains, folds):
    spans = stats.batch_spans(domains, folds, stats.BATCH_DAYS)
    edges = set(np.cumsum(domains).tolist()) | set(np.cumsum(folds).tolist())
    for start, length in spans:
        assert length >= stats.BATCH_DAYS
        assert not any(start < edge < start + length for edge in edges)
    assert all(a + n <= b for (a, n), (b, _) in zip(spans, spans[1:]))


def test_domains_shorter_than_a_batch_give_no_inference():
    x = np.random.default_rng(1).standard_normal(500)
    out = stats.estimate(x, [4, 16] * 25, 0, 5, 999, 1, folds=[100] * 5)
    assert out["p"] == 1.0 and out["ci_low"] is None and out["df"] == 0 and out["excluded_days"] == 500
    assert out["degenerate"]


def test_short_domains_are_left_out_of_the_estimate_and_the_spread():
    x = np.random.default_rng(2).standard_normal(500)
    domains, folds = [90, 10] * 5, [100] * 5
    out = stats.estimate(x, domains, 0, 5, 999, 1, folds=folds)
    kept = np.concatenate([x[i:i + 90] for i in range(0, 500, 100)])
    assert out["excluded_days"] == 50 and out["n"] == 500
    assert out["estimate"] == pytest.approx(float(kept.mean()), abs=1e-15)
    changed = x.copy()
    for i in range(90, 500, 100):
        changed[i:i + 10] += 100
    assert stats.estimate(changed, domains, 0, 5, 999, 1, folds=folds)["p"] == out["p"]
    assert out["df"] == 19 and out["p"] < 1  # four batches of 22 or 23 days per fold


def test_without_gaps_the_new_method_is_the_old_arithmetic():
    x = np.random.default_rng(3).standard_normal(500)
    out = stats.estimate(x, [100] * 5, 0, 5, 999, 1, folds=[100] * 5)
    sums = x.reshape(25, 20).sum(axis=1)
    se = math.sqrt(25 / 24 * float(((sums - 20 * x.mean()) ** 2).sum())) / 500
    assert out["method"] == "batch-t-v2" and out["df"] == 24 and out["excluded_days"] == 0
    assert out["p"] == pytest.approx(stats.t_tail(x.mean() / se, 24), rel=1e-12)


def test_a_result_of_the_retired_method_stays_insufficient(client, dirs):
    _, protocol = frozen(client, synthetic(days=80))
    done = attempt(client, protocol)["attempt"]["id"]

    def retired(result):
        strong(result)
        result["evidence"]["primary"]["method"] = "batch-t-v1"

    plant(dirs, done, retired)
    found = ok(client.get("/api/lab/attempts/%s" % done))["evidence"]
    assert found["verdict"]["outcome"] == "insufficient" and found["p_adj"] == 1.0


# ---- the t tail far out


@pytest.mark.parametrize("t", [1e8, 1e50, 1e99, 1e100, 1e101, 1e154, 1e155, 1e200, 1e307, 1e308])
def test_the_cauchy_tail_has_a_small_relative_error(t):
    assert stats.t_tail(t, 1) == pytest.approx(math.atan(1 / t) / math.pi, rel=1e-12, abs=0)


def test_the_tail_is_monotone_and_symmetric_for_every_df():
    ts = [0.0, 1e-200, 1e-9, 0.5, 1.0, 10.0, 1e8, 1e50, 1e99, 1e100, 1e101, 1e154, 1e155, 1e200, 1e308,
          float("inf")]
    for df in range(1, 1000):
        tails = [stats.t_tail(t, df) for t in ts]
        assert all(0 <= p <= 0.5 for p in tails), df
        assert all(a >= b for a, b in zip(tails, tails[1:])), df
        assert all(abs(p + stats.t_tail(-t, df) - 1) < 1e-14 for t, p in zip(ts, tails)), df


def test_the_two_degrees_of_freedom_tail_matches_its_closed_form():
    for t in (0.0, 0.5, 3.0, 100.0, 1e4):
        assert stats.t_tail(t, 2) == pytest.approx(0.5 - 0.5 * t / math.hypot(t, math.sqrt(2)), abs=1e-13)


# ---- the Q7 comparison count may not be a number remembered from the day of the study


def test_the_study_warns_nothing_about_resampling_resolution_for_an_analytic_p(client, dirs):
    _, protocol = frozen(client, synthetic(days=80))
    done = attempt(client, protocol)["attempt"]["id"]
    study = robustness(client, protocol, done)["study"]["id"]
    with Store(dirs / "data")._db() as db:  # what the older code stored
        result = json.loads(zlib.decompress(db.execute("SELECT result FROM lab_studies").fetchone()[0]))
        result["warnings"].append("Resolusi 1/(R+1) terlalu kasar untuk Holm atas 7 pembanding: inkonklusif.")
        db.execute("UPDATE lab_studies SET result=?", (zlib.compress(json.dumps(result).encode()),))
    shown = ok(client.get("/api/lab/studies/%s" % study))
    assert not any("1/(R+1)" in w for w in shown["result"]["warnings"])


# ---- the five fixes of the second audit, probed the auditor's way


def test_a_sealed_p_moves_no_open_number(client, dirs):
    _, early = frozen(client, synthetic(days=560), **MEASURABLE)
    hidden = attempt(client, early)["attempt"]["id"]
    _, late = frozen(client, synthetic(days=540), **MEASURABLE)
    shown = attempt(client, late)["attempt"]["id"]
    set_p(dirs, shown, 0.021)
    study = robustness(client, late, shown)["study"]["id"]
    rows = []
    for p in (0.0001, 0.999):
        set_p(dirs, hidden, p)
        rows.append(numbers(client, late, shown, study))
    assert rows[0] == rows[1] and rows[0]["view"][0] == pytest.approx(0.042)


# `end` is the OPEN of the last bar: this hourly data holds the whole hour after it (findings on d65dbb6, run.last)
HOURLY = 3_600_000


@pytest.mark.parametrize("seal_symbol,offset,hidden", [("XAGUSD", 0, False), ("GOLD", 0, True),
                                                       ("GOLD", HOURLY - 1, True), ("GOLD", HOURLY, False),
                                                       ("GOLD", None, True)],
                         ids=["other-market", "exact-end", "inside-the-last-bar", "after-the-last-bar",
                              "dataset-gone"])
def test_a_legacy_export_without_a_symbol(client, dirs, seal_symbol, offset, hidden):
    ds = setup_run_env(client, dirs, days=55)
    project = ok(client.post("/api/projects", json={"name": "Indep"}))["id"]
    run = run_bt(client, ds, project_id=project)
    end = run["end"]
    with Store(dirs / "data")._db() as db:
        db.execute("UPDATE runs SET summary=json_remove(summary, '$.symbol')")
    if offset is None:
        Store(dirs / "data").delete_dataset(ds)
    seal(dirs, end + (offset or 0), 9999999999999, seal_symbol)
    for path in ("summary", "export.json"):
        body = ok(client.get("/api/projects/%s/%s" % (project, path)))
        found = body.get("summary", body)["items"]["runs"][0]
        assert (found["metrics"] is None) == hidden, path


def test_aliases_are_one_test_in_view_study_and_plan(client, dirs):
    raw = synthetic(days=560)
    _, plain = frozen(client, raw, **MEASURABLE)
    _, alias = frozen(client, raw, "XAUUSD.m", **MEASURABLE)
    attempt(client, plain)
    done = attempt(client, alias)
    assert done["evidence"]["comparisons"] == 1
    row = robustness(client, alias, done["attempt"]["id"])["evidence"][0]
    assert row["p_raw"] == row["p_adj"]
    plan = execute(client, approved(client, [plain, alias]))
    assert plan["counts"]["confirmatory_tests"] == 1 and plan["promotable"] is False


def test_descriptive_stays_and_nothing_is_promoted():
    assert stats.CALIBRATED is False


# ---- found by the fresh review of this diff


@pytest.mark.parametrize("kind", ["robustness", "portfolio"])
def test_a_study_of_the_retired_method_says_so_and_corrects_to_one(client, dirs, kind):
    if kind == "robustness":
        _, protocol = frozen(client, synthetic(days=80))
        made = robustness(client, protocol, attempt(client, protocol)["attempt"]["id"])
    else:
        made = portfolio(client, two_protocols(client))
    study = made["study"]["id"]
    assert not any("metode inferensi lama" in w for w in made["result"]["warnings"])
    with Store(dirs / "data")._db() as db:  # what the code before kept
        result = json.loads(zlib.decompress(db.execute("SELECT result FROM lab_studies WHERE id=?",
                                                       (study,)).fetchone()[0]))
        if kind == "robustness":
            del result["method"]
        else:
            result["paired"]["method"] = "batch-t-v1"
        db.execute("UPDATE lab_studies SET result=? WHERE id=?", (zlib.compress(json.dumps(result).encode()), study))
    shown = ok(client.get("/api/lab/studies/%s" % study))
    assert any("metode inferensi lama" in w for w in shown["result"]["warnings"])
    assert all(row["quality"] == "insufficient" and row.get("p_adj", 1.0) == 1.0 for row in shown["evidence"])
    if kind == "robustness":
        assert all(found["p_adj"] == 1.0 for cases in shown["result"]["lengths"].values() for found in cases.values())


def test_an_abstention_that_read_no_evidence_is_not_withheld(client):
    _, protocol = frozen(client, synthetic(days=80))
    out = ok(client.post("/api/lab/drafts", json=dict(parent_id=protocol["id"], intent="shorter_wait",
                                                      evidence_ids=[])))
    shown = entry(client, out["id"])
    assert shown["reason"] == "no_evidence" and "withheld" not in shown


def test_the_stress_gate_reads_the_same_days_as_the_estimate():
    values = np.arange(200, dtype=float)
    assert stats.read_days([90, 10, 100], [100, 100], 20).tolist() == [True] * 90 + [False] * 10 + [True] * 100
    assert stats.read_days([4, 16] * 10, [100, 100], 20).all()  # no batch at all: every day, as the estimate
    daily = []
    for arm in ("control", "bos"):
        for case in ("base", "x1.5", "x2"):
            equity = 10_000.0
            for i, v in enumerate(values[:100]):
                equity += (-50 if i >= 90 else 1) if arm == "bos" else 0
                daily.append({"arm": arm, "cost_case": case, "fold": 1, "session_date": "d%03d" % i,
                              "equity_close": equity, "quality": "gap" if i == 90 else "ok"})
    spec = {"criteria": {"delta_bp": 0, "block_days": 5, "replicates": 100, "seed": 1}}
    found = runner.evidence(daily, spec, 10_000.0)
    assert found["primary"]["excluded_days"] == 10
    assert found["stress"]["x1.5"] == pytest.approx(found["primary"]["estimate"]) and found["stress"]["x1.5"] > 0
