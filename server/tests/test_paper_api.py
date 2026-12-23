"""P2: the local API, isolation from the research stores, and no way to send an order anywhere."""
import ast
import socket
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from app.storage import Store
from paper_helpers import csv_bytes, draft, walk

PAPER = Path(__file__).resolve().parents[1] / "app" / "paper"


def body():
    window = {"start_ms": 1_893_456_000_000, "end_ms": 1_900_000_000_000}  # 2030: after any real freeze time
    return draft(rule={"lookback_h1": 5}, window=window)


def rows():
    return walk("2030-01-07T00:00", minutes=6 * 1440)


def start(client, key=None):
    frozen = client.post("/api/paper/protocols/freeze", json=body())
    assert frozen.status_code == 200, frozen.text
    made = client.post("/api/paper/attempts", json={"protocol_id": frozen.json()["protocol_id"]},
                       headers={"Idempotency-Key": key} if key else {})
    return made.json()["attempt_id"]


def upload(client, attempt, part):
    return client.post("/api/paper/attempts/%s/segments" % attempt,
                       files={"file": ("seg.csv", csv_bytes(part), "text/csv")})


def test_full_flow_without_touching_research_data_or_the_network(client, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Paper opened a research store or the network")

    for name in ("base", "candles", "dataset", "datasets", "run", "runs"):
        monkeypatch.setattr(Store, name, forbidden)
    monkeypatch.setattr(pq, "read_table", forbidden)
    monkeypatch.setattr(pq, "ParquetFile", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)

    attempt = start(client, "a1")
    assert start(client, "a1") == attempt
    monkeypatch.setattr("app.paper.service.time.time", lambda: 1_900_000_000.0)  # the files arrive afterwards
    data = rows()
    assert upload(client, attempt, data[:4000]).json()["status"] == "accepted"
    assert upload(client, attempt, data[4000:]).json()["applied"] == len(data) - 4000
    view = client.get("/api/paper/attempts/" + attempt).json()
    assert view["processed_seq"] == len(data) and view["mode"] == "prospective"
    page = client.get("/api/paper/attempts/%s/events?limit=5" % attempt).json()
    following = client.get("/api/paper/attempts/%s/events?limit=5&after_seq=%d"
                           % (attempt, page["next_after_seq"])).json()
    assert page["events"][-1]["seq"] < following["events"][0]["seq"]
    assert client.get("/api/paper/attempts/%s/daily" % attempt).json()["summary"]["promotion"] is False
    assert client.get("/api/paper/attempts/%s/reconciliation" % attempt).json()["consistent"] is True
    evidence = client.get("/api/paper/attempts/%s/evidence" % attempt).json()
    assert evidence["replay_consistent"] is True and evidence["prospective_evidence_sufficient"] is False
    assert len(evidence["sha256"]) == 64 and "bid" not in str(evidence["daily"]["days"][0].keys())
    stop = client.post("/api/paper/attempts/%s/commands" % attempt, headers={"Idempotency-Key": "c1"},
                       json={"name": "seal", "reason": "selesai", "expected_seq": len(data)})
    assert stop.json()["status"] == "SEALED"
    assert len(client.get("/api/paper/attempts").json()) == 1


def test_errors_are_409_422_404(client):
    attempt = start(client)
    assert client.post("/api/paper/protocols/freeze", json=dict(body(), adapter="x")).status_code == 422
    assert client.post("/api/paper/attempts", json={"protocol_id": "0" * 64}).status_code == 404
    assert client.get("/api/paper/attempts/zzz").status_code == 404
    assert client.post("/api/paper/attempts/%s/commands" % attempt,
                       json={"name": "pause", "reason": "x", "expected_seq": 9}).status_code == 409
    assert client.post("/api/paper/attempts/%s/segments" % attempt,
                       files={"file": ("x.csv", b"nope", "text/csv")}).status_code == 422
    assert client.post("/api/paper/attempts/%s/commands" % attempt, headers={"origin": "http://evil.example"},
                       json={"name": "pause", "reason": "x", "expected_seq": 0}).status_code == 403


def test_kill_switch(client, monkeypatch):
    monkeypatch.setenv("DICKMOVE_PAPER", "0")
    assert client.get("/api/paper/attempts").status_code == 404


def test_paper_has_no_order_client_and_imports_no_research_store():
    banned = {"requests", "httpx", "urllib", "socket", "websockets", "aiohttp", "subprocess", "MetaTrader5", "ccxt"}
    for path in PAPER.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""] + [a.name for a in node.names]
            else:
                continue
            for name in names:
                assert name.split(".")[0] not in banned | {"storage"}, "%s imports %s" % (path.name, name)


def test_no_submit_or_live_route(client):
    routes = {r.path for r in client.app.routes if r.path.startswith("/api/paper")}
    assert routes and not [r for r in routes if "order" in r or "live" in r or "submit" in r or "broker" in r]


def test_evidence_counts_only_what_was_replayed(client, monkeypatch):
    from app.paper import journal

    attempt = start(client)
    monkeypatch.setattr("app.paper.service.time.time", lambda: 1_900_000_000.0)
    real, calls = journal.Journal.commit_step, []

    def dying(self, *args, **kwargs):
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError("crash")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(journal.Journal, "commit_step", dying)
    with pytest.raises(RuntimeError):
        upload(client, attempt, rows()[:5000])
    evidence = client.get("/api/paper/attempts/%s/evidence" % attempt).json()
    assert (evidence["inputs"], evidence["pending_inputs"], evidence["replay_consistent"]) == (2880, 2120, False)
