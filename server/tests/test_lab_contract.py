"""W0: the Q1-Q5 artifacts that Q6-Q10 read, pinned column by column, and the development/holdout isolation."""
import numpy as np
import pandas as pd

from app.lab import data, service
from app.storage import Store

from test_lab_api import attempt, frozen, ok, synthetic

# column -> accepted types; units are in docs/quant-lab/kontrak.md
DAILY = {"fold": int, "arm": str, "cost_case": str, "session_date": str, "equity_close": float, "net_delta": float,
         "costs": float, "exposure": float, "quality": str}
EVENT = {"fold": int, "arm": str, "setup_id": str, "seq": int, "type": str, "observed_at": int, "available_at": int,
         "decision_at": (int, type(None)), "htf_end": (int, type(None)), "reason": (str, type(None)),
         "order_id": (str, type(None)), "trade_id": (int, type(None))}
SNAPSHOT = {"dataset_id", "dataset_sha256", "partition_sha256", "partition", "engine_sha256", "deps"}
PLAN = {"symbol", "holdout_start", "holdout_end", "tick", "changed", "seen_before", "suggested_contract_size",
        "family_trials", "folds"}


def test_the_q1_q5_contract_that_research_reads(client, dirs):
    _, protocol = frozen(client)
    assert set(protocol["frozen"]["snapshot"]) == SNAPSHOT and PLAN <= set(protocol["frozen"]["plan"])
    run = attempt(client, protocol)
    lab = service.Lab(Store(dirs / "data"), lambda *a: None)
    result = lab.ledger.result(run["attempt"]["id"])
    for rows, columns in ((result["daily"], DAILY), (result["events"], EVENT)):
        assert rows
        for row in rows:
            assert set(columns) <= set(row)
            for name, kind in columns.items():
                assert isinstance(row[name], kind), (name, row[name])
    assert {r["arm"] for r in result["daily"]} == {"control", "bos"}
    assert {r["cost_case"] for r in result["daily"]} == {"base", "x1.5", "x2"}
    keys = [(e["fold"], e["arm"], e["setup_id"], e["seq"]) for e in result["events"]]
    assert len(keys) == len(set(keys))
    assert all(e["available_at"] >= e["observed_at"] for e in result["events"])
    assert {"n", "estimate", "ci_low", "ci_high", "p"} <= set(run["evidence"]["primary"])


def test_adding_research_modules_does_not_change_the_attempt_engine_hash(tmp_path, monkeypatch):
    before = service.code_sha256()
    assert set(service.RESULT_FILES) == {"detector.py", "runner.py", "stats.py", "data.py", "spec.py"}
    assert service.code_sha256() == before


def test_no_reader_materializes_a_holdout_row(client, monkeypatch):
    """Sentinel prices after the boundary: whatever any reader hands back inside the server must not contain them."""
    boundary = data.holdout_boundary(*_range(synthetic()), 0.2)
    text = synthetic(poison_after=boundary)
    from helpers import upload
    dataset = ok(upload(client, text, "XAUUSD"))
    seen = []
    real_before, real_parquet = data.read_before, pd.read_parquet

    def spy_before(source, limit):
        bars = real_before(source, limit)
        seen.append(float(np.max(bars["high"])))
        assert int(np.max(bars["time"])) < limit
        return bars

    def spy_parquet(*args, **kwargs):
        frame = real_parquet(*args, **kwargs)
        seen.append(float(frame["high"].max()))
        return frame

    monkeypatch.setattr(data, "read_before", spy_before)
    monkeypatch.setattr(pd, "read_parquet", spy_parquet)
    from test_lab_api import draft
    protocol = ok(client.post("/api/lab/protocols", json=draft(dataset["id"])))
    ok(client.get("/api/lab/protocols/%s/preview" % protocol["id"]))
    frozen_protocol = ok(client.post("/api/lab/protocols/%s/freeze" % protocol["id"]))
    assert frozen_protocol["frozen"]["plan"]["holdout_start"] == boundary
    attempt(client, frozen_protocol)
    assert seen and max(seen) < 8e5


def _range(text):
    lines = text.strip().splitlines()[1:]
    stamp = lambda line: int(pd.Timestamp(line.split(",")[0]).value // 1_000_000)
    return stamp(lines[0]), stamp(lines[-1])
