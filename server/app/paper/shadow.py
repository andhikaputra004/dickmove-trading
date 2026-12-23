"""Deterministic shadow: replay the committed inputs from an empty state, through a read-only connection, and stop at
the first input whose events or digest differ from what was stored. It has no feed and cannot write."""
import json
import sqlite3
from pathlib import Path

from ..lab.spec import canonical
from .journal import sha
from .reducer import ARMS, Reducer

CLASSES = {"gap": "data", "command": "clock", "setup": "signal", "bos": "signal", "order": "signal",
           "skip": "signal", "exit_intent": "clock", "fill": "fill", "order_cancelled": "fill", "exit": "fill",
           "posting": "accounting", "daily": "accounting", "censored": "accounting", "sealed": "clock"}


def compare(path: Path, attempt_id: str, mutate=None, backend=None) -> dict:
    """`mutate(seq, item)` injects a fault into the shadow's own input (tests only)."""
    db = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN")
        manifest = json.loads(db.execute(
            "SELECT p.manifest FROM protocol p JOIN attempt a USING (protocol_id) WHERE a.attempt_id=?",
            (attempt_id,)).fetchone()[0])
        engine = Reducer(manifest, backend=backend)
        processed = db.execute("SELECT COALESCE(MAX(seq),0) FROM step WHERE attempt_id=?", (attempt_id,)).fetchone()[0]
        chain, matched, difference = "", 0, None
        stored = db.execute("SELECT seq, ordinal, payload FROM event WHERE attempt_id=? ORDER BY seq, ordinal",
                            (attempt_id,))
        pending = stored.fetchone()
        rows = db.execute("SELECT i.seq, i.payload, i.hash, s.digest FROM input i JOIN step s USING (attempt_id, seq) "
                          "WHERE i.attempt_id=? ORDER BY i.seq", (attempt_id,))
        for row in rows:
            seq = row["seq"]
            chain = sha(chain + row["payload"])
            if chain != row["hash"]:
                difference = {"seq": seq, "ordinal": None, "kind": "input", "class": "data", "expected": row["hash"],
                              "actual": chain}
                break
            item = json.loads(row["payload"])
            events = engine.apply(mutate(seq, item) if mutate else item)
            kept = []
            while pending is not None and pending["seq"] == seq:
                kept.append(json.loads(pending["payload"]))
                pending = stored.fetchone()
            difference = first_difference(seq, kept, events)
            if not difference and engine.digest != row["digest"]:
                difference = {"seq": seq, "ordinal": None, "kind": "state", "class": "accounting",
                              "expected": row["digest"], "actual": engine.digest}
            if difference:
                break
            matched = seq
        invariants = False
        if difference is None:
            difference = _leftovers(db, attempt_id, engine, matched, pending)
            invariants = _money(db, attempt_id, manifest, engine)
        return {"consistent": difference is None and invariants, "inputs": processed, "matched": matched,
                "first_difference": difference, "invariants_ok": invariants}
    finally:
        db.close()


def _leftovers(db, attempt_id, engine, matched, pending):
    """After the replay nothing may remain: no extra event, no missing step, and the checkpoint and posting table
    must say what the replay says."""
    def differs(kind, expected, actual, seq=matched):
        return {"seq": seq, "ordinal": None, "kind": kind, "class": "accounting", "expected": expected,
                "actual": actual}

    if pending is not None:
        return differs("event", json.loads(pending["payload"]), None, pending["seq"])
    stored = db.execute("SELECT seq, state FROM checkpoint WHERE attempt_id=?", (attempt_id,)).fetchone()
    seq = stored["seq"] if stored else 0
    if seq != matched:
        return differs("checkpoint", seq, matched)
    if stored and stored["state"] != canonical(engine.dump()):
        return differs("checkpoint", "tersimpan", "hasil replay")
    booked = sorted(tuple(r) for r in db.execute(
        "SELECT arm, posting_id, amount FROM posting WHERE attempt_id=?", (attempt_id,)))
    events = []
    for row in db.execute("SELECT payload FROM event WHERE attempt_id=? AND kind='posting'", (attempt_id,)):
        e = json.loads(row["payload"])
        events.append((e["arm"], e["posting_id"], e["amount"]))
    if booked != sorted(events):
        return differs("posting", len(events), len(booked))
    return None


def first_difference(seq, expected: list, actual: list):
    for ordinal in range(max(len(expected), len(actual))):
        a = expected[ordinal] if ordinal < len(expected) else None
        b = actual[ordinal] if ordinal < len(actual) else None
        if a is None or b is None or canonical(a) != canonical(b):
            kind = (a or b)["kind"]
            return {"seq": seq, "ordinal": ordinal, "kind": kind, "class": CLASSES.get(kind, "accounting"),
                    "expected": a, "actual": b}
    return None


def _money(db, attempt_id, manifest, engine) -> bool:
    """Capital plus every posting equals cash, in both accounts."""
    capital = manifest["account"]["capital"] * 1_000_000
    sums = dict(db.execute("SELECT arm, SUM(amount) FROM posting WHERE attempt_id=? GROUP BY arm", (attempt_id,)))
    return all(capital + sums.get(name, 0) == engine.arms[name].cash for name in ARMS)
