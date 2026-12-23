"""Findings on d65dbb6 (Elli). Synthetic data only.

1 Paper: results of a sealed period stayed readable, and an import overtaken by a freeze was stored anyway.
2 Chart: a D1 or W1 candle longer than its nominal length (DST) leaked sealed minutes.
3 Lab.freeze: validation, plan, partition and seal were not one step.
4 Writes whose answer (or error) was not checked against a seal made while it was built.
5 A run's range was cut at the open of its last candle, not at the last minute it used."""
import json
import os
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi.responses import JSONResponse

from app.lab import data as lab_data, service, studies
from app.lab.ledger import Ledger
from app.paper import journal, service as paper_service
from app.sealing import Gate
from app.storage import Store
from app.aggregate import BadRequest

from backtest_helpers import write
from helpers import csv, ms, upload
from paper_helpers import csv_bytes, draft as paper_draft, ms as paper_ms, walk
from test_audit_lanjutan import held, overlapped
from test_audit_pascamerge import seal
from test_lab_api import attempt, draft, frozen, ok, synthetic

MARK = "synthetic-marker-d65"
MIN = 60_000


def lab_of(dirs):
    """A second connection to the same data, as another process would have."""
    store = Store(dirs / "data")
    return service.Lab(store, Gate(store).guard)


def lab_protocol(client, dataset, **change):
    return ok(client.post("/api/lab/protocols", json=draft(dataset["id"], **change)))


def lab_freeze(client, protocol_id):
    return client.post("/api/lab/protocols/%s/freeze" % protocol_id)


def dataset_of(client, text=None, symbol="XAUUSD"):
    return ok(upload(client, text or synthetic(), symbol))


# ---- 1: Paper


PAPER_READS = ("", "/daily", "/events", "/reconciliation", "/evidence")


def paper_attempt(client, minutes=1560, upload_it=True):
    window = {"start_ms": paper_ms("2025-02-01T00:00"), "end_ms": paper_ms("2025-03-01T00:00")}
    made = ok(client.post("/api/paper/protocols/freeze", json=paper_draft(window=window)))
    assert made["mode"] == "exploration"
    attempt_id = ok(client.post("/api/paper/attempts", json={"protocol_id": made["protocol_id"]}))["attempt_id"]
    segment = csv_bytes(walk("2025-02-11T00:00", minutes=minutes))
    if upload_it:
        ok(send(client, attempt_id, segment))
    return attempt_id, segment


def send(client, attempt_id, segment):
    return client.post("/api/paper/attempts/%s/segments" % attempt_id,
                       files={"file": ("seg.csv", segment, "text/csv")})


def paper_stored(dirs, attempt_id):
    db = sqlite3.connect(dirs / "data" / "paper" / "paper.db")
    try:
        return tuple(db.execute("SELECT COUNT(*) FROM %s WHERE attempt_id=?" % table, (attempt_id,)).fetchone()[0]
                     for table in ("input", "segment", "event"))
    finally:
        db.close()


def eur_lab(client):
    """45 days of EURUSD from 8 January 2024 moved to 2025, so that a 35% holdout covers 11-14 February 2025."""
    frame = synthetic(days=45).replace("\n2024-", "\n2025-")
    return dataset_of(client, frame, "EURUSD")


def eur_freeze(client):
    dataset = eur_lab(client)
    protocol = lab_protocol(client, dataset, holdout_fraction=.35)
    return protocol["id"]


def assert_paper_closed(client, attempt_id):
    listed = [a for a in ok(client.get("/api/paper/attempts")) if a["attempt_id"] == attempt_id][0]
    assert listed["sealed"] is True and listed["arms"] == {} and listed["segments"] == []
    assert listed["digest"] == "" and listed["last_bar"] is None and listed["processed_seq"] == 0
    for path in PAPER_READS:
        response = client.get("/api/paper/attempts/%s%s" % (attempt_id, path))
        assert response.status_code == 403, "%r: %s %s" % (path, response.status_code, response.text[:200])


def test_a_lab_seal_censors_the_list_and_refuses_every_paper_read(client, dirs):
    attempt_id, _ = paper_attempt(client)
    for path in PAPER_READS:
        ok(client.get("/api/paper/attempts/%s%s" % (attempt_id, path)))
    ok(lab_freeze(client, eur_freeze(client)))
    assert min(s["final_start"] for s in Store(dirs / "data").seals("EURUSD")) < paper_ms("2025-02-11T00:00")
    assert_paper_closed(client, attempt_id)


