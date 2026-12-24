"""The seal invariants, asked of every surface at once (docs/quant-lab/kontrak-segel.md). Synthetic data only.

1 Every /api route is either probed here or listed in EXEMPT with the reason it holds no market data.
2 Two markets that differ only inside a sealed period answer every probe the same, or refuse it.
3 What GET refuses, POST refuses too, on M1 and on coarse H1, H4 and D1 data.
4 Every writer of a seal waits for the one lock, also against another process, and leaves nothing behind.

A new route fails part 1 until it gets a probe. A probe is executed, so "covered" is never only a claim."""
import json
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import storage
from app.lab import data as lab_data, service
from app.main import create_app
from app.storage import Store

SERVER = Path(__file__).resolve().parents[1]
MIN = 60_000
HOUR = 60 * MIN
DAY = 24 * HOUR


def ms(text):
    return int(datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp() * 1000)


def csv_text(times, o, h, l, c, volume=None):
    stamps = pd.to_datetime(times, unit="ms").strftime("%Y-%m-%d %H:%M")
    lines = ["time,open,high,low,close,volume"]
    volume = np.full(len(times), 10) if volume is None else volume
    lines += ["%s,%.2f,%.2f,%.2f,%.2f,%d" % row for row in zip(stamps, o, h, l, c, volume)]
    return "\n".join(lines) + "\n"


def ok(response):
    assert response.status_code in (200, 202), "%s %s" % (response.status_code, response.text[:400])
    return response.json()


def upload(client, text, symbol):
    return ok(client.post("/api/datasets", data={"symbol": symbol}, files={"file": ("d.csv", text, "text/csv")}))


def add_seal(dirs, start, end, symbol="XAUUSD", name="probe"):
    """A holdout made by somebody else, written the way the Lab writes one."""
    with Store(dirs / "data")._db() as db:
        db.execute("INSERT INTO lab_seals VALUES (?,?,?,?)", (name, symbol, start, end))


def new_world(root):
    for name in ("data", "strategies", "indicators"):
        (root / name).mkdir(parents=True)
    for name, text in STRATEGIES.items():
        (root / "strategies" / ("%s.py" % name)).write_text(text)
    (root / "indicators" / "sma200.py").write_text(SMA)
    app = create_app(root / "data", root / "strategies", root / "indicators", script_timeout=60)
    return TestClient(app)


STRATEGIES = {
    "hold": "def on_bar(ctx):\n    if not ctx.position:\n        ctx.buy(sl=1.0)\n",
    # trades only when the history it was given holds a sealed price
    "peek": """
def on_bar(ctx):
    days = ctx.tf("D1")
    if not ctx.position and len(days.closes) and float(days.closes.max()) > 5000.0:
        c = float(ctx.closes[-1])
        ctx.buy(sl=c - 50.0, tp=c + 5.0)
""",
    "diag": """
PARAMS = {"every": 7}

def on_bar(ctx):
    ctx.tf("D1")
    if not ctx.position and ctx.index % ctx.params["every"] == 0:
        c = float(ctx.closes[-1])
        ctx.buy(sl=c - 3.0, tp=c + 3.0)
""",
    # "diag" without ctx.tf: its final run reads the final period only, so only the choice itself closes it
    "plain": """
PARAMS = {"every": 7}

def on_bar(ctx):
    if not ctx.position and ctx.index % ctx.params["every"] == 0:
        c = float(ctx.closes[-1])
        ctx.buy(sl=c - 3.0, tp=c + 3.0)
""",
}

SMA = """
PARAMS = {}
def compute(data, params):
    return {"sma": data["close"].rolling(200, min_periods=1).mean()}
"""

# ---- the two markets

SEAL = (ms("2024-01-29 00:00"), ms("2024-02-02 23:59"))
AFTER = ms("2024-02-05 12:00")
AFTER_END = ms("2024-02-09 00:00")
BEFORE_END = ms("2024-01-26 00:00")
LAB_SYMBOLS = ("XAGUSD", "XZNUSD")
# one bad tick in the open and one behind the seal: the import report lists such a bar with its prices
SPIKES = (ms("2024-01-23 12:00"), ms("2024-01-30 12:00"))
PAPER_SEAL = (ms("2025-02-11 12:00"), ms("2025-02-11 18:00"))


def market(shift, seed=5, days=45):
    """Weekday M1 from 8 January 2024, the same in both worlds except `shift` inside SEAL."""
    rng = np.random.default_rng(seed)
    times = ms("2024-01-07 23:00") + MIN * np.arange(days * 1440)
    local = pd.DatetimeIndex(times.astype("datetime64[ms]")).tz_localize("UTC").tz_convert("America/New_York")
    closed = (local.dayofweek == 5) | ((local.dayofweek == 4) & (local.hour >= 17)) \
        | ((local.dayofweek == 6) & (local.hour < 17))
    times = times[~closed]
    n = len(times)
    close = 2000 + 25 * np.sin(np.arange(n) / 1500) + np.cumsum(rng.normal(0, 0.25, n))
    opened = np.r_[close[0], close[:-1]]
    high = np.maximum(opened, close) + rng.uniform(0, 0.3, n)
    low = np.minimum(opened, close) - rng.uniform(0, 0.3, n)
    inside = np.where((times >= SEAL[0]) & (times <= SEAL[1]), shift, 0.0)
    opened, high, low, close = (values + inside for values in (opened, high, low, close))
    volume = np.full(len(times), 10)
    for spike in SPIKES:  # wide, back at its open, on thin volume, between calm neighbours
        at = int(np.searchsorted(times, spike))
        close[at] = opened[at]
        opened[at + 1] = close[at]
        high[at], low[at], volume[at] = opened[at] * 1.2, opened[at] - 0.1, 1
        high[at + 1], low[at + 1] = max(high[at + 1], opened[at + 1]), min(low[at + 1], opened[at + 1])
    return csv_text(times, opened, high, low, close, volume)


def paper_segment(shift, start="2025-02-11 00:00", minutes=1560):
    rng = np.random.default_rng(7)
    times = ms(start) + MIN * np.arange(minutes)
    close = 110_000 + np.cumsum(rng.integers(-9, 10, minutes))
    opened = np.r_[110_000, close[:-1]]
    high, low = np.maximum(opened, close) + 3, np.minimum(opened, close) - 3
    inside = np.where((times >= PAPER_SEAL[0]) & (times <= PAPER_SEAL[1]), shift, 0)
    lines = ["time,bid_open,bid_high,bid_low,bid_close,ask_open,ask_high,ask_low,ask_close"]
    for t, *bid, add in zip(times, opened, high, low, close, inside):
        stamp = datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        ticks = [v + add for v in bid]
        lines.append(stamp + "," + ",".join("%.5f" % (v / 100_000) for v in ticks + [v + 8 for v in ticks]))
    return ("\n".join(lines) + "\n").encode()


