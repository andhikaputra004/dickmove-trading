"""Four failures of Prove It Works on d2bc502 (Elli). Synthetic data only.

1 History before the start of a run (indicator warmup, ctx.tf, diagnosis) was read from inside a sealed period.
2 A coarse base bar that opens before a seal and reaches into it was accepted by the POST endpoints.
3 A Paper import into a sealed attempt answered duplicate or quarantined.
4 A study whose development data is sealed still named its final candidate."""
from datetime import datetime, timezone

import pytest

from app.storage import Store

from backtest_helpers import write
from helpers import csv, ms, upload
from paper_helpers import csv_bytes, walk
from test_audit_pascamerge import seal
from test_temuan_d65dbb6 import HOLD, paper_attempt, paper_stored, send
from test_lab_api import ok

MIN = 60_000
HOUR = 60 * MIN
CONFIG = {"contract_size": 1, "lots": 1, "leverage": 0}

# ---- 1: history before the start


SEAL = (ms("2025-01-08 00:00"), ms("2025-01-10 23:59"))
AFTER = ms("2025-01-13 00:00")

SMA = """
PARAMS = {}
def compute(data, params):
    return {"sma": data["close"].rolling(200, min_periods=1).mean()}
"""

PEEK = """
def on_bar(ctx):
    days = ctx.tf("D1")
    if not ctx.position and len(days.closes) and float(days.closes.max()) > 5000.0:
        c = float(ctx.closes[-1])
        ctx.buy(sl=c - 50.0, tp=c + 5.0)
"""

# trades whatever the history says, so that the derived reports have something to report
ALWAYS = """
def on_bar(ctx):
    ctx.tf("D1")
    if not ctx.position:
        c = float(ctx.closes[-1])
        ctx.buy(sl=c - 3.0, tp=c + 3.0)
"""


def wavy(inside, days=range(2, 25)):
    """XAUUSD M1 on weekdays of January 2025: the same everywhere but inside the sealed period, where it is `inside`."""
    rows = []
    for day in days:
        if datetime(2025, 1, day).weekday() >= 5:
            continue
        for minute in range(0, 24 * 60):
            t = ms("2025-01-%02d 00:00" % day) + minute * MIN
            price = inside if SEAL[0] <= t <= SEAL[1] else 2000.0 + (minute % 37) / 3.0
            rows.append((datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M"),
                         price, price + 1, price - 1, price, 1))
    return csv(rows)


@pytest.fixture
def pair(client, dirs):
    """Two datasets of one market that differ only inside the period that is about to be sealed."""
    write(dirs, "sma200", SMA, folder="indicators")
    write(dirs, "peek", PEEK)
    write(dirs, "always", ALWAYS)
    write(dirs, "hold", HOLD)
    return [ok(upload(client, wavy(inside), "XAUUSD")) for inside in (2000.0, 9000.0)]


def run(client, dataset, strategy, **extra):
    body = dict(dataset_id=dataset["id"], strategy=strategy, timeframe="M15", config=CONFIG, start=AFTER,
                end=ms("2025-01-17 00:00"))
    body.update(extra)
    return client.post("/api/backtests", json=body)


def told(result):
    return {key: result[key] for key in ("metrics", "trades", "equity", "start", "end")}


def test_an_indicator_after_a_seal_reads_nothing_of_it(client, dirs, pair):
    seal(dirs, *SEAL)
    answers = [ok(client.post("/api/indicators/sma200", json=dict(
        dataset_id=d["id"], timeframe="M15", start=AFTER, end=ms("2025-01-14 00:00")))) for d in pair]
    assert answers[0]["timestamps"] and answers[0] == answers[1]


@pytest.mark.parametrize("strategy", ["peek", "always"])
def test_a_higher_timeframe_after_a_seal_reads_nothing_of_it(client, dirs, pair, strategy):
    seal(dirs, *SEAL)
    a, b = (ok(run(client, d, strategy)) for d in pair)
    assert told(a) == told(b)
    assert (len(a["trades"]) > 0) == (strategy == "always")
    for stored in (a, b):
        ok(client.get("/api/backtests/" + stored["id"]))


@pytest.mark.parametrize("path", ["diagnosis", "findings", "entry-exit", "replay-sl"])
def test_a_report_of_a_run_after_a_seal_reads_nothing_of_it(client, dirs, pair, path):
    seal(dirs, *SEAL)
    a, b = (ok(run(client, d, "always")) for d in pair)
    answers = [client.get("/api/runs/%s/%s" % (r["id"], path)) for r in (a, b)]
    bodies = [ok(response) for response in answers]
    for body, stored in zip(bodies, (a, b)):
        body.pop("run_id", None)
        assert stored["id"] not in str(body.get("timing", ""))
    assert str(bodies[0]).replace(a["id"], "") == str(bodies[1]).replace(b["id"], "")


