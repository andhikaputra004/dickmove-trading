"""RESEARCH-PROJECTS G1 (K1.1-K1.5): additive SQLite migration, CRUD, grouping, locks, guard & kill-switch."""
import json
import sqlite3
import time

from fastapi.testclient import TestClient

from app.main import create_app
from app.storage import Store
from backtest_helpers import write
from helpers import csv, upload
from test_sweep import hourly_walk

LEGACY_SCHEMA_49959BC = """
CREATE TABLE IF NOT EXISTS datasets (id TEXT PRIMARY KEY, symbol TEXT, created REAL, info TEXT);
CREATE TABLE IF NOT EXISTS drawings (symbol TEXT PRIMARY KEY, items TEXT);
CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, created REAL, summary TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, created REAL, data TEXT);
CREATE TABLE IF NOT EXISTS experiments (id TEXT PRIMARY KEY, created REAL, data TEXT);
CREATE TABLE IF NOT EXISTS trials (study_id TEXT, trial_key TEXT, run_id TEXT, PRIMARY KEY (study_id, trial_key));
CREATE TABLE IF NOT EXISTS locks (strategy_sha256 TEXT, dataset_sha256 TEXT, start INTEGER, "end" INTEGER, run_id TEXT);
CREATE TABLE IF NOT EXISTS selection_studies (id TEXT PRIMARY KEY, created REAL, data TEXT);
CREATE TABLE IF NOT EXISTS selection_audit (seq INTEGER PRIMARY KEY AUTOINCREMENT, study_id TEXT, ts REAL, action TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS seals (study_id TEXT PRIMARY KEY, symbol TEXT, final_start INTEGER, final_end INTEGER, released INTEGER DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS seals_active ON seals (symbol) WHERE released = 0;
CREATE TABLE IF NOT EXISTS final_claims (study_id TEXT PRIMARY KEY, ts REAL);
CREATE UNIQUE INDEX IF NOT EXISTS locks_key ON locks (strategy_sha256, dataset_sha256, IFNULL(start, -1), IFNULL("end", -1));
"""

STRAT = """
PARAMS = {"step": 6}
def on_bar(ctx):
    step = int(ctx.params["step"])
    if ctx.position:
        ctx.close()
    elif ctx.index % step == 0:
        c = float(ctx.closes[-1])
        ctx.buy(sl=c - 1.0, tp=c + 2.0)
"""


def setup_run_env(client, dirs, days=40):
    write(dirs, "rp_strat", STRAT)
    ds = upload(client, csv(hourly_walk(days)), symbol="XAUUSD").json()["id"]
    return ds