def test_a_selection_seal_closes_paper_reads_too(client, dirs):
    attempt_id, _ = paper_attempt(client)
    with Store(dirs / "data")._db() as db:
        db.execute("INSERT INTO seals VALUES ('study1','EURUSD',?,?,0)",
                   (paper_ms("2025-02-11T12:00"), paper_ms("2025-02-28T00:00")))
    assert_paper_closed(client, attempt_id)


def test_paper_outside_the_seal_stays_readable(client, dirs):
    attempt_id, _ = paper_attempt(client)
    seal(dirs, paper_ms("2025-02-20T00:00"), paper_ms("2025-02-28T00:00"), "EURUSD")
    seal(dirs, paper_ms("2025-02-01T00:00"), paper_ms("2025-02-28T00:00"), "XAUUSD", "other-market")
    for path in PAPER_READS:
        ok(client.get("/api/paper/attempts/%s%s" % (attempt_id, path)))
    assert "sealed" not in ok(client.get("/api/paper/attempts"))[0]


def test_a_freeze_that_comes_first_leaves_nothing_of_the_segment(client, dirs, monkeypatch):
    """Held right after the first look at the seals, so only the check at the commit can see the freeze."""
    attempt_id, segment = paper_attempt(client, upload_it=False)
    protocol_id = eur_freeze(client)
    with ThreadPoolExecutor(2) as pool:
        response, first = overlapped(client, monkeypatch, pool, Store, "seals",
                                     lambda: send(client, attempt_id, segment),
                                     lambda: lab_freeze(client, protocol_id), after=True)
    assert first and response.status_code == 409
    assert paper_stored(dirs, attempt_id) == (0, 0, 0)
    evidence = ok(client.get("/api/paper/attempts/%s/evidence" % attempt_id))
    assert evidence["inputs"] == 0 and evidence["segments"] == []


def test_a_seal_written_by_another_process_before_the_commit_leaves_nothing(client, dirs, monkeypatch):
    attempt_id, segment = paper_attempt(client, upload_it=False)
    original, once = Store.seals, [True]

    def seals(self, symbol):
        out = original(self, symbol)
        if once and once.pop():
            seal(dirs, paper_ms("2025-02-11T00:00"), paper_ms("2025-02-28T00:00"), "EURUSD")
        return out

    monkeypatch.setattr(Store, "seals", seals)
    assert send(client, attempt_id, segment).status_code == 409
    assert paper_stored(dirs, attempt_id) == (0, 0, 0)


def test_a_commit_that_comes_first_is_answered_and_then_sealed(client, dirs, monkeypatch):
    attempt_id, segment = paper_attempt(client, upload_it=False)
    protocol_id = eur_freeze(client)
    with ThreadPoolExecutor(2) as pool:
        response, first = overlapped(client, monkeypatch, pool, journal.Journal, "append_inputs",
                                     lambda: send(client, attempt_id, segment),
                                     lambda: lab_freeze(client, protocol_id))
    assert not first, "the freeze finished between the check of the seals and the commit"
    assert response.status_code == 200 and response.json()["applied"] == 1560, response.text
    assert paper_stored(dirs, attempt_id)[:2] == (1560, 1)
    assert_paper_closed(client, attempt_id)


def test_a_command_answers_no_status_of_a_sealed_attempt(client, dirs):
    attempt_id, _ = paper_attempt(client)
    seal(dirs, paper_ms("2025-02-11T12:00"), paper_ms("2025-02-28T00:00"), "EURUSD")
    response = client.post("/api/paper/attempts/%s/commands" % attempt_id,
                           json={"name": "stop", "reason": "uji", "expected_seq": 1560})
    assert response.status_code == 403
    assert paper_stored(dirs, attempt_id)[0] == 1560


# ---- 2: the chart at a DST change


SENTINEL = (9999.0, 9998.0)
HOLDOUT = 1762120800000  # 2025-11-02 22:00 UTC


def dst_text():
    start, stop = ms("2025-10-15 00:00"), ms("2025-11-08 00:00")
    rows = []
    for t in range(start, stop, MIN):
        high, low, close = 2001.0, 1999.0, 2000.0
        if HOLDOUT <= t < HOLDOUT + 60 * MIN:
            high, close = SENTINEL
        rows.append((datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M"), 2000.0, high, low,
                     close, 1))
    return csv(rows)


@pytest.fixture
def dst(client, dirs):
    dataset = dataset_of(client, dst_text())
    seal(dirs, HOLDOUT, dataset["end"])
    return dataset


@pytest.mark.parametrize("day_hour", [17, 18])
@pytest.mark.parametrize("timeframe", ["H4", "D1", "W1", "M1"])
def test_no_candle_of_a_dst_week_shows_a_sealed_minute(client, dst, timeframe, day_hour):
    url = "/api/datasets/%s/candles?timeframe=%s&day_hour=%d&limit=50000" % (dst["id"], timeframe, day_hour)
    shown = ok(client.get(url))["candles"]
    assert shown
    assert max(c["high"] for c in shown) == 2001.0
    assert max(c["close"] for c in shown) == 2000.0


