"""Local persistence: candles in Parquet, everything else in SQLite."""
import contextvars
import json
import re
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path

import pandas as pd

from . import capture, rust_bridge
from .aggregate import FIELDS, TIMEFRAMES, BadRequest, aggregate, check_day
from .instruments import parse_pair

SCHEMA = """
CREATE TABLE IF NOT EXISTS datasets (id TEXT PRIMARY KEY, symbol TEXT, created REAL, info TEXT);
CREATE TABLE IF NOT EXISTS drawings (symbol TEXT PRIMARY KEY, items TEXT);
CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, created REAL, summary TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS decision_logs (run_id TEXT PRIMARY KEY, meta TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, created REAL, data TEXT);
CREATE TABLE IF NOT EXISTS experiments (id TEXT PRIMARY KEY, created REAL, data TEXT);
CREATE TABLE IF NOT EXISTS trials (study_id TEXT, trial_key TEXT, run_id TEXT, PRIMARY KEY (study_id, trial_key));
CREATE TABLE IF NOT EXISTS locks (strategy_sha256 TEXT, dataset_sha256 TEXT, start INTEGER, "end" INTEGER, run_id TEXT);
CREATE TABLE IF NOT EXISTS selection_studies (id TEXT PRIMARY KEY, created REAL, data TEXT);
CREATE TABLE IF NOT EXISTS selection_audit (seq INTEGER PRIMARY KEY AUTOINCREMENT, study_id TEXT, ts REAL, action TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS seals (study_id TEXT PRIMARY KEY, symbol TEXT, final_start INTEGER, final_end INTEGER, released INTEGER DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS seals_active ON seals (symbol) WHERE released = 0;
CREATE TABLE IF NOT EXISTS lab_seals (protocol_id TEXT PRIMARY KEY, symbol TEXT, final_start INTEGER, final_end INTEGER);
CREATE TABLE IF NOT EXISTS final_claims (study_id TEXT PRIMARY KEY, ts REAL);
CREATE UNIQUE INDEX IF NOT EXISTS locks_key ON locks (strategy_sha256, dataset_sha256, IFNULL(start, -1), IFNULL("end", -1));
CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, created REAL, updated REAL, status TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS project_items (project_id TEXT, item_kind TEXT, item_id TEXT, attached REAL, PRIMARY KEY (project_id, item_kind, item_id));
CREATE INDEX IF NOT EXISTS project_items_by_item ON project_items (item_kind, item_id);
CREATE TABLE IF NOT EXISTS project_hypotheses (id TEXT PRIMARY KEY, project_id TEXT, created REAL, updated REAL, latest_rev INTEGER, data TEXT);
CREATE INDEX IF NOT EXISTS project_hypotheses_by_project ON project_hypotheses (project_id);
CREATE TABLE IF NOT EXISTS project_hypothesis_revisions (hypothesis_id TEXT, rev INTEGER, created REAL, data TEXT, PRIMARY KEY (hypothesis_id, rev));
"""
CACHE_SIZE = 12
SEAL_WAIT_SECONDS = 60


class NotFound(LookupError):
    pass


SYMBOL_ALIASES = {"GOLD": "XAUUSD", "SILVER": "XAGUSD"}


def canonical_symbol(symbol) -> str:
    """One name per market, so a re-import under a broker spelling (XAUUSD.m, XAU_USD, US30.cash, GOLD) stays under
    the seal. Erring on the side of "same market" only makes a seal stricter."""
    text = str(symbol or "").upper().replace("/", "")
    split = re.match(r"^([A-Z]{3})[._-]([A-Z]{3})(?![A-Z])", text)
    if split and parse_pair(split.group(1) + split.group(2)):
        return split.group(1) + split.group(2)
    head = re.split(r"[._#-]", text, maxsplit=1)[0]
    if head in SYMBOL_ALIASES:
        return SYMBOL_ALIASES[head]
    if parse_pair(head[:6]):
        return head[:6]
    if len(head) > 3 and head.endswith("M"):  # the broker's "mini/micro" suffix
        head = head[:-1]
    return SYMBOL_ALIASES.get(head, head)


class SealBusy(Exception):
    pass


# the HTTP answer being built on this request's behalf: {"own": seals the request made itself, "final": its body was
# built while the seal lock was held}. None outside a request (jobs, tests of one function)
ANSWER = contextvars.ContextVar("answer", default=None)