@pytest.mark.parametrize("strategy,extra", [("always", {}), ("peek", {})])
def test_a_run_made_before_the_seal_with_that_history_is_closed(client, dirs, pair, strategy, extra):
    made = ok(run(client, pair[1], strategy, **extra))
    seal(dirs, *SEAL)
    assert client.get("/api/backtests/" + made["id"]).status_code == 403
    listed = next(r for r in ok(client.get("/api/backtests")) if r["id"] == made["id"])
    assert listed["sealed"] is True and listed["metrics"] is None


def test_a_run_that_read_no_history_stays_open_but_its_look_back_does_not(client, dirs, pair):
    made = ok(run(client, pair[1], "hold"))
    seal(dirs, *SEAL)
    ok(client.get("/api/backtests/" + made["id"]))
    for path in ("diagnosis", "findings", "entry-exit"):
        response = client.get("/api/runs/%s/%s" % (made["id"], path))
        assert response.status_code == 403, "%s: %s" % (path, response.text[:200])


def test_a_walk_forward_after_a_seal_reads_nothing_of_it_and_stays_open(client, dirs, pair):
    seal(dirs, *SEAL)
    a, b = (ok(client.post("/api/backtests/walk-forward", json=dict(
        dataset_id=d["id"], strategy="peek", timeframe="M15", n_folds=2, config=CONFIG, start=AFTER,
        end=ms("2025-01-17 00:00")))) for d in pair)
    assert a["folds"] == b["folds"] and a["metrics"] == b["metrics"]
    ok(client.get("/api/backtests/" + b["id"]))


def test_a_job_result_computed_before_the_seal_with_that_history_is_refused(client, dirs, pair):
    import time
    job = ok_job(client, dict(kind="multi-timeframe", request=dict(
        dataset_id=pair[1]["id"], strategy="peek", timeframes=["M15"], config=CONFIG, start=AFTER,
        end=ms("2025-01-17 00:00"))))
    for _ in range(200):
        if client.get("/api/jobs/" + job).json()["status"] in ("done", "failed"):
            break
        time.sleep(.1)
    ok(client.get("/api/jobs/%s/result" % job))
    seal(dirs, *SEAL)
    assert client.get("/api/jobs/%s/result" % job).status_code == 403


def ok_job(client, body):
    response = client.post("/api/jobs", json=body)
    assert response.status_code == 202, response.text
    return response.json()["id"]


# ---- 2: a coarse base bar across the start of a seal


BAR = ms("2025-01-08 10:00")


@pytest.fixture
def coarse(client, dirs):
    """H1 base data with 7777 in the bar of 10:00; the seal starts at 10:30 on the same day."""
    write(dirs, "hold", HOLD)
    write(dirs, "last", "PARAMS = {}\ndef compute(data, params):\n    return {'close': data['close']}\n",
          folder="indicators")
    rows = []
    for t in range(ms("2025-01-06 00:00"), ms("2025-01-10 00:00"), HOUR):
        price = 7777 if t == BAR else 2000
        rows.append((datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M"),
                     price, price, price, price, 1))
    dataset = ok(upload(client, csv(rows), "XAUUSD"))
    seal(dirs, BAR + 30 * MIN, ms("2025-01-09 23:00"))
    return dataset


def stored_runs(client):
    return ok(client.get("/api/backtests"))


@pytest.mark.parametrize("end", [BAR, BAR + 30 * MIN - 1, None])
def test_a_backtest_never_takes_the_bar_that_crosses_into_the_seal(client, coarse, end):
    body = dict(dataset_id=coarse["id"], strategy="hold", timeframe="H1", config=CONFIG)
    if end is not None:
        body["end"] = end
    response = client.post("/api/backtests", json=body)
    assert response.status_code == 403, response.text[:300]
    assert "7777" not in response.text and stored_runs(client) == []
    body.update(n_folds=2)
    assert client.post("/api/backtests/walk-forward", json=body).status_code == 403
    assert stored_runs(client) == []


@pytest.mark.parametrize("extra", [{"end": BAR}, {"end": BAR + 30 * MIN - 1}, {"until": BAR + 30 * MIN - 1}])
def test_an_indicator_to_an_explicit_end_refuses_that_bar(client, coarse, extra):
    response = client.post("/api/indicators/last", json=dict(dataset_id=coarse["id"], timeframe="H1", **extra))
    assert response.status_code == 403 and "7777" not in response.text, response.text[:300]


def test_an_open_ended_indicator_stops_before_that_bar(client, coarse):
    answer = ok(client.post("/api/indicators/last", json=dict(dataset_id=coarse["id"], timeframe="H1")))
    assert answer["timestamps"][-1] == BAR - HOUR and 7777 not in answer["series"]["close"]


