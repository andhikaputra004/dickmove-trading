"""Second audit of the Quant Lab (P0, P1 x3, P2), each with the auditor's "accept when" as the test.
Synthetic data only; a database is edited only to plant numbers or to imitate records of older code."""
import json
import zlib

import numpy as np
import pytest

from app.lab import stats
from app.storage import Store

from helpers import upload
from test_lab_api import attempt, draft, frozen, ok, synthetic
from test_lab_plans import approved, execute
from test_lab_robustness import run as robustness
from test_projects_core import run_bt, setup_run_env

DAY = 86_400_000


def plant(dirs, attempt_id, edit):
    """Change the stored result of one attempt."""
    with Store(dirs / "data")._db() as db:
        result = json.loads(zlib.decompress(db.execute("SELECT result FROM lab_attempts WHERE id=?",
                                                       (attempt_id,)).fetchone()[0]))
        edit(result)
        db.execute("UPDATE lab_attempts SET result=? WHERE id=?",
                   (zlib.compress(json.dumps(result).encode()), attempt_id))


def set_p(dirs, attempt_id, p):
    plant(dirs, attempt_id, lambda r: r["evidence"]["primary"].update(p=p))


def sliced(text, first_day, days):
    """The calendar days [first_day, first_day + days) of a synthetic series."""
    lines = text.decode().splitlines() if isinstance(text, bytes) else text.splitlines()
    stamps = [line.split(",")[0][:10] for line in lines[1:]]
    wanted = set(sorted(set(stamps))[first_day:first_day + days])
    return "\n".join([lines[0]] + [line for line, day in zip(lines[1:], stamps) if day in wanted]) + "\n"


def numbers(client, protocol, attempt_id, study_id):
    """Every representation of the multiplicity correction of one open attempt."""
    view = ok(client.get("/api/lab/attempts/%s" % attempt_id))["evidence"]
    manifest = ok(client.get("/api/lab/attempts/%s/manifest.json" % attempt_id))["evidence"]
    catalog = ok(client.get("/api/lab/evidence", params={"protocol_id": protocol["id"]}))
    study = ok(client.get("/api/lab/studies/%s" % study_id))
    return {"view": (view["p_adj"], view["verdict"], view["comparisons"]),
            "manifest": (manifest["p_adj"], manifest["verdict"]),
            "catalog": [(row["id"], row["value"]) for row in catalog if row["kind"] == "p_adj"],
            "study": [r["p_adj"] for cases in study["result"]["lengths"].values() for r in cases.values()],
            "study_evidence": [row["p_adj"] for row in study["evidence"]]}


# ---- P0: a sealed p may not be read through Holm


def test_no_sealed_number_moves_an_open_result_even_in_a_study_stored_before_the_seal(client, dirs):
    text = synthetic(days=200)
    # the earlier market period (will be sealed later) and a later one of the same symbol
    _, early = frozen(client, sliced(text, 0, 50))
    client_late = sliced(text, 90, 60)
    dataset = ok(upload(client, client_late, "XAUUSD"))
    # frozen first, so that the seal of `early` does not cap it
    with Store(dirs / "data")._db() as db:
        seal = db.execute("SELECT * FROM lab_seals").fetchone()
        db.execute("DELETE FROM lab_seals")
    protocol = ok(client.post("/api/lab/protocols", json=draft(dataset["id"])))
    late = ok(client.post("/api/lab/protocols/%s/freeze" % protocol["id"]))
    with Store(dirs / "data")._db() as db:
        db.execute("INSERT INTO lab_seals VALUES (?,?,?,?)", tuple(seal))
    hidden = attempt(client, early)["attempt"]
    shown = attempt(client, late)["attempt"]["id"]
    set_p(dirs, shown, 0.03)
    set_p(dirs, hidden["id"], 0.001)
    study = robustness(client, late, shown)["study"]["id"]
    before = numbers(client, late, shown, study)
    assert before["view"][0] == 0.03 and before["view"][2] == 2  # both readable: a normal Holm correction

    end = hidden["effective_range"]["end"]
    with Store(dirs / "data")._db() as db:
        db.execute("INSERT INTO lab_seals VALUES ('later', 'XAUUSD', ?, ?)", (end - DAY, end))
    assert client.get("/api/lab/attempts/%s" % hidden["id"]).status_code == 403
    seen = []
    for p in (0.001, 0.02, 0.9):
        set_p(dirs, hidden["id"], p)
        seen.append(numbers(client, late, shown, study))
    assert seen[0] == seen[1] == seen[2]
    # still counted, and as the worst possible value, so the correction cannot be smaller than with any real p
    assert seen[0]["view"][0] == 0.06 and seen[0]["view"][2] == 2
    assert seen[0]["manifest"][0] == 0.06
    for row in ok(client.get("/api/lab/studies/%s" % study))["evidence"]:
        assert row["p_adj"] == min(1.0, 2 * row["p_raw"])


