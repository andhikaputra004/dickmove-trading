"""RESEARCH-PROJECTS G2 (K2.1-K2.4): dated hypothesis notes, immutable revisions, diff & Markdown/JSON exports."""
import json

from app import export
from test_projects_core import run_bt, setup_run_env


# ---- K2.1: dated hypothesis notes with immutable append-only revisions

def test_k21_hypothesis_revisions_are_immutable_and_cleaned_on_project_delete(client, dirs):
    p = client.post("/api/projects", json={"name": "Hipotesis London"}).json()["id"]

    # Validation errors
    assert client.post("/api/projects/%s/hypotheses" % p, json={"title": "  ", "body": "isi"}).status_code == 400
    assert client.post("/api/projects/%s/hypotheses" % p, json={"title": "Judul", "body": "   "}).status_code == 400

    # Create note -> rev 1
    h = client.post("/api/projects/%s/hypotheses" % p, json={
        "title": "Filter sesi Asia",
        "body": "Baris 1: hindari entry Asia.\nBaris 2: fokus open London.",
        "change_note": "Versi awal",
    })
    assert h.status_code == 200, h.text
    note = h.json()
    note_id = note["id"]
    assert note["latest_rev"] == 1
    assert note["latest_revision"]["rev"] == 1
    assert note["latest_revision"]["change_note"] == "Versi awal"

    # Add rev 2 and rev 3 with run link
    r2 = client.post("/api/projects/%s/hypotheses/%s/revisions" % (p, note_id), json={
        "body": "Baris 1: hindari entry Asia.\nBaris 2: fokus open London + NY overlap.\nBaris 3: SL 1.5 ATR.",
        "change_note": "Tambah NY overlap",
        "linked_run_id": "run123456789",
    })
    assert r2.status_code == 200, r2.text
    assert r2.json()["latest_rev"] == 2

    r3 = client.post("/api/projects/%s/hypotheses/%s/revisions" % (p, note_id), json={
        "body": "Baris 1: hindari entry Asia.\nBaris 2: fokus open London + NY overlap.\nBaris 3: SL 1.2 ATR.",
        "change_note": "Perketat SL",
    })
    assert r3.status_code == 200 and r3.json()["latest_rev"] == 3

    # Prior revisions MUST remain immutable!
    rev1 = client.get("/api/projects/%s/hypotheses/%s/revisions/1" % (p, note_id)).json()
    rev2 = client.get("/api/projects/%s/hypotheses/%s/revisions/2" % (p, note_id)).json()
    rev3 = client.get("/api/projects/%s/hypotheses/%s/revisions/3" % (p, note_id)).json()
    assert rev1["body"] == "Baris 1: hindari entry Asia.\nBaris 2: fokus open London."
    assert rev2["linked_run_id"] == "run123456789"
    assert rev3["body"].endswith("SL 1.2 ATR.")
    assert rev1["created_at"] <= rev2["created_at"] <= rev3["created_at"]

    all_revs = client.get("/api/projects/%s/hypotheses/%s/revisions" % (p, note_id)).json()
    assert [r["rev"] for r in all_revs["revisions"]] == [1, 2, 3]

    # Project detail & counts reflect hypothesis
    detail = client.get("/api/projects/%s" % p).json()
    assert detail["counts"]["hypotheses"] == 1
    assert detail["summary"]["latest_hypothesis"]["id"] == note_id
    assert detail["summary"]["latest_hypothesis"]["latest_rev"] == 3

    # Delete project removes hypotheses cleanly
    assert client.delete("/api/projects/%s" % p).status_code == 200
    assert client.get("/api/projects/%s/hypotheses" % p).status_code == 404


# ---- K2.2: read & deterministic diff between revisions