def test_the_bar_before_it_stays_readable(client, coarse):
    body = dict(dataset_id=coarse["id"], strategy="hold", timeframe="H1", config=CONFIG, end=BAR - HOUR)
    made = ok(client.post("/api/backtests", json=body))
    ok(client.get("/api/backtests/" + made["id"]))


def test_replay_does_not_step_onto_that_bar(client, coarse):
    response = client.get("/api/datasets/%s/replay/step" % coarse["id"],
                          params={"cursor": BAR - HOUR, "timeframe": "H1", "interval": "H1"})
    assert response.status_code == 403 and "7777" not in response.text, response.text[:300]


# ---- 3: a Paper import into a sealed attempt


def sealed_attempt(client, dirs):
    attempt_id, segment = paper_attempt(client)
    seal(dirs, ms("2025-02-11 12:00"), ms("2025-02-28 00:00"), "EURUSD")
    return attempt_id, segment


@pytest.mark.parametrize("which", ["same", "new", "broken"])
def test_an_import_into_a_sealed_attempt_is_refused_without_a_word_of_it(client, dirs, which):
    attempt_id, segment = sealed_attempt(client, dirs)
    before = paper_stored(dirs, attempt_id)
    data = {"same": segment, "new": csv_bytes(walk("2025-02-03T00:00", minutes=60)), "broken": b"nope"}[which]
    response = send(client, attempt_id, data)
    assert response.status_code == 403, response.text[:300]
    assert set(response.json()) == {"detail"} and "sudah disegel." not in response.text
    assert paper_stored(dirs, attempt_id) == before


def test_a_duplicate_is_not_confirmed_when_a_seal_arrives_after_the_first_look(client, dirs, monkeypatch):
    attempt_id, segment = paper_attempt(client)
    original, once = Store.seals, [True]

    def seals(self, symbol):
        out = original(self, symbol)
        if once and once.pop():
            seal(dirs, ms("2025-02-11 00:00"), ms("2025-02-28 00:00"), "EURUSD")
        return out

    monkeypatch.setattr(Store, "seals", seals)
    response = send(client, attempt_id, segment)
    assert response.status_code in (403, 409) and "sha256" not in response.text, response.text[:300]


def test_an_open_attempt_still_answers_duplicate(client, dirs):
    attempt_id, segment = paper_attempt(client)
    assert ok(send(client, attempt_id, segment))["status"] == "duplicate"


# ---- 4: a study whose development data is sealed


def test_no_surface_names_the_final_candidate_of_a_sealed_development(client, dirs):
    from test_selection_api import ranked
    _, study = ranked(client, dirs)
    url = "/api/selection/%s" % study["id"]
    project = ok(client.post("/api/projects", json={"name": "p"}))["id"]
    ok(client.post("/api/projects/%s/items" % project, json={"kind": "selection_study", "item_id": study["id"]}))
    eligible = next(r["index"] for r in study["ranking"] if r["eligible"])
    ok(client.post(url + "/lock", json={"candidate": eligible}))
    done = ok(client.post(url + "/evaluate-final"))
    assert done["final"]["candidate"] == eligible and done["final"]["params"]
    seal(dirs, study["development"]["start"], study["development"]["end"])
    listed = next(s for s in ok(client.get("/api/selection")) if s["id"] == study["id"])
    summary = ok(client.get("/api/projects/%s/summary" % project))["items"]["selection_studies"][0]
    exported = ok(client.get("/api/projects/%s/export.json" % project))
    for view in (ok(client.get(url)), listed, summary, exported["summary"]["items"]["selection_studies"][0]):
        assert view["locked"] is None
        assert view["final"]["candidate"] is None and view["final"]["params"] is None, view["final"]
        for key in ("metrics", "expectancy", "run_id"):  # its run is closed; its figures are the same figures
            assert view["final"].get(key) is None, (key, view["final"])
    assert "exp=–" in client.get("/api/projects/%s/export.md" % project).text
    markdown = client.get("/api/projects/%s/export.md" % project)
    assert markdown.status_code == 200 and "cand #" not in markdown.text


# ---- found by the review of this fix


def test_the_final_run_of_a_sealed_development_does_not_name_its_candidate(client, dirs):
    from test_selection_api import ranked
    _, study = ranked(client, dirs)
    url = "/api/selection/%s" % study["id"]
    eligible = next(r["index"] for r in study["ranking"] if r["eligible"])
    ok(client.post(url + "/lock", json={"candidate": eligible}))
    run_id = ok(client.post(url + "/evaluate-final"))["final"]["run_id"]
    ok(client.get("/api/backtests/" + run_id))
    seal(dirs, study["development"]["start"], study["development"]["end"])
    assert client.get("/api/backtests/" + run_id).status_code == 403
    listed = next(r for r in ok(client.get("/api/backtests")) if r["id"] == run_id)
    assert listed["sealed"] is True and listed["params"] == {}