def paper_attempt(client, segment=None, window=("2025-02-01 00:00", "2025-03-01 00:00")):
    draft = {"family": "sintetis", "hypothesis": "BOS menambah ekuitas bersih",
             "window": {"start_ms": ms(window[0]), "end_ms": ms(window[1])},
             "costs": {"slippage_ticks": 1, "commission_micro_per_1000": 50_000},
             "account": {"capital": 10_000, "units": 1000},
             "feed": {"source": "fixture sintetis", "rights": "buatan sendiri"}}
    made = ok(client.post("/api/paper/protocols/freeze", json=draft))
    attempt = ok(client.post("/api/paper/attempts", json={"protocol_id": made["protocol_id"]}))["attempt_id"]
    if segment is not None:
        ok(send_segment(client, attempt, segment))
    return attempt


def send_segment(client, attempt, segment):
    return client.post("/api/paper/attempts/%s/segments" % attempt, files={"file": ("s.csv", segment, "text/csv")})


def lab_draft(dataset, **change):
    out = {"name": "sweep", "hypothesis": "Menunggu BOS menambah hasil harian.", "dataset_id": dataset,
           "account": {"contract_size": 1, "lots": 1}, "tick": 0.01, "costs": {"spread": 0.2, "slippage": 0.05},
           "folds": {"n_folds": 2}, "criteria": {"replicates": 300, "min_fills": 1}}
    out.update(change)
    return out


def finished(client, kind, request):
    job = ok(client.post("/api/jobs", json={"kind": kind, "request": request}))["id"]
    for _ in range(1200):
        state = client.get("/api/jobs/" + job).json()["status"]
        if state not in ("queued", "running"):
            assert state == "succeeded", (kind, client.get("/api/jobs/" + job).json())
            return job
        time.sleep(.05)
    raise AssertionError("job %s did not finish" % kind)


def build(client, shift):
    """Everything a person could have made before anybody sealed the period. Returns the names of it."""
    w = {}
    gold = upload(client, market(shift), "XAUUSD")["id"]
    # the Lab has its own markets: its holdout must not be what closes a probe on XAUUSD
    silver, zinc = (upload(client, market(shift, seed=seed), symbol)["id"] for seed, symbol in zip((5, 9), LAB_SYMBOLS))
    w["ds"] = gold
    w["upload"] = market(shift)
    w["project"] = ok(client.post("/api/projects", json={"name": "p"}))["id"]
    body = dict(dataset_id=gold, strategy="diag", timeframe="M15", config={"contract_size": 1, "lots": 1,
                                                                             "leverage": 0})
    w["request"] = body
    w["run"] = ok(client.post("/api/backtests", json=body))["id"]
    w["run2"] = ok(client.post("/api/backtests", json=dict(body, params={"every": 11})))["id"]
    w["clean"] = ok(client.post("/api/backtests", json=dict(body, end=BEFORE_END)))["id"]
    w["logged"] = ok(client.post("/api/backtests", json=dict(
        dataset_id=gold, strategy="mtf_trend_pullback", timeframe="M15", decision_log=True)))["id"]
    # after the sealed period, without ctx.tf: open itself, closed to whatever reads the bars before its entries
    w["later"] = ok(client.post("/api/backtests", json=dict(body, strategy="plain", start=AFTER, end=AFTER_END)))["id"]
    w["job_variants"] = finished(client, "entry-variants", {"run_id": w["later"]})
    w["wf"] = ok(client.post("/api/backtests/walk-forward", json=dict(body, n_folds=2)))["id"]
    w["experiment"] = ok(client.post("/api/experiments", json={
        "run_id": w["run"], "change": {"type": "param", "name": "every", "value": 9}}))["id"]
    w["job_sweep"] = finished(client, "sweep", dict(body, axes=[{"param": "every", "values": [7, 9]}], study_id="s1"))
    w["job_run"] = finished(client, "backtest", body)

    study = ok(client.post("/api/selection", json=dict(
        body, strategy="plain", axes=[{"param": "every", "values": [7, 9]}], n_folds=2, final_fraction=.2,
        criteria={"min_test_trades": 1})))["id"]
    ranking = ok(client.post("/api/selection/%s/run" % study))["ranking"]
    ok(client.post("/api/selection/%s/lock" % study,
                   json={"candidate": next(r["index"] for r in ranking if r["eligible"])}))
    w["study"] = study
    w["final_run"] = ok(client.post("/api/selection/%s/evaluate-final" % study))["final"]["run_id"]
    w["job_final"] = finished(client, "cost-sensitivity", {"run_id": w["final_run"], "multipliers": [1]})
    for kind, item in (("run", w["run"]), ("experiment", w["experiment"]), ("selection_study", study)):
        ok(client.post("/api/projects/%s/items" % w["project"], json={"kind": kind, "item_id": item}))

    # three more studies, stopped before each step, each on its own market (one open seal per symbol)
    for name, symbol in (("created", "XCUUSD"), ("ranked", "XPTUSD"), ("locked", "XPDUSD")):
        other = upload(client, market(shift), symbol)["id"]
        made = ok(client.post("/api/selection", json=dict(
            body, dataset_id=other, axes=[{"param": "every", "values": [7, 9]}], n_folds=2, final_fraction=.2,
            criteria={"min_test_trades": 1})))["id"]
        if name != "created":
            ranking = ok(client.post("/api/selection/%s/run" % made))["ranking"]
        if name == "locked":
            ok(client.post("/api/selection/%s/lock" % made,
                           json={"candidate": next(r["index"] for r in ranking if r["eligible"])}))
        w["study_" + name] = made

    protocols = []
    for dataset in (silver, zinc):
        made = ok(client.post("/api/lab/protocols", json=lab_draft(dataset)))["id"]
        ok(client.post("/api/lab/protocols/%s/freeze" % made))
        protocols.append(made)
    w["protocol"], w["protocol2"] = protocols
    w["loose"] = ok(client.post("/api/lab/protocols", json=lab_draft(silver, rule={"wait_bars": 6})))["id"]
    w["attempt"] = ok(client.post("/api/lab/protocols/%s/attempts" % w["protocol"],
                                  json={"idempotency_key": "a1"}))["attempt"]["id"]
    ok(client.post("/api/lab/protocols/%s/attempts" % w["protocol2"], json={"idempotency_key": "a2"}))
    w["factors"] = ok(client.post("/api/lab/factors", json={
        "protocol_id": w["protocol"], "replicates": 300, "idempotency_key": "f1"}))["study"]["id"]
    ok(client.post("/api/lab/robustness", json={"attempt_id": w["attempt"], "replicates": 300,
                                                 "idempotency_key": "r1"}))
    w["plan_body"] = {"protocol_ids": [w["protocol"]]}
    digest = ok(client.post("/api/lab/plans/preview", json=w["plan_body"]))["approval_digest"]
    w["digest"] = digest
    w["plan"] = ok(client.post("/api/lab/plans", json=dict(w["plan_body"], approval_digest=digest),
                               headers={"Idempotency-Key": "plan-1"}))["id"]
    ok(client.post("/api/lab/plans/%s/run" % w["plan"]))
    other_body = {"protocol_ids": [w["protocol2"]]}
    other_digest = ok(client.post("/api/lab/plans/preview", json=other_body))["approval_digest"]
    w["plan_waiting"] = ok(client.post("/api/lab/plans", json=dict(other_body, approval_digest=other_digest),
                                       headers={"Idempotency-Key": "plan-2"}))["id"]
    catalog = ok(client.get("/api/lab/evidence", params={"protocol_id": w["protocol"]}))
    w["evidence_id"] = catalog[0]["id"]
    w["draft"] = ok(client.post("/api/lab/drafts", json={
        "parent_id": w["protocol"], "intent": "shorter_wait", "evidence_ids": [w["evidence_id"]]}))["id"]

    w["paper"] = paper_attempt(client, paper_segment(shift * 10))
    w["paper_new"] = paper_attempt(client, window=("2025-02-01 00:00", "2025-03-02 00:00"))
    w["segment"] = paper_segment(shift * 10)
    return w