def run_bt(client, ds, **extra):
    body = {"dataset_id": ds, "strategy": "rp_strat", "timeframe": "H1", "params": {"step": 6}, "config": {}}
    body.update(extra)
    resp = client.post("/api/backtests", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---- K1.1: additive migration from legacy app.db without mutating existing rows

def test_k11_legacy_db_migration_preserves_all_existing_rows_and_ids(tmp_path):
    data_dir = tmp_path / "data"
    (data_dir / "candles").mkdir(parents=True)
    db_path = data_dir / "app.db"
    conn = sqlite3.connect(str(db_path))
    with conn:
        conn.executescript(LEGACY_SCHEMA_49959BC)
        old_summary = {
            "id": "legacyrun001", "created": 1_700_000_000_000, "strategy": "old_s", "symbol": "EURUSD",
            "dataset_id": "ds001", "timeframe": "H1", "day_tz": "America/New_York", "day_hour": 17,
            "params": {"a": 1}, "config": {"capital": 10000.0}, "start": 1_700_000_000_000,
            "end": 1_700_086_400_000, "metrics": {"trades": 1, "net_profit": 42.0},
            "snapshot": {"research_mode": "locked", "study_id": "st-old", "strategy": {"name": "old_s", "sha256": "a" * 64},
                         "dataset": {"id": "ds001", "sha256": "b" * 64}, "request": {"timeframe": "H1", "params": {"a": 1},
                         "start": None, "end": None, "day_tz": "America/New_York", "day_hour": 17, "part": None, "split": 0.7},
                         "config": {"capital": 10000.0}},
        }
        old_result = {
            "trades": [{"side": "long", "lots": 0.1, "entry_time": 1_700_000_000_000, "entry_price": 1.1,
                        "exit_time": 1_700_003_600_000, "exit_price": 1.2, "reason": "tp", "pnl": 42.0}],
            "equity": [{"timestamp": 1_700_000_000_000, "equity": 10000.0, "drawdown": 0.0}],
            "skipped_orders": 0,
        }
        conn.execute("INSERT INTO runs VALUES (?,?,?,?)",
                     ("legacyrun001", time.time(), json.dumps(old_summary), json.dumps(old_result)))
        conn.execute("INSERT INTO trials VALUES (?,?,?)", ("st-old", "tk-1", "legacyrun001"))
        conn.execute('INSERT INTO locks VALUES (?,?,?,?,?)', ("a" * 64, "b" * 64, None, None, "legacyrun001"))
        conn.execute("INSERT INTO experiments VALUES (?,?,?)",
                     ("expold000001", 1_700_000_001_000, json.dumps({"id": "expold000001", "status": "succeeded"})))
    conn.close()

    store = Store(data_dir)
    # Legacy rows intact bit-for-bit
    runs = store.runs()
    assert len(runs) == 1 and runs[0]["id"] == "legacyrun001"
    assert runs[0]["snapshot"] == old_summary["snapshot"]
    full = store.run("legacyrun001")
    assert full["capture"]["legacy"] is True
    assert store.trial_count("st-old") == 1
    assert store.is_locked(("a" * 64, "b" * 64, None, None)) is True
    assert store.experiment("expold000001")["id"] == "expold000001"
    # New tables ready and empty
    assert store.projects() == []
    assert store.attached_item_ids("run") == set()


# ---- K1.2: CRUD Project & non-destructive delete

def test_k12_project_crud_validation_filter_and_nondestructive_delete(client, dirs):
    ds = setup_run_env(client, dirs, days=20)
    run = run_bt(client, ds)

    # Validation errors
    assert client.post("/api/projects", json={"name": "   "}).status_code == 400
    assert client.post("/api/projects", json={"name": "X", "status": "invalid"}).status_code == 400

    # Create minimal (ADHD low friction: name only) and full
    p1 = client.post("/api/projects", json={"name": "Breakout London"}).json()
    assert p1["status"] == "active" and p1["thesis"] == "" and p1["goal"] == "" and p1["archived_at"] is None
    assert p1["counts"] == {"runs": 0, "experiments": 0, "selection_studies": 0, "locks": 0, "hypotheses": 0}

    p2 = client.post("/api/projects", json={
        "name": "Mean Reversion Asia", "thesis": "Fade ekstrem sesi Tokyo",
        "goal": "PF > 1.3 di OOS", "status": "paused",
    }).json()
    assert p2["status"] == "paused" and p2["thesis"] == "Fade ekstrem sesi Tokyo"

    # List & filter by status and query
    assert len(client.get("/api/projects").json()) == 2
    assert [p["id"] for p in client.get("/api/projects", params={"status": "active"}).json()] == [p1["id"]]
    assert [p["id"] for p in client.get("/api/projects", params={"q": "tokyo"}).json()] == [p2["id"]]
    assert client.get("/api/projects", params={"status": "bogus"}).status_code == 400

    # Patch status -> archived sets archived_at; restoring clears archived_at
    patched = client.patch("/api/projects/%s" % p1["id"], json={"thesis": "Tesis baru", "status": "archived"}).json()
    assert patched["thesis"] == "Tesis baru" and patched["status"] == "archived" and patched["archived_at"] is not None
    restored = client.patch("/api/projects/%s" % p1["id"], json={"status": "completed"}).json()
    assert restored["status"] == "completed" and restored["archived_at"] is None

    # Attach run then delete project: run MUST survive!
    att = client.post("/api/projects/%s/items" % p1["id"], json={"kind": "run", "item_id": run["id"]})
    assert att.status_code == 200 and att.json()["already_attached"] is False
    assert client.delete("/api/projects/%s" % p1["id"]).status_code == 200
    assert client.get("/api/projects/%s" % p1["id"]).status_code == 404
    assert client.get("/api/backtests/%s" % run["id"]).status_code == 200


# ---- K1.3: grouping runs/experiments/selection, Inbox filter, auto-attach & snapshot/DSR invariance

def test_k13_grouping_filters_many_to_many_and_governance_invariance(client, dirs):
    ds = setup_run_env(client, dirs, days=35)
    p1 = client.post("/api/projects", json={"name": "Proyek A"}).json()["id"]
    p2 = client.post("/api/projects", json={"name": "Proyek B"}).json()["id"]

    # Run without project -> appears in unassigned (Inbox)
    r_inbox = run_bt(client, ds, study_id="dsr-study", research_mode="strict")
    # Run with project_id -> auto-attached, snapshot/trial_key unchanged
    r_proj = run_bt(client, ds, params={"step": 8}, study_id="dsr-study", research_mode="strict", project_id=p1)

    # Default GET /api/backtests untouched
    all_runs = client.get("/api/backtests").json()
    assert {r["id"] for r in all_runs} == {r_inbox["id"], r_proj["id"]}
    # Filter project_id vs unassigned
    assert [r["id"] for r in client.get("/api/backtests", params={"project_id": p1}).json()] == [r_proj["id"]]
    assert [r["id"] for r in client.get("/api/backtests", params={"unassigned": "true"}).json()] == [r_inbox["id"]]
    assert client.get("/api/backtests", params={"project_id": p1, "unassigned": "true"}).status_code == 400
    assert client.get("/api/backtests", params={"project_id": "nope"}).status_code == 404

    # Many-to-many & idempotent attach
    a1 = client.post("/api/projects/%s/items" % p2, json={"kind": "run", "item_id": r_proj["id"]}).json()
    a2 = client.post("/api/projects/%s/items" % p2, json={"kind": "run", "item_id": r_proj["id"]}).json()
    assert a1["already_attached"] is False and a2["already_attached"] is True
    assert client.post("/api/projects/%s/items" % p1, json={"kind": "run", "item_id": "missing"}).status_code == 404

    # Governance invariance: project_id is NOT in snapshot["request"], trial_count intact, cost-sensitivity passes verify
    assert "project_id" not in r_proj["snapshot"]["request"]
    assert r_proj["snapshot"]["trial_count"] == 2
    cs = client.post("/api/research/cost-sensitivity", json={"run_id": r_proj["id"], "multipliers": [0, 1]})
    assert cs.status_code == 200, cs.text

    # Experiment with project_id auto-attaches and filters cleanly
    exp = client.post("/api/experiments", json={
        "run_id": r_proj["id"], "change": {"type": "param", "name": "step", "value": 10},
        "hypothesis": "Langkah lebih jarang", "project_id": p1,
    })
    assert exp.status_code == 200, exp.text
    exp_id = exp.json()["id"]
    assert [e["id"] for e in client.get("/api/experiments", params={"project_id": p1}).json()] == [exp_id]
    assert client.get("/api/experiments", params={"unassigned": "true"}).json() == []

    # Detach from p1 -> still in p2, not in p1
    det = client.delete("/api/projects/%s/items/run/%s" % (p1, r_proj["id"])).json()
    assert det["detached"] is True
    assert client.get("/api/backtests", params={"project_id": p1}).json() == []
    assert [r["id"] for r in client.get("/api/backtests", params={"project_id": p2}).json()] == [r_proj["id"]]


# ---- K1.4: progress & lock summary (including deleted locked run) + seal anti-leakage

def test_k14_summary_tracks_locks_after_delete_and_redacts_sealed_runs(client, dirs):
    ds = setup_run_env(client, dirs, days=60)
    p = client.post("/api/projects", json={"name": "Lock & Seal Test"}).json()["id"]

    # Locked run attached to project (covers full range -> will later intersect sealed final period!)
    r_locked = run_bt(client, ds, research_mode="locked", project_id=p)
    # Second locked run on a slightly different param/window? Locks key is (strat_sha, ds_sha, start, end).
    # Create a separate locked run on an early slice, then delete it via delete_run!
    early_end = r_locked["start"] + 15 * 86_400_000
    r_early = run_bt(client, ds, start=r_locked["start"], end=early_end, research_mode="locked", project_id=p)

    # Create a selection study attached to project (seals final 20% of XAUUSD!)
    study_resp = client.post("/api/selection", json={
        "dataset_id": ds, "strategy": "rp_strat", "timeframe": "H1",
        "axes": [{"param": "step", "values": [5, 7]}], "n_folds": 2, "final_fraction": 0.2,
        "criteria": {"min_test_trades": 1}, "name": "Seleksi Emas", "project_id": p,
    })
    assert study_resp.status_code == 200, study_resp.text
    study = study_resp.json()

    # Delete r_early: lock row stays in SQLite, summary must not crash and must still report the lock
    assert client.delete("/api/backtests/%s" % r_early["id"]).status_code == 200

    detail = client.get("/api/projects/%s" % p).json()
    summary = detail["summary"]
    assert summary["counts"]["runs"] == 2
    assert summary["counts"]["runs_deleted"] == 1
    assert summary["counts"]["runs_sealed"] == 1
    assert summary["counts"]["locks"] == 2
    assert summary["counts"]["selection_studies"] == 1
    assert summary["counts"]["active_seals"] == 1

    runs_by_id = {r["id"]: r for r in summary["items"]["runs"]}
    # Sealed run MUST have metrics redacted!
    assert runs_by_id[r_locked["id"]]["sealed"] is True
    assert runs_by_id[r_locked["id"]]["metrics"] is None
    assert runs_by_id[r_locked["id"]]["locked"] is True
    # Deleted locked run MUST be marked deleted and still tracked in locks
    assert runs_by_id[r_early["id"]]["deleted"] is True
    assert runs_by_id[r_early["id"]]["locked"] is True
    locks_by_run = {lk["run_id"]: lk for lk in summary["items"]["locks"]}
    assert locks_by_run[r_early["id"]]["run_deleted"] is True
    assert locks_by_run[r_locked["id"]]["sealed"] is True

    # Selection study must NOT expose `final` while status != final_evaluated
    st_item = summary["items"]["selection_studies"][0]
    assert st_item["id"] == study["id"] and st_item["seal_active"] is True
    assert "final" not in st_item
    # Latest visible run must not be the sealed one
    assert summary["latest_run"] is None

    # Selection filter by project_id & unassigned
    assert [s["id"] for s in client.get("/api/selection", params={"project_id": p}).json()] == [study["id"]]
    assert client.get("/api/selection", params={"unassigned": "true"}).json() == []


def test_k13_walk_forward_sweep_and_mtf_auto_attach(client, dirs):
    ds = setup_run_env(client, dirs, days=45)
    p = client.post("/api/projects", json={"name": "Batch Auto-Attach"}).json()["id"]

    wf = client.post("/api/backtests/walk-forward", json={
        "dataset_id": ds, "strategy": "rp_strat", "timeframe": "H1",
        "params": {"step": 6}, "n_folds": 2, "project_id": p,
    })
    assert wf.status_code == 200, wf.text
    wf_id = wf.json()["id"]

    sw = client.post("/api/backtests/sweep", json={
        "dataset_id": ds, "strategy": "rp_strat", "timeframe": "H1",
        "axes": [{"param": "step", "values": [5, 7]}], "study_id": "sw-p", "project_id": p,
    })
    assert sw.status_code == 200, sw.text
    sw_ids = [c["run_id"] for c in sw.json()["cells"] if c["run_id"]]

    mtf = client.post("/api/backtests/multi-timeframe", json={
        "dataset_id": ds, "strategy": "rp_strat", "timeframes": ["H1", "H4"],
        "params": {"step": 6}, "project_id": p,
    })
    assert mtf.status_code == 200, mtf.text
    mtf_ids = [r["run_id"] for r in mtf.json()["rows"] if r["run_id"]]

    attached_ids = {r["id"] for r in client.get("/api/backtests", params={"project_id": p}).json()}
    assert {wf_id, *sw_ids, *mtf_ids} == attached_ids
    summary = client.get("/api/projects/%s/summary" % p).json()
    assert summary["counts"]["runs_walk_forward"] == 1
    assert summary["counts"]["runs_backtest"] == len(sw_ids) + len(mtf_ids)


# ---- K1.5: kill-switch DICKMOVE_RESEARCH_PROJECTS=0

def test_k15_kill_switch_disables_project_routes_without_breaking_legacy_api(dirs, monkeypatch):
    app = create_app(dirs / "data", dirs / "strategies", dirs / "indicators", script_timeout=20)
    with TestClient(app) as client:
        ds = setup_run_env(client, dirs, days=20)
        p = client.post("/api/projects", json={"name": "Sebelum Mati"}).json()["id"]

        monkeypatch.setenv("DICKMOVE_RESEARCH_PROJECTS", "0")
        assert client.get("/api/projects").status_code == 404
        assert client.post("/api/projects", json={"name": "Baru"}).status_code == 404
        assert client.get("/api/projects/%s" % p).status_code == 404
        assert client.get("/api/projects/%s/summary" % p).status_code == 404
        assert client.patch("/api/projects/%s" % p, json={"name": "Ubah"}).status_code == 404
        assert client.delete("/api/projects/%s" % p).status_code == 404
        assert client.post("/api/projects/%s/items" % p, json={"kind": "run", "item_id": "x"}).status_code == 404

        # Legacy endpoints still work cleanly even if optional project_id is sent
        r = run_bt(client, ds, project_id="ignored-when-off")
        assert client.get("/api/backtests", params={"project_id": p}).status_code == 200
        assert len(client.get("/api/backtests").json()) == 1
        assert client.get("/api/backtests/%s" % r["id"]).status_code == 200