def test_k22_revision_diff_forward_reverse_same_and_errors(client, dirs):
    p = client.post("/api/projects", json={"name": "Diff Test"}).json()["id"]
    note_id = client.post("/api/projects/%s/hypotheses" % p, json={
        "title": "Aturan Entry",
        "body": "A\nB\nC",
    }).json()["id"]
    client.post("/api/projects/%s/hypotheses/%s/revisions" % (p, note_id), json={"body": "A\nB2\nC\nD"})

    d12 = client.get("/api/projects/%s/hypotheses/%s/diff" % (p, note_id), params={"from_rev": 1, "to_rev": 2})
    assert d12.status_code == 200, d12.text
    body = d12.json()
    assert body["changed"] is True
    assert body["summary"] == {"added_lines": 2, "removed_lines": 1, "unchanged_lines": 2}
    kinds = [(line["kind"], line["text"]) for line in body["lines"]]
    assert kinds == [("equal", "A"), ("removed", "B"), ("added", "B2"), ("equal", "C"), ("added", "D")]
    assert "--- rev 1" in body["unified_diff"] and "+++ rev 2" in body["unified_diff"]

    # Determinism: repeated call yields identical payload
    assert client.get("/api/projects/%s/hypotheses/%s/diff" % (p, note_id),
                      params={"from_rev": 1, "to_rev": 2}).json() == body

    # Same revision -> changed=False
    d11 = client.get("/api/projects/%s/hypotheses/%s/diff" % (p, note_id), params={"from_rev": 1, "to_rev": 1}).json()
    assert d11["changed"] is False and d11["summary"] == {"added_lines": 0, "removed_lines": 0, "unchanged_lines": 3}

    # Reverse diff 2 -> 1
    d21 = client.get("/api/projects/%s/hypotheses/%s/diff" % (p, note_id), params={"from_rev": 2, "to_rev": 1}).json()
    assert d21["changed"] is True and d21["summary"] == {"added_lines": 1, "removed_lines": 2, "unchanged_lines": 2}

    # Missing revision / invalid revision number
    assert client.get("/api/projects/%s/hypotheses/%s/diff" % (p, note_id), params={"from_rev": 1, "to_rev": 9}).status_code == 404
    assert client.get("/api/projects/%s/hypotheses/%s/diff" % (p, note_id), params={"from_rev": 0, "to_rev": 1}).status_code == 400
    assert client.get("/api/projects/%s/hypotheses/missing/revisions/1" % p).status_code == 404


# ---- K2.3 & K2.4: Markdown & strict JSON exports respecting seals & kill-switch