# ---- 1 and 2: the probes. (route, case, expected status, request)

def get(path, **params):
    return lambda c, w: c.get(path.format(**w), params=params or None)


def post(path, make=lambda w: None, **headers):
    return lambda c, w: c.post(path.format(**w), json=make(w), headers=headers or None)


def later(w, **change):
    return dict(w["request"], start=AFTER, end=AFTER_END, **change)


def indicator(**change):
    return lambda w: dict(dataset_id=w["ds"], timeframe="M15", **change)


P = "/api/lab/protocols/{protocol}"
PROBES = []


def probe(method, route, case, status, send):
    PROBES.append((method, route, case, status, send))


# the import report
probe("GET", "/api/datasets", "list", 200, get("/api/datasets"))
# candles and replay
for tf in ("M1", "H4", "D1", "W1"):
    probe("GET", "/api/datasets/{dataset_id}/candles", tf, 200,
          get("/api/datasets/{ds}/candles", timeframe=tf, limit=50000))
probe("GET", "/api/datasets/{dataset_id}/replay/step", "before the seal", 200,
      get("/api/datasets/{ds}/replay/step", cursor=BEFORE_END, timeframe="M15", interval="M15"))
probe("GET", "/api/datasets/{dataset_id}/replay/step", "into the seal", 403,
      get("/api/datasets/{ds}/replay/step", cursor=SEAL[0], timeframe="M15", interval="M15"))

# indicators: open, explicit, and after the seal (warmup)
I = "/api/indicators/{name}"
probe("POST", I, "open", 200, post("/api/indicators/sma200", indicator()))
probe("POST", I, "explicit before", 200, post("/api/indicators/sma200", indicator(end=BEFORE_END)))
probe("POST", I, "explicit over", 403, post("/api/indicators/sma200", indicator(end=AFTER_END)))
probe("POST", I, "after the seal", 200, post("/api/indicators/sma200", indicator(start=AFTER, end=AFTER_END)))
probe("POST", I, "open after the seal", 200, post("/api/indicators/sma200", indicator(start=AFTER)))

# computations
B = "/api/backtests"
probe("POST", B, "over the seal", 403, post(B, lambda w: w["request"]))
probe("POST", B, "before the seal", 200, post(B, lambda w: dict(w["request"], end=BEFORE_END)))
probe("POST", B, "ctx.tf after the seal", 200, post(B, lambda w: later(w, strategy="peek")))
probe("POST", B, "W1 after the seal", 200, post(B, lambda w: dict(later(w, strategy="hold", timeframe="W1"), end=None)))
probe("POST", B + "/walk-forward", "after the seal", 200,
      post(B + "/walk-forward", lambda w: later(w, strategy="peek", n_folds=2)))
probe("POST", B + "/walk-forward", "over the seal", 403, post(B + "/walk-forward", lambda w: dict(w["request"], n_folds=2)))
axes = [{"param": "every", "values": [7, 9]}]
probe("POST", B + "/sweep", "after the seal", 200, post(B + "/sweep", lambda w: later(w, axes=axes, study_id="s2")))
probe("POST", B + "/sweep", "over the seal", 403, post(B + "/sweep", lambda w: dict(w["request"], axes=axes, study_id="s3")))


def several(w, **change):
    out = dict(w["request"], timeframes=["M15", "H1"], **change)
    del out["timeframe"]
    return out


probe("POST", B + "/multi-timeframe", "after the seal", 200,
      post(B + "/multi-timeframe", lambda w: several(w, start=AFTER, end=AFTER_END)))
probe("POST", B + "/multi-timeframe", "over the seal", 403, post(B + "/multi-timeframe", several))

# stored runs made over the sealed data
probe("GET", B, "list", 200, get(B))
probe("GET", B + "/{run_id}", "over", 403, get(B + "/{run}"))
probe("GET", B + "/{run_id}", "walk-forward", 403, get(B + "/{wf}"))
probe("GET", B + "/{run_id}", "final run", 403, get(B + "/{final_run}"))
probe("GET", B + "/{run_id}", "made before the seal period", 200, get(B + "/{clean}"))
for name in ("diagnosis", "diagnosis.csv", "entry-exit", "equity.csv", "export.json", "findings", "replay-sl",
             "replay-sl.csv", "report.html", "trades.csv"):
    probe("GET", "/api/runs/{run_id}/" + name, "over", 403, get("/api/runs/{run}/" + name))
    probe("GET", "/api/runs/{run_id}/" + name, "final run", 403, get("/api/runs/{final_run}/" + name))
for name in ("decisions", "decisions/summary"):
    probe("GET", "/api/runs/{run_id}/" + name, "over", 403, get("/api/runs/{logged}/" + name))
probe("GET", "/api/runs/{run_id}/walk-forward.csv", "over", 403, get("/api/runs/{wf}/walk-forward.csv"))
probe("POST", "/api/runs/{run_id}/validate", "over", 403, post("/api/runs/{run}/validate", lambda w: {}))
probe("POST", "/api/runs/{run_id}/entry-variants", "over", 403,
      post("/api/runs/{run}/entry-variants", lambda w: {"run_id": w["run"]}))
