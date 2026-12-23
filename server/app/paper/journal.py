"""The append-only paper ledger: one SQLite file (WAL, synchronous FULL), one writer at a time.

Inputs are committed first. The reducer then consumes the committed prefix, and each transaction writes its events,
step digests, the cursor and a checkpoint together. A writer holds a lease with a fencing token; every write checks it.
Nothing here updates or deletes history (the checkpoint and the lease are derived state)."""
import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from ..lab.spec import canonical

LEASE_MS = 60_000
SCHEMA = """
CREATE TABLE IF NOT EXISTS protocol (protocol_id TEXT PRIMARY KEY, manifest TEXT NOT NULL, frozen_at INTEGER NOT NULL,
  mode TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS attempt (attempt_id TEXT PRIMARY KEY, protocol_id TEXT NOT NULL, created INTEGER NOT NULL,
  failed TEXT);
CREATE TABLE IF NOT EXISTS input (attempt_id TEXT, seq INTEGER, payload TEXT NOT NULL, hash TEXT NOT NULL,
  received_at INTEGER NOT NULL, segment_no INTEGER, ts INTEGER, PRIMARY KEY (attempt_id, seq));
CREATE TABLE IF NOT EXISTS step (attempt_id TEXT, seq INTEGER, digest TEXT NOT NULL, PRIMARY KEY (attempt_id, seq));
CREATE TABLE IF NOT EXISTS event (cursor INTEGER PRIMARY KEY AUTOINCREMENT, attempt_id TEXT, seq INTEGER,
  ordinal INTEGER, kind TEXT, payload TEXT NOT NULL, UNIQUE (attempt_id, seq, ordinal));
CREATE TABLE IF NOT EXISTS posting (attempt_id TEXT, arm TEXT, posting_id TEXT, amount INTEGER,
  PRIMARY KEY (attempt_id, posting_id));
CREATE TABLE IF NOT EXISTS segment (attempt_id TEXT, no INTEGER, sha256 TEXT, chain TEXT, start INTEGER, stop INTEGER,
  rows INTEGER, applied INTEGER, received_at INTEGER, status TEXT, reason TEXT, PRIMARY KEY (attempt_id, no));
CREATE TABLE IF NOT EXISTS checkpoint (attempt_id TEXT PRIMARY KEY, seq INTEGER, state TEXT, sha256 TEXT);
CREATE TABLE IF NOT EXISTS lease (attempt_id TEXT PRIMARY KEY, owner TEXT, token INTEGER, expires INTEGER);
CREATE TABLE IF NOT EXISTS request (key TEXT PRIMARY KEY, sha256 TEXT, response TEXT);
"""


class Busy(RuntimeError):
    """Another writer holds the attempt, or this writer's token is no longer the newest."""


