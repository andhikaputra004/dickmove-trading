"""Research studies over frozen protocols (Q6, Q7, Q10): one record per request, evidence rows, seal checked reads.

A study only ever opens the development partitions of frozen protocols, in a child process, and every read of its
result goes through the period seals again."""
import json
import sqlite3
import time
import uuid
import zlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ..aggregate import BadRequest
from ..control import Cancelled
from ..instruments import parse_pair
from ..snapshot import file_sha256
from ..storage import NotFound
from . import spec, stats
from .child import SERVER_DIR, spawn
from .data import DAY_HOUR, DAY_TZ
from .service import Conflict, code_sha256

SCHEMA = """
CREATE TABLE IF NOT EXISTS lab_studies (id TEXT PRIMARY KEY, kind TEXT, idempotency_key TEXT, created REAL,
    status TEXT, data TEXT, result BLOB, UNIQUE (kind, idempotency_key));
CREATE TABLE IF NOT EXISTS lab_evidence (id TEXT PRIMARY KEY, protocol_id TEXT, source_id TEXT, data TEXT);
"""
# what decides a study's numbers, on top of the attempt engine
DESCRIPTIVE = "CI dan p bersifat deskriptif: belum lolos kalibrasi null, bukan dasar promosi."
RETIRED = ("Dihitung dengan metode inferensi lama (batch melintasi gap): CI dan p tidak dipakai, p Holm = 1; "
           "ulangi studi.")
RESEARCH_FILES = ("account.py", "child.py", "factors.py", "kernels.py", "portfolio.py", "research.py", "robustness.py",
                  "studies.py")


def research_sha256() -> str:
    lab = SERVER_DIR / "app" / "lab"
    return spec.digest([code_sha256()] + [file_sha256(lab / n) for n in RESEARCH_FILES if (lab / n).exists()])


def _session(time_ms: int) -> str:
    """The NY 17:00 trading day a moment belongs to, named by the date on which it ends."""
    local = datetime.fromtimestamp(time_ms / 1000, ZoneInfo(DAY_TZ))
    return (local + timedelta(hours=24 - DAY_HOUR) - timedelta(milliseconds=1)).date().isoformat()


def evidence_id(source: str, name: str) -> str:
    return "e" + spec.digest([source, name])[:12]


def study_is_open(lab, study: dict) -> bool:
    """Every source of a study may be read today; a source that is gone counts as closed."""
    try:
        attempt_id = (study.get("params") or {}).get("attempt_id")
        if attempt_id and lab.ledger.attempt(attempt_id)["protocol_id"] not in study["protocol_ids"]:
            return False
        return bool(study["protocol_ids"]) and all(lab.is_open(p) for p in study["protocol_ids"])
    except Exception:  # fail closed
        return False