probe("POST", "/api/research/cost-sensitivity", "over", 403,
      post("/api/research/cost-sensitivity", lambda w: {"run_id": w["run"], "multipliers": [1]}))
probe("POST", "/api/portfolio/xray", "over", 403,
      post("/api/portfolio/xray", lambda w: {"run_ids": [w["run"], w["run2"]]}))
probe("GET", "/api/experiments", "list", 200, get("/api/experiments"))
probe("GET", "/api/experiments/{experiment_id}", "over", 403, get("/api/experiments/{experiment}"))
probe("POST", "/api/experiments", "over", 403, post("/api/experiments", lambda w: {
    "run_id": w["run"], "change": {"type": "param", "name": "every", "value": 13}}))

probe("GET", B + "/{run_id}", "after the seal, read no history", 200, get(B + "/{later}"))
for name in ("diagnosis", "diagnosis.csv", "entry-exit", "findings"):
    probe("GET", "/api/runs/{run_id}/" + name, "looks back into it", 403, get("/api/runs/{later}/" + name))
probe("POST", "/api/runs/{run_id}/entry-variants", "looks back into it", 403,
      post("/api/runs/{later}/entry-variants", lambda w: {"run_id": w["later"]}))
probe("GET", "/api/jobs/{job_id}/result", "looks back into it", 403, get("/api/jobs/{job_variants}/result"))

# jobs that finished before the seal
probe("GET", "/api/jobs", "list", 200, get("/api/jobs"))
probe("GET", "/api/jobs/{job_id}", "status", 200, get("/api/jobs/{job_sweep}"))
for job in ("job_sweep", "job_run", "job_final"):
    probe("GET", "/api/jobs/{job_id}/result", job, 403, get("/api/jobs/{%s}/result" % job))
probe("POST", "/api/jobs/{job_id}/cancel", "done", 200, post("/api/jobs/{job_run}/cancel"))
probe("POST", "/api/jobs", "over the seal", 202, post("/api/jobs", lambda w: {"kind": "backtest",
                                                                           "request": w["request"]}))

# projects carry summaries of runs and studies
PR = "/api/projects"
probe("GET", PR, "list", 200, get(PR))
for name in ("", "/summary", "/export.json", "/export.md"):
    probe("GET", PR + "/{project_id}" + name, "sealed items", 200, get(PR + "/{project}" + name))

# selection study made before the seal, over its development data
S = "/api/selection"
probe("GET", S, "list", 200, get(S))
probe("GET", S + "/{study_id}", "development sealed", 200, get(S + "/{study}"))
probe("GET", S + "/{study_id}/audit", "development sealed", 200, get(S + "/{study}/audit"))
probe("POST", S + "/{study_id}/run", "done", 409, post(S + "/{study}/run"))
probe("POST", S + "/{study_id}/run", "development sealed", 403, post(S + "/{study_created}/run"))
probe("POST", S + "/{study_id}/lock", "development sealed", 403,
      post(S + "/{study_ranked}/lock", lambda w: {"candidate": 0}))
probe("POST", S + "/{study_id}/evaluate-final", "development sealed", 403, post(S + "/{study_locked}/evaluate-final"))

# the Lab: results computed over a partition that now holds a sealed period
L = "/api/lab"
AT = L + "/attempts/{attempt_id}"
probe("GET", AT, "over", 403, get(L + "/attempts/{attempt}"))
for name in ("/daily.csv", "/events", "/events.csv", "/manifest.json"):
    probe("GET", AT + name, "over", 403, get(L + "/attempts/{attempt}" + name))
probe("GET", L + "/protocols", "list", 200, get(L + "/protocols"))
PID = L + "/protocols/{protocol_id}"
probe("GET", PID + "/preview", "frozen", 200, get(L + "/protocols/{protocol}/preview"))
probe("GET", PID + "/preview", "draft", 200, get(L + "/protocols/{loose}/preview"))
probe("GET", PID + "/audit", "frozen", 200, get(L + "/protocols/{protocol}/audit"))
probe("POST", PID + "/attempts", "over", 403, post(L + "/protocols/{protocol}/attempts",
                                                  lambda w: {"idempotency_key": "again"}))
probe("POST", PID + "/migrate", "same engine", 409, post(L + "/protocols/{protocol}/migrate"))
probe("GET", L + "/studies", "list", 200, get(L + "/studies"))
probe("GET", L + "/studies/{study_id}", "over", 403, get(L + "/studies/{factors}"))
probe("GET", L + "/studies/{study_id}/rows", "over", 403, get(L + "/studies/{factors}/rows", as_of_ms=2 ** 45))
probe("POST", L + "/factors", "over", 403, post(L + "/factors", lambda w: {
    "protocol_id": w["protocol"], "replicates": 300, "idempotency_key": "f2"}))
probe("POST", L + "/robustness", "over", 403, post(L + "/robustness", lambda w: {
    "attempt_id": w["attempt"], "replicates": 300, "idempotency_key": "r2"}))
probe("POST", L + "/portfolios", "over", 403, post(L + "/portfolios", lambda w: {
    "protocol_ids": [w["protocol"], w["protocol2"]], "idempotency_key": "p1"}))
probe("GET", L + "/evidence", "over", 403, lambda c, w: c.get(L + "/evidence", params={"protocol_id": w["protocol"]}))
probe("GET", L + "/drafts", "log", 200, get(L + "/drafts"))
probe("POST", L + "/drafts", "over", 403, post(L + "/drafts", lambda w: {
    "parent_id": w["protocol"], "intent": "longer_wait", "evidence_ids": [w["evidence_id"]]}))
probe("POST", L + "/drafts/{draft_id}/save", "over", 409, post(L + "/drafts/{draft}/save"))
probe("GET", L + "/plans", "list", 200, get(L + "/plans"))
probe("GET", L + "/plans/{plan_id}", "over", 200, get(L + "/plans/{plan}"))
probe("POST", L + "/plans/preview", "over", 200, post(L + "/plans/preview", lambda w: w["plan_body"]))
probe("POST", L + "/plans", "retry", 200, post(L + "/plans", lambda w: dict(w["plan_body"],
      approval_digest=w["digest"]), **{"Idempotency-Key": "plan-1"}))
probe("POST", L + "/plans/{plan_id}/run", "done", 409, post(L + "/plans/{plan}/run"))
probe("POST", L + "/plans/{plan_id}/run", "approved before the seal", 200, post(L + "/plans/{plan_waiting}/run"))
probe("POST", L + "/plans/{plan_id}/cancel", "over", 200, post(L + "/plans/{plan}/cancel"))
# last: what a draft frozen now may hold stops before the seal
probe("POST", PID + "/freeze", "after the seal", 200, post(L + "/protocols/{loose}/freeze"))