def test_an_h4_candle_of_five_hours_is_cut_at_its_real_end(client, dirs):
    """Fall back with the default day hour: the H4 candle that opens 05:00 UTC closes 10:00 UTC."""
    start, stop = ms("2025-10-28 00:00"), ms("2025-11-05 00:00")
    hot = (ms("2025-11-02 09:00"), ms("2025-11-02 10:00"))
    dataset = dataset_of(client, csv([(datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M"),
                                       2000, 8888 if hot[0] <= t < hot[1] else 2001, 1999, 2000, 1)
                                      for t in range(start, stop, MIN)]))
    seal(dirs, hot[0], dataset["end"])
    url = "/api/datasets/%s/candles?timeframe=H4&limit=50000" % dataset["id"]
    assert max(c["high"] for c in ok(client.get(url))["candles"]) == 2001


# ---- 3: Lab.freeze


def partition_rows(dirs, protocol_id):
    return pd.read_parquet(dirs / "data" / "lab" / "partitions" / ("%s.parquet" % protocol_id))


def finish_if_it_can(waiting):
    try:
        waiting.result(timeout=2)
    except Exception as error:
        assert type(error).__name__ == "TimeoutError", error


def test_two_freezes_of_one_draft_give_one_winner_and_keep_its_partition(client, dirs, monkeypatch):
    dataset = dataset_of(client, synthetic(days=80))
    mine = lab_protocol(client, dataset)
    narrow = lab_protocol(client, dataset, holdout_fraction=.5)
    original, entered, resume, first = lab_data.write_partition, threading.Event(), threading.Event(), [True]

    def write_partition(*args):
        if first and first.pop():
            entered.set()
            assert resume.wait(30)
        return original(*args)

    monkeypatch.setattr(lab_data, "write_partition", write_partition)
    with ThreadPoolExecutor(3) as pool:
        one = pool.submit(lab_freeze, client, mine["id"])
        assert entered.wait(10)
        sealing = pool.submit(lab_freeze, client, narrow["id"])
        finish_if_it_can(sealing)  # without one lock the narrower seal lands here, and the next plan is another one
        two = pool.submit(lab_freeze, client, mine["id"])
        finish_if_it_can(two)
        resume.set()
        answers = [one.result(30), two.result(30)]
        ok(sealing.result(30))
    assert sorted(r.status_code for r in answers) == [200, 409], [r.text[:300] for r in answers]
    winner = next(r for r in answers if r.status_code == 200).json()
    stored = next(p for p in ok(client.get("/api/lab/protocols")) if p["id"] == mine["id"])
    kept = stored["frozen"]["snapshot"]["partition_sha256"]
    assert kept == winner["frozen"]["snapshot"]["partition_sha256"]
    assert kept == service.file_sha256(dirs / "data" / "lab" / "partitions" / ("%s.parquet" % mine["id"]))


def test_a_temporary_left_behind_does_not_block_a_partition(dirs, tmp_path):
    source, target = tmp_path / "source.parquet", tmp_path / "p" / "one.parquet"
    pd.DataFrame({f: [1.0, 2.0] for f in ("open", "high", "low", "close", "volume")}
                 | {"time": [0, MIN]}).to_parquet(source, index=False)
    target.parent.mkdir()
    stale = target.with_suffix(".tmp")
    stale.write_bytes(b"of another writer")
    os.chmod(stale, 0o444)
    assert lab_data.write_partition(source, target, MIN)["rows"] == 1
    assert stale.read_bytes() == b"of another writer"


def test_two_writers_of_one_partition_do_not_collide(tmp_path, monkeypatch):
    source, target = tmp_path / "source.parquet", tmp_path / "one.parquet"
    pd.DataFrame({f: [1.0, 2.0] for f in ("open", "high", "low", "close", "volume")}
                 | {"time": [0, MIN]}).to_parquet(source, index=False)
    original, entered, resume, first = os.replace, threading.Event(), threading.Event(), [True]

    def replace(a, b):
        if first and first.pop():
            entered.set()
            assert resume.wait(30)
        return original(a, b)

    monkeypatch.setattr(lab_data.os, "replace", replace)
    with ThreadPoolExecutor(2) as pool:
        one = pool.submit(lab_data.write_partition, source, target, 2 * MIN)
        assert entered.wait(10)
        two = pool.submit(lab_data.write_partition, source, target, 2 * MIN)
        assert two.result(30)["rows"] == 2
        resume.set()
        assert one.result(30)["rows"] == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["one.parquet", "source.parquet"]


