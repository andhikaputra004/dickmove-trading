"""Local persistence: candles in Parquet, everything else in SQLite."""
import json
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path

import pandas as pd

from . import capture
from .aggregate import FIELDS, TIMEFRAMES, BadRequest, aggregate, check_day

SCHEMA = """
CREATE TABLE IF NOT EXISTS datasets (id TEXT PRIMARY KEY, symbol TEXT, created REAL, info TEXT);
CREATE TABLE IF NOT EXISTS drawings (symbol TEXT PRIMARY KEY, items TEXT);
CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, created REAL, summary TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, created REAL, data TEXT);
CREATE TABLE IF NOT EXISTS experiments (id TEXT PRIMARY KEY, created REAL, data TEXT);
CREATE TABLE IF NOT EXISTS trials (study_id TEXT, trial_key TEXT, run_id TEXT, PRIMARY KEY (study_id, trial_key));
CREATE TABLE IF NOT EXISTS locks (strategy_sha256 TEXT, dataset_sha256 TEXT, start INTEGER, "end" INTEGER, run_id TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS locks_key ON locks (strategy_sha256, dataset_sha256, IFNULL(start, -1), IFNULL("end", -1));
"""
CACHE_SIZE = 12


class NotFound(LookupError):
    pass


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
            frame = pd.read_parquet(self.candle_path(dataset_id))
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

    def add_run(self, summary: dict, result: dict) -> str:
        run_id = uuid.uuid4().hex[:12]
        summary = dict(summary, id=run_id, created=int(time.time() * 1000))
        with self._db() as db:
            db.execute("INSERT INTO runs VALUES (?,?,?,?)",
                       (run_id, time.time(), json.dumps(summary), json.dumps(result)))
        return run_id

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

    # background jobs (status, progress and result of long runs)

    def save_job(self, job: dict):
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO jobs VALUES (?,?,?)", (job["id"], job["created"], json.dumps(job)))

    def jobs(self) -> list:
        with self._db() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT data FROM jobs ORDER BY created DESC")]