# Paper: an attempt whose segment holds the sealed hours
PA = "/api/paper/attempts"
probe("GET", PA, "list", 200, get(PA))
probe("GET", PA + "/{attempt_id}", "over", 403, get(PA + "/{paper}"))
for name in ("/daily", "/events", "/evidence", "/reconciliation"):
    probe("GET", PA + "/{attempt_id}" + name, "over", 403, get(PA + "/{paper}" + name))
probe("POST", PA + "/{attempt_id}/commands", "over", 403, post(PA + "/{paper}/commands", lambda w: {
    "name": "pause", "reason": "uji", "expected_seq": 1560}))
probe("POST", PA + "/{attempt_id}/segments", "again", 403, lambda c, w: send_segment(c, w["paper"], w["segment"]))
probe("POST", PA + "/{attempt_id}/segments", "new attempt", 422,
      lambda c, w: send_segment(c, w["paper_new"], w["segment"]))

probe("POST", "/api/datasets", "report of an upload", 200,
      lambda c, w: c.post("/api/datasets", data={"symbol": "XAUUSD"},
                          files={"file": ("d.csv", w["upload"], "text/csv")}))

# routes that hold no market data: what the person typed, or which things exist
EXEMPT = {
    ("POST", "/api/preview"): "columns of the file just sent",
    ("DELETE", "/api/datasets/{dataset_id}"): "deletes",
    ("GET", "/api/drawings/{symbol}"): "the person's own drawings",
    ("PUT", "/api/drawings/{symbol}"): "the person's own drawings",
    ("GET", "/api/scripts/{kind}"): "script names and PARAMS",
    ("POST", "/api/strategies/check"): "syntax of a script",
    ("DELETE", "/api/backtests/{run_id}"): "deletes",
    ("POST", "/api/projects"): "a name",
    ("PATCH", "/api/projects/{project_id}"): "a name and status",
    ("DELETE", "/api/projects/{project_id}"): "deletes",
    ("POST", "/api/projects/{project_id}/items"): "links an id",
    ("DELETE", "/api/projects/{project_id}/items/{kind}/{item_id}"): "unlinks an id",
    ("GET", "/api/projects/{project_id}/hypotheses"): "the person's own text",
    ("POST", "/api/projects/{project_id}/hypotheses"): "the person's own text",
    ("GET", "/api/projects/{project_id}/hypotheses/{note_id}/diff"): "the person's own text",
    ("GET", "/api/projects/{project_id}/hypotheses/{note_id}/revisions"): "the person's own text",
    ("POST", "/api/projects/{project_id}/hypotheses/{note_id}/revisions"): "the person's own text",
    ("GET", "/api/projects/{project_id}/hypotheses/{note_id}/revisions/{rev}"): "the person's own text",
    ("POST", "/api/lab/protocols"): "a draft the person typed",
    ("PUT", "/api/lab/protocols/{protocol_id}"): "a draft the person typed",
    ("POST", "/api/lab/protocols/{protocol_id}/duplicate"): "a copy of a draft",
    ("GET", "/api/paper/protocols"): "manifests the person typed",
    ("POST", "/api/paper/protocols/freeze"): "a manifest the person typed",
    ("POST", "/api/paper/attempts"): "an empty attempt",
    # writers of a seal: their answer is the new seal itself; part 4 covers them
    ("POST", "/api/selection"): "criteria and the new seal (part 4)",
}

VOLATILE = {"created", "updated", "frozen_at", "received_at", "started", "finished", "saved_at", "ranked_at", "ts",
            "elapsed", "elapsed_seconds", "cpu_seconds", "duration", "seconds", "at",
            "created_at", "updated_at", "attached_at", "exported_at", "locked_at", "first_at", "last_at", "claimed_at"}


