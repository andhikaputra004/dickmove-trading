"""Q1/Q2: freeze, partition, seal, attempts, export and audit through the HTTP API, on synthetic data only."""
import json
import os
import stat
import subprocess
import time

import numpy as np
import pandas as pd
import pytest

from app.lab import data, runner, service

from helpers import csv, ms, upload

START = ms("2024-01-07 23:00")


def synthetic(days=40, seed=5, poison_after=None):
    """A week-day M1 random walk with a slow swing, so that H4 trends and H1 sweeps both occur."""
    rng = np.random.default_rng(seed)
    times = START + 60_000 * np.arange(days * 1440)
    local = pd.DatetimeIndex(times.astype("datetime64[ms]")).tz_localize("UTC").tz_convert("America/New_York")
    closed = (local.dayofweek == 5) | ((local.dayofweek == 4) & (local.hour >= 17)) | ((local.dayofweek == 6) & (local.hour < 17))
    times = times[~closed]
    n = len(times)
    close = 2000 + 25 * np.sin(np.arange(n) / 1500) + np.cumsum(rng.normal(0, 0.25, n))
    opened = np.r_[close[0], close[:-1]]
    high = np.maximum(opened, close) + rng.uniform(0, 0.3, n)
    low = np.minimum(opened, close) - rng.uniform(0, 0.3, n)
    if poison_after is not None:
        bad = times >= poison_after
        opened, high, low, close = (np.where(bad, v, x) for v, x in
                                    ((9e5, opened), (9.5e5, high), (8.5e5, low), (9e5, close)))
    stamps = pd.to_datetime(times, unit="ms").strftime("%Y-%m-%d %H:%M")
    return csv(zip(stamps, opened.round(2), high.round(2), low.round(2), close.round(2), [1] * n))


def draft(dataset_id, **change):
    base = {"name": "sweep", "hypothesis": "Menunggu BOS menambah hasil harian.", "dataset_id": dataset_id,
            "account": {"contract_size": 1, "lots": 1}, "tick": 0.01, "costs": {"spread": 0.2, "slippage": 0.05},
            "folds": {"n_folds": 2}, "criteria": {"replicates": 300, "min_fills": 1}}
    base.update(change)
    return base


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def frozen(client, text=None, symbol="XAUUSD", **change):
    dataset = ok(upload(client, text or synthetic(), symbol))
    protocol = ok(client.post("/api/lab/protocols", json=draft(dataset["id"], **change)))
    return dataset, ok(client.post("/api/lab/protocols/%s/freeze" % protocol["id"]))


def attempt(client, protocol, key="k1"):
    return ok(client.post("/api/lab/protocols/%s/attempts" % protocol["id"], json={"idempotency_key": key}))


def test_freeze_writes_a_read_only_dev_partition_and_seals_the_holdout(client, dirs):
    dataset, protocol = frozen(client)
    plan = protocol["frozen"]["plan"]
    path = dirs / "data" / "lab" / "partitions" / ("%s.parquet" % protocol["id"])
    kept = pd.read_parquet(path)
    assert kept["time"].max() < plan["holdout_start"] <= dataset["end"]
    assert not os.stat(path).st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
    assert protocol["frozen"]["control_spec"]["require_bos"] is False
    refused = client.post("/api/backtests", json={"dataset_id": dataset["id"], "strategy": "x", "timeframe": "M15"})
    assert refused.status_code in (403, 404)
    shown = ok(client.get("/api/datasets/%s/candles" % dataset["id"], params={"timeframe": "H1", "limit": 50000}))
    assert shown["candles"][-1]["timestamp"] + 3_600_000 <= plan["holdout_start"]


@pytest.mark.parametrize("alias", ["XAUUSD.M", "XAUUSDm", "GOLD"])
def test_the_seal_covers_other_spellings_of_the_symbol(client, alias):
    text = synthetic()
    _, protocol = frozen(client, text)
    other = ok(upload(client, text, alias))
    shown = ok(client.get("/api/datasets/%s/candles" % other["id"], params={"timeframe": "H1", "limit": 50000}))
    assert shown["candles"][-1]["timestamp"] < protocol["frozen"]["plan"]["holdout_start"]