TUNED_PEEK = """
PARAMS = {'x': 1}
def on_bar(ctx):
    ctx.tf("H4")
    if not ctx.position:
        c = float(ctx.closes[-1])
        ctx.buy(sl=c - 3.0, tp=c + 3.0)
"""


def test_a_study_that_looked_back_is_closed_by_a_seal_over_that_history(client, dirs):
    write(dirs, "tuned", TUNED_PEEK)
    dataset = ok(upload(client, wavy(2000.0), "XAUUSD"))
    start = ms("2025-01-09 00:00")
    study = ok(client.post("/api/selection", json=dict(
        dataset_id=dataset["id"], strategy="tuned", timeframe="M15", start=start, axes=[{"param": "x", "values": [1, 2]}],
        n_folds=2, final_fraction=.2, criteria={"min_test_trades": 1})))
    url = "/api/selection/%s" % study["id"]
    assert ok(client.post(url + "/run"))["ranking"]
    seal(dirs, ms("2025-01-02 00:00"), start - 1)
    shown = ok(client.get(url))
    assert shown["ranking"] is None and shown["sealed"] is True
    assert client.post(url + "/lock", json={"candidate": 0}).status_code == 403


def test_an_experiment_job_is_refused_when_its_variant_looked_into_a_seal(client, dirs, pair):
    import time
    write(dirs, "maybe", """
PARAMS = {"peek": 0}
def on_bar(ctx):
    if ctx.params["peek"]:
        ctx.tf("D1")
    if not ctx.position:
        c = float(ctx.closes[-1])
        ctx.buy(sl=c - 3.0, tp=c + 3.0)
""")
    base = ok(run(client, pair[1], "maybe"))
    job = ok_job(client, dict(kind="experiment", request=dict(
        run_id=base["id"], hypothesis="h", change={"type": "param", "name": "peek",
                                                   "value": 1})))
    for _ in range(200):
        if client.get("/api/jobs/" + job).json()["status"] in ("done", "failed"):
            break
        time.sleep(.1)
    ok(client.get("/api/jobs/%s/result" % job))
    seal(dirs, *SEAL)
    assert client.get("/api/jobs/%s/result" % job).status_code == 403


@pytest.mark.parametrize("step,bars", [(24 * HOUR, 910), (4 * HOUR, 900)])
def test_a_study_on_coarse_data_can_still_run_beside_its_own_seal(client, dirs, step, bars):
    write(dirs, "tuned", "PARAMS = {'x': 1}\n" + HOLD)
    rows, t = [], ms("2023-01-02 00:00" if step == 24 * HOUR else "2023-01-02 22:00")
    while len(rows) < bars:
        if datetime.fromtimestamp(t / 1000, timezone.utc).weekday() < 5:
            price = 2000 + len(rows) % 11
            rows.append((datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M"),
                         price, price + 1, price - 1, price, 1))
        t += step
    dataset = ok(upload(client, csv(rows), "XAUUSD"))
    study = ok(client.post("/api/selection", json=dict(
        dataset_id=dataset["id"], strategy="tuned", timeframe="D1", axes=[{"param": "x", "values": [1, 2]}],
        n_folds=2, final_fraction=.2, criteria={"min_test_trades": 1})))
    assert ok(client.post("/api/selection/%s/run" % study["id"]))["status"] == "ranked"


def test_a_seal_older_than_the_data_closes_no_old_run(client, dirs, pair):
    made = ok(run(client, pair[0], "peek"))
    from test_temuan_d65dbb6 import forget_last
    forget_last(dirs, made["id"], True, history_from=None)
    seal(dirs, ms("2020-01-01 00:00"), ms("2020-02-01 00:00"))
    ok(client.get("/api/backtests/" + made["id"]))
    ok(client.get("/api/runs/%s/diagnosis" % made["id"]))


def test_a_job_on_the_final_run_is_refused_once_its_development_is_sealed(client, dirs):
    import time
    from test_selection_api import ranked
    _, study = ranked(client, dirs)
    url = "/api/selection/%s" % study["id"]
    eligible = next(r["index"] for r in study["ranking"] if r["eligible"])
    ok(client.post(url + "/lock", json={"candidate": eligible}))
    run_id = ok(client.post(url + "/evaluate-final"))["final"]["run_id"]
    job = ok_job(client, dict(kind="cost-sensitivity", request=dict(run_id=run_id, multipliers=[0, 1])))
    for _ in range(200):
        if client.get("/api/jobs/" + job).json()["status"] in ("done", "failed"):
            break
        time.sleep(.1)
    ok(client.get("/api/jobs/%s/result" % job))
    seal(dirs, study["development"]["start"], study["development"]["end"])
    assert client.get("/api/jobs/%s/result" % job).status_code == 403