def seal_made(seal_id: str):
    """The request that makes a seal is not overtaken by it."""
    answer = ANSWER.get()
    if answer is not None:
        answer["own"].add(seal_id)


def body_is_final():
    """Called under the seal lock once the body exists: a seal made later is ordered after this answer."""
    answer = ANSWER.get()
    if answer is not None:
        answer["final"] = True


class _Turns:
    """A lock that is handed out in the order it was asked for, so that a stream of readers cannot starve a freeze
    (SQLite's own wait is a sleep and retry, which is not a queue)."""

    def __init__(self):
        self.changed, self.waiting = threading.Condition(), []

    def acquire(self, timeout: float) -> bool:
        mine = object()
        with self.changed:
            self.waiting.append(mine)
            if self.changed.wait_for(lambda: self.waiting[0] is mine, timeout):
                return True
            self.waiting.remove(mine)
            self.changed.notify_all()
            return False

    def release(self):
        with self.changed:
            self.waiting.pop(0)
            self.changed.notify_all()


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        (self.root / "candles").mkdir(parents=True, exist_ok=True)
        self._cache = OrderedDict()
        self._lock = threading.RLock()
        self._seal_turns = _Turns()
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self):
        connection = sqlite3.connect(str(self.root / "app.db"))
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def candle_path(self, dataset_id: str) -> Path:
        return self.root / "candles" / ("%s.parquet" % dataset_id)

    @contextmanager
    def seal_lock(self):
        """While held no seal can be added, by this process or another one on the same data. Every writer of a seal
        takes it, and so does every answer that must not be older than the seals it was checked against. It is a
        database of its own, so the holder may still write to app.db. Not reentrant."""
        busy = "Server sedang sibuk memeriksa segel; coba lagi."
        if not self._seal_turns.acquire(SEAL_WAIT_SECONDS):
            raise SealBusy(busy)
        try:
            connection = sqlite3.connect(str(self.root / "seals.lock"), timeout=SEAL_WAIT_SECONDS,
                                         isolation_level=None)
            try:
                try:
                    connection.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError:  # another process has it
                    raise SealBusy(busy)
                yield
            finally:
                connection.close()  # drops the lock
        finally:
            self._seal_turns.release()

    # datasets

    def add_dataset(self, symbol: str, bars: pd.DataFrame, report: dict) -> dict:
        dataset_id = uuid.uuid4().hex[:12]
        info = {"id": dataset_id, "symbol": symbol, "rows": len(bars), "base_seconds": report["base_seconds"],
                "start": int(bars["time"].iloc[0]), "end": int(bars["time"].iloc[-1]), "report": report}
        bars.to_parquet(self.candle_path(dataset_id), index=False)
        with self._db() as db:
            db.execute("INSERT INTO datasets VALUES (?,?,?,?)", (dataset_id, symbol, time.time(), json.dumps(info)))
        return info

    def datasets(self) -> list:
        with self._db() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT info FROM datasets ORDER BY created")]

    def dataset(self, dataset_id: str) -> dict:
        with self._db() as db:
            row = db.execute("SELECT info FROM datasets WHERE id=?", (dataset_id,)).fetchone()
        if not row:
            raise NotFound("Dataset tidak ditemukan.")
        return json.loads(row[0])

    def delete_dataset(self, dataset_id: str):
        self.dataset(dataset_id)
        with self._db() as db:
            db.execute("DELETE FROM datasets WHERE id=?", (dataset_id,))
        with self._lock:
            for key in [key for key in self._cache if key[0] == dataset_id]:
                del self._cache[key]
        self.candle_path(dataset_id).unlink()

    # candles

    def _cached(self, key, build):
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            value = self._cache[key] = build()
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
            return value

    def base(self, dataset_id: str):
        def build():
            path = self.candle_path(dataset_id)
            native = rust_bridge.get_native("worker")
            if native is not None:
                return native.read_parquet_ohlcv(str(path), None)
            frame = pd.read_parquet(path)
            return {field: frame[field].to_numpy() for field in FIELDS}

        self.dataset(dataset_id)
        return self._cached((dataset_id,), build)

    def candles(self, dataset_id: str, timeframe: str, day_tz: str, day_hour: int):
        info = self.dataset(dataset_id)
        if timeframe not in TIMEFRAMES:
            raise BadRequest("Timeframe tidak dikenal: %s" % timeframe)
        if TIMEFRAMES[timeframe] < min(info["base_seconds"], TIMEFRAMES["D1"]):
            raise BadRequest("Data dasar lebih kasar daripada %s." % timeframe)
        check_day(day_tz, day_hour)
        return self._cached((dataset_id, timeframe, day_tz, day_hour),
                            lambda: aggregate(self.base(dataset_id), timeframe, day_tz, day_hour))

    # drawings

    def drawings(self, symbol: str) -> list:
        with self._db() as db:
            row = db.execute("SELECT items FROM drawings WHERE symbol=?", (symbol,)).fetchone()
        return json.loads(row[0]) if row else []

    def save_drawings(self, symbol: str, items: list):
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO drawings VALUES (?,?)", (symbol, json.dumps(items)))

    # backtest runs

    def add_run(self, summary: dict, result: dict, log: dict = None) -> str:
        run_id = uuid.uuid4().hex[:12]
        summary = dict(summary, id=run_id, created=int(time.time() * 1000))
        with self._db() as db:
            db.execute("INSERT INTO runs VALUES (?,?,?,?)",
                       (run_id, time.time(), json.dumps(summary), json.dumps(result)))
            if log:
                meta = {key: value for key, value in log.items() if key != "data"}
                db.execute("INSERT INTO decision_logs VALUES (?,?,?)", (run_id, json.dumps(meta), log["data"]))
        return run_id

    def decision_log(self, run_id: str):
        with self._db() as db:
            row = db.execute("SELECT meta, data FROM decision_logs WHERE run_id=?", (run_id,)).fetchone()
        return (json.loads(row[0]), row[1]) if row else None

    def runs(self) -> list:
        with self._db() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT summary FROM runs ORDER BY created DESC")]

    def run(self, run_id: str) -> dict:
        with self._db() as db:
            row = db.execute("SELECT summary, result FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise NotFound("Run tidak ditemukan.")
        run = dict(json.loads(row[0]), **json.loads(row[1]))
        if "trades" in run and "equity" in run:  # a plain backtest run: say what was captured (old runs: legacy)
            run["capture"] = capture.summary(run)
        return run

    # research governance

    def is_locked(self, key: tuple) -> bool:
        with self._db() as db:
            return db.execute('SELECT 1 FROM locks WHERE strategy_sha256=? AND dataset_sha256=? '
                              'AND IFNULL(start,-1)=IFNULL(?,-1) AND IFNULL("end",-1)=IFNULL(?,-1)',
                              key).fetchone() is not None

    def claim_lock(self, key: tuple, run_id: str) -> bool:
        """False when the combination was already executed (also under a race)."""
        try:
            with self._db() as db:
                db.execute('INSERT INTO locks VALUES (?,?,?,?,?)', key + (run_id,))
        except sqlite3.IntegrityError:
            return False
        return True

    def add_trial(self, study_id: str, trial_key: str, run_id: str) -> int:
        """Record a trial (a repeat of an identical one does not count again); return the study's trial count."""
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO trials VALUES (?,?,?)", (study_id, trial_key, run_id))
            return db.execute("SELECT COUNT(*) FROM trials WHERE study_id=?", (study_id,)).fetchone()[0]

    def trial_count(self, study_id: str) -> int:
        with self._db() as db:
            return db.execute("SELECT COUNT(*) FROM trials WHERE study_id=?", (study_id,)).fetchone()[0]

    def set_snapshot(self, run_id: str, snapshot: dict):
        with self._lock, self._db() as db:
            row = db.execute("SELECT summary FROM runs WHERE id=?", (run_id,)).fetchone()
            if row:
                db.execute("UPDATE runs SET summary=? WHERE id=?",
                           (json.dumps(dict(json.loads(row[0]), snapshot=snapshot)), run_id))

    def set_validation(self, run_id: str, validation: dict):
        """Keep the validation result in the run's summary, next to its other metadata."""
        with self._lock, self._db() as db:
            row = db.execute("SELECT summary FROM runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                raise NotFound("Run tidak ditemukan.")
            summary = dict(json.loads(row[0]), validation=validation)
            db.execute("UPDATE runs SET summary=? WHERE id=?", (json.dumps(summary), run_id))

    def delete_run(self, run_id: str):
        self.run(run_id)
        with self._db() as db:  # trials and locks stay: deleting a run must not hide what was tried
            db.execute("DELETE FROM runs WHERE id=?", (run_id,))
            db.execute("DELETE FROM decision_logs WHERE run_id=?", (run_id,))

    # experiments (every attempt is kept, failed and refused ones too)

    def add_experiment(self, record: dict) -> dict:
        record = dict(record, id=uuid.uuid4().hex[:12], created=int(time.time() * 1000))
        with self._db() as db:
            db.execute("INSERT INTO experiments VALUES (?,?,?)", (record["id"], record["created"], json.dumps(record)))
        return record

    def experiments(self) -> list:
        with self._db() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT data FROM experiments ORDER BY created DESC, rowid DESC")]

    def experiment(self, experiment_id: str) -> dict:
        with self._db() as db:
            row = db.execute("SELECT data FROM experiments WHERE id=?", (experiment_id,)).fetchone()
        if not row:
            raise NotFound("Eksperimen tidak ditemukan.")
        return json.loads(row[0])

    # selection studies: criteria, the sealed final period, the audit trail and the one-shot final claim

    def add_study(self, study: dict, seal: dict, check=None) -> bool:
        """Insert the study and its seal together; False when the symbol already has an active seal (also under a race).
        `check()` raises to refuse; it runs under the seal lock, so no seal can appear between it and the insert."""
        try:
            with self.seal_lock():
                if check:
                    check()
                with self._lock, self._db() as db:
                    db.execute("INSERT INTO seals VALUES (?,?,?,?,0)",
                               (study["id"], seal["symbol"], seal["final_start"], seal["final_end"]))
                    db.execute("INSERT INTO selection_studies VALUES (?,?,?)",
                               (study["id"], study["created"], json.dumps(study)))
        except sqlite3.IntegrityError:
            return False
        seal_made(study["id"])
        return True

    def study(self, study_id: str) -> dict:
        with self._db() as db:
            row = db.execute("SELECT data FROM selection_studies WHERE id=?", (study_id,)).fetchone()
        if not row:
            raise NotFound("Study seleksi tidak ditemukan.")
        return json.loads(row[0])

    def studies(self) -> list:
        with self._db() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT data FROM selection_studies ORDER BY created DESC, rowid DESC")]

    def transition(self, study_id: str, allowed, **changes) -> bool:
        """Atomic status change: apply `changes` only while the study is in one of `allowed` states."""
        with self._lock, self._db() as db:
            row = db.execute("SELECT data FROM selection_studies WHERE id=?", (study_id,)).fetchone()
            if not row:
                raise NotFound("Study seleksi tidak ditemukan.")
            data = json.loads(row[0])
            if data["status"] not in allowed:
                return False
            data.update(changes)
            db.execute("UPDATE selection_studies SET data=? WHERE id=?", (json.dumps(data), study_id))
        return True

    def seals(self, symbol: str) -> list:
        """Every sealed period of the market, whatever name the dataset was imported under (selection and lab)."""
        wanted = canonical_symbol(symbol)
        with self._db() as db:
            rows = db.execute("SELECT study_id, symbol, final_start, final_end FROM seals WHERE released=0 UNION ALL "
                              "SELECT 'lab:' || protocol_id, symbol, final_start, final_end FROM lab_seals").fetchall()
        return [{"study_id": r[0], "final_start": r[2], "final_end": r[3]} for r in rows
                if canonical_symbol(r[1]) == wanted]

    def seal_ids(self) -> set:
        """Every active seal of every market; used to tell whether one appeared while an answer was being built."""
        with self._db() as db:
            return {r[0] for r in db.execute("SELECT study_id FROM seals WHERE released=0 UNION ALL "
                                             "SELECT 'lab:' || protocol_id FROM lab_seals")}

    def release_seal(self, study_id: str):
        with self._db() as db:
            db.execute("UPDATE seals SET released=1 WHERE study_id=?", (study_id,))

    def audit_add(self, study_id: str, action: str, detail: dict = None):
        with self._db() as db:
            db.execute("INSERT INTO selection_audit (study_id, ts, action, detail) VALUES (?,?,?,?)",
                       (study_id, time.time(), action, json.dumps(detail or {})))

    def audit(self, study_id: str) -> list:
        with self._db() as db:
            return [{"seq": r[0], "ts": r[1], "action": r[2], "detail": json.loads(r[3])} for r in db.execute(
                "SELECT seq, ts, action, detail FROM selection_audit WHERE study_id=? ORDER BY seq", (study_id,))]

    def claim_final(self, study_id: str) -> bool:
        """The one and only final evaluation of a study: False once claimed, also for a concurrent second request."""
        try:
            with self._db() as db:
                db.execute("INSERT INTO final_claims VALUES (?,?)", (study_id, time.time()))
        except sqlite3.IntegrityError:
            return False
        return True

    # background jobs (status, progress and result of long runs)

    def save_job(self, job: dict):
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO jobs VALUES (?,?,?)", (job["id"], job["created"], json.dumps(job)))

    def jobs(self) -> list:
        with self._db() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT data FROM jobs ORDER BY created DESC")]

    # optional lookups for project summaries (never mutate legacy tables)

    def dataset_optional(self, dataset_id: str):
        with self._db() as db:
            row = db.execute("SELECT info FROM datasets WHERE id=?", (dataset_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def run_meta(self, run_id: str):
        """Return (summary, legacy_capture) or None when the run was deleted."""
        with self._db() as db:
            row = db.execute("SELECT summary, result FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            return None
        summary = json.loads(row[0])
        result = json.loads(row[1])
        legacy = False
        if "trades" in result and "equity" in result and summary.get("kind") != "walk-forward":
            legacy = bool(capture.summary(result)["legacy"])
        return summary, legacy

    def experiment_optional(self, experiment_id: str):
        with self._db() as db:
            row = db.execute("SELECT data FROM experiments WHERE id=?", (experiment_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def study_optional(self, study_id: str):
        with self._db() as db:
            row = db.execute("SELECT data FROM selection_studies WHERE id=?", (study_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def locks_for_runs(self, run_ids: list) -> list:
        if not run_ids:
            return []
        marks = ",".join("?" for _ in run_ids)
        with self._db() as db:
            rows = db.execute(
                'SELECT strategy_sha256, dataset_sha256, start, "end", run_id '
                'FROM locks WHERE run_id IN (%s) ORDER BY rowid DESC' % marks,
                tuple(run_ids),
            ).fetchall()
        return [{"strategy_sha256": r[0], "dataset_sha256": r[1], "start": r[2], "end": r[3], "run_id": r[4]}
                for r in rows]

    # research projects (additive: never deletes or mutates runs, experiments, studies, trials or locks)

    def add_project(self, project: dict) -> dict:
        with self._db() as db:
            db.execute("INSERT INTO projects VALUES (?,?,?,?,?)",
                       (project["id"], project["created_at"], project["updated_at"], project["status"], json.dumps(project)))
        return project

    def projects(self, status: str = None, q: str = None) -> list:
        with self._db() as db:
            if status:
                rows = db.execute("SELECT data FROM projects WHERE status=? ORDER BY updated DESC, created DESC, rowid DESC",
                                  (status,)).fetchall()
            else:
                rows = db.execute("SELECT data FROM projects ORDER BY updated DESC, created DESC, rowid DESC").fetchall()
        items = [json.loads(row[0]) for row in rows]
        if q:
            needle = q.strip().lower()
            if needle:
                items = [p for p in items if needle in (p.get("name") or "").lower()
                         or needle in (p.get("thesis") or "").lower()
                         or needle in (p.get("goal") or "").lower()]
        return items

    def project(self, project_id: str) -> dict:
        with self._db() as db:
            row = db.execute("SELECT data FROM projects WHERE id=?", (project_id,)).fetchone()
        if not row:
            raise NotFound("Proyek tidak ditemukan.")
        return json.loads(row[0])

    def update_project(self, project_id: str, project: dict) -> dict:
        with self._lock, self._db() as db:
            row = db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone()
            if not row:
                raise NotFound("Proyek tidak ditemukan.")
            db.execute("UPDATE projects SET updated=?, status=?, data=? WHERE id=?",
                       (project["updated_at"], project["status"], json.dumps(project), project_id))
        return project

    def delete_project(self, project_id: str):
        self.project(project_id)
        with self._lock, self._db() as db:
            note_ids = [r[0] for r in db.execute(
                "SELECT id FROM project_hypotheses WHERE project_id=?", (project_id,)).fetchall()]
            if note_ids:
                marks = ",".join("?" for _ in note_ids)
                db.execute("DELETE FROM project_hypothesis_revisions WHERE hypothesis_id IN (%s)" % marks, tuple(note_ids))
            db.execute("DELETE FROM project_hypotheses WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM project_items WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM projects WHERE id=?", (project_id,))

    # dated hypothesis notes with append-only immutable revisions

    def _touch_project(self, db, project_id: str, now_ms: int):
        row = db.execute("SELECT data FROM projects WHERE id=?", (project_id,)).fetchone()
        if row:
            proj = dict(json.loads(row[0]), updated_at=now_ms)
            db.execute("UPDATE projects SET updated=?, data=? WHERE id=?", (now_ms, json.dumps(proj), project_id))

    def add_hypothesis(self, project_id: str, note: dict, first_revision: dict) -> dict:
        self.project(project_id)
        with self._lock, self._db() as db:
            db.execute("INSERT INTO project_hypotheses VALUES (?,?,?,?,?,?)",
                       (note["id"], project_id, note["created_at"], note["updated_at"], 1, json.dumps(note)))
            db.execute("INSERT INTO project_hypothesis_revisions VALUES (?,?,?,?)",
                       (note["id"], 1, first_revision["created_at"], json.dumps(first_revision)))
            self._touch_project(db, project_id, note["updated_at"])
        return dict(note, latest_revision=first_revision)

    def add_hypothesis_revision(self, project_id: str, note_id: str, body: str, change_note: str = "",
                                linked_run_id: str = None, linked_experiment_id: str = None,
                                now_ms: int = None) -> dict:
        self.project(project_id)
        now = int(time.time() * 1000) if now_ms is None else int(now_ms)
        with self._lock, self._db() as db:
            row = db.execute("SELECT latest_rev, data FROM project_hypotheses WHERE id=? AND project_id=?",
                             (note_id, project_id)).fetchone()
            if not row:
                raise NotFound("Catatan hipotesis tidak ditemukan.")
            next_rev = int(row[0]) + 1
            note = json.loads(row[1])
            note["latest_rev"] = next_rev
            note["updated_at"] = now
            revision = {
                "hypothesis_id": note_id,
                "rev": next_rev,
                "created_at": now,
                "body": body,
                "change_note": change_note,
                "linked_run_id": linked_run_id,
                "linked_experiment_id": linked_experiment_id,
            }
            db.execute("INSERT INTO project_hypothesis_revisions VALUES (?,?,?,?)",
                       (note_id, next_rev, now, json.dumps(revision)))
            db.execute("UPDATE project_hypotheses SET updated=?, latest_rev=?, data=? WHERE id=?",
                       (now, next_rev, json.dumps(note), note_id))
            self._touch_project(db, project_id, now)
        return dict(note, latest_revision=revision)

    def hypothesis_count(self, project_id: str) -> int:
        with self._db() as db:
            return db.execute("SELECT COUNT(*) FROM project_hypotheses WHERE project_id=?", (project_id,)).fetchone()[0]

    def hypotheses(self, project_id: str) -> list:
        self.project(project_id)
        with self._db() as db:
            rows = db.execute(
                "SELECT id, latest_rev, data FROM project_hypotheses WHERE project_id=? "
                "ORDER BY updated DESC, created DESC, rowid DESC",
                (project_id,),
            ).fetchall()
            out = []
            for note_id, latest_rev, raw in rows:
                note = json.loads(raw)
                rev_row = db.execute(
                    "SELECT data FROM project_hypothesis_revisions WHERE hypothesis_id=? AND rev=?",
                    (note_id, latest_rev),
                ).fetchone()
                note["latest_revision"] = json.loads(rev_row[0]) if rev_row else None
                out.append(note)
        return out

    def hypothesis(self, project_id: str, note_id: str) -> dict:
        self.project(project_id)
        with self._db() as db:
            row = db.execute("SELECT data FROM project_hypotheses WHERE id=? AND project_id=?",
                             (note_id, project_id)).fetchone()
        if not row:
            raise NotFound("Catatan hipotesis tidak ditemukan.")
        return json.loads(row[0])

    def hypothesis_revisions(self, project_id: str, note_id: str) -> list:
        self.hypothesis(project_id, note_id)
        with self._db() as db:
            rows = db.execute(
                "SELECT data FROM project_hypothesis_revisions WHERE hypothesis_id=? ORDER BY rev ASC",
                (note_id,),
            ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def hypothesis_revision(self, project_id: str, note_id: str, rev: int) -> dict:
        self.hypothesis(project_id, note_id)
        with self._db() as db:
            row = db.execute(
                "SELECT data FROM project_hypothesis_revisions WHERE hypothesis_id=? AND rev=?",
                (note_id, rev),
            ).fetchone()
        if not row:
            raise NotFound("Revisi %d tidak ditemukan." % rev)
        return json.loads(row[0])

    def hypotheses_with_revisions(self, project_id: str) -> list:
        notes = self.hypotheses(project_id)
        out = []
        for note in notes:
            revs = self.hypothesis_revisions(project_id, note["id"])
            out.append(dict(note, revisions=revs))
        return out

    def attach_project_item(self, project_id: str, item_kind: str, item_id: str) -> dict:
        self.project(project_id)
        now = int(time.time() * 1000)
        with self._lock, self._db() as db:
            existing = db.execute(
                "SELECT attached FROM project_items WHERE project_id=? AND item_kind=? AND item_id=?",
                (project_id, item_kind, item_id),
            ).fetchone()
            if existing:
                return {"project_id": project_id, "item_kind": item_kind, "item_id": item_id,
                        "attached_at": int(existing[0]), "already_attached": True}
            db.execute("INSERT INTO project_items VALUES (?,?,?,?)", (project_id, item_kind, item_id, now))
            row = db.execute("SELECT data FROM projects WHERE id=?", (project_id,)).fetchone()
            if row:
                proj = dict(json.loads(row[0]), updated_at=now)
                db.execute("UPDATE projects SET updated=?, data=? WHERE id=?", (now, json.dumps(proj), project_id))
        return {"project_id": project_id, "item_kind": item_kind, "item_id": item_id,
                "attached_at": now, "already_attached": False}

    def detach_project_item(self, project_id: str, item_kind: str, item_id: str) -> bool:
        self.project(project_id)
        now = int(time.time() * 1000)
        with self._lock, self._db() as db:
            cur = db.execute("DELETE FROM project_items WHERE project_id=? AND item_kind=? AND item_id=?",
                             (project_id, item_kind, item_id))
            if cur.rowcount:
                row = db.execute("SELECT data FROM projects WHERE id=?", (project_id,)).fetchone()
                if row:
                    proj = dict(json.loads(row[0]), updated_at=now)
                    db.execute("UPDATE projects SET updated=?, data=? WHERE id=?", (now, json.dumps(proj), project_id))
            return cur.rowcount > 0

    def project_items(self, project_id: str, item_kind: str = None) -> list:
        with self._db() as db:
            if item_kind:
                rows = db.execute(
                    "SELECT project_id, item_kind, item_id, attached FROM project_items "
                    "WHERE project_id=? AND item_kind=? ORDER BY attached DESC, rowid DESC",
                    (project_id, item_kind),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT project_id, item_kind, item_id, attached FROM project_items "
                    "WHERE project_id=? ORDER BY attached DESC, rowid DESC",
                    (project_id,),
                ).fetchall()
        return [{"project_id": r[0], "item_kind": r[1], "item_id": r[2], "attached_at": int(r[3])} for r in rows]

    def attached_item_ids(self, item_kind: str, project_id: str = None) -> set:
        with self._db() as db:
            if project_id is not None:
                rows = db.execute("SELECT item_id FROM project_items WHERE project_id=? AND item_kind=?",
                                  (project_id, item_kind)).fetchall()
            else:
                rows = db.execute("SELECT DISTINCT item_id FROM project_items WHERE item_kind=?",
                                  (item_kind,)).fetchall()
        return {r[0] for r in rows}

    def item_project_ids(self, item_kind: str, item_ids: list = None) -> dict:
        with self._db() as db:
            if item_ids is not None:
                if not item_ids:
                    return {}
                marks = ",".join("?" for _ in item_ids)
                rows = db.execute(
                    "SELECT item_id, project_id FROM project_items WHERE item_kind=? AND item_id IN (%s) "
                    "ORDER BY attached DESC" % marks,
                    (item_kind,) + tuple(item_ids),
                ).fetchall()
            else:
                rows = db.execute("SELECT item_id, project_id FROM project_items WHERE item_kind=? ORDER BY attached DESC",
                                  (item_kind,)).fetchall()
        out = {}
        for item_id, proj_id in rows:
            out.setdefault(item_id, []).append(proj_id)
        return out
