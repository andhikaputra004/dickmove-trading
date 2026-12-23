"""Audit findings A and B: once a period is sealed, no cached job, stored run or derived view shows a number of it.
Positive side: everything that lies in the development range stays readable. Synthetic data only."""
import pytest

from app.main import WALK_FORWARD_COLUMNS, WALK_FORWARD_FIELDS
from app.storage import Store

from backtest_helpers import SCRIPTED, write
from test_jobs import submit, wait
from test_lab_api import draft, frozen, ok, synthetic, upload, START

SENTINELS = ("987654", "456789", "765432")
DAY = 86_400_000


def dataset(client, dirs, text=None):
    write(dirs, "scripted", SCRIPTED)
    return ok(upload(client, text or synthetic(), "XAUUSD"))["id"]


def freeze(client, ds):
    protocol = ok(client.post("/api/lab/protocols", json=draft(ds)))
    return ok(client.post("/api/lab/protocols/%s/freeze" % protocol["id"]))["frozen"]["plan"]


def request(ds, **change):
    return dict({"dataset_id": ds, "strategy": "scripted", "timeframe": "H1", "params": {"close_at": 40}}, **change)


def jobs_of(client, ds, **change):
    """One job of every kind that keeps or reaches numbers, finished before any seal exists."""
    run = ok(client.post("/api/backtests", json=request(ds, **change)))["id"]
    wanted = {
        "backtest": request(ds, **change),
        "walk-forward": request(ds, n_folds=2, embargo_bars=1, **change),
        "sweep": request(ds, axes=[{"param": "close_at", "values": [30, 40]}], study_id="audit", **change),
        "cost-sensitivity": {"run_id": run},
        "multi-timeframe": dict(request(ds, **change), timeframes=["H1", "H4"], timeframe=None),
        "entry-variants": {"run_id": run},
        "experiment": {"run_id": run, "change": {"type": "param", "name": "close_at", "value": 50}},
    }
    wanted["multi-timeframe"].pop("timeframe")
    out = {}
    for kind, body in wanted.items():
        job = submit(client, kind, body)
        done = wait(client, job["id"])
        assert done["status"] == "succeeded", (kind, done)
        out[kind] = job["id"]
    return out


def test_a_job_finished_before_the_seal_returns_nothing_after_it(client, dirs):
    ds = dataset(client, dirs)
    jobs = jobs_of(client, ds)
    for job in jobs.values():
        ok(client.get("/api/jobs/%s/result" % job))
    freeze(client, ds)
    for kind, job in jobs.items():
        response = client.get("/api/jobs/%s/result" % job)
        assert response.status_code == 403, (kind, response.text[:300])


def test_jobs_inside_the_development_range_stay_readable(client, dirs):
    ds = dataset(client, dirs)
    jobs = jobs_of(client, ds, end=START + 10 * DAY)
    assert freeze(client, ds)["holdout_start"] > START + 10 * DAY
    for kind, job in jobs.items():
        assert client.get("/api/jobs/%s/result" % job).status_code == 200, kind


def stored(dirs, ds, start):
    """Old records holding sentinels, over [start, start + 5 days] (the audit's probe)."""
    store = Store(dirs / "data")
    meta = dict(metrics=dict(net_profit=456789, trades=1), symbol="XAUUSD", strategy="old", timeframe="H1",
                dataset_id=ds, start=start, end=start + 5 * DAY, config=dict(capital=1000), params={})
    runs = [store.add_run(meta, dict(trades=[dict(pnl=12345)], equity=[
        dict(timestamp=start + i * DAY, equity=1000 + i * i + j * i) for i in range(6)])) for j in range(2)]
    fields = dict.fromkeys(WALK_FORWARD_FIELDS, 987654)
    walk = store.add_run(dict(meta, kind="walk-forward"),
                         dict(folds=[dict(dict.fromkeys(WALK_FORWARD_COLUMNS[:5], 1), train=fields, test=fields)]))
    experiment = store.add_experiment(dict(run_id=runs[0], baseline_run_id=runs[0], variant_run_id=runs[1],
                                           status="succeeded", comparison=dict(delta=765432)))["id"]
    return runs, walk, experiment