def test_the_holdout_never_reaches_a_result(client, dirs):
    """Two datasets that differ only inside the holdout must give identical events, days and evidence."""
    _, first = frozen(client, synthetic(days=90, seed=2), folds={"n_folds": 1, "train_ratio": 0.1})
    boundary = first["frozen"]["plan"]["holdout_start"]
    one = attempt(client, first)
    events = ok(client.get("/api/lab/attempts/%s/events" % one["attempt"]["id"]))
    _, second = frozen(client, synthetic(days=90, seed=2, poison_after=boundary), "EURUSD",
                       folds={"n_folds": 1, "train_ratio": 0.1})
    assert second["frozen"]["plan"]["holdout_start"] == boundary
    fills = [f["arms"][arm]["base"]["fills"] for f in one["folds"] for arm in ("control", "bos")]
    assert fills[0] >= 5 and fills[1] >= 1, fills  # not a vacuous comparison
    two = attempt(client, second)
    other = ok(client.get("/api/lab/attempts/%s/events" % two["attempt"]["id"]))
    strip = lambda rows: [{k: v for k, v in r.items() if k not in ("setup_id", "stop")} for r in rows]
    assert one["evidence"]["daily_diff"] == two["evidence"]["daily_diff"]
    assert one["folds"] == two["folds"]
    assert strip(events) == strip(other)
    assert max(e["available_at"] for e in events) <= boundary


def test_the_reader_is_only_ever_given_the_partition(client, monkeypatch):
    seen = []
    real = service.subprocess.Popen

    def spy(args, **kwargs):
        with open(args[-2]) as handle:
            seen.append(json.load(handle))
        return real(args, **kwargs)

    monkeypatch.setattr(service.subprocess, "Popen", spy)
    dataset, protocol = frozen(client)
    attempt(client, protocol)
    assert seen[0]["partition"].endswith("lab/partitions/%s.parquet" % protocol["id"])
    assert dataset["id"] not in json.dumps({k: v for k, v in seen[0].items() if k != "spec"})