def test_a_failed_write_leaves_no_temporary(tmp_path, monkeypatch):
    source, target = tmp_path / "source.parquet", tmp_path / "one.parquet"
    pd.DataFrame({f: [1.0, 2.0] for f in ("open", "high", "low", "close", "volume")}
                 | {"time": [0, MIN]}).to_parquet(source, index=False)

    def broken(a, b):
        raise OSError("disk")

    monkeypatch.setattr(lab_data.os, "replace", broken)
    with pytest.raises(OSError):
        lab_data.write_partition(source, target, 2 * MIN)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["source.parquet"]


@pytest.mark.parametrize("held_fraction, other_fraction", [(.2, .4), (.4, .2)], ids=["20-first", "40-first"])
def test_the_second_partition_of_one_market_ends_before_the_first_seal(client, dirs, monkeypatch, held_fraction,
                                                                       other_fraction):
    dataset = dataset_of(client, synthetic(days=80))
    one = lab_protocol(client, dataset, holdout_fraction=held_fraction)
    two = lab_protocol(client, dataset, holdout_fraction=other_fraction)
    other = lab_of(dirs)  # another connection
    with ThreadPoolExecutor(2) as pool:
        response, _ = overlapped(client, monkeypatch, pool, lab_data, "write_partition",
                                 lambda: lab_freeze(client, one["id"]),
                                 lambda: other.freeze(two["id"]) and
                                 client.get("/api/lab/protocols/%s/preview" % two["id"]))
    ok(response)
    with sqlite3.connect(dirs / "data" / "app.db") as db:
        order = [r for r in db.execute("SELECT protocol_id, final_start FROM lab_seals ORDER BY rowid")]
    (_, first_start), (second_id, _) = order
    assert partition_rows(dirs, second_id)["time"].max() < first_start


# ---- 4: answers that a seal overtook


def narrow_freeze(client, dirs, dataset, fraction=.5):
    protocol = lab_protocol(client, dataset, holdout_fraction=fraction)
    return lambda: lab_of(dirs).freeze(protocol["id"])


def from_elsewhere(freeze):
    """In a thread of its own, as another request: a seal made on the request's own thread would count as its own."""
    def run():
        worker = threading.Thread(target=freeze)
        worker.start()
        worker.join(30)
        assert not worker.is_alive()

    return run


def failing_spawn(monkeypatch, owner, before=lambda: None):
    def spawn(*args, **kwargs):
        from_elsewhere(before)()
        raise BadRequest("Percobaan gagal: %s" % MARK)

    monkeypatch.setattr(owner, "spawn", spawn)


@pytest.fixture
def two(client):
    dataset = dataset_of(client, synthetic(days=80))
    protocol = ok(lab_freeze(client, lab_protocol(client, dataset)["id"]))
    return dataset, protocol


def test_the_error_of_an_attempt_is_kept_while_its_data_is_open(client, monkeypatch, two):
    failing_spawn(monkeypatch, service)
    response = client.post("/api/lab/protocols/%s/attempts" % two[1]["id"], json={"idempotency_key": "k"})
    assert response.status_code == 400 and MARK in response.text


def test_the_error_of_an_attempt_is_dropped_when_a_freeze_overtakes_it(client, dirs, monkeypatch, two):
    dataset, protocol = two
    failing_spawn(monkeypatch, service, narrow_freeze(client, dirs, dataset))
    response = client.post("/api/lab/protocols/%s/attempts" % protocol["id"], json={"idempotency_key": "k"})
    assert response.status_code == 409 and MARK not in response.text, response.text


@pytest.mark.parametrize("study", ["factors", "robustness", "portfolios"])
def test_the_error_of_a_study_is_dropped_when_a_freeze_overtakes_it(client, dirs, monkeypatch, two, study):
    dataset, protocol = two
    body = {"idempotency_key": "s"}
    if study == "factors":
        body["protocol_id"] = protocol["id"]
    elif study == "robustness":
        body["attempt_id"] = attempt(client, protocol)["attempt"]["id"]
    else:
        euro = dataset_of(client, synthetic(days=80, seed=9), "EURUSD")
        other = ok(lab_freeze(client, lab_protocol(client, euro)["id"]))
        body["protocol_ids"] = [protocol["id"], other["id"]]
    failing_spawn(monkeypatch, studies, narrow_freeze(client, dirs, dataset))
    response = client.post("/api/lab/%s" % study, json=body)
    assert response.status_code == 409 and MARK not in response.text, response.text