def test_a_chain_of_seals_over_http_only_reveals_nothing(client):
    options = dict(folds=dict(n_folds=1, train_ratio=.1), criteria=dict(block_days=2, min_fills=1, replicates=300))
    _, first = frozen(client, synthetic(days=560), **options)
    old = attempt(client, first)["attempt"]["id"]
    _, second = frozen(client, synthetic(days=540), **options)
    new = attempt(client, second)
    assert client.get("/api/lab/attempts/%s" % old).status_code == 403
    p = new["evidence"]["primary"]["p"]
    assert new["evidence"]["p_adj"] == pytest.approx(min(1.0, 2 * p))


# ---- P1 (B): a run of older code is sealed by the symbol of its dataset, everywhere


def legacy_project(client, dirs, seal):
    ds = setup_run_env(client, dirs, days=55)
    project = client.post("/api/projects", json={"name": "Test"}).json()["id"]
    ran = run_bt(client, ds, project_id=project)
    if seal:
        ok(client.post("/api/selection", json=dict(
            dataset_id=ds, strategy="rp_strat", timeframe="H1", axes=[dict(param="step", values=[5, 8])],
            n_folds=2, final_fraction=.2, criteria=dict(min_test_trades=1), name="test")))
    with Store(dirs / "data")._db() as db:
        db.execute("UPDATE runs SET summary=json_remove(summary,'$.symbol') WHERE id=?", (ran["id"],))
    out = ok(client.get("/api/projects/%s/export.json" % project))
    markdown = client.get("/api/projects/%s/export.md" % project).text
    row = next(line for line in markdown.splitlines() if ran["id"] in line)
    summary = ok(client.get("/api/projects/%s/summary" % project))
    return out["summary"], summary, row


def test_a_legacy_run_under_a_seal_is_censored_in_the_project_exports(client, dirs):
    exported, summary, row = legacy_project(client, dirs, seal=True)
    for shown in (exported, summary):
        entry = shown["items"]["runs"][0]
        assert entry["sealed"] and entry["metrics"] is None and entry["symbol"] == "XAUUSD"
        assert shown["counts"]["runs_sealed"] == 1 and shown["date_range"] is None
    assert "tersegel" in row and "disembunyikan" in row


def test_a_legacy_run_in_an_open_range_stays_readable(client, dirs):
    exported, _, row = legacy_project(client, dirs, seal=False)
    entry = exported["items"]["runs"][0]
    assert not entry["sealed"] and entry["metrics"] and entry["symbol"] == "XAUUSD"
    assert "XAUUSD" in row and "tersegel" not in row


def test_an_experiment_with_an_unverifiable_source_shows_no_numbers(client, dirs):
    store = Store(dirs / "data")
    dataset = ok(upload(client, synthetic(), "XAUUSD"))
    meta = dict(symbol="XAUUSD", dataset_id=dataset["id"], start=dataset["start"], end=dataset["start"] + DAY)
    here = store.add_run(meta, {})
    orphan = store.add_experiment(dict(baseline_run_id=here, variant_run_id="missing", comparison={"delta": 765432}))
    detail, listed = client.get("/api/experiments/%s" % orphan["id"]), client.get("/api/experiments")
    assert detail.status_code == 403 and listed.status_code == 200
    assert "765432" not in detail.text + listed.text
    # positive: both sources readable, or the record itself still says which data both used
    both = store.add_experiment(dict(baseline_run_id=here, variant_run_id=store.add_run(meta, {}),
                                     comparison={"delta": 111}))
    deleted = store.add_experiment(dict(baseline_run_id=here, variant_run_id="missing", comparison={"delta": 222},
                                        dataset={"id": dataset["id"]},
                                        request={"start": meta["start"], "end": meta["end"]}))
    for record, value in ((both, 111), (deleted, 222)):
        assert ok(client.get("/api/experiments/%s" % record["id"]))["comparison"] == {"delta": value}


# ---- P1 (G/D): a family member is counted once

# long enough that the resampled p is a real one (a degenerate series has p = 1, which no double count can move)
MEASURABLE = dict(folds=dict(n_folds=1, train_ratio=.1), criteria=dict(block_days=2, min_fills=1, replicates=300))


def real_p(study):
    row = study["evidence"][0]
    assert 0 < row["p_raw"] < 0.5
    return row


