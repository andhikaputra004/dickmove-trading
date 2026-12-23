"""Q1: the experiment registry. Protocols are immutable once frozen; attempts are only ever added."""
import json
import sqlite3
import time
import uuid
import zlib

from ..storage import NotFound, seal_made

SCHEMA = """
CREATE TABLE IF NOT EXISTS lab_protocols (id TEXT PRIMARY KEY, family_id TEXT, created REAL, status TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS lab_attempts (id TEXT PRIMARY KEY, protocol_id TEXT, trial_key TEXT, attempt_no INTEGER,
    idempotency_key TEXT, created REAL, status TEXT, data TEXT, result BLOB, UNIQUE (protocol_id, idempotency_key));
CREATE TABLE IF NOT EXISTS lab_audit (seq INTEGER PRIMARY KEY AUTOINCREMENT, protocol_id TEXT, ts REAL, action TEXT, detail TEXT);
"""


class Ledger:
    def __init__(self, store):
        self.store = store
        with store._db() as db:
            db.executescript(SCHEMA)
        with store._db() as db:  # a server that stopped mid-run says so; the attempt stays in the record
            db.execute("UPDATE lab_attempts SET status='failed', data=json_set(data, '$.error', ?) WHERE status='running'",
                       ("Server berhenti saat percobaan berjalan.",))
            db.execute("UPDATE lab_protocols SET status='failed' WHERE status='running'")

    def audit(self, protocol_id: str, action: str, detail: dict = None):
        with self.store._db() as db:
            db.execute("INSERT INTO lab_audit (protocol_id, ts, action, detail) VALUES (?,?,?,?)",
                       (protocol_id, time.time(), action, json.dumps(detail or {})))

    def audit_rows(self, protocol_id: str) -> list:
        with self.store._db() as db:
            return [{"seq": r[0], "ts": r[1], "action": r[2], "detail": json.loads(r[3])} for r in db.execute(
                "SELECT seq, ts, action, detail FROM lab_audit WHERE protocol_id=? ORDER BY seq", (protocol_id,))]

    # protocols

    def new_record(self, draft: dict, parent: dict = None) -> dict:
        protocol_id = uuid.uuid4().hex[:12]
        return {"id": protocol_id, "family_id": parent["family_id"] if parent else protocol_id,
                "parent_id": parent["id"] if parent else None, "status": "draft",
                "created": int(time.time() * 1000), "draft": draft}

    def add_protocol(self, draft: dict, parent: dict = None) -> dict:
        record = self.new_record(draft, parent)
        protocol_id = record["id"]
        with self.store._db() as db:
            db.execute("INSERT INTO lab_protocols VALUES (?,?,?,?,?)",
                       (protocol_id, record["family_id"], time.time(), "draft", json.dumps(record)))
        self.audit(protocol_id, "created", {"parent_id": record["parent_id"]})
        return record

    def protocol(self, protocol_id: str) -> dict:
        with self.store._db() as db:
            row = db.execute("SELECT status, data FROM lab_protocols WHERE id=?", (protocol_id,)).fetchone()
        if not row:
            raise NotFound("Protokol tidak ditemukan.")
        return dict(json.loads(row[1]), status=row[0])

    def stored(self, protocol_id: str) -> bool:
        with self.store._db() as db:
            return db.execute("SELECT 1 FROM lab_protocols WHERE id=?", (protocol_id,)).fetchone() is not None

    def protocols(self) -> list:
        with self.store._db() as db:
            return [dict(json.loads(r[1]), status=r[0]) for r in db.execute(
                "SELECT status, data FROM lab_protocols ORDER BY created DESC")]

    def family(self, family_id: str) -> list:
        with self.store._db() as db:
            return [dict(json.loads(r[1]), status=r[0]) for r in db.execute(
                "SELECT status, data FROM lab_protocols WHERE family_id=? ORDER BY created", (family_id,))]

    def update_draft(self, protocol: dict) -> bool:
        with self.store._db() as db:
            return db.execute("UPDATE lab_protocols SET data=? WHERE id=? AND status='draft'",
                              (json.dumps(protocol), protocol["id"])).rowcount == 1

    def freeze(self, protocol: dict, seal: dict) -> bool:
        """Store the frozen protocol and its holdout seal together; False when it is no longer a draft. The caller
        holds the seal lock."""
        with self.store._db() as db:
            changed = db.execute("UPDATE lab_protocols SET status='frozen', data=? WHERE id=? AND status='draft'",
                                 (json.dumps(protocol), protocol["id"])).rowcount
            if changed:
                self._seal(db, protocol["id"], seal)
        if changed:
            seal_made("lab:" + protocol["id"])
        return bool(changed)

    def add_frozen(self, protocol: dict, seal: dict):
        """A protocol that is born frozen: the record and its seal in one transaction, never one without the other.
        The caller holds the seal lock."""
        with self.store._db() as db:
            db.execute("INSERT INTO lab_protocols VALUES (?,?,?,?,?)", (protocol["id"], protocol["family_id"],
                       time.time(), "frozen", json.dumps(protocol)))
            self._seal(db, protocol["id"], seal)
        seal_made("lab:" + protocol["id"])
        self.audit(protocol["id"], "created", {"parent_id": protocol["parent_id"]})

    def _seal(self, db, protocol_id: str, seal: dict):
        db.execute("INSERT INTO lab_seals VALUES (?,?,?,?)",
                   (protocol_id, seal["symbol"], seal["final_start"], seal["final_end"]))

    def set_status(self, protocol_id: str, expected: tuple, status: str) -> bool:
        marks = ",".join("?" * len(expected))
        with self.store._db() as db:
            return db.execute("UPDATE lab_protocols SET status=? WHERE id=? AND status IN (%s)" % marks,
                              (status, protocol_id) + tuple(expected)).rowcount == 1

    # attempts

    def start_attempt(self, protocol_id: str, trial_key: str, idempotency_key: str, info: dict):
        """(attempt, True) for a new one, (the earlier attempt, False) when the same request arrives again."""
        attempt_id = uuid.uuid4().hex[:12]
        record = dict(info, id=attempt_id, protocol_id=protocol_id, trial_key=trial_key,
                      idempotency_key=idempotency_key, created=int(time.time() * 1000), error=None)
        try:
            with self.store._db() as db:
                number = db.execute("SELECT COUNT(*) FROM lab_attempts WHERE trial_key=?", (trial_key,)).fetchone()[0] + 1
                record["attempt_no"] = number
                db.execute("INSERT INTO lab_attempts VALUES (?,?,?,?,?,?,?,?,NULL)",
                           (attempt_id, protocol_id, trial_key, number, idempotency_key, time.time(), "running",
                            json.dumps(record)))
        except sqlite3.IntegrityError:
            with self.store._db() as db:
                row = db.execute("SELECT id FROM lab_attempts WHERE protocol_id=? AND idempotency_key=?",
                                 (protocol_id, idempotency_key)).fetchone()
            return self.attempt(row[0]), False
        self.audit(protocol_id, "attempt_started", {"attempt_id": attempt_id, "attempt_no": record["attempt_no"]})
        return dict(record, status="running"), True

    def finish_attempt(self, attempt: dict, status: str, result: dict = None, error: str = None):
        data = dict(attempt, error=error)
        data.pop("status", None)
        blob = None if result is None else zlib.compress(json.dumps(result, allow_nan=False).encode(), 6)
        with self.store._db() as db:
            db.execute("UPDATE lab_attempts SET status=?, data=?, result=? WHERE id=? AND status='running'",
                       (status, json.dumps(data), blob, attempt["id"]))
        self.audit(attempt["protocol_id"], "attempt_" + status, {"attempt_id": attempt["id"], "error": error})

    def attempt(self, attempt_id: str) -> dict:
        with self.store._db() as db:
            row = db.execute("SELECT status, data FROM lab_attempts WHERE id=?", (attempt_id,)).fetchone()
        if not row:
            raise NotFound("Percobaan tidak ditemukan.")
        return dict(json.loads(row[1]), status=row[0])

    def attempts(self, protocol_ids: list) -> list:
        marks = ",".join("?" * len(protocol_ids))
        with self.store._db() as db:
            return [dict(json.loads(r[1]), status=r[0]) for r in db.execute(
                "SELECT status, data FROM lab_attempts WHERE protocol_id IN (%s) ORDER BY created" % marks,
                protocol_ids)]

    def result(self, attempt_id: str) -> dict:
        with self.store._db() as db:
            row = db.execute("SELECT result FROM lab_attempts WHERE id=?", (attempt_id,)).fetchone()
        if not row or row[0] is None:
            raise NotFound("Percobaan ini tidak punya hasil.")
        return json.loads(zlib.decompress(row[0]))