class during_render:
    """Runs `freeze` (another connection) while the first JSON body carrying the marker is being written."""

    def __init__(self, monkeypatch, freeze):
        self.finished = self.thread = None
        original = JSONResponse.render

        def render(response, content):
            if self.thread is None and MARK in json.dumps(content, default=str):
                self.thread = threading.Thread(target=freeze)
                self.thread.start()
                self.thread.join(2)
                self.finished = not self.thread.is_alive()
            return original(response, content)

        monkeypatch.setattr(JSONResponse, "render", render)

    def check(self, response):
        """The body was either written before the freeze could finish, or it does not carry the text."""
        assert self.thread is not None or MARK not in response.text
        if self.thread is not None:
            self.thread.join(30)
            assert not self.thread.is_alive(), "deadlock"
            assert not (self.finished and MARK in response.text), "a freeze finished while the text was still sent"


def planned(client, protocol, key="p1"):
    shown = ok(client.post("/api/lab/plans/preview", json={"protocol_ids": [protocol["id"]]}))
    body = {"protocol_ids": [protocol["id"]], "approval_digest": shown["approval_digest"]}
    return body, {"Idempotency-Key": key}


@pytest.mark.parametrize("route", ["submit-again", "run", "cancel"])
def test_a_plan_answer_is_not_overtaken(client, dirs, monkeypatch, two, route):
    dataset, protocol = two
    failing_spawn(monkeypatch, service)
    body, headers = planned(client, protocol)
    plan_id = ok(client.post("/api/lab/plans", json=body, headers=headers))["id"]
    if route != "run":
        assert MARK in client.post("/api/lab/plans/%s/run" % plan_id).text
    watch = during_render(monkeypatch, narrow_freeze(client, dirs, dataset))
    if route == "submit-again":
        response = client.post("/api/lab/plans", json=body, headers=headers)
    else:
        response = client.post("/api/lab/plans/%s/%s" % (plan_id, route))
    assert response.status_code in (200, 409), response.text
    watch.check(response)
    assert MARK not in client.get("/api/lab/plans/%s" % plan_id).text


def test_a_cancelled_job_answer_is_not_overtaken(client, dirs, monkeypatch, two):
    dataset, protocol = two
    failing_spawn(monkeypatch, service)
    job = client.post("/api/jobs", json={"kind": "lab", "request": {"protocol_id": protocol["id"],
                                                                    "idempotency_key": "j"}}).json()
    for _ in range(200):
        if client.get("/api/jobs/" + job["id"]).json()["status"] == "failed":
            break
        threading.Event().wait(.05)
    assert MARK in client.get("/api/jobs/" + job["id"]).text
    watch = during_render(monkeypatch, narrow_freeze(client, dirs, dataset))
    response = client.post("/api/jobs/%s/cancel" % job["id"])
    assert response.status_code in (200, 409), response.text
    watch.check(response)
    assert MARK not in client.get("/api/jobs/" + job["id"]).text


# ---- 5: the range of a run ends at the last minute it used

HOLD = """
def on_bar(ctx):
    if not ctx.position:
        c = float(ctx.closes[-1])
        ctx.buy(sl=c - 50.0, tp=c + 100000.0)
"""


def spike_text():
    """XAUUSD M1, weekdays 6-31 January 2025 (ends 31 Jan 20:59), 2000 until the price is 5000 on the 30th."""
    start, stop, jump = ms("2025-01-06 00:00"), ms("2025-01-31 21:00"), ms("2025-01-30 00:00")
    rows = []
    for t in range(start, stop, MIN):
        moment = datetime.fromtimestamp(t / 1000, timezone.utc)
        if moment.weekday() >= 5:
            continue
        price = 5000.0 if t >= jump else 2000.0
        rows.append((moment.strftime("%Y-%m-%d %H:%M"), price, price, price, price, 1))
    return csv(rows)


@pytest.fixture
def spike(client, dirs):
    write(dirs, "hold", HOLD)
    return dataset_of(client, spike_text())


def backtest(client, dataset, timeframe, **extra):
    return ok(client.post("/api/backtests", json=dict(dataset_id=dataset["id"], strategy="hold", timeframe=timeframe,
                                                      config={"contract_size": 1, "lots": 1, "leverage": 0},
                                                      **extra)))


def walk_forward(client, dataset, timeframe="H1", n_folds=2):
    return ok(client.post("/api/backtests/walk-forward", json=dict(dataset_id=dataset["id"], strategy="hold",
                                                                   timeframe=timeframe, n_folds=n_folds,
                                                                   config={"contract_size": 1, "lots": 1,
                                                                           "leverage": 0})))


