"""Paper protocols, attempts, segment import, commands and the daily table.

Input is only ever bytes the user uploads: there is no path, URL or dataset argument, and nothing here opens the
research stores. Processing = the reducer consuming the committed input prefix from the last checkpoint."""
import csv
import hashlib
import io
import json
import time
import uuid
from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone

from ..lab.spec import canonical
from . import calendar, journal as ledger, protocol, shadow
from .reducer import ARMS, SYMBOL, Reducer

COLUMNS = ["time"] + ["%s_%s" % (side, f) for side in ("bid", "ask") for f in ("open", "high", "low", "close")]
CHUNK = 1440  # inputs per commit: about one day of M1
MAX_ROWS = 200_000
MAX_BYTES = 32 * 1024 * 1024


class Refused(ValueError):
    pass


class Conflict(RuntimeError):
    pass


class Sealed(RuntimeError):
    """The attempt was computed from a period that is sealed now."""


SEALED_NOTE = "Periode final disegel: hasil attempt ini disembunyikan."


class Missing(KeyError):
    def __str__(self):
        return self.args[0]


def parse_segment(data: bytes, holidays=()) -> list:
    """Strict CSV -> bars in integer ticks. The whole file is refused on the first thing that is wrong."""
    if len(data) > MAX_BYTES:
        raise Refused("Berkas terlalu besar.")
    try:
        reader = csv.reader(io.StringIO(data.decode("utf-8")))
        if next(reader, None) != COLUMNS:
            raise Refused("Kolom harus persis: %s." % ",".join(COLUMNS))
        out, previous = [], None
        for line, row in enumerate(reader, 2):
            if len(row) != len(COLUMNS):
                raise Refused("Baris %d: jumlah kolom salah." % line)
            if len(row[0]) != 20 or row[0][10] != "T" or row[0][19] != "Z":
                raise Refused("Baris %d: waktu harus berbentuk 2027-01-11T12:00:00Z." % line)
            stamp = datetime.fromisoformat(row[0][:19]).replace(tzinfo=timezone.utc)
            t = int(stamp.timestamp()) * 1000
            if t % calendar.MINUTE or (previous is not None and t <= previous):
                raise Refused("Baris %d: waktu harus menit bulat dan urut naik tanpa ganda." % line)
            ticks = []
            for text in row[1:]:
                value = float(text) * 100_000
                if not 0 < value < 10 ** 8 or abs(value - round(value)) > 1e-4:
                    raise Refused("Baris %d: harga atau presisi tidak sah (tick 0,00001)." % line)
                ticks.append(int(round(value)))
            bid, ask = ticks[:4], ticks[4:]
            for o, h, low, c in (bid, ask):
                if not low <= min(o, c) <= max(o, c) <= h:
                    raise Refused("Baris %d: OHLC tidak konsisten." % line)
            if any(a < b for b, a in zip(bid, ask)):
                raise Refused("Baris %d: bid lebih tinggi dari ask." % line)
            if not calendar.is_open(t, holidays):
                raise Refused("Baris %d: pasar tutup pada %s." % (line, row[0]))
            previous = t
            out.append([t] + ticks)
            if len(out) > MAX_ROWS:
                raise Refused("Terlalu banyak baris dalam satu segmen.")
    except (UnicodeDecodeError, csv.Error, ValueError) as error:
        if isinstance(error, Refused):
            raise
        raise Refused("Berkas tidak bisa dibaca: %s" % str(error)[:120])
    if not out:
        raise Refused("Berkas tidak berisi bar.")
    return out