def test_a_single_protocol_is_not_counted_twice(client, dirs):
    _, protocol = frozen(client, synthetic(days=560), **MEASURABLE)
    done = attempt(client, protocol)["attempt"]["id"]
    set_p(dirs, done, 0.9)  # a second copy of itself would now double every resampled p
    study = robustness(client, protocol, done)
    for cases in study["result"]["lengths"].values():
        for found in cases.values():
            assert found["p_adj"] == found["p"]
    assert real_p(study)["p_adj"] == study["evidence"][0]["p_raw"]
    assert not any("pembanding" in w for w in study["result"]["warnings"])


def test_two_aliases_are_one_test_on_every_path(client):
    raw = synthetic(days=560)
    _, first = frozen(client, raw, **MEASURABLE)
    _, alias = frozen(client, raw, "GOLD", **MEASURABLE)
    plan = execute(client, approved(client, [first]))
    attempt(client, first, "manual-1")
    done = attempt(client, alias, "manual-2")
    assert done["evidence"]["comparisons"] == 1
    assert done["evidence"]["p_adj"] == done["evidence"]["primary"]["p"]
    study = robustness(client, alias, done["attempt"]["id"])
    assert real_p(study)["p_adj"] == study["evidence"][0]["p_raw"]
    counts = ok(client.get("/api/lab/plans/%s" % plan["id"]))["counts"]
    assert counts["confirmatory_tests"] == 1 and counts["unique_hypotheses"] == 1
    both = execute(client, approved(client, [first, alias], key="plan-2"))
    assert both["counts"]["confirmatory_tests"] == 1


def test_every_path_agrees_after_a_migration(client, monkeypatch):
    from app.lab import service
    _, parent = frozen(client, synthetic(days=560), **MEASURABLE)
    attempt(client, parent)
    monkeypatch.setattr(service, "code_sha256", lambda: "f" * 64)
    child = ok(client.post("/api/lab/protocols/%s/migrate" % parent["id"]))
    done = attempt(client, child)
    assert done["evidence"]["comparisons"] == 2  # a new engine is a new test (decision D32)
    study = robustness(client, child, done["attempt"]["id"])
    found = real_p(study)
    other = ok(client.get("/api/lab/attempts/%s" % done["attempt"]["id"]))["evidence"]["primary"]["p"]
    assert found["p_adj"] == stats.holm([found["p_raw"], other])[0]
    plan = execute(client, approved(client, [child]))
    assert plan["counts"]["confirmatory_tests"] == 1  # this list holds one of the two


# ---- P1 (D): nothing descriptive is ever offered as promotable


def test_a_finished_but_insufficient_plan_is_complete_and_not_promotable(client):
    _, protocol = frozen(client)
    plan = execute(client, approved(client, [protocol]))
    assert plan["status"] == "succeeded" and plan["complete"] is True
    assert plan["promotable"] is False and plan["inference"] == "descriptive"


def strong(result):
    """The audit's fixture: every gate of the verdict is met."""
    found = result["evidence"]
    found["primary"].update(ci_low=3, ci_high=5, p=.0001, degenerate=[], n=400, estimate=4)
    found["stress"]["x1.5"] = 3
    found["daily_diff"] = []
    for fold in result["folds"]:
        for arm in ("control", "bos"):
            fold["arms"][arm]["base"].update(fills=50, max_drawdown_percent=1)
        found["daily_diff"] += [dict(fold=fold["fold"], bp=4)] * 200


def test_a_strong_fixture_is_descriptive_in_every_representation(client, dirs):
    _, protocol = frozen(client, synthetic(days=80))
    done = attempt(client, protocol)["attempt"]["id"]
    plant(dirs, done, strong)
    for url in ("/api/lab/attempts/%s" % done, "/api/lab/attempts/%s/manifest.json" % done):
        found = ok(client.get(url))["evidence"]
        assert found["verdict"]["outcome"] == "descriptive" and found["inference"] == "descriptive"
    plan = execute(client, approved(client, [protocol]))
    assert plan["complete"] is True and plan["promotable"] is False
    catalog = ok(client.get("/api/lab/evidence", params={"protocol_id": protocol["id"]}))
    assert catalog and all(row["inference"] == "descriptive" for row in catalog)
    body = dict(parent_id=protocol["id"], intent="shorter_wait", evidence_ids=[r["id"] for r in catalog])
    drafted = ok(client.post("/api/lab/drafts", json=body))
    claims = [c["text"] for c in drafted["claims"] if "CI 95%" in c["text"] or "p Holm" in c["text"]]
    assert len(claims) == 2 and all("deskriptif" in text for text in claims)
    study = robustness(client, protocol, done)
    assert study["result"]["inference"] == "descriptive"
    assert all(row["inference"] == "descriptive" for row in study["evidence"])


