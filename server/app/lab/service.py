"""Protocol life cycle (draft -> frozen -> running -> reviewed / failed), attempts, and what may be shown.

Every read of results goes through the period seals again, so a seal that appeared after a run still closes it."""
import importlib.util
import json
import platform
import queue
import subprocess
import sys
import tempfile
import threading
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
from ..snapshot import file_sha256
from ..storage import canonical_symbol
from . import data, detector, spec, stats
from .ledger import Ledger
from .runner import Market

SERVER_DIR = Path(__file__).resolve().parents[2]
TIMEOUT_SECONDS = 3600


class Conflict(Exception):
    pass


def code_sha256() -> str:
    """One hash over the code that decides a result."""
    app = SERVER_DIR / "app"
    files = sorted((app / "lab").glob("*.py")) + [app / n for n in ("backtest.py", "aggregate.py", "capture.py",
                                                                    "instruments.py", "validation.py", "worker.py")]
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
        touched = [run["id"] for run in self.store.runs()
                   if canonical_symbol(run.get("symbol")) == symbol
                   and selection.intersects(run.get("start"), run.get("end"), boundary, info["end"])]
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
            return "Kode mesin atau Lab berubah sejak dibekukan; duplikasi dan bekukan ulang."
        if deps() != kept["deps"]:
            return "Dependensi atau mesin Rust berubah sejak dibekukan."
        return None

    def run(self, protocol_id: str, idempotency_key: str, ctl) -> dict:
        protocol = self.ledger.protocol(protocol_id)
        if protocol["status"] == "draft":
            raise Conflict("Bekukan protokol sebelum menjalankan.")
        earlier = [a for a in self.ledger.attempts([protocol_id]) if a["idempotency_key"] == idempotency_key]
        if earlier:
            return self.view(earlier[0]["id"])
        frozen = protocol["frozen"]
        kept, plan = frozen["snapshot"], frozen["plan"]
        key = spec.digest([frozen["digest"], kept["partition_sha256"], kept["engine_sha256"]])
        # before anything opens the partition: a seal made since the freeze may cover part of it
        self.guard(plan["symbol"], kept["partition"]["start"], kept["partition"]["end"], "partisi pengembangan Lab")
        before = protocol["status"]
        if not self.ledger.set_status(protocol_id, ("frozen", "reviewed", "failed"), "running"):
            raise Conflict("Protokol ini sedang berjalan.")
        status = "failed"
        try:
            attempt, new = self.ledger.start_attempt(protocol_id, key, idempotency_key, {
                "origin": "manual", "snapshot": kept, "effective_range": None, "digest": frozen["digest"]})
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
        with tempfile.TemporaryDirectory() as folder:
            job_file, out_file = Path(folder, "job.json"), Path(folder, "out.json")
            job_file.write_text(json.dumps(job))
            with open(Path(folder, "err.txt"), "w+b") as errors:
                child = subprocess.Popen([sys.executable, "-m", "app.lab.runner", str(job_file), str(out_file)],
                                         cwd=str(SERVER_DIR), stdout=subprocess.PIPE, stderr=errors)
                deadline, lines = time.monotonic() + TIMEOUT_SECONDS, queue.Queue()

                def read():
                    for line in child.stdout:
                        lines.put(line)
                    lines.put(None)

                reader = threading.Thread(target=read, daemon=True)
                reader.start()
                try:
                    while True:
                        if ctl.event.is_set():
                            raise Cancelled()
                        if time.monotonic() > deadline:
                            raise BadRequest("Percobaan melebihi batas waktu.")
                        try:
                            line = lines.get(timeout=0.1)
                        except queue.Empty:
                            continue
                        if line is None:
                            break
                        word = line.split()
                        if len(word) == 3 and word[0] == b"PROGRESS":
                            ctl.progress(int(word[1]), int(word[2]), "Menjalankan fold")
                    child.wait(timeout=30)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait()
                    reader.join(timeout=5)
                    child.stdout.close()
                errors.seek(0)
                tail = errors.read().decode(errors="replace")[-1000:]
            if child.returncode != 0 or not out_file.exists():
                raise BadRequest("Proses percobaan berhenti (kode %s). %s" % (child.returncode, tail))
            output = json.loads(out_file.read_text())
        if "error" in output:
            raise BadRequest("Percobaan gagal: %s" % output["error"].strip().splitlines()[-1])
        return output["result"]

    # ---- reading

    def _trials(self, symbol: str) -> dict:
        """digest -> p of every distinct variant ever run on this market, however its draft was made (a failure
        counts as p = 1). Starting a fresh draft does not start the multiple-testing count over."""
        protocols = [p["id"] for p in self.ledger.protocols()
                     if p["status"] != "draft" and p["frozen"]["plan"]["symbol"] == symbol]
        trials = {}
        for attempt in self.ledger.attempts(protocols) if protocols else []:
            trials.setdefault(attempt["digest"], 1.0)
            if attempt["status"] == "succeeded":
                trials[attempt["digest"]] = self.ledger.result(attempt["id"])["evidence"]["primary"]["p"]
        return trials

    def _readable(self, attempt_id: str, what: str):
        attempt = self.ledger.attempt(attempt_id)
        protocol = self.ledger.protocol(attempt["protocol_id"])
        result = self.ledger.result(attempt_id)
        seen = attempt["effective_range"]
        self.guard(protocol["frozen"]["plan"]["symbol"], seen["start"], seen["end"], what)
        return attempt, protocol, result

    def view(self, attempt_id: str) -> dict:
        attempt = self.ledger.attempt(attempt_id)
        if attempt["status"] != "succeeded":
            return {"attempt": attempt, "evidence": None}
        attempt, protocol, result = self._readable(attempt_id, "hasil Lab")
        found, criteria = result["evidence"], protocol["draft"]["criteria"]
        trials = self._trials(protocol["frozen"]["plan"]["symbol"])
        digests = list(trials)
        adjusted = stats.holm([trials[d] for d in digests])[digests.index(attempt["digest"])]
        folds = result["folds"]
        found["verdict"] = stats.verdict(
            found["primary"]["ci_low"], adjusted, criteria["delta_bp"], found["stress"]["x1.5"],
            max(f["arms"]["bos"]["base"]["max_drawdown_percent"] for f in folds), criteria["max_drawdown_percent"],
            {arm: [f["arms"][arm]["base"]["fills"] for f in folds] for arm in ("control", "bos")},
            [sum(d["fold"] == f["fold"] for d in found["daily_diff"]) for f in folds],
            criteria["block_days"], criteria["min_fills"])
        found["p_adj"], found["comparisons"] = adjusted, len(digests)
        return {"attempt": attempt, "evidence": found, "folds": folds, "seconds": result["seconds"],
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