class Paper:
    def __init__(self, folder, sealed=None, clock=None, backend=None, lock=None, committed=None):
        """`lock()` is held while no seal can be added; `committed()` is told, under it, that the answer is decided."""
        self.journal = ledger.Journal(folder)
        self.sealed = sealed or (lambda symbol, start, end: False)
        self.lock, self.committed = lock or nullcontext, committed or (lambda: None)
        self.clock = clock or (lambda: int(time.time() * 1000))
        self.backend = backend

    # --- protocols and attempts ---

    def freeze(self, draft: dict) -> dict:
        record = protocol.freeze(draft, self.clock())
        with self.journal.write() as db:  # the first freeze of a manifest keeps its time
            db.execute("INSERT OR IGNORE INTO protocol VALUES (?,?,?,?)",
                       (record["protocol_id"], canonical(record["manifest"]), record["frozen_at"], record["mode"]))
        return self.protocol(record["protocol_id"])

    def protocol(self, protocol_id: str) -> dict:
        row = self.journal.one("SELECT * FROM protocol WHERE protocol_id=?", protocol_id)
        if not row:
            raise Missing("Protokol tidak ditemukan.")
        row["manifest"] = json.loads(row["manifest"])
        return row

    def protocols(self) -> list:
        return [self.protocol(r["protocol_id"]) for r in
                self.journal.rows("SELECT protocol_id FROM protocol ORDER BY frozen_at DESC, protocol_id")]

    def create_attempt(self, protocol_id: str) -> dict:
        self.protocol(protocol_id)
        attempt_id = uuid.uuid4().hex[:16]
        with self.journal.write() as db:
            db.execute("INSERT INTO attempt VALUES (?,?,?,NULL)", (attempt_id, protocol_id, self.clock()))
        return self.view(attempt_id)

    def attempts(self) -> list:
        return [self._hidden(r["attempt_id"]) if self._closed(r["attempt_id"]) else self.view(r["attempt_id"])
                for r in self.journal.rows("SELECT attempt_id FROM attempt ORDER BY created DESC, attempt_id")]

    def _closed(self, attempt_id: str) -> bool:
        return any(self.sealed(SYMBOL, s["start"], s["stop"] - 1) for s in
                   self.journal.rows("SELECT start, stop FROM segment WHERE attempt_id=?", attempt_id))

    def _open(self, attempt_id: str):
        if self._closed(attempt_id):
            raise Sealed(SEALED_NOTE)

    def _hidden(self, attempt_id: str) -> dict:
        """Which attempt it is, never anything that came out of its data."""
        row, record = self._attempt(attempt_id)
        return {"attempt_id": attempt_id, "protocol_id": row["protocol_id"], "mode": record["mode"],
                "frozen_at": record["frozen_at"], "sealed": True, "sealed_note": SEALED_NOTE, "status": "TERSEGEL",
                "last_seq": 0, "processed_seq": 0, "digest": "", "last_bar": None, "last_gap": None, "setups": 0,
                "arms": {}, "segments": []}

    def _attempt(self, attempt_id: str) -> tuple:
        row = self.journal.one("SELECT * FROM attempt WHERE attempt_id=?", attempt_id)
        if not row:
            raise Missing("Attempt tidak ditemukan.")
        return row, self.protocol(row["protocol_id"])

    def _engine(self, record: dict) -> Reducer:
        if record["manifest"]["build"]["code_sha256"] != protocol.code_sha256() \
                or record["manifest"]["calendar"]["tzdata"] != calendar.tzdata_version():
            raise Conflict("Kode mesin atau tzdata berubah sejak freeze. Buat protokol baru.")
        return Reducer(record["manifest"], backend=self.backend)

    def view(self, attempt_id: str) -> dict:
        row, record = self._attempt(attempt_id)
        self._open(attempt_id)
        last = self.journal.one("SELECT COALESCE(MAX(seq),0) AS s FROM input WHERE attempt_id=?", attempt_id)["s"]
        stored = self.journal.one("SELECT seq, state FROM checkpoint WHERE attempt_id=?", attempt_id)
        out = {"attempt_id": attempt_id, "protocol_id": row["protocol_id"], "mode": record["mode"],
               "frozen_at": record["frozen_at"], "last_seq": last, "processed_seq": 0, "digest": "",
               "status": "FROZEN", "last_bar": None, "arms": {}, "last_gap": None, "setups": 0,
               "segments": self.journal.rows("SELECT no, sha256, chain, start, stop, rows, applied, status, reason, "
                                             "received_at FROM segment WHERE attempt_id=? ORDER BY no", attempt_id)}
        if stored:
            try:
                state = json.loads(stored["state"])
                engine = Reducer(record["manifest"], backend=self.backend)
                engine.load(state)
                out.update(processed_seq=stored["seq"], digest=state["digest"], status=engine.status(),
                           last_bar=state["last_ts"],
                           arms={n: {k: state["arms"][n][k] for k in ("cash", "equity", "position", "order")}
                                 for n in ARMS})
            except (ValueError, KeyError, TypeError):
                out["status"] = "FAILED"
        gap = self.journal.one("SELECT payload FROM event WHERE attempt_id=? AND kind='gap' ORDER BY cursor DESC "
                               "LIMIT 1", attempt_id)
        out["last_gap"] = gap and json.loads(gap["payload"])
        if row["failed"]:
            out.update(status="FAILED", reason=row["failed"])
        return out

    # --- writing ---

    def _locked(self, attempt_id: str, work):
        row, record = self._attempt(attempt_id)
        if row["failed"]:
            raise Conflict("Attempt gagal tertutup: %s" % row["failed"])
        token = self.journal.acquire(attempt_id, uuid.uuid4().hex, self.clock())
        try:
            engine = self._engine(record)
            self._process(attempt_id, token, engine)  # anything left over from a crash comes first
            return work(token, engine, record)
        except ledger.Corrupt as error:
            self.journal.fail(attempt_id, str(error))
            raise
        finally:
            self.journal.release(attempt_id, token)

    def _process(self, attempt_id: str, token: int, engine: Reducer) -> int:
        done, state = self.journal.checkpoint(attempt_id)
        if state:
            engine.load(state)
        total = 0
        previous = self.journal.one("SELECT hash FROM input WHERE attempt_id=? AND seq=?", attempt_id, done)
        chain = previous["hash"] if previous else ""
        while True:
            pending = self.journal.rows("SELECT seq, payload, hash FROM input WHERE attempt_id=? AND seq>? ORDER BY seq "
                                        "LIMIT ?", attempt_id, done, CHUNK)
            if not pending:
                return total
            steps = []
            for row in pending:
                chain = ledger.sha(chain + row["payload"])
                if chain != row["hash"]:
                    raise ledger.Corrupt("Rantai hash input rusak di seq %d." % row["seq"])
                events = engine.apply(json.loads(row["payload"]))
                steps.append((row["seq"], engine.digest, events))
            done = pending[-1]["seq"]
            self.journal.commit_step(attempt_id, token, steps, (done, engine.dump()), self.clock())
            total += len(steps)

    def resume_processing(self, attempt_id: str) -> dict:
        self._attempt(attempt_id)
        self._open(attempt_id)
        self._locked(attempt_id, lambda *a: None)
        return self.view(attempt_id)

    def import_segment(self, attempt_id: str, data: bytes) -> dict:
        def work(token, engine, record):
            manifest = record["manifest"]
            digest = hashlib.sha256(data).hexdigest()
            known = self.journal.one("SELECT * FROM segment WHERE attempt_id=? AND sha256=?", attempt_id, digest)
            if known:
                with self.lock():  # even "you sent this before" is not said of a sealed attempt
                    self._open(attempt_id)
                    self.committed()
                return dict(known, status="duplicate" if known["status"] == "accepted" else known["status"], applied=0)
            bars = parse_segment(data, tuple(manifest["holidays"]))
            start, stop = bars[0][0], bars[-1][0] + calendar.MINUTE
            if self.sealed(SYMBOL, start, stop - 1):
                raise Refused("Segmen menyentuh periode yang disegel Lab/seleksi.")
            if record["mode"] == "prospective" and stop > self.clock():
                raise Refused("Data bertanggal di masa depan: periksa zona waktu berkas (harus UTC).")
            if record["mode"] == "prospective" and start < record["frozen_at"] \
                    and digest not in manifest["warmup_segments"]:
                raise Refused("Data sebelum freeze hanya boleh dari segmen warmup yang tercatat di manifest.")
            last = self.journal.one("SELECT MAX(ts) AS t FROM input WHERE attempt_id=?", attempt_id)["t"]
            fresh, reason = bars, None
            if last is not None and start <= last:
                stored = {r["ts"]: r["payload"] for r in self.journal.rows(
                    "SELECT ts, payload FROM input WHERE attempt_id=? AND ts BETWEEN ? AND ?", attempt_id, start,
                    stop)}
                old = [b for b in bars if b[0] <= last]
                fresh = bars[len(old):]
                if any(stored.get(b[0]) != canonical(["bar"] + b) for b in old):
                    reason = "Tumpang tindih berbeda isi atau mengisi mundur periode yang sudah diproses."
            if engine.sealed:
                reason = "Attempt sudah disegel."
            previous = self.journal.one("SELECT chain FROM segment WHERE attempt_id=? ORDER BY no DESC LIMIT 1",
                                        attempt_id)
            number = self.journal.one("SELECT COUNT(*) AS n FROM segment WHERE attempt_id=?", attempt_id)["n"] + 1
            segment = {"no": number, "sha256": digest, "start": start, "stop": stop, "rows": len(bars),
                       "chain": ledger.sha((previous["chain"] if previous else "") + digest),
                       "applied": 0 if reason else len(fresh), "received_at": self.clock(),
                       "status": "quarantined" if reason else "accepted", "reason": reason}
            with self.lock():  # asked again where it counts: no seal can appear between this and the commit
                self._open(attempt_id)
                if self.sealed(SYMBOL, start, stop - 1):
                    raise Refused("Segmen menyentuh periode yang disegel Lab/seleksi.")
                self.journal.append_inputs(attempt_id, token, [] if reason else [["bar"] + b for b in fresh],
                                           segment["received_at"], segment)
                self.committed()
            self._process(attempt_id, token, engine)
            return segment

        self._attempt(attempt_id)
        self._open(attempt_id)  # before anything is looked up or processed: a sealed attempt answers nothing
        return self._locked(attempt_id, work)

    def command(self, attempt_id: str, name: str, reason: str, expected_seq: int, key: str = None) -> dict:
        if name not in ("pause", "resume", "stop", "seal") or not reason.strip() or len(reason) > 500:
            raise Refused("Perintah harus pause, resume, stop, atau seal, disertai alasan.")

        def work(token, engine, record):
            stored = self._answered(key, request)  # the first request may have committed while we waited
            if stored is not None:
                return stored
            current = self.journal.one("SELECT COALESCE(MAX(seq),0) AS s FROM input WHERE attempt_id=?",
                                       attempt_id)["s"]
            if current != expected_seq:
                raise Conflict("Keadaan sudah berubah (seq %d, bukan %d). Muat ulang." % (current, expected_seq))
            if engine.sealed:
                raise Conflict("Attempt sudah disegel.")
            now = self.clock()
            eligible = effective = now  # prospective: it acts on bars from the moment it was given
            last = self.journal.one("SELECT MAX(ts) AS t FROM input WHERE attempt_id=?", attempt_id)["t"]
            if record["mode"] == "exploration" and last is not None:  # historical data: the next bar of the tape
                effective = last + calendar.MINUTE
                eligible = effective + record["manifest"]["latency_ms"]
            elif record["mode"] == "exploration":
                effective = 0
            item = ["cmd", name, reason, now, eligible, effective]
            preview = self._engine(record)
            preview.load(json.loads(canonical(engine.dump())))
            preview.apply(item)
            response = {"seq": current + 1, "status": preview.status()}
            with self.lock():
                self._open(attempt_id)
                self.journal.append_inputs(attempt_id, token, [item], now,
                                           request=key and (key, ledger.sha(canonical(request)), canonical(response)))
                self.committed()
            self._process(attempt_id, token, engine)
            return response

        request = ["command", attempt_id, name, reason, expected_seq]
        self._open(attempt_id)  # its answer says what state the data led to
        found = self._answered(key, request)
        return found if found is not None else self._locked(attempt_id, work)

    def idempotent(self, key, request, work):
        """The same key with the same request returns the first answer; with another request it conflicts."""
        found = self._answered(key, request)
        if found is not None:
            return found
        response = work()
        if key:
            with self.journal.write() as db:
                db.execute("INSERT OR IGNORE INTO request VALUES (?,?,?)",
                           (key, ledger.sha(canonical(request)), canonical(response)))
        return response

    def _answered(self, key, request):
        found = key and self.journal.one("SELECT * FROM request WHERE key=?", key)
        if not found:
            return None
        if found["sha256"] != ledger.sha(canonical(request)):
            raise Conflict("Idempotency-Key sudah dipakai untuk permintaan lain.")
        return json.loads(found["response"])

    # --- reading ---

    def events(self, attempt_id: str, after_seq: int = 0, limit: int = 500, kinds=None) -> dict:
        """Events of whole inputs after `after_seq`, oldest first; `next_after_seq` continues from there."""
        self._attempt(attempt_id)
        self._open(attempt_id)
        where, args = "attempt_id=? AND seq>?", [attempt_id, after_seq]
        if kinds:
            where += " AND kind IN (%s)" % ",".join("?" * len(kinds))
            args += list(kinds)
        rows = self.journal.rows("SELECT seq, ordinal, payload FROM event WHERE %s ORDER BY seq, ordinal LIMIT ?"
                                 % where, *args, limit + 1)
        more = len(rows) > limit
        if more:  # never cut one input in half
            cut = rows[limit]["seq"]
            rows = [r for r in rows[:limit] if r["seq"] < cut] or self.journal.rows(
                "SELECT seq, ordinal, payload FROM event WHERE %s AND seq=? ORDER BY ordinal" % where, *args, cut)
        events = [dict(json.loads(r["payload"]), seq=r["seq"], ordinal=r["ordinal"]) for r in rows]
        return {"events": events, "next_after_seq": events[-1]["seq"] if more and events else None}

    def daily(self, attempt_id: str) -> dict:
        _, record = self._attempt(attempt_id)
        self._open(attempt_id)
        holidays = record["manifest"]["holidays"]
        rows = [json.loads(r["payload"]) for r in self.journal.rows(
            "SELECT payload FROM event WHERE attempt_id=? AND kind='daily' ORDER BY seq, ordinal", attempt_id)]
        by_date = {r["date"]: r for r in rows}
        days = []
        if rows:
            day, end = date.fromisoformat(rows[0]["date"]), date.fromisoformat(rows[-1]["date"])
            while day <= end:
                name = day.isoformat()
                if name in by_date:
                    days.append({k: by_date[name][k] for k in ("date", "quality", "d_bp", "control", "bos")})
                elif day.weekday() < 5 and name not in holidays:
                    days.append({"date": name, "quality": "missing", "d_bp": None, "control": None, "bos": None})
                day += timedelta(days=1)
        values = [d["d_bp"] for d in days if d["d_bp"] is not None]
        return {"days": days, "summary": {
            "valid_days": len(values), "gap_days": sum(d["quality"] == "gap" for d in days),
            "missing_days": sum(d["quality"] == "missing" for d in days),
            "mean_d_bp": sum(values) / len(values) if values else None,
            "flat_days": sum(v == 0 for v in values), "promotion": False,
            "note": "Deskriptif saja: tanpa selang kepercayaan, tanpa promosi."}}

    def reconcile(self, attempt_id: str) -> dict:
        self._attempt(attempt_id)
        self._open(attempt_id)
        return shadow.compare(self.journal.path, attempt_id, backend=self.backend)