def assert_run_closed(client, run_id, dataset, walk=False):
    listed = next(r for r in ok(client.get("/api/backtests")) if r["id"] == run_id)
    assert listed["sealed"] is True and listed["metrics"] is None, listed
    paths = ["/api/backtests/%s" % run_id]
    if walk:
        paths.append("/api/runs/%s/walk-forward.csv" % run_id)
    else:
        paths += ["/api/runs/%s/%s" % (run_id, name) for name in (
            "trades.csv", "equity.csv", "export.json", "report.html", "diagnosis", "diagnosis.csv", "replay-sl",
            "replay-sl.csv", "entry-exit", "findings")]
    for path in paths:
        response = client.get(path)
        assert response.status_code == 403, "%s: %s %s" % (path, response.status_code, response.text[:200])
    if walk:
        return
    for path, body in (("/api/runs/%s/validate" % run_id, {}), ("/api/runs/%s/entry-variants" % run_id, {}),
                       ("/api/research/cost-sensitivity", {"run_id": run_id}),
                       ("/api/experiments", {"run_id": run_id, "change": {"type": "param", "name": "x", "value": 1}})):
        response = client.post(path, json=body)
        assert response.status_code == 403, "%s: %s %s" % (path, response.status_code, response.text[:200])


def test_the_weekly_run_of_the_report_is_sealed_after_a_lab_freeze(client, spike):
    run = backtest(client, spike, "W1")
    assert run["end"] == 1737928800000 and run["last"] == 1738357140000
    assert run["metrics"]["net_profit"] == 3000.0
    protocol = ok(lab_freeze(client, lab_protocol(client, spike, holdout_fraction=.1)["id"]))
    assert protocol["frozen"]["plan"]["holdout_start"] == 1738188000000
    assert protocol["frozen"]["plan"]["seen_before"]["runs"] == [run["id"]]
    assert_run_closed(client, run["id"], spike)
    response = client.post("/api/portfolio/xray", json={"run_ids": [run["id"], run["id"] + "x"]})
    assert response.status_code in (403, 404)


def last_candle_seal(dirs, run, dataset):
    """A seal that starts after the open of the run's last candle and before its last minute."""
    last = ms("2025-01-31 20:59")
    start = run["end"] + 30 * MIN
    assert run["end"] < start <= last
    seal(dirs, start, dataset["end"])


@pytest.mark.parametrize("timeframe", ["W1", "D1", "H4", "H1"])
def test_every_surface_of_a_run_is_closed_by_a_seal_inside_its_last_candle(client, dirs, spike, timeframe):
    run, other = backtest(client, spike, timeframe), backtest(client, spike, timeframe, params={"b": 1})
    project = ok(client.post("/api/projects", json={"name": "p"}))["id"]
    ok(client.post("/api/projects/%s/items" % project, json={"kind": "run", "item_id": run["id"]}))
    job = client.post("/api/jobs", json={"kind": "backtest", "request": {
        "dataset_id": spike["id"], "strategy": "hold", "timeframe": timeframe}}).json()
    for _ in range(400):
        if client.get("/api/jobs/" + job["id"]).json()["status"] in ("succeeded", "failed"):
            break
        threading.Event().wait(.05)
    ok(client.get("/api/jobs/%s/result" % job["id"]))
    for path in ("export.json", "trades.csv"):
        assert client.get("/api/runs/%s/%s" % (run["id"], path)).status_code == 200
    last_candle_seal(dirs, run, spike)
    assert_run_closed(client, run["id"], spike)
    assert client.get("/api/jobs/%s/result" % job["id"]).status_code == 403
    assert client.post("/api/portfolio/xray", json={"run_ids": [run["id"], other["id"]]}).status_code == 403
    summary = ok(client.get("/api/projects/%s/summary" % project))
    assert summary["items"]["runs"][0]["sealed"] is True and summary["items"]["runs"][0]["metrics"] is None
    for name in ("export.json", "export.md"):
        assert "3000" not in client.get("/api/projects/%s/%s" % (project, name)).text


def test_a_run_that_ends_before_the_seal_stays_open(client, dirs, spike):
    run = backtest(client, spike, "H4", end=ms("2025-01-20 00:00"))
    seal(dirs, ms("2025-01-29 22:00"), spike["end"])
    ok(client.get("/api/backtests/" + run["id"]))
    ok(client.get("/api/runs/%s/export.json" % run["id"]))
    assert ok(client.get("/api/backtests"))[0]["metrics"] is not None


def forget_last(dirs, run_id, result_too, **summary_change):
    """The record as older code stored it: no `last` in the summary, maybe none anywhere."""
    with sqlite3.connect(dirs / "data" / "app.db") as db:
        summary, result = db.execute("SELECT summary, result FROM runs WHERE id=?", (run_id,)).fetchone()
        summary, result = json.loads(summary), json.loads(result)
        summary.pop("last", None)
        for key, value in summary_change.items():
            summary.pop(key) if value is None else summary.update({key: value})
        if result_too:
            result.pop("last", None)
            result.pop("effective_end", None)
        db.execute("UPDATE runs SET summary=?, result=? WHERE id=?", (json.dumps(summary), json.dumps(result), run_id))