def test_after_a_calibration_only_a_plan_with_enough_evidence_is_promotable(client, dirs, monkeypatch):
    _, protocol = frozen(client, synthetic(days=80))
    plan = execute(client, approved(client, [protocol]))
    monkeypatch.setattr(stats, "CALIBRATED", True)
    assert ok(client.get("/api/lab/plans/%s" % plan["id"]))["promotable"] is False  # insufficient
    plant(dirs, plan["items"][0]["attempt_id"], strong)
    assert ok(client.get("/api/lab/plans/%s" % plan["id"]))["promotable"] is True


def test_a_study_stored_by_older_code_is_marked_when_read(client, dirs):
    _, protocol = frozen(client, synthetic(days=80))
    done = attempt(client, protocol)["attempt"]["id"]
    study = robustness(client, protocol, done)["study"]["id"]
    with Store(dirs / "data")._db() as db:  # what the code before the audit kept: no warning, no flag
        result = json.loads(zlib.decompress(db.execute("SELECT result FROM lab_studies WHERE id=?",
                                                       (study,)).fetchone()[0]))
        result["warnings"] = [w for w in result["warnings"] if "deskriptif" not in w]
        result.pop("inference", None)
        db.execute("UPDATE lab_studies SET result=? WHERE id=?",
                   (zlib.compress(json.dumps(result).encode()), study))
        for row_id, data in db.execute("SELECT id, data FROM lab_evidence WHERE source_id=?", (study,)).fetchall():
            row = json.loads(data)
            row.pop("inference", None)
            db.execute("UPDATE lab_evidence SET data=? WHERE id=?", (json.dumps(row), row_id))
    shown = ok(client.get("/api/lab/studies/%s" % study))
    assert shown["result"]["inference"] == "descriptive"
    assert any("deskriptif" in w for w in shown["result"]["warnings"])
    assert all(row["inference"] == "descriptive" for row in shown["evidence"])


def test_a_stored_draft_drops_a_p_that_is_no_longer_current(client, dirs):
    _, protocol = frozen(client, synthetic(days=80))
    done = attempt(client, protocol)["attempt"]["id"]
    plant(dirs, done, strong)
    catalog = ok(client.get("/api/lab/evidence", params={"protocol_id": protocol["id"]}))
    body = dict(parent_id=protocol["id"], intent="shorter_wait", evidence_ids=[r["id"] for r in catalog])
    ok(client.post("/api/lab/drafts", json=body))
    texts = lambda: " ".join(c["text"] for c in ok(client.get("/api/lab/drafts"))[0]["claims"])
    assert "p Holm" in texts()
    set_p(dirs, done, 0.04)
    assert "p Holm" not in texts() and "Fill" in texts()


# ---- P2: the tail around zero


@pytest.mark.parametrize("t", [0.0, 1e-12, 1e-9, 1e-200])
def test_the_tail_is_finite_symmetric_and_continuous_at_zero(t):
    for df in (1, 19, 499):
        above, below = stats.t_tail(t, df), stats.t_tail(-t, df)
        assert above + below == pytest.approx(1.0, abs=1e-15)
        assert above == pytest.approx(0.5, abs=1e-8) and above <= 0.5 <= below


@pytest.mark.parametrize("t,df", [(3e8, 4), (1e9, 19), (1e12, 499), (1e200, 9), (float("inf"), 9)])
def test_the_tail_stays_finite_far_out(t, df):
    assert 0 <= stats.t_tail(t, df) < 1e-15 and stats.t_tail(-t, df) == pytest.approx(1.0)


def test_the_tail_matches_the_closed_form_of_one_degree_of_freedom():
    for t in (-1e9, -30.0, -1.0, -1e-6, 1e-6, 0.3, 1.0, 30.0, 1e9):
        assert stats.t_tail(t, 1) == pytest.approx(0.5 - np.arctan(t) / np.pi, rel=1e-6, abs=1e-12)


def test_a_nan_t_stays_nan():
    assert np.isnan(stats.t_tail(float("nan"), 9))


@pytest.mark.parametrize("shift", [-1e-12, 0.0, 1e-12])
def test_an_estimate_at_a_t_of_about_zero(shift):
    x = np.random.default_rng(44).normal(size=500)
    found = stats.estimate(x - x.mean() + shift, [100] * 5, 0, 5, 999, 123, folds=[100] * 5)
    assert found["p"] == pytest.approx(0.5, abs=1e-6)