class Studies:
    def __init__(self, lab):
        self.lab, self.store = lab, lab.store
        with self.store._db() as db:
            db.executescript(SCHEMA)
        with self.store._db() as db:
            db.execute("UPDATE lab_studies SET status='failed', data=json_set(data, '$.error', ?) "
                       "WHERE status='running'", ("Server berhenti saat studi berjalan.",))

    def inputs(self, protocol_id: str) -> tuple:
        """(protocol, what the child may be told about it); refuses drafts, sealed ranges and changed inputs."""
        protocol = self.lab.ledger.protocol(protocol_id)
        if protocol["status"] == "draft":
            raise Conflict("Bekukan protokol sebelum membuat studi.")
        frozen = protocol["frozen"]
        kept, plan = frozen["snapshot"], frozen["plan"]
        self.lab.guard(plan["symbol"], kept["partition"]["start"], kept["partition"]["end"],
                       "partisi pengembangan Lab")
        reason = self.lab._blocked(protocol)
        if reason:
            raise Conflict(reason)
        return protocol, {"protocol_id": protocol_id, "digest": frozen["digest"],
                          "partition": str(self.lab.partition_path(protocol_id).resolve()),
                          "partition_sha256": kept["partition_sha256"], "symbol": plan["symbol"],
                          "tick": plan["tick"], "holdout_start": plan["holdout_start"], "spec": protocol["draft"]}

    def run(self, kind: str, protocol_ids: list, params: dict, key: str, ctl, extra: dict = None,
            sources: dict = None) -> dict:
        """`params` identify the request (same key, same params -> the stored study). `extra` is handed to the
        child as is; `sources` names what the evidence was computed from."""
        request = {"protocol_ids": protocol_ids, "params": params}
        request_sha = spec.digest(request)
        earlier = self._by_key(kind, key)
        if earlier:
            return self._same(earlier, request_sha)
        pairs = [self.inputs(p) for p in protocol_ids]
        record = dict(request, id=uuid.uuid4().hex[:12], kind=kind, request_sha256=request_sha, idempotency_key=key,
                      created=int(time.time() * 1000), code_sha256=research_sha256(), error=None,
                      sources=sources or {})
        try:
            with self.store._db() as db:
                db.execute("INSERT INTO lab_studies VALUES (?,?,?,?,?,?,NULL)",
                           (record["id"], kind, key, time.time(), "running", json.dumps(record)))
        except sqlite3.IntegrityError:
            return self._same(self._by_key(kind, key), request_sha)
        for protocol, _ in pairs:
            self.lab.ledger.audit(protocol["id"], "study_started", {"study_id": record["id"], "kind": kind})
        try:
            job = {"kind": kind, "protocols": [item for _, item in pairs], "params": params, "extra": extra or {}}
            result = spawn("app.lab.research", job, ctl, "Menghitung studi")
            ctl.check()
            self._guard(protocol_ids, "hasil studi Lab (dicek ulang sebelum disimpan)")
            rows = self._evidence(record, pairs, result.pop("evidence", []))
            self._finish(record, "succeeded", result, rows)
        except Cancelled:
            self._finish(record, "cancelled")
            raise
        except BaseException as error:
            record["error"] = str(getattr(error, "detail", error))[-2000:]
            self._finish(record, "failed")
            raise
        return self.view(record["id"])

    def robustness(self, attempt_id: str, params: dict, key: str, ctl) -> dict:
        """Q7 on the stored daily series of one succeeded attempt (read through the seals like any result)."""
        attempt = self.lab.ledger.attempt(attempt_id)
        if attempt["status"] != "succeeded":
            raise Conflict("Uji ketahanan butuh percobaan yang berhasil.")
        attempt, protocol, result = self.lab._readable(attempt_id, "deret harian Lab")
        # one row per setup the control arm ordered: (fold, session of the decision)
        decisions = [[e["fold"], _session(e["decision_at"])] for e in result["events"]
                     if e["type"] == "order" and e["arm"] == "control"]
        extra = {"daily": result["daily"], "decisions": decisions,
                 "other_p": self.lab.other_p(protocol)}
        return self.run("robustness", [protocol["id"]], dict(params, attempt_id=attempt_id), key, ctl, extra,
                        {"attempt_id": attempt_id, "daily_sha256": spec.digest(result["daily"])})

    def portfolio(self, protocol_ids: list, params: dict, key: str, ctl) -> dict:
        """Q10: refused before anything is computed when the markets cannot share an account."""
        protocols = [self.inputs(p)[0] for p in protocol_ids]
        symbols = [p["frozen"]["plan"]["symbol"] for p in protocols]
        if len(set(symbols)) != len(symbols):
            raise BadRequest("Tiap protokol harus untuk simbol berbeda.")
        if len({spec.canonical(p["draft"]["folds"]) for p in protocols}) != 1:
            raise BadRequest("Semua protokol harus memakai pengaturan fold yang sama.")
        currencies = {p["draft"]["account"]["account_currency"].upper() for p in protocols}
        if len(currencies) != 1:
            raise BadRequest("Semua protokol harus memakai mata uang akun yang sama.")
        currency, rates = currencies.pop(), {}
        for protocol, symbol in zip(protocols, symbols):
            fx = protocol["draft"]["account"]["fx_rate"]
            pair = parse_pair(symbol)
            if pair is None:  # audit I: the quote currency is unknown, so it has to be said
                if not fx:
                    raise BadRequest("Mata uang kuotasi %s tidak diketahui: isi fx_rate di protokolnya (nilai 1 unit "
                                     "kuotasi dalam %s; isi 1 bila sudah %s)." % (symbol, currency, currency))
                rates[symbol] = {"rate": float(fx), "inverse": False}
            elif pair[1] == currency:
                rates[symbol] = {"rate": 1.0, "inverse": False}
            elif fx:
                rates[symbol] = {"rate": float(fx), "inverse": False}
            elif pair[0] == currency:
                rates[symbol] = {"rate": 1.0, "inverse": True}
            else:
                raise BadRequest("%s pada akun %s butuh kurs %s/%s: isi fx_rate di protokolnya (triangulasi tidak "
                                 "didukung)." % (symbol, currency, pair[1], currency))
        return self.run("portfolio", protocol_ids, params, key, ctl, {"rates": rates})

    def _same(self, study: dict, request_sha: str) -> dict:
        if study["request_sha256"] != request_sha:
            raise Conflict("Kunci idempotensi ini sudah dipakai untuk permintaan lain.")
        if study["status"] == "running":
            raise Conflict("Permintaan yang sama sedang dihitung.")
        return self.view(study["id"])

    def _evidence(self, record: dict, pairs: list, found: list) -> list:
        digests = [protocol["frozen"]["digest"] for protocol, _ in pairs]
        rows = []
        for item in found:
            row = dict(item, id=evidence_id(record["id"], item["name"]), source_id=record["id"],
                       protocol_id=record["protocol_ids"][0], protocol_digest=digests[0],
                       metric_version=record["code_sha256"][:12], as_of=record["created"])
            rows.append(row)
        return rows

    def _finish(self, record: dict, status: str, result: dict = None, evidence: list = ()):
        blob = None if result is None else zlib.compress(json.dumps(result, allow_nan=False).encode(), 6)
        with self.store._db() as db:
            db.execute("UPDATE lab_studies SET status=?, data=?, result=? WHERE id=? AND status='running'",
                       (status, json.dumps(record), blob, record["id"]))
            for row in evidence:
                db.execute("INSERT OR IGNORE INTO lab_evidence VALUES (?,?,?,?)",
                           (row["id"], row["protocol_id"], row["source_id"], json.dumps(row)))
        for protocol_id in record["protocol_ids"]:
            self.lab.ledger.audit(protocol_id, "study_" + status, {"study_id": record["id"], "error": record["error"]})

    def _row(self, where: str, values: tuple):
        with self.store._db() as db:
            return db.execute("SELECT status, data, result FROM lab_studies WHERE " + where, values).fetchone()

    def _by_key(self, kind: str, key: str):
        row = self._row("kind=? AND idempotency_key=?", (kind, key))
        return None if row is None else dict(json.loads(row[1]), status=row[0])

    def _guard(self, protocol_ids: list, what: str):
        for protocol_id in protocol_ids:
            frozen = self.lab.ledger.protocol(protocol_id)["frozen"]
            seen = frozen["snapshot"]["partition"]
            self.lab.guard(frozen["plan"]["symbol"], seen["start"], seen["end"], what)

    def list(self) -> list:
        with self.store._db() as db:
            rows = db.execute("SELECT status, data FROM lab_studies ORDER BY created DESC").fetchall()
        return [self._shown(dict(json.loads(r[1]), status=r[0])) for r in rows]

    def _shown(self, study: dict) -> dict:
        """A study's record as it may be read today: `sources` hashes the series it was computed from, so it (and a
        stored error) goes as soon as one of its partitions is sealed or cannot be checked."""
        if study_is_open(self.lab, study):
            return study
        return dict({k: v for k, v in study.items() if k not in ("sources", "error")}, sealed=True)

    def view(self, study_id: str) -> dict:
        row = self._row("id=?", (study_id,))
        if row is None:
            raise NotFound("Studi tidak ditemukan.")
        study = dict(json.loads(row[1]), status=row[0])
        if row[2] is None:
            return {"study": self._shown(study), "result": None, "evidence": []}
        self._guard(study["protocol_ids"], "hasil studi Lab")
        with self.store._db() as db:
            evidence = [json.loads(r[0]) for r in db.execute(
                "SELECT data FROM lab_evidence WHERE source_id=? ORDER BY rowid", (study_id,))]
        result = json.loads(zlib.decompress(row[2]))
        self._current(study, result, evidence)
        return {"study": study, "result": result, "evidence": evidence}

    def _current(self, study: dict, result: dict, evidence: list):
        """What a stored study may say today, whenever and by whatever code it was made. The Holm correction is
        recomputed from the family as it may be read now: the stored one may hold a p that has been sealed since."""
        if study["kind"] == "robustness":
            others = self.lab.other_p(self.lab.ledger.protocol(study["protocol_ids"][0]))
            for cases in result["lengths"].values():
                for found in cases.values():
                    found["p_adj"] = stats.holm([found["p"]] + others)[0]
            for row in evidence:
                if "p_raw" in row:
                    row["p_adj"] = stats.holm([row["p_raw"]] + others)[0]
        method = {"robustness": result.get("method"), "portfolio": result.get("paired", {}).get("method")}
        if study["kind"] in method and method[study["kind"]] != stats.METHOD:
            for cases in result.get("lengths", {}).values():
                for found in cases.values():
                    found["p_adj"] = 1.0
            for row in evidence:
                row["quality"] = "insufficient"
                if "p_adj" in row:
                    row["p_adj"] = 1.0
            if RETIRED not in result.setdefault("warnings", []):
                result["warnings"].append(RETIRED)
        # older studies kept this: wrong for an analytic p, and its comparison count was that of the day
        if "warnings" in result:
            result["warnings"] = [w for w in result["warnings"] if not w.startswith("Resolusi 1/(R+1)")]
        result["inference"] = stats.inference()
        if result["inference"] == "descriptive":
            if DESCRIPTIVE not in result.setdefault("warnings", []):
                result["warnings"].append(DESCRIPTIVE)
            for row in evidence:
                row["inference"] = "descriptive"