@pytest.mark.parametrize("result_too", [False, True], ids=["last-in-record", "no-last-at-all"])
@pytest.mark.parametrize("timeframe", ["W1", "D1", "H4", "H1"])
def test_an_archive_without_last_is_closed_too(client, dirs, spike, timeframe, result_too):
    run = backtest(client, spike, timeframe)
    forget_last(dirs, run["id"], result_too)
    last_candle_seal(dirs, run, spike)
    assert_run_closed(client, run["id"], spike)


def test_an_archive_whose_range_cannot_be_told_is_refused(client, dirs, spike):
    run = backtest(client, spike, "H1", end=ms("2025-01-20 00:00"))
    forget_last(dirs, run["id"], True, timeframe=None)
    seal(dirs, ms("2025-01-29 22:00"), spike["end"])
    assert ok(client.get("/api/backtests"))[0]["metrics"] is None
    assert client.get("/api/backtests/" + run["id"]).status_code == 403


def test_an_archive_that_asked_for_an_earlier_end_stays_open(client, dirs, spike):
    run = backtest(client, spike, "W1", end=ms("2025-01-20 00:00"))
    forget_last(dirs, run["id"], True)
    seal(dirs, ms("2025-01-29 22:00"), spike["end"])
    ok(client.get("/api/backtests/" + run["id"]))


@pytest.mark.parametrize("archive", [False, True], ids=["new", "archive"])
@pytest.mark.parametrize("timeframe", ["H1", "W1"])
def test_a_walk_forward_is_closed_by_a_seal_inside_its_last_candle(client, dirs, spike, archive, timeframe):
    run = walk_forward(client, spike, timeframe, n_folds=1)
    assert run["end"] < run["last"]
    if archive:
        forget_last(dirs, run["id"], True)
    job = client.post("/api/jobs", json={"kind": "walk-forward", "request": {
        "dataset_id": spike["id"], "strategy": "hold", "timeframe": timeframe, "n_folds": 1}}).json()
    for _ in range(400):
        if client.get("/api/jobs/" + job["id"]).json()["status"] in ("succeeded", "failed"):
            break
        threading.Event().wait(.05)
    ok(client.get("/api/jobs/%s/result" % job["id"]))
    last_candle_seal(dirs, run, spike)
    assert_run_closed(client, run["id"], spike, walk=True)
    assert client.get("/api/jobs/%s/result" % job["id"]).status_code == 403


def test_contamination_lists_the_run_that_reaches_the_final_period(client, dirs, spike):
    run = backtest(client, spike, "W1")
    write(dirs, "tuned", "PARAMS = {'x': 1}\n" + HOLD)
    study = ok(client.post("/api/selection", json=dict(
        dataset_id=spike["id"], strategy="tuned", timeframe="H1", axes=[{"param": "x", "values": [1, 2]}],
        n_folds=2, final_fraction=.1, criteria={"min_test_trades": 1})))
    assert run["end"] < study["final_period"]["start"] <= run["last"]
    assert study["contamination"] == [run["id"]]


def test_a_study_ranking_is_closed_by_a_seal_inside_its_last_development_candle(client, dirs):
    from test_selection_api import ranked
    _, study = ranked(client, dirs)
    seal(dirs, study["development"]["end"] + 5 * MIN, study["final_period"]["end"])
    shown = ok(client.get("/api/selection/" + study["id"]))
    assert shown["ranking"] is None and shown["sealed"] is True


# ---- older notes of the audit


def test_a_freeze_and_a_selection_study_cannot_both_seal_the_same_period(client, dirs, monkeypatch):
    """D15: the overlap check of a new study and its insert are one step under the seal lock."""
    write(dirs, "tuned", "PARAMS = {'x': 1}\n" + HOLD)
    dataset = dataset_of(client, synthetic(days=80))
    protocol = lab_protocol(client, dataset)
    body = dict(dataset_id=dataset["id"], strategy="tuned", timeframe="H1", axes=[{"param": "x", "values": [1, 2]}],
                n_folds=2, final_fraction=.2, criteria={"min_test_trades": 1})
    with ThreadPoolExecutor(2) as pool:
        response, _ = overlapped_status(monkeypatch, pool, Store, "add_study",
                                        lambda: client.post("/api/selection", json=body),
                                        lambda: lab_freeze(client, protocol["id"]))
    study, freeze = response
    assert sorted((study.status_code, freeze.status_code)) == [200, 409], (study.text[:200], freeze.text[:200])
    assert len(Store(dirs / "data").seals("XAUUSD")) == 1


