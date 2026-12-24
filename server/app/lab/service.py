"""Protocol life cycle (draft -> frozen -> running -> reviewed / failed), attempts, and what may be shown.

Every read of results goes through the period seals again, so a seal that appeared after a run still closes it."""
import importlib.util
import platform
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow

from .. import rust_bridge, selection
from ..aggregate import BadRequest
from ..backtest import ENGINE_VERSION
from ..control import Cancelled
from ..instruments import contract_size
from ..sealing import Gate
from ..snapshot import file_sha256
from ..storage import canonical_symbol
from . import data, detector, spec, stats
from .child import TIMEOUT_SECONDS, spawn
from .ledger import Ledger
from .runner import Market

SERVER_DIR = Path(__file__).resolve().parents[2]


class Conflict(Exception):
    pass


# stands in for free error text (it may carry a child's stderr) once its source may not be read
HIDDEN_ERROR = "disembunyikan: periode disegel atau sumber tidak bisa diperiksa"


# the lab files that decide what an attempt computes; research modules (Q6-Q10) are deliberately not among them,
# so that adding one does not block every frozen protocol
RESULT_FILES = ("data.py", "detector.py", "runner.py", "spec.py", "stats.py")


def code_sha256() -> str:
    """One hash over the code that decides a result."""
    app = SERVER_DIR / "app"
    files = [app / "lab" / n for n in RESULT_FILES] + [app / n for n in (
        "backtest.py", "aggregate.py", "capture.py", "instruments.py", "validation.py", "worker.py")]
    return spec.digest([ENGINE_VERSION, detector.VERSION] + [file_sha256(f) for f in files])


def deps() -> dict:
    out = {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
           "pyarrow": pyarrow.__version__, "rust_engine": rust_bridge.global_mode(), "native_sha256": None}
    found = importlib.util.find_spec(rust_bridge.NATIVE_MODULE)
    if rust_bridge.get_native() is not None and found and found.origin:
        package = Path(found.origin).parent
        libraries = sorted(package.glob("*.so")) + sorted(package.glob("*.pyd"))
        out["native_sha256"] = file_sha256(libraries[0] if libraries else found.origin)
    return out