class Corrupt(RuntimeError):
    """A stored hash does not match its content: nothing may be written on top of it."""


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class Journal:
    def __init__(self, folder: Path):
        Path(folder).mkdir(parents=True, exist_ok=True)
        self.path = Path(folder) / "paper.db"
        self._wal()
        with self.write() as db:
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)

    def _wal(self):
        """Switch a new file to WAL once (the mode is stored in the file). SQLite does not wait on a busy file for
        this one statement, so two openers at once have to retry."""
        for attempt in range(100):
            db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
            try:
                db.execute("PRAGMA journal_mode=WAL")
                return
            except sqlite3.OperationalError:
                if attempt == 99:
                    raise
                time.sleep(0.02)
            finally:
                db.close()

    @contextmanager
    def write(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        finally:
            db.close()

    @contextmanager
    def read(self):
        db = sqlite3.connect("file:%s?mode=ro" % self.path, uri=True, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN")  # one snapshot for everything the caller reads
            yield db
        finally:
            db.close()

    def rows(self, sql, *args) -> list:
        with self.read() as db:
            return [dict(r) for r in db.execute(sql, args)]

    def one(self, sql, *args):
        found = self.rows(sql, *args)
        return found[0] if found else None

    # --- lease ---

    def acquire(self, attempt_id: str, owner: str, now: int) -> int:
        with self.write() as db:
            held = db.execute("SELECT * FROM lease WHERE attempt_id=?", (attempt_id,)).fetchone()
            if held and held["owner"] != owner and held["expires"] > now:
                raise Busy("Attempt sedang ditulis proses lain.")
            token = (held["token"] if held else 0) + 1
            db.execute("INSERT OR REPLACE INTO lease VALUES (?,?,?,?)", (attempt_id, owner, token, now + LEASE_MS))
        return token

    def release(self, attempt_id: str, token: int):
        with self.write() as db:
            db.execute("UPDATE lease SET expires=0 WHERE attempt_id=? AND token=?", (attempt_id, token))

    @staticmethod
    def fence(db, attempt_id: str, token: int):
        row = db.execute("SELECT token FROM lease WHERE attempt_id=?", (attempt_id,)).fetchone()
        if not row or row["token"] != token:
            raise Busy("Token penulis sudah usang.")

    # --- writes of one attempt ---

    def append_inputs(self, attempt_id, token, items, received_at, segment=None, request=None):
        """Append inputs (each a JSON list) to the hash chain, with their segment record, in one transaction."""
        with self.write() as db:
            self.fence(db, attempt_id, token)
            last = db.execute("SELECT seq, hash FROM input WHERE attempt_id=? ORDER BY seq DESC LIMIT 1",
                              (attempt_id,)).fetchone()
            seq, previous = (last["seq"], last["hash"]) if last else (0, "")
            out = []
            for item in items:
                seq, payload = seq + 1, canonical(item)
                previous = sha(previous + payload)
                out.append((attempt_id, seq, payload, previous, received_at, segment and segment["no"],
                            item[1] if item[0] == "bar" else None))
            db.executemany("INSERT INTO input VALUES (?,?,?,?,?,?,?)", out)
            if segment:
                self.add_segment(db, attempt_id, segment)
            if request:  # (key, request sha, response): the effect and its receipt are one commit
                db.execute("INSERT INTO request VALUES (?,?,?)", request)
        return seq

    @staticmethod
    def add_segment(db, attempt_id, s):
        db.execute("INSERT INTO segment VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (attempt_id, s["no"], s["sha256"], s["chain"], s["start"], s["stop"], s["rows"], s["applied"],
                    s["received_at"], s["status"], s["reason"]))

    def commit_step(self, attempt_id, token, steps, checkpoint, now=None):
        """`steps` = [(seq, digest, events)]; `checkpoint` = (seq, state dict). All or nothing."""
        with self.write() as db:
            self.fence(db, attempt_id, token)
            if now is not None:  # a long import keeps its lease while it makes progress
                db.execute("UPDATE lease SET expires=? WHERE attempt_id=?", (now + LEASE_MS, attempt_id))
            for seq, digest, events in steps:
                db.execute("INSERT INTO step VALUES (?,?,?)", (attempt_id, seq, digest))
                for ordinal, event in enumerate(events):
                    db.execute("INSERT INTO event (attempt_id, seq, ordinal, kind, payload) VALUES (?,?,?,?,?)",
                               (attempt_id, seq, ordinal, event["kind"], canonical(event)))
                    if event["kind"] == "posting":  # the primary key refuses a second effect of one posting
                        db.execute("INSERT INTO posting VALUES (?,?,?,?)",
                                   (attempt_id, event["arm"], event["posting_id"], event["amount"]))
            if checkpoint:
                state = canonical(checkpoint[1])
                db.execute("INSERT OR REPLACE INTO checkpoint VALUES (?,?,?,?)",
                           (attempt_id, checkpoint[0], state, sha(state)))

    def checkpoint(self, attempt_id):
        row = self.one("SELECT * FROM checkpoint WHERE attempt_id=?", attempt_id)
        if not row:
            return 0, None
        if sha(row["state"]) != row["sha256"]:
            raise Corrupt("Checkpoint tidak cocok dengan hash-nya.")
        return row["seq"], json.loads(row["state"])

    def fail(self, attempt_id, reason):
        with self.write() as db:
            db.execute("UPDATE attempt SET failed=? WHERE attempt_id=?", (reason, attempt_id))