def test_both_arms_share_the_opportunities_and_the_funnel_matches_the_events(client):
    _, protocol = frozen(client)
    view = attempt(client, protocol)
    assert view["attempt"]["status"] == "succeeded", view
    events = ok(client.get("/api/lab/attempts/%s/events" % view["attempt"]["id"]))
    swept = {arm: {(e["fold"], e["setup_id"]) for e in events if e["arm"] == arm and e["type"] == "sweep"}
             for arm in ("control", "bos")}
    assert swept["control"] == swept["bos"] and swept["bos"]
    for arm in ("control", "bos"):
        steps = view["funnel"][arm]["steps"]
        fills = sum(f["arms"][arm]["base"]["fills"] for f in view["folds"])
        assert steps["sweep"] == len(swept[arm]) and steps["fill"] == fills
        assert steps["sweep"] >= steps["h4_context"] >= steps["pivot_valid"] >= steps["order"] >= steps["fill"]
        # every opportunity ends in a state
        ended = {(e["fold"], e["setup_id"]) for e in events if e["arm"] == arm and e["type"] != "sweep"}
        assert ended == swept[arm]
    assert view["funnel"]["control"]["steps"]["order"] >= view["funnel"]["bos"]["steps"]["order"]
    assert view["evidence"]["verdict"]["outcome"] in ("insufficient", "not_passed", "review")
    assert view["evidence"]["comparisons"] == 1
    cut = sorted(e["available_at"] for e in events)[len(events) // 2]
    early = ok(client.get("/api/lab/attempts/%s/events" % view["attempt"]["id"], params={"as_of_ms": cut}))
    assert early and all(e["available_at"] <= cut for e in early) and len(early) < len(events)


def test_reload_does_not_add_a_trial_and_a_child_must_change_one_thing(client):
    _, protocol = frozen(client)
    first = attempt(client, protocol)
    assert attempt(client, protocol)["attempt"]["id"] == first["attempt"]["id"]
    again = attempt(client, protocol, "k2")
    assert again["attempt"]["attempt_no"] == 2 and again["evidence"]["comparisons"] == 1
    assert again["evidence"]["daily_diff"] == first["evidence"]["daily_diff"]

    child = ok(client.post("/api/lab/protocols/%s/duplicate" % protocol["id"]))
    refused = client.post("/api/lab/protocols/%s/freeze" % child["id"])
    assert refused.status_code == 400 and "tepat satu" in refused.text
    changed = dict(child["draft"], rule=dict(child["draft"]["rule"], wait_bars=4))
    ok(client.put("/api/lab/protocols/%s" % child["id"], json=changed))
    child = ok(client.post("/api/lab/protocols/%s/freeze" % child["id"]))
    assert child["family_id"] == protocol["family_id"]
    assert attempt(client, child, "c1")["evidence"]["comparisons"] == 2
    assert client.put("/api/lab/protocols/%s" % child["id"], json=changed).status_code == 409


def test_a_changed_partition_or_dataset_blocks_the_attempt(client, dirs):
    _, protocol = frozen(client)
    path = dirs / "data" / "lab" / "partitions" / ("%s.parquet" % protocol["id"])
    os.chmod(path, 0o644)
    with open(path, "ab") as handle:
        handle.write(b"x")
    refused = client.post("/api/lab/protocols/%s/attempts" % protocol["id"], json={"idempotency_key": "a"})
    assert refused.status_code == 409 and "Hash partisi" in refused.text
    listed = ok(client.get("/api/lab/protocols"))[0]
    assert listed["status"] == "failed" and listed["attempts"][0]["status"] == "failed"


def test_a_seal_that_appears_later_closes_results_and_exports(client):
    dataset, protocol = frozen(client)
    view = attempt(client, protocol)
    base = "/api/lab/attempts/%s" % view["attempt"]["id"]
    assert ok(client.get(base + "/manifest.json"))["attempt"]["id"] == view["attempt"]["id"]
    assert client.get(base + "/daily.csv").text.startswith("fold,arm,cost_case")
    assert client.get(base + "/events.csv").text.startswith("fold,arm,setup_id")
    # another, earlier holdout on the same symbol now covers part of what this attempt read
    ok(upload(client, synthetic(days=20), "XAUUSD.X"))
    early = ok(client.get("/api/datasets"))[-1]
    other = ok(client.post("/api/lab/protocols", json=draft(early["id"], holdout_fraction=0.5, folds={"n_folds": 1})))
    ok(client.post("/api/lab/protocols/%s/freeze" % other["id"]))
    for suffix in ("", "/events", "/manifest.json", "/events.csv", "/daily.csv"):
        assert client.get(base + suffix).status_code == 403, suffix


def test_cancel_leaves_a_cancelled_attempt_and_the_next_run_is_clean(client, monkeypatch):
    _, protocol = frozen(client)

    def slow(args, **kwargs):  # the child hangs, so the cancel always finds it running
        return subprocess.__dict__["_real"]([args[0], "-c", "import time; time.sleep(30)"], **kwargs)

    real = service.subprocess.Popen
    monkeypatch.setitem(subprocess.__dict__, "_real", real)
    monkeypatch.setattr(service.subprocess, "Popen", slow)
    response = client.post("/api/jobs", json={"kind": "lab", "request": {"protocol_id": protocol["id"], "idempotency_key": "j1"}})
    assert response.status_code == 202, response.text
    job = response.json()
    for _ in range(100):
        if ok(client.get("/api/lab/protocols"))[0]["attempts"]:
            break
        time.sleep(0.05)
    client.post("/api/jobs/%s/cancel" % job["id"])
    for _ in range(600):
        status = ok(client.get("/api/jobs/%s" % job["id"]))["status"]
        if status in ("succeeded", "cancelled", "failed"):
            break
        time.sleep(0.05)
    assert status == "cancelled"
    attempts = ok(client.get("/api/lab/protocols"))[0]["attempts"]
    assert [a["status"] for a in attempts] == ["cancelled"]
    monkeypatch.setattr(service.subprocess, "Popen", real)
    assert attempt(client, protocol, "next")["attempt"]["status"] == "succeeded"


def test_boundary_comes_from_metadata_and_native_and_fallback_readers_agree(tmp_path):
    boundary = data.holdout_boundary(ms("2024-03-04 00:00"), ms("2024-03-24 00:00"), 0.2)
    assert boundary == ms("2024-03-20 21:00")  # 17:00 New York, after the DST change
    frame = pd.DataFrame({"time": np.arange(10) * 60_000, **{k: np.arange(10.0) for k in ("open", "high", "low", "close", "volume")}})
    source = tmp_path / "s.parquet"
    frame.to_parquet(source, index=False)
    assert data.read_before(source, 300_000)["time"].tolist() == [0, 60_000, 120_000, 180_000, 240_000]


def test_segments_break_on_outages_but_not_on_the_weekend_or_the_daily_break():
    bar = 900_000
    friday, sunday = ms("2024-03-08 21:45"), ms("2024-03-10 21:00")
    times = np.array([friday - bar, friday, sunday, sunday + bar, sunday + 6 * bar, sunday + 20 * bar])
    assert runner.segments(times).tolist() == [0, 0, 0, 0, 0, 1]


@pytest.mark.parametrize("name,market", [("XAU_USD", "XAUUSD"), ("XAU-USD", "XAUUSD"), ("XAU.USD", "XAUUSD"),
                                         ("XAUUSDm", "XAUUSD"), ("US30.CASH", "US30"), ("US30M", "US30"),
                                         ("BTCUSD.X", "BTCUSD"), ("BTCUSDM", "BTCUSD"), ("GOLD.PRO", "XAUUSD")])
def test_symbol_spellings_share_one_seal(name, market):
    from app.storage import canonical_symbol
    assert canonical_symbol(name) == market


def test_a_reused_idempotency_key_stays_within_its_protocol(client):
    _, first = frozen(client)
    _, second = frozen(client, symbol="EURUSD")
    one, two = attempt(client, first, "same"), attempt(client, second, "same")
    assert two["attempt"]["protocol_id"] == second["id"] and one["attempt"]["id"] != two["attempt"]["id"]


def study(dataset_id):
    return {"dataset_id": dataset_id, "strategy": "s", "timeframe": "M15", "axes": [{"param": "n", "values": [1]}],
            "criteria": {"min_test_trades": 1}}


SCRIPT = "PARAMS = {'n': 1}\n\ndef on_bar(ctx):\n    pass\n"


def test_lab_and_selection_holdouts_do_not_stack_on_one_symbol(client, dirs):
    (dirs / "strategies" / "s.py").write_text(SCRIPT)
    dataset = ok(upload(client, synthetic(), "XAUUSD"))
    ok(client.post("/api/selection", json=study(dataset["id"])))
    protocol = ok(client.post("/api/lab/protocols", json=draft(dataset["id"])))
    refused = client.post("/api/lab/protocols/%s/freeze" % protocol["id"])
    assert refused.status_code == 409 and "evaluasi final" in refused.text
    other = ok(upload(client, synthetic(), "EURUSD"))
    second = ok(client.post("/api/lab/protocols", json=draft(other["id"])))
    ok(client.post("/api/lab/protocols/%s/freeze" % second["id"]))
    refused = client.post("/api/selection", json=study(other["id"]))
    assert refused.status_code == 409 and "Lab" in refused.text


def test_a_partition_that_runs_into_a_newer_seal_is_never_opened(client, monkeypatch):
    dataset, wide = frozen(client)
    narrow = ok(client.post("/api/lab/protocols", json=draft(dataset["id"], holdout_fraction=0.5)))
    ok(client.post("/api/lab/protocols/%s/freeze" % narrow["id"]))
    monkeypatch.setattr(service.subprocess, "Popen", lambda *a, **k: pytest.fail("child must not start"))
    refused = client.post("/api/lab/protocols/%s/attempts" % wide["id"], json={"idempotency_key": "x"})
    assert refused.status_code == 403
    listed = {p["id"]: p for p in ok(client.get("/api/lab/protocols"))}
    assert listed[wide["id"]]["attempts"] == [] and listed[wide["id"]]["status"] == "frozen"


def test_a_job_result_carries_no_numbers(client):
    _, protocol = frozen(client)
    job = client.post("/api/jobs", json={"kind": "lab", "request": {"protocol_id": protocol["id"], "idempotency_key": "j"}}).json()
    for _ in range(600):
        if ok(client.get("/api/jobs/%s" % job["id"]))["status"] == "succeeded":
            break
        time.sleep(0.05)
    assert list(ok(client.get("/api/jobs/%s/result" % job["id"]))) == ["attempt_id"]


def test_a_fresh_draft_on_the_same_symbol_still_counts_in_holm(client):
    dataset, first = frozen(client)
    attempt(client, first)
    other = ok(client.post("/api/lab/protocols", json=draft(dataset["id"], rule={"wait_bars": 4})))
    other = ok(client.post("/api/lab/protocols/%s/freeze" % other["id"]))
    assert attempt(client, other, "b")["evidence"]["comparisons"] == 2


def test_a_crashed_child_leaves_a_failed_attempt_and_the_next_run_is_clean(client, monkeypatch):
    _, protocol = frozen(client)
    real = service.subprocess.Popen
    monkeypatch.setattr(service.subprocess, "Popen", lambda args, **kw: real([args[0], "-c", "raise SystemExit(3)"], **kw))
    refused = client.post("/api/lab/protocols/%s/attempts" % protocol["id"], json={"idempotency_key": "boom"})
    assert refused.status_code == 400 and "kode 3" in refused.text
    monkeypatch.setattr(service.subprocess, "Popen", real)
    assert attempt(client, protocol, "after")["attempt"]["status"] == "succeeded"
    assert [a["status"] for a in ok(client.get("/api/lab/protocols"))[0]["attempts"]] == ["failed", "succeeded"]