def overlapped_status(monkeypatch, pool, owner, name, request, other):
    """Both answers, with `request` held at `owner.name` while `other` is asked."""
    with held(monkeypatch, owner, name) as (entered, resume):
        one = pool.submit(request)
        assert entered.wait(10)
        two = pool.submit(other)
        try:
            two.result(timeout=2)
        except Exception as error:
            assert type(error).__name__ == "TimeoutError", error
        resume.set()
        return (one.result(30), two.result(30)), None


@pytest.mark.parametrize("missed", ["migrated", "migrated_from"])
def test_a_repeated_migration_writes_the_audit_it_missed(client, monkeypatch, missed):
    dataset = dataset_of(client, synthetic(days=80))
    parent = ok(lab_freeze(client, lab_protocol(client, dataset)["id"]))
    url = "/api/lab/protocols/%s/migrate" % parent["id"]
    original, failing = Ledger.audit, [True]

    def audit(self, protocol_id, action, detail=None):
        if action == missed and failing and failing.pop():
            raise BadRequest("disk")
        return original(self, protocol_id, action, detail)

    monkeypatch.setattr(Ledger, "audit", audit)
    monkeypatch.setattr(service, "code_sha256", lambda: "f" * 64)
    assert client.post(url).status_code == 400
    child = ok(client.post(url))
    ok(client.post(url))  # and only once
    of = lambda i, action: [r for r in ok(client.get("/api/lab/protocols/%s/audit" % i)) if r["action"] == action]
    assert len(of(parent["id"], "migrated")) == 1 and len(of(child["id"], "migrated_from")) == 1
    assert of(child["id"], "migrated_from")[0]["detail"] == child["lineage"]


# ---- found by the review of the fix


def test_a_seal_inside_the_last_bar_of_coarse_data_closes_the_run(client, dirs):
    """D1 base data: `last` is when the last bar OPENS; it holds the whole day."""
    write(dirs, "hold", HOLD)
    rows = [("2025-01-%02d 22:00" % day, 2000, 2000, 2000, 2000, 1) for day in (5, 6, 7, 8, 9, 12, 13, 14, 15, 16)]
    dataset = dataset_of(client, csv(rows))
    run = backtest(client, dataset, "D1")
    assert run["last"] == dataset["end"]
    seal(dirs, run["last"] + 12 * 60 * MIN, run["last"] + 48 * 60 * MIN)
    assert client.get("/api/backtests/" + run["id"]).status_code == 403


def test_a_study_whose_development_is_sealed_tells_nothing_of_it(client, dirs):
    from test_selection_api import ranked
    _, study = ranked(client, dirs)
    seal(dirs, study["development"]["start"], study["development"]["end"])
    url = "/api/selection/%s" % study["id"]
    for candidate in range(3):
        response = client.post(url + "/lock", json={"candidate": candidate})
        assert response.status_code == 403, response.text
    told = {r["action"]: r["detail"] for r in ok(client.get(url + "/audit"))}
    assert told["ranked"] == {} and told["created"]["symbol"] == "XAUUSD"


def test_a_locked_study_keeps_its_claim_and_figures_under_a_seal(client, dirs):
    from test_selection_api import ranked
    _, study = ranked(client, dirs)
    url = "/api/selection/%s" % study["id"]
    eligible = next(r["index"] for r in study["ranking"] if r["eligible"])
    ok(client.post(url + "/lock", json={"candidate": eligible}))
    seal(dirs, study["development"]["start"], study["development"]["end"])
    assert client.post(url + "/evaluate-final").status_code == 403
    assert ok(client.get(url))["locked"] is None
    told = {r["action"]: r["detail"] for r in ok(client.get(url + "/audit"))}
    assert told["locked"] == {}
    with Store(dirs / "data")._db() as db:
        assert db.execute("SELECT COUNT(*) FROM final_claims").fetchone()[0] == 0


def test_contamination_lists_a_run_of_the_same_market_under_another_name(client, dirs, spike):
    write(dirs, "tuned", "PARAMS = {'x': 1}\n" + HOLD)
    gold = dataset_of(client, spike_text(), "GOLD")
    run = backtest(client, gold, "H1")
    study = ok(client.post("/api/selection", json=dict(
        dataset_id=spike["id"], strategy="tuned", timeframe="H1", axes=[{"param": "x", "values": [1, 2]}],
        n_folds=2, final_fraction=.1, criteria={"min_test_trades": 1})))
    assert study["contamination"] == [run["id"]]