class Lab:
    def __init__(self, store, guard):
        """`guard(symbol, start, end, what)` refuses a range that touches a sealed period."""
        self.store, self.guard = store, guard
        self.ledger = Ledger(store)
        self.partitions = store.root / "lab" / "partitions"

    def partition_path(self, protocol_id: str) -> Path:
        return self.partitions / ("%s.parquet" % protocol_id)

    # ---- drafts

    def _checked(self, raw: dict) -> dict:
        draft = spec.Draft.model_validate(raw).model_dump()
        self.store.dataset(draft["dataset_id"])
        return draft

    def create(self, raw: dict) -> dict:
        return self.ledger.add_protocol(self._checked(raw))

    def update(self, protocol_id: str, raw: dict) -> dict:
        protocol = self.ledger.protocol(protocol_id)
        protocol["draft"] = self._checked(raw)
        if protocol["status"] != "draft" or not self.ledger.update_draft(protocol):
            raise Conflict("Protokol sudah beku dan tidak bisa diubah; duplikasi untuk membuat varian.")
        self.ledger.audit(protocol_id, "updated")
        return protocol

    def duplicate(self, protocol_id: str) -> dict:
        parent = self.ledger.protocol(protocol_id)
        return self.ledger.add_protocol(dict(parent["draft"], name=(parent["draft"]["name"] + " (anak)")[:120]), parent)

    # ---- preview and freeze

    def _plan(self, protocol: dict) -> dict:
        """What freezing would fix. Reads only what lies before the holdout boundary."""
        draft = protocol["draft"]
        info = self.store.dataset(draft["dataset_id"])
        symbol = canonical_symbol(info["symbol"])
        boundary = data.holdout_boundary(info["start"], info["end"], draft["holdout_fraction"])
        seals = self.store.seals(symbol)
        studies = [s["study_id"] for s in seals if not s["study_id"].startswith("lab:")]
        if studies:
            raise Conflict("Study seleksi %s masih menyegel %s; selesaikan evaluasi final-nya dulu, supaya holdout Lab "
                           "tidak menguncinya selamanya." % (studies[0], symbol))
        sealed = [seal["final_start"] for seal in seals]
        boundary = min([boundary] + sealed)
        if boundary <= info["start"]:
            raise BadRequest("Seluruh dataset berada di dalam periode yang disegel.")
        changed = []
        if protocol["parent_id"]:
            parent = self.ledger.protocol(protocol["parent_id"])
            changed = spec.differences(parent["draft"], draft)
        gate = Gate(self.store)
        touched = [run["id"] for run in self.store.runs()
                   if canonical_symbol(gate.symbol_or_none(run)) == symbol
                   and selection.intersects(gate.data_start(run), gate.data_end(run), boundary, info["end"])]
        opened = [study["id"] for study in self.store.studies()
                  if canonical_symbol(study.get("symbol")) == symbol and study.get("status") == "final_evaluated"
                  and study["final_period"]["end"] >= boundary]
        tick = draft["tick"] or spec.default_tick(symbol)
        return {"symbol": symbol, "holdout_start": boundary, "holdout_end": info["end"], "tick": tick,
                "changed": changed, "seen_before": {"runs": touched, "final_evaluations": opened},
                "suggested_contract_size": contract_size(symbol), "family_trials": len(self._trials(symbol))}

    def preview(self, protocol_id: str) -> dict:
        protocol = self.ledger.protocol(protocol_id)
        if protocol["status"] != "draft":
            plan = protocol["frozen"]["plan"]
            return dict(plan, family_trials=len(self._trials(plan["symbol"])))
        plan = self._plan(protocol)
        source = self.store.candle_path(protocol["draft"]["dataset_id"])
        market = Market(data.read_before(source, plan["holdout_start"]))
        try:
            folds = market.folds(protocol["draft"]["folds"])
        except ValueError as error:
            raise BadRequest(str(error))
        times, ends = market.m15["time"], market.m15["end"]
        plan["folds"] = [{"fold": f["fold"], "train_start": int(times[f["train_start"]]),
                          "train_end": int(ends[f["train_end"] - 1]), "test_start": int(times[f["test_start"]]),
                          "test_end": int(ends[f["test_end"] - 1])} for f in folds]
        return plan

    def freeze(self, protocol_id: str) -> dict:
        """The status, the plan against the seals as they are now, the partition and the seal are one step, also
        against another process: a second freeze reads what the first one stored."""
        with self.store.seal_lock():
            return self._frozen(protocol_id)

    def _frozen(self, protocol_id: str) -> dict:
        protocol = self.ledger.protocol(protocol_id)
        if protocol["status"] != "draft":
            raise Conflict("Protokol sudah beku.")
        if protocol["parent_id"]:
            if self.ledger.protocol(protocol["parent_id"])["status"] == "draft":
                raise Conflict("Bekukan induknya dulu.")
        plan = self.preview(protocol_id)
        if protocol["parent_id"] and len(plan["changed"]) != 1:
            raise BadRequest("Varian harus mengubah tepat satu hal dari induknya; sekarang: %s."
                             % (", ".join(plan["changed"]) or "tidak ada"))
        draft = protocol["draft"]
        source = self.store.candle_path(draft["dataset_id"])
        target = self.partition_path(protocol_id)
        try:
            return self._store_frozen(protocol, plan, source, target)
        except BaseException:
            # only a partition nothing refers to: once the freeze is stored (a later audit entry failed), it stays
            if self.ledger.protocol(protocol_id)["status"] == "draft":
                target.unlink(missing_ok=True)
            raise

    def _store_frozen(self, protocol: dict, plan: dict, source: Path, target: Path) -> dict:
        protocol_id, draft = protocol["id"], protocol["draft"]
        written = data.write_partition(source, target, plan["holdout_start"])
        snapshot = {"dataset_id": draft["dataset_id"], "dataset_sha256": file_sha256(source),
                    "partition_sha256": file_sha256(target), "partition": written,
                    "engine_sha256": code_sha256(), "deps": deps()}
        frozen = {"plan": plan, "snapshot": snapshot, "frozen_at": int(time.time() * 1000),
                  "rule_spec": dict(draft["rule"], require_bos=True),
                  "control_spec": dict(draft["rule"], require_bos=False),
                  "digest": spec.digest({"draft": spec.semantic(draft), "tick": plan["tick"], "symbol": plan["symbol"],
                                         "holdout_start": plan["holdout_start"],
                                         "dataset_sha256": snapshot["dataset_sha256"]})}
        protocol.update(status="frozen", frozen=frozen)
        seal = {"symbol": plan["symbol"], "final_start": plan["holdout_start"], "final_end": plan["holdout_end"]}
        if not self.ledger.freeze(protocol, seal):
            raise Conflict("Protokol sudah beku.")
        self.ledger.audit(protocol_id, "frozen", {"digest": frozen["digest"], "seal": seal,
                                                  "seen_before": plan["seen_before"]})
        return protocol

    # ---- migration

    def migrate(self, protocol_id: str) -> dict:
        """The same question on the engine of today (audit C): not a variant. The draft is copied unchanged and frozen
        with the parent's own holdout boundary; only the engine, the dependencies and so the hashes are new. The
        parent, its seal and its results stay. A variant still has to change exactly one thing."""
        parent = self.ledger.protocol(protocol_id)
        if parent["status"] == "draft":
            raise Conflict("Draf belum dibekukan; tidak ada yang perlu dimigrasi.")
        frozen = parent["frozen"]
        kept, plan = frozen["snapshot"], frozen["plan"]
        engine, current = code_sha256(), deps()
        if engine == kept["engine_sha256"] and current == kept["deps"]:
            raise Conflict("Mesin dan dependensi sama dengan saat dibekukan; jalankan protokol ini langsung.")
        # looked up, written and sealed as one: a timeout of the lock comes before anything exists, and two requests
        # at once make one child
        with self.store.seal_lock():
            return self._migrated(parent, engine, current)

    def _migrated(self, parent: dict, engine: str, current: dict) -> dict:
        protocol_id, frozen = parent["id"], parent["frozen"]
        kept, plan = frozen["snapshot"], frozen["plan"]
        for other in self.ledger.family(parent["family_id"]):
            if (other.get("lineage") or {}).get("migrated_from") == protocol_id and other["status"] != "draft" \
                    and other["frozen"]["snapshot"]["engine_sha256"] == engine \
                    and other["frozen"]["snapshot"]["deps"] == current:
                self._note_migration(protocol_id, other)  # an entry that failed after the commit is written now
                return other
        self.guard(plan["symbol"], kept["partition"]["start"], kept["partition"]["end"], "migrasi protokol Lab")
        source = self.store.candle_path(kept["dataset_id"])
        try:
            unchanged = file_sha256(source) == kept["dataset_sha256"]
        except OSError:
            unchanged = False
        if not unchanged:
            raise Conflict("Dataset induk hilang atau berubah; migrasi butuh data yang sama persis.")
        child = self.ledger.new_record(parent["draft"], parent)
        target = self.partition_path(child["id"])
        try:
            self._store_migrated(child, parent, source, target, engine, current)
        except BaseException:
            # only what nothing refers to: once the child is stored (a later audit entry failed), its partition stays
            if not self.ledger.stored(child["id"]):
                target.unlink(missing_ok=True)
            raise
        return child

    def _store_migrated(self, child: dict, parent: dict, source: Path, target: Path, engine: str, current: dict):
        protocol_id, frozen = parent["id"], parent["frozen"]
        kept, plan = frozen["snapshot"], frozen["plan"]
        written = data.write_partition(source, target, plan["holdout_start"])
        snapshot = dict(kept, partition_sha256=file_sha256(target), partition=written, engine_sha256=engine,
                        deps=current)
        lineage = {"migrated_from": protocol_id, "parent_digest": frozen["digest"],
                   "from_engine_sha256": kept["engine_sha256"], "to_engine_sha256": engine,
                   "version": (parent.get("lineage") or {}).get("version", 1) + 1}
        child.update(status="frozen", lineage=lineage, frozen=dict(
            frozen, plan=dict(plan, changed=[]), snapshot=snapshot, frozen_at=int(time.time() * 1000),
            digest=spec.digest([frozen["digest"], engine, current])))
        seal = {"symbol": plan["symbol"], "final_start": plan["holdout_start"], "final_end": plan["holdout_end"]}
        self.ledger.add_frozen(child, seal)
        self._note_migration(protocol_id, child)

    def _note_migration(self, parent_id: str, child: dict):
        for protocol_id, action, detail in ((child["id"], "created", {"parent_id": child["parent_id"]}),
                                            (parent_id, "migrated", {"to": child["id"]}),
                                            (child["id"], "migrated_from", child["lineage"])):
            if not any(row["action"] == action and row["detail"] == detail
                       for row in self.ledger.audit_rows(protocol_id)):
                self.ledger.audit(protocol_id, action, detail)

    # ---- attempts

    def _blocked(self, protocol: dict):
        """Why the frozen inputs are no longer the same, or None."""
        kept = protocol["frozen"]["snapshot"]
        checks = (("dataset", self.store.candle_path(kept["dataset_id"]), kept["dataset_sha256"]),
                  ("partisi pengembangan", self.partition_path(protocol["id"]), kept["partition_sha256"]))
        for label, path, expected in checks:
            try:
                if file_sha256(path) != expected:
                    return "Hash %s berubah sejak dibekukan." % label
            except OSError:
                return "File %s tidak bisa dibaca." % label
        if code_sha256() != kept["engine_sha256"]:
            return "Kode mesin atau Lab berubah sejak dibekukan; pakai Migrasi untuk menjalankannya di mesin sekarang."
        if deps() != kept["deps"]:
            return "Dependensi atau mesin Rust berubah sejak dibekukan; pakai Migrasi."
        return None

    def run(self, protocol_id: str, idempotency_key: str, ctl, origin: str = "manual") -> dict:
        protocol = self.ledger.protocol(protocol_id)
        if protocol["status"] == "draft":
            raise Conflict("Bekukan protokol sebelum menjalankan.")
        earlier = [a for a in self.ledger.attempts([protocol_id]) if a["idempotency_key"] == idempotency_key]
        if earlier:
            return self.view(earlier[0]["id"])
        frozen = protocol["frozen"]
        kept, plan = frozen["snapshot"], frozen["plan"]
        key = spec.computation_key(protocol)
        # before anything opens the partition: a seal made since the freeze may cover part of it
        self.guard(plan["symbol"], kept["partition"]["start"], kept["partition"]["end"], "partisi pengembangan Lab")
        before = protocol["status"]
        if not self.ledger.set_status(protocol_id, ("frozen", "reviewed", "failed"), "running"):
            raise Conflict("Protokol ini sedang berjalan.")
        status = "failed"
        try:
            attempt, new = self.ledger.start_attempt(protocol_id, key, idempotency_key, {
                "origin": origin, "snapshot": kept, "effective_range": None, "digest": frozen["digest"]})
            if not new:  # the same request arrived twice at once: the other one owns the attempt
                status = before
                return self.view(attempt["id"])
            try:
                reason = self._blocked(protocol)
                if reason:
                    raise Conflict(reason)
                result = self._child(protocol, ctl)
                ctl.check()
                if result["effective_range"]["end"] >= plan["holdout_start"]:
                    raise AssertionError("Hasil menyentuh holdout.")
                self.guard(plan["symbol"], result["effective_range"]["start"], result["effective_range"]["end"],
                           "hasil Lab (dicek ulang sebelum disimpan)")
                attempt["effective_range"] = result["effective_range"]
                self.ledger.finish_attempt(attempt, "succeeded", result)
                status = "reviewed"
            except Cancelled:
                self.ledger.finish_attempt(attempt, "cancelled")
                status = before
                raise
            except BaseException as error:
                self.ledger.finish_attempt(attempt, "failed", error=str(getattr(error, "detail", error))[-2000:])
                raise
        finally:
            self.ledger.set_status(protocol_id, ("running",), status)
        return self.view(attempt["id"])

    def _child(self, protocol: dict, ctl) -> dict:
        frozen = protocol["frozen"]
        job = {"partition": str(self.partition_path(protocol["id"]).resolve()),
               "partition_sha256": frozen["snapshot"]["partition_sha256"], "symbol": frozen["plan"]["symbol"],
               "holdout_start": frozen["plan"]["holdout_start"], "tick": frozen["plan"]["tick"],
               "spec": protocol["draft"]}
        return spawn("app.lab.runner", job, ctl, "Menjalankan fold")

    # ---- reading

    def _trials(self, symbol: str, read: set = None) -> dict:
        """computation key -> p of every distinct variant ever run on this market, however its draft was made (a
        failure counts as p = 1). Neither a fresh draft nor the same data under another name starts or adds a
        count.

        A result under a seal is not read at all: it stays in the count as p = 1, the largest value, so no open
        correction can be smaller than the true one and no sealed number can be seen through it.

        `read` collects the attempts whose result went into it: what a p computed from this depends on."""
        keys = {p["id"]: spec.computation_key(p) for p in self.ledger.protocols()
                if p["status"] != "draft" and p["frozen"]["plan"]["symbol"] == symbol}
        trials, gate = {}, Gate(self.store)
        for attempt in self.ledger.attempts(list(keys)) if keys else []:
            key = keys[attempt["protocol_id"]]
            trials.setdefault(key, 1.0)
            seen = attempt.get("effective_range")
            if attempt["status"] == "succeeded" and seen and not gate.sealed(symbol, seen["start"], seen["end"]):
                primary = self.ledger.result(attempt["id"])["evidence"]["primary"]
                if read is not None:
                    read.add(attempt["id"])
                # a p from the retired (anti-conservative) method may not lower anybody's Holm correction
                trials[key] = primary["p"] if primary.get("method") == stats.METHOD else 1.0
        return trials

    def other_p(self, protocol: dict) -> list:
        """The p of every other member of the family of tests this frozen protocol belongs to."""
        own = spec.computation_key(protocol)
        return [p for key, p in self._trials(protocol["frozen"]["plan"]["symbol"]).items() if key != own]

    def _readable(self, attempt_id: str, what: str):
        attempt = self.ledger.attempt(attempt_id)
        protocol = self.ledger.protocol(attempt["protocol_id"])
        result = self.ledger.result(attempt_id)
        seen = attempt["effective_range"]
        self.guard(protocol["frozen"]["plan"]["symbol"], seen["start"], seen["end"], what)
        return attempt, protocol, result

    def is_open(self, protocol_id: str) -> bool:
        """Whether the data a protocol computes from may be read today; False when that cannot be checked. A draft
        has computed nothing yet."""
        try:
            protocol = self.ledger.protocol(protocol_id)
            if protocol["status"] == "draft":
                return True
            seen = protocol["frozen"]["snapshot"]["partition"]
            return not Gate(self.store).sealed(protocol["frozen"]["plan"]["symbol"], seen["start"], seen["end"])
        except Exception:  # fail closed
            return False

    def shown_attempt(self, attempt: dict) -> dict:
        if not attempt.get("error") or self.is_open(attempt["protocol_id"]):
            return attempt
        return dict(attempt, error=HIDDEN_ERROR)

    def view(self, attempt_id: str) -> dict:
        attempt = self.ledger.attempt(attempt_id)
        if attempt["status"] != "succeeded":
            return {"attempt": self.shown_attempt(attempt), "evidence": None}
        attempt, protocol, result = self._readable(attempt_id, "hasil Lab")
        found, criteria = result["evidence"], protocol["draft"]["criteria"]
        sources = set()
        trials = self._trials(protocol["frozen"]["plan"]["symbol"], sources)
        digests = list(trials)
        adjusted = stats.holm([trials[d] for d in digests])[digests.index(spec.computation_key(protocol))]
        folds = result["folds"]
        primary = found["primary"]
        current = primary.get("method") == stats.METHOD
        found["verdict"] = stats.verdict(
            primary["ci_low"] if current else None, adjusted, criteria["delta_bp"], found["stress"]["x1.5"],
            max(f["arms"]["bos"]["base"]["max_drawdown_percent"] for f in folds), criteria["max_drawdown_percent"],
            {arm: [f["arms"][arm]["base"]["fills"] for f in folds] for arm in ("control", "bos")},
            [sum(d["fold"] == f["fold"] for d in found["daily_diff"]) for f in folds],
            criteria["block_days"], criteria["min_fills"],
            primary["degenerate"] if current else
            ["dihitung dengan metode inferensi lama; migrasikan protokol lalu jalankan ulang"])
        left_out = primary.get("excluded_days")
        if left_out:
            found["verdict"]["reasons"].append(
                "%d hari di rentang < %d hari tidak masuk estimasi dan CI" % (left_out, primary["batch_days"])
                if left_out < primary["n"] else
                "tidak ada rentang %d hari tanpa gap: estimasi adalah rerata semua hari, tanpa CI" % primary["batch_days"])
        found["p_adj"], found["comparisons"] = adjusted, len(digests)
        found["inference"] = stats.inference()
        return {"attempt": attempt, "evidence": found, "folds": folds, "seconds": result["seconds"],
                "correction_sources": sorted(sources),
                "funnel": funnel(result["events"])}

    def events(self, attempt_id: str, as_of_ms=None, fold=None, arm=None, reason=None) -> list:
        _, _, result = self._readable(attempt_id, "event Lab")
        return [e for e in result["events"]
                if (as_of_ms is None or e["available_at"] <= as_of_ms) and (fold is None or e["fold"] == fold)
                and (arm is None or e["arm"] == arm) and (reason is None or e["reason"] == reason)]

    def daily(self, attempt_id: str) -> list:
        return self._readable(attempt_id, "deret harian Lab")[2]["daily"]

    def manifest(self, attempt_id: str) -> dict:
        view = self.view(attempt_id)
        attempt, protocol, result = self._readable(attempt_id, "ekspor manifest Lab")
        self.ledger.audit(protocol["id"], "exported", {"attempt_id": attempt_id, "what": "manifest"})
        return {"protocol": protocol, "attempt": attempt, "evidence": view["evidence"], "folds": result["folds"],
                "funnel": view["funnel"],
                "events_sha256": spec.digest(result["events"]), "daily_sha256": spec.digest(result["daily"])}


def funnel(events: list) -> dict:
    """How far the opportunities of each arm got (each counted once per step)."""
    out = {}
    before_pivot = {"two_sided", "unavailable", "h4_unknown", "h4_neutral", "against_h4"}
    for arm in ("control", "bos"):
        mine = [e for e in events if e["arm"] == arm]
        ids = lambda kind: {(e["fold"], e["setup_id"]) for e in mine if e["type"] == kind}
        rejected = {}
        for e in mine:
            if e["type"] in ("rejected", "no_bos", "invalidated", "censored", "gap", "order_rejected"):
                rejected[e["reason"]] = rejected.get(e["reason"], 0) + 1
        swept = ids("sweep")
        dropped = lambda reasons: {(e["fold"], e["setup_id"]) for e in mine
                                   if e["type"] == "rejected" and e["reason"] in reasons}
        context = swept - dropped(before_pivot)
        steps = {"sweep": len(swept), "h4_context": len(context),
                 "pivot_valid": len(context - dropped({"locked_out", "no_pivot"}))}
        if arm == "bos":
            steps["bos"] = len(ids("bos"))
        steps.update(order=len(ids("order")), fill=len(ids("fill")))
        out[arm] = {"steps": steps, "rejected": rejected}
    return out
