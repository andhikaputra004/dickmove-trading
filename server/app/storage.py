"""Local persistence: candles in Parquet, everything else in SQLite."""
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
"""
CACHE_SIZE = 12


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


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        (self.root / "candles").mkdir(parents=True, exist_ok=True)
        self._cache = OrderedDict()
        self._lock = threading.RLock()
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

    def add_study(self, study: dict, seal: dict) -> bool:
        """Insert the study and its seal together; False when the symbol already has an active seal (also under a race)."""
        try:
            with self._lock, self._db() as db:
                db.execute("INSERT INTO seals VALUES (?,?,?,?,0)",
                           (study["id"], seal["symbol"], seal["final_start"], seal["final_end"]))
                db.execute("INSERT INTO selection_studies VALUES (?,?,?)", (study["id"], study["created"], json.dumps(study)))
        except sqlite3.IntegrityError:
            return False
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