def test_k23_k24_exports_markdown_json_seal_safety_and_kill_switch(client, dirs, monkeypatch):
    ds = setup_run_env(client, dirs, days=55)

    # Empty project exports cleanly
    p_empty = client.post("/api/projects", json={"name": "Proyek Kosong"}).json()["id"]
    md_empty = client.get("/api/projects/%s/export.md" % p_empty)
    assert md_empty.status_code == 200
    assert md_empty.headers["content-type"].startswith("text/markdown")
    assert 'attachment; filename="project-%s.md"' % p_empty in md_empty.headers["content-disposition"]
    assert md_empty.headers["x-content-type-options"] == "nosniff"
    assert "# Proyek Riset: Proyek Kosong" in md_empty.text

    # Populated project with visible run, sealed locked run, deleted locked run, experiment, selection study, hypothesis revisions
    p = client.post("/api/projects", json={
        "name": "Emas H1 | Tesis",
        "thesis": "Breakout terarah pada volatilitas sehat",
        "goal": "Stabil lintas fold OOS",
    }).json()["id"]

    r_full_locked = run_bt(client, ds, research_mode="locked", project_id=p)
    early_end = r_full_locked["start"] + 15 * 86_400_000
    r_early = run_bt(client, ds, start=r_full_locked["start"], end=early_end, project_id=p)
    r_del_locked = run_bt(client, ds, start=r_full_locked["start"], end=early_end - 86_400_000,
                          research_mode="locked", project_id=p)
    exp = client.post("/api/experiments", json={
        "run_id": r_early["id"], "change": {"type": "param", "name": "step", "value": 9},
        "hypothesis": "Kurangi churn", "project_id": p,
    })
    assert exp.status_code == 200, exp.text
    study = client.post("/api/selection", json={
        "dataset_id": ds, "strategy": "rp_strat", "timeframe": "H1",
        "axes": [{"param": "step", "values": [5, 8]}], "n_folds": 2, "final_fraction": 0.2,
        "criteria": {"min_test_trades": 1}, "name": "Seleksi XAU", "project_id": p,
    })
    assert study.status_code == 200, study.text
    assert client.delete("/api/backtests/%s" % r_del_locked["id"]).status_code == 200

    note_id = client.post("/api/projects/%s/hypotheses" % p, json={
        "title": "Hipotesis utama", "body": "Awal: step 6.\nTarget: PF > 1.2.", "change_note": "Init",
    }).json()["id"]
    client.post("/api/projects/%s/hypotheses/%s/revisions" % (p, note_id), json={
        "body": "Awal: step 8.\nTarget: PF > 1.3.", "change_note": "Naikkan step", "linked_run_id": r_early["id"],
    })

    # Markdown export with include_diff=true
    md = client.get("/api/projects/%s/export.md" % p, params={"include_diff": "true"})
    assert md.status_code == 200
    text = md.text
    for needle in (
        "# Proyek Riset: Emas H1 | Tesis",
        "Breakout terarah pada volatilitas sehat",
        "## Ringkasan Progres & Lock",
        "## Catatan Hipotesis Bertanggal",
        "Hipotesis utama",
        "```diff",
        "-Awal: step 6.",
        "+Awal: step 8.",
        r_early["id"],
        "tersegel",
        "terhapus",
        "Seleksi XAU",
        "## Locks (Mode Locked)",
    ):
        assert needle in text, needle

    # Strict JSON export (reject NaN/Infinity)
    js_resp = client.get("/api/projects/%s/export.json" % p)
    assert js_resp.status_code == 200
    assert 'attachment; filename="project-%s.json"' % p in js_resp.headers["content-disposition"]
    assert js_resp.headers["x-content-type-options"] == "nosniff"
    data = json.loads(js_resp.text, parse_constant=lambda c: (_ for _ in ()).throw(AssertionError(c)))
    assert data["export_version"] == 1
    assert data["project"]["id"] == p
    assert len(data["hypotheses"]) == 1 and len(data["hypotheses"][0]["revisions"]) == 2
    runs_by_id = {r["id"]: r for r in data["summary"]["items"]["runs"]}
    assert runs_by_id[r_full_locked["id"]]["sealed"] is True and runs_by_id[r_full_locked["id"]]["metrics"] is None
    assert runs_by_id[r_del_locked["id"]]["deleted"] is True and runs_by_id[r_del_locked["id"]]["locked"] is True
    assert "final" not in data["summary"]["items"]["selection_studies"][0]

    # Non-finite float sanitization unit check
    strict = export.project_json({"bad": float("nan"), "inf": float("inf"), "ok": 1.5})
    assert "NaN" not in strict and "Infinity" not in strict
    assert json.loads(strict) == {"bad": None, "inf": None, "ok": 1.5}

    # Kill-switch DICKMOVE_RESEARCH_PROJECTS=0 disables all G2 routes with 404
    monkeypatch.setenv("DICKMOVE_RESEARCH_PROJECTS", "0")
    assert client.get("/api/projects/%s/hypotheses" % p).status_code == 404
    assert client.post("/api/projects/%s/hypotheses" % p, json={"title": "x", "body": "y"}).status_code == 404
    assert client.get("/api/projects/%s/hypotheses/%s/diff" % (p, note_id), params={"from_rev": 1, "to_rev": 2}).status_code == 404
    assert client.get("/api/projects/%s/export.md" % p).status_code == 404
    assert client.get("/api/projects/%s/export.json" % p).status_code == 404