def reads(client, runs, walk, experiment):
    return {"validate": client.post("/api/runs/%s/validate" % runs[0], json={}),
            "xray": client.post("/api/portfolio/xray", json={"run_ids": runs}),
            "walk-forward.csv": client.get("/api/runs/%s/walk-forward.csv" % walk),
            "backtests": client.get("/api/backtests"),
            "experiments": client.get("/api/experiments"),
            "experiment": client.get("/api/experiments/%s" % experiment)}


def test_old_records_of_a_sealed_period_are_refused_or_censored(client, dirs):
    ds = dataset(client, dirs)
    plan_start = START + 33 * DAY  # inside the last fifth of the 40 days
    runs, walk, experiment = stored(dirs, ds, plan_start)
    assert freeze(client, ds)["holdout_start"] <= plan_start
    for name, response in reads(client, runs, walk, experiment).items():
        assert response.status_code == (200 if name in ("backtests", "experiments") else 403), (name, response.text)
        assert not any(s in response.text for s in SENTINELS), name
    listed = ok(client.get("/api/backtests"))
    assert {r["id"] for r in listed} == set(runs) | {walk} and all(r["sealed"] and r["metrics"] is None for r in listed)
    [found] = ok(client.get("/api/experiments"))
    assert found["sealed"] and found["comparison"] is None
    assert "validation" not in Store(dirs / "data").run(runs[0])  # nothing was written


def test_one_sealed_run_refuses_the_whole_xray_and_development_runs_still_work(client, dirs):
    ds = dataset(client, dirs)
    early, early_wf, early_experiment = stored(dirs, ds, START + 2 * DAY)
    late, _, _ = stored(dirs, ds, START + 33 * DAY)
    freeze(client, ds)
    assert client.post("/api/portfolio/xray", json={"run_ids": [early[0], late[0]]}).status_code == 403
    for name, response in reads(client, early, early_wf, early_experiment).items():
        assert response.status_code == 200, (name, response.text)
    assert "765432" in client.get("/api/experiments/%s" % early_experiment).text
    ok(client.get("/api/runs/%s/export.json" % early[0]))


def test_a_finished_selection_evaluation_closes_under_a_later_seal(client, dirs):
    ds = dataset(client, dirs)
    store = Store(dirs / "data")
    study = {"id": "s1", "created": 1, "symbol": "XAUUSD", "status": "final_evaluated", "name": "lama",
             "development": {"start": START, "end": START + 30 * DAY}, "ranking": [{"index": 0, "expectancy": 765432}],
             "final_period": {"start": START + 33 * DAY, "end": START + 39 * DAY},
             "final": {"metrics": {"net_profit": 456789}}}
    with store._db() as db:
        db.execute("INSERT INTO selection_studies VALUES (?,?,?)", ("s1", 1, __import__("json").dumps(study)))
    assert "456789" in client.get("/api/selection/s1").text
    freeze(client, ds)
    for url in ("/api/selection/s1", "/api/selection"):
        text = client.get(url).text
        assert "456789" not in text and "lama" in text, url


def test_a_freeze_that_lands_while_a_request_computes_refuses_its_answer(client, dirs, monkeypatch):
    """The "at the same time" half of finding A: the seal appears after the first check and before the answer."""
    from app import main
    ds = dataset(client, dirs)
    run = ok(client.post("/api/backtests", json=request(ds)))["id"]
    store, real = Store(dirs / "data"), main.scripts.execute

    def sealing(job, *args):
        result = real(job, *args)
        with store._db() as db:
            db.execute("INSERT OR IGNORE INTO lab_seals VALUES ('race', 'XAUUSD', ?, ?)",
                       (START + 33 * DAY, START + 39 * DAY))
        return result

    monkeypatch.setattr(main.scripts, "execute", sealing)
    calls = {
        "/api/backtests/walk-forward": request(ds, n_folds=2, embargo_bars=1),
        "/api/backtests/sweep": request(ds, axes=[{"param": "close_at", "values": [30, 40]}], study_id="race"),
        "/api/backtests/multi-timeframe": dict(request(ds), timeframes=["H1"]),
        "/api/research/cost-sensitivity": {"run_id": run},
    }
    before = len(store.runs())
    for url, body in calls.items():
        with store._db() as db:
            db.execute("DELETE FROM lab_seals")
        response = client.post(url, json=body)
        assert response.status_code == 403, (url, response.text[:200])
    assert not [r for r in store.runs() if r.get("kind") == "walk-forward"] and len(store.runs()) >= before