def stable(value):
    if isinstance(value, dict):
        return {k: stable(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [stable(v) for v in value]
    return value


def told(response):
    """What an answer says, without the names and clock readings that differ between any two worlds."""
    try:
        text = json.dumps(stable(response.json()), sort_keys=True)
    except ValueError:
        text = response.text
    text = re.sub(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "<id>", text)
    text = re.sub(r'"(lab:)?[0-9a-f]{8,64}"', '"<id>"', text)  # quoted: also an id that happens to be all digits
    text = re.sub(r"(?<![0-9a-zA-Z])(?=[0-9a-f]*[a-f])[0-9a-f]{8,64}(?![0-9a-zA-Z])", "<id>", text)
    text = re.sub(r"(?<=[`/ -])[0-9]{12}(?=[`/ .<)])", "<id>", text)
    # clock readings written into Markdown and HTML (this year; the data is from 2023-2025)
    return re.sub(r"\b%d-\d\d-\d\d[T ]\d\d:\d\d(:\d\d(\.\d+)?)?(Z|\+00:00)?" % datetime.now().year, "<time>", text)


def seal_everything(root):
    add_seal(root, *SEAL)
    for symbol in ("XCUUSD", "XPTUSD", "XPDUSD") + LAB_SYMBOLS:
        add_seal(root, *SEAL, symbol=symbol, name="probe-" + symbol)
    add_seal(root, *PAPER_SEAL, symbol="EURUSD", name="probe-paper")


@pytest.fixture(scope="module")
def answers(tmp_path_factory):
    """Three worlds built and asked the same way: A and B are sealed and differ only inside the seal; the control is
    never sealed, so whatever it refuses is not refused because of a seal."""
    out = {}
    for name, shift, sealed in (("a", 0, True), ("b", 7000, True), ("control", 0, False)):
        root = tmp_path_factory.mktemp(name)
        logged = (SERVER.parent / "strategies" / "mtf_trend_pullback.py").read_text()
        with new_world(root) as client:
            (root / "strategies" / "mtf_trend_pullback.py").write_text(logged)
            world = build(client, shift)
            candles = client.get("/api/datasets/%s/candles" % world["ds"],
                                 params={"timeframe": "D1", "limit": 50000}).json()["candles"]
            if sealed:
                seal_everything(root)
            got = {}
            for method, route, case, _, send in PROBES:
                response = send(client, world)
                got[method, route, case] = (response.status_code, told(response), response.text[:600])
        out[name] = (got, max(c["high"] for c in candles))
    return out


def api_routes(app):
    return {(method, route.path) for route in app.routes if route.path.startswith("/api/")
            for method in route.methods if method not in ("HEAD", "OPTIONS")}


def test_every_api_route_is_probed_or_exempt(dirs):
    routes = api_routes(create_app(dirs / "data", dirs / "strategies", dirs / "indicators"))
    probed = {(method, route) for method, route, *_ in PROBES}
    assert not routes - probed - set(EXEMPT), \
        "route baru tanpa uji segel (tambahkan probe, atau EXEMPT dengan alasan): %s" % sorted(routes - probed - set(EXEMPT))
    assert not (probed | set(EXEMPT)) - routes, "entri untuk route yang sudah tidak ada"
    assert not probed & set(EXEMPT), "satu route tidak boleh dua-duanya: %s" % sorted(probed & set(EXEMPT))


def test_the_two_worlds_really_differ_before_the_seal(answers):
    assert answers["a"][1] < 5000 < answers["b"][1]


def test_only_the_seal_makes_a_probe_refuse(answers):
    hollow = ["%s %s [%s]" % (method, route, case) for method, route, case, status, _ in PROBES
              if status == 403 and answers["control"][0][method, route, case][0] == 403]
    assert not hollow, "probe ini 403 juga tanpa segel, jadi tidak menguji segel: %s" % hollow


@pytest.mark.parametrize("method,route,case,status",
                         [p[:4] for p in PROBES], ids=["%s %s [%s]" % p[:3] for p in PROBES])
def test_a_sealed_period_changes_no_answer(answers, method, route, case, status):
    (status_a, said_a, raw_a), (status_b, said_b, raw_b) = (answers[name][0][method, route, case] for name in "ab")
    if status_a == status_b == 403:
        assert status == 403, "ditolak, padahal kontrolnya harus %d: %s" % (status, raw_a)
        return
    assert (status_a, status_b) == (status, status), "A %s %s | B %s %s" % (status_a, raw_a, status_b, raw_b)
    if said_a != said_b:  # not `assert ==`: pytest would spend minutes diffing megabytes
        pytest.fail(first_difference(said_a, said_b), pytrace=False)


def first_difference(a, b):
    at = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return "jawaban bergantung pada data tersegel: A ...%s... | B ...%s..." % (a[max(0, at - 120):at + 120],
                                                                            b[max(0, at - 120):at + 120])


def test_a_sealed_development_names_no_choice(dirs):
    """Both worlds may pick the same candidate, so comparing them cannot see this one. No Lab holdout here: only the
    development data is sealed, the final period stays readable."""
    client = new_world(dirs / "choice")
    dataset = upload(client, small_market(), "XAUUSD")["id"]
    study = ok(client.post("/api/selection", json=dict(
        dataset_id=dataset, strategy="plain", timeframe="M15", axes=[{"param": "every", "values": [7, 9]}], n_folds=2,
        final_fraction=.2, criteria={"min_test_trades": 1})))
    url = "/api/selection/%s" % study["id"]
    ranking = ok(client.post(url + "/run"))["ranking"]
    ok(client.post(url + "/lock", json={"candidate": next(r["index"] for r in ranking if r["eligible"])}))
    run_id = ok(client.post(url + "/evaluate-final"))["final"]["run_id"]
    ok(client.get("/api/backtests/" + run_id))  # the control: readable before the seal
    add_seal(dirs / "choice", study["development"]["start"], study["development"]["end"])
    view = ok(client.get(url))
    assert view["ranking"] is None and view["locked"] is None
    for key in ("candidate", "params", "run_id", "metrics", "expectancy", "development_expectancy", "gap"):
        assert view["final"].get(key) is None, (key, view["final"])
    assert client.get("/api/backtests/" + run_id).status_code == 403
    row = next(r for r in ok(client.get("/api/backtests")) if r["id"] == run_id)
    assert row["sealed"] is True and row["params"] == {} and row["metrics"] is None, row


def locked_study(dirs, name):
    client = new_world(dirs / name)
    dataset = upload(client, small_market(), "XAUUSD")["id"]
    study = ok(client.post("/api/selection", json=dict(
        dataset_id=dataset, strategy="plain", timeframe="M15", axes=[{"param": "every", "values": [7, 9]}], n_folds=2,
        final_fraction=.2, criteria={"min_test_trades": 1})))
    url = "/api/selection/%s" % study["id"]
    ranking = ok(client.post(url + "/run"))["ranking"]
    ok(client.post(url + "/lock", json={"candidate": next(r["index"] for r in ranking if r["eligible"])}))
    return client, study, url


def test_the_audit_of_a_sealed_development_tells_no_result(dirs):
    client, study, url = locked_study(dirs, "audit")
    assert any(row["detail"] for row in ok(client.get(url + "/audit")) if row["action"] == "ranked")
    add_seal(dirs / "audit", study["development"]["start"], study["development"]["end"])
    for row in ok(client.get(url + "/audit")):
        assert row["action"] in ("created", "criteria_saved", "access_denied") or row["detail"] == {}, row


def test_a_seal_over_the_final_period_hides_the_final_result(dirs):
    client, study, url = locked_study(dirs, "final")
    assert ok(client.post(url + "/evaluate-final"))["final"]["run_id"]
    period = study["final_period"]
    add_seal(dirs / "final", period["start"], period["end"])
    view = ok(client.get(url))
    assert view["final"] is None and view["sealed"] is True and view["ranking"]


def test_a_final_evaluation_under_somebody_elses_seal_is_refused_and_not_spent(dirs):
    client, study, url = locked_study(dirs, "claim")
    period = study["final_period"]
    add_seal(dirs / "claim", period["start"], period["end"])
    assert client.post(url + "/evaluate-final").status_code == 403
    assert ok(client.get(url))["status"] == "locked"
    with Store(dirs / "claim" / "data")._db() as db:
        db.execute("DELETE FROM lab_seals")
    ok(client.post(url + "/evaluate-final"))  # the one claim is still there


def listed_ticks(report):
    return [a["time"] for a in report["anomalies"] if a["kind"] == "bad_tick"]


def test_the_import_report_keeps_bad_ticks_outside_the_seal_and_hides_the_rest(dirs):
    client = new_world(dirs / "report")
    text = market(0)
    before = upload(client, text, "XAUUSD")["report"]
    assert listed_ticks(before) == list(SPIKES) and before["bad_ticks"] == 2
    add_seal(dirs / "report", *SEAL)
    listed = ok(client.get("/api/datasets"))[0]["report"]
    again = upload(client, text, "XAUUSD")["report"]
    for report in (listed, again):
        assert listed_ticks(report) == [SPIKES[0]] and report["bad_ticks"] == 1 and report["anomalies_sealed"] is True
    assert upload(client, text, "XPTUSD")["report"] == before  # another market: nothing is sealed there


@pytest.mark.parametrize("minutes,hidden", [(5, True), (11, True), (12, False)])
def test_a_bad_tick_judged_with_sealed_neighbours_is_hidden_too(dirs, minutes, hidden):
    """The detector looks ten bars to either side, so a tick just before a seal was judged with sealed bars."""
    client = new_world(dirs / "near")
    upload(client, market(0), "XAUUSD")
    add_seal(dirs / "near", SPIKES[0] + (minutes - 1) * MIN, SPIKES[0] + 60 * MIN)
    report = ok(client.get("/api/datasets"))[0]["report"]
    assert (SPIKES[0] not in listed_ticks(report)) is hidden


@pytest.mark.parametrize("minutes,hidden", [(5, True), (10, True), (11, False)])
def test_a_bad_tick_judged_with_sealed_bars_behind_it_is_hidden_too(dirs, minutes, hidden):
    client = new_world(dirs / "behind")
    upload(client, market(0), "XAUUSD")
    add_seal(dirs / "behind", SPIKES[0] - 60 * MIN, SPIKES[0] - minutes * MIN)
    report = ok(client.get("/api/datasets"))[0]["report"]
    assert (SPIKES[0] not in listed_ticks(report)) is hidden


def test_a_warning_about_the_clock_stays_under_a_seal(dirs):
    """It names hours of the day, no price: a feed read in the wrong time zone has to be said."""
    client = new_world(dirs / "clock")
    times = ms("2024-01-01 00:00") + MIN * np.arange(21 * 1440)
    stamps = pd.to_datetime(times, unit="ms")
    times = times[~(((stamps.dayofweek == 4) & (stamps.hour >= 12)) | (stamps.dayofweek == 5)
                    | ((stamps.dayofweek == 6) & (stamps.hour < 12)))]
    price = np.full(len(times), 2000.0)
    dataset = upload(client, csv_text(times, price, price + 1, price - 1, price), "XAUUSD")
    warned = [a for a in dataset["report"]["anomalies"] if a["kind"] == "offset"]
    assert warned
    add_seal(dirs / "clock", int(times[-100]), int(times[-1]))
    assert ok(client.get("/api/datasets"))[0]["report"]["anomalies"] == warned


def test_a_cut_list_of_bad_ticks_says_no_count_under_a_seal(dirs):
    """Only the first 50 are listed; how many of the others are sealed cannot be told, so none is shown."""
    client = new_world(dirs / "many")
    times = ms("2024-01-23 00:00") + MIN * np.arange(3000)
    price = np.full(3000, 2000.0)
    high, volume = price + 1, np.full(3000, 10)
    high[20:2420:40], volume[20:2420:40] = 2400, 1
    report = upload(client, csv_text(times, price, high, price - 1, price, volume), "XAUUSD")["report"]
    assert report["bad_ticks"] == 60 and len(listed_ticks(report)) == 50
    add_seal(dirs / "many", int(times[2900]), int(times[-1]))
    shown = ok(client.get("/api/datasets"))[0]["report"]
    assert shown["bad_ticks"] is None and listed_ticks(shown) == []


# ---- 2b: candles around a clock change (a bar there is longer than its name)


@pytest.fixture(scope="module", params=["2025-11-02 09:00", "2025-11-02 21:00", "2025-11-02 22:00"])
def fall_back(request, tmp_path_factory):
    start = ms(request.param)
    times = np.arange(ms("2025-10-15 00:00"), ms("2025-11-08 00:00"), MIN)
    clients = []
    for name, sealed_price in (("a", 2000.0), ("b", 9000.0)):
        root = tmp_path_factory.mktemp("dst" + name)
        client = new_world(root)
        price = np.where((times >= start) & (times < start + 90 * MIN), sealed_price, 2000.0)
        dataset = upload(client, csv_text(times, price, price + 1, price - 1, price), "XAUUSD")
        add_seal(root, start, dataset["end"])
        clients.append((client, dataset["id"]))
    return clients


@pytest.mark.parametrize("day_hour", [17, 18])
@pytest.mark.parametrize("timeframe", ["M1", "H4", "D1", "W1"])
def test_no_candle_of_a_clock_change_shows_a_sealed_minute(fall_back, timeframe, day_hour):
    shown = [ok(client.get("/api/datasets/%s/candles" % dataset, params={
        "timeframe": timeframe, "day_hour": day_hour, "limit": 50000}))["candles"] for client, dataset in fall_back]
    same = shown[0] == shown[1]
    assert shown[0] and same, "lilin %s yang menyeberangi segel ikut tampil" % timeframe


def test_a_week_is_judged_by_its_last_minute_not_the_open_of_its_last_candle(dirs):
    """A W1 run and a W1 walk-forward, then a seal in the middle of their last week."""
    client = new_world(dirs / "w1")
    times = np.arange(ms("2024-01-01 00:00"), ms("2024-03-01 00:00"), HOUR)
    price = 2000 + np.arange(len(times)) % 13
    dataset = upload(client, csv_text(times, price, price + 1, price - 1, price), "XAUUSD")["id"]
    body = dict(dataset_id=dataset, strategy="hold", timeframe="W1", config={"contract_size": 1, "lots": 1,
                                                                              "leverage": 0})
    made = ok(client.post("/api/backtests", json=body))["id"]
    walked = ok(client.post("/api/backtests/walk-forward", json=dict(body, n_folds=2)))
    add_seal(dirs / "w1", ms("2024-02-28 00:00"), ms("2024-03-10 00:00"))
    assert client.get("/api/backtests/" + made).status_code == 403
    # the walk-forward stops a candle earlier: a seal from the middle of the last week it did read
    add_seal(dirs / "w1", walked["last"] - 3 * DAY, ms("2024-03-10 00:00"), name="probe-wf")
    assert client.get("/api/backtests/" + walked["id"]).status_code == 403


# ---- 3: GET and POST agree at the edge of a seal


STEPS = {"M1": MIN, "H1": HOUR, "H4": 4 * HOUR, "D1": DAY}


@pytest.mark.parametrize("base", list(STEPS))
def test_what_get_refuses_post_refuses_too(dirs, base):
    """The seal starts half way into one base bar; every end around that bar is asked all three ways."""
    step = STEPS[base]
    root = dirs / base
    client = new_world(root)
    times = ms("2023-01-02 00:00") + step * np.arange(120)
    price = 2000 + np.arange(120) % 11
    dataset = upload(client, csv_text(times, price, price + 1, price - 1, price), "XAUUSD")["id"]
    bar = int(times[60])
    body = dict(dataset_id=dataset, strategy="hold", timeframe=base,
                config={"contract_size": 1, "lots": 1, "leverage": 0})
    ends = [int(times[40]), bar - step, bar - 1, bar, bar + step // 2, bar + step, None]
    made = [ok(client.post("/api/backtests", json=dict(body, **({} if end is None else {"end": end}))))["id"]
            for end in ends]
    add_seal(root, bar + step // 2, int(times[-1]) + step)
    seen = set()
    for end, run_id in zip(ends, made):
        extra = {} if end is None else {"end": end}
        read = client.get("/api/backtests/" + run_id).status_code
        wrote = client.post("/api/backtests", json=dict(body, **extra)).status_code
        walked = client.post("/api/backtests/walk-forward", json=dict(body, n_folds=2, **extra)).status_code
        assert (read, wrote, walked) in ((200, 200, 200), (403, 403, 403)), \
            "%s end=%s GET %d POST %d walk-forward %d" % (base, end, read, wrote, walked)
        seen.add(read)
        if end is not None:  # an open indicator range is clipped instead of refused (contract)
            shown = client.post("/api/indicators/sma200", json=dict(dataset_id=dataset, timeframe=base, end=end))
            assert shown.status_code == read, "%s end=%s indikator %d, GET %d" % (base, end, shown.status_code, read)
    assert seen == {200, 403}  # both controls happened


# ---- 4: the writers of a seal


def files_of(root):
    """Every file under the data folder that is not a database, and every row of every database."""
    out = {}
    for path in sorted((root / "data").rglob("*")):
        if not path.is_file() or path.name.startswith("seals.lock"):
            continue
        name = str(path.relative_to(root))
        if ".db" not in path.name:
            out[name] = path.stat().st_size
        elif path.suffix == ".db":
            db = sqlite3.connect(path)
            try:
                for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                    if table != "lease":
                        out[name, table] = sorted(map(repr, db.execute("SELECT * FROM %s" % table).fetchall()))
            finally:
                db.close()
    return out


def unchanged(root, before):
    now = files_of(root)
    changed = sorted(str(key) for key in set(now) | set(before) if now.get(key) != before.get(key))
    assert not changed, "berubah: %s" % changed


def small_market(days=30):
    return market(0, days=days)


def writer_freeze(client, monkeypatch):
    dataset = upload(client, small_market(), "XAUUSD")["id"]
    made = ok(client.post("/api/lab/protocols", json=lab_draft(dataset)))["id"]
    return lambda: client.post("/api/lab/protocols/%s/freeze" % made)


def writer_migrate(client, monkeypatch):
    freeze = writer_freeze(client, monkeypatch)
    parent = ok(freeze())["id"]
    monkeypatch.setattr(service, "code_sha256", lambda: "0" * 64)
    return lambda: client.post("/api/lab/protocols/%s/migrate" % parent)


def writer_selection(client, monkeypatch):
    dataset = upload(client, small_market(), "XAUUSD")["id"]
    body = dict(dataset_id=dataset, strategy="diag", timeframe="M15", axes=[{"param": "every", "values": [7, 9]}],
                n_folds=2, final_fraction=.2, criteria={"min_test_trades": 1})
    return lambda: client.post("/api/selection", json=body)


def writer_paper_import(client, monkeypatch):
    attempt = paper_attempt(client)
    return lambda: send_segment(client, attempt, paper_segment(0, minutes=300))


def writer_paper_command(client, monkeypatch):
    attempt = paper_attempt(client, paper_segment(0, minutes=300))
    return lambda: client.post("/api/paper/attempts/%s/commands" % attempt,
                               json={"name": "pause", "reason": "uji", "expected_seq": 300})


WRITERS = [writer_freeze, writer_migrate, writer_selection, writer_paper_import, writer_paper_command]
HOLDER = """
import sys, time
from app.storage import Store
with Store(__import__('pathlib').Path(sys.argv[1])).seal_lock():
    print('held', flush=True)
    sys.stdin.readline()
"""


def another_process_holds(root):
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(root / "data")], cwd=SERVER, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert holder.stdout.readline().strip() == "held"
    return holder


def release(holder):
    holder.communicate("\n", timeout=30)


@pytest.mark.parametrize("writer", WRITERS, ids=lambda f: f.__name__[7:])
def test_a_seal_writer_times_out_on_the_lock_of_another_process_and_leaves_nothing(dirs, monkeypatch, writer):
    root = dirs / "w"
    client = new_world(root)
    write = writer(client, monkeypatch)
    before = files_of(root)
    monkeypatch.setattr(storage, "SEAL_WAIT_SECONDS", 0.2)
    holder = another_process_holds(root)
    try:
        response = write()
    finally:
        release(holder)
    assert response.status_code == 503, "%d %s" % (response.status_code, response.text[:300])
    unchanged(root, before)
    monkeypatch.setattr(storage, "SEAL_WAIT_SECONDS", 30)
    ok(write())
    assert not list((root / "data").rglob("*.tmp"))


@pytest.mark.parametrize("writer", WRITERS, ids=lambda f: f.__name__[7:])
def test_a_seal_writer_waits_for_another_process_and_then_writes(dirs, monkeypatch, writer):
    from concurrent.futures import ThreadPoolExecutor
    root = dirs / "w"
    client = new_world(root)
    write = writer(client, monkeypatch)
    before = files_of(root)
    holder = another_process_holds(root)
    with ThreadPoolExecutor(1) as pool:
        try:
            pending = pool.submit(write)
            time.sleep(1.5)
            assert not pending.done(), "menulis selagi proses lain memegang kunci segel"
            unchanged(root, before)
        finally:
            release(holder)
        ok(pending.result(60))


@pytest.mark.parametrize("writer,owner,name", [
    (writer_freeze, "app.lab.ledger.Ledger", "freeze"),
    (writer_migrate, "app.lab.ledger.Ledger", "add_frozen"),
    (writer_freeze, "app.lab.data", "write_partition"),
    (writer_selection, "app.storage.Store", "add_study"),
    (writer_paper_import, "app.paper.journal.Journal", "append_inputs"),
    (writer_paper_command, "app.paper.journal.Journal", "append_inputs"),
], ids=["freeze", "migrate", "freeze-partition", "selection", "paper-import", "paper-command"])
def test_a_seal_writer_that_fails_leaves_no_file_behind(dirs, monkeypatch, writer, owner, name):
    root = dirs / "w"
    client = new_world(root)
    write = writer(client, monkeypatch)
    before = files_of(root)

    def broken(*args, **kwargs):
        raise OSError("disk penuh (uji)")

    with monkeypatch.context() as patched:
        patched.setattr("%s.%s" % (owner, name), broken)
        with pytest.raises(OSError):
            write()
    unchanged(root, before)
    ok(write())
