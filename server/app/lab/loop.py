"""Q9: run a fixed, approved list of frozen protocols once, within a budget, keeping every outcome.

proposed -> rejected | duplicate, or reserved -> running -> succeeded | failed | cancelled | expired.
The approval is the digest of the exact manifest; anything that changes the manifest voids it. A worker may only
publish with the token it got when it claimed the item. There is no adaptive search and no final action."""
import json
import os
import threading
import time
import uuid

from fastapi import HTTPException

from ..aggregate import BadRequest
from ..control import Cancelled, Control
from ..storage import NotFound
from . import spec, stats
from .runner import ARMS, COST_CASES
from .service import HIDDEN_ERROR, Conflict, code_sha256

SCHEMA = """
CREATE TABLE IF NOT EXISTS lab_plans (id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE, payload_sha256 TEXT,
    created REAL, status TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS lab_plan_items (plan_id TEXT, position INTEGER, trial_key TEXT, status TEXT, token TEXT,
    data TEXT, PRIMARY KEY (plan_id, position));
CREATE TABLE IF NOT EXISTS lab_plan_events (seq INTEGER PRIMARY KEY AUTOINCREMENT, plan_id TEXT, position INTEGER,
    ts REAL, event TEXT, detail TEXT);
"""
DEFAULT_BUDGET = {"jobs": 500, "cpu_seconds": 7200.0, "elapsed_seconds": 3600.0}
MAX_TRIES = 2  # one retry, for infrastructure errors only
MAX_INFRA_IN_A_ROW = 3
ACTIVE = ("reserved", "running")
INFRA_MARKS = ("Proses percobaan berhenti", "melebihi batas waktu")


def cpu_seconds() -> float:
    used = os.times()
    return used.children_user + used.children_system


class Plans:
    def __init__(self, lab):
        self.lab, self.store = lab, lab.store
        self._running = {}  # plan id -> Control of the attempt in flight
        with self.store._db() as db:
            db.executescript(SCHEMA)
        with self.store._db() as db:  # a server that stopped mid-run: the item may be tried again, within its limit
            db.execute("UPDATE lab_plan_items SET status='reserved', token=NULL WHERE status='running'")
            db.execute("UPDATE lab_plans SET status='interrupted' WHERE status='running'")

    # ---- proposing

    def _jobs_of(self, protocol: dict) -> int:
        """Worst case engine jobs of one attempt: per fold and arm, one train detection and every cost case."""
        return protocol["draft"]["folds"]["n_folds"] * len(ARMS) * (1 + len(COST_CASES))

    def manifest(self, protocol_ids: list, budget: dict) -> dict:
        items = []
        for protocol_id in protocol_ids:
            protocol = self.lab.ledger.protocol(protocol_id)
            frozen = protocol.get("frozen")
            items.append({"protocol_id": protocol_id, "digest": frozen["digest"] if frozen else None,
                          "partition_sha256": frozen["snapshot"]["partition_sha256"] if frozen else None,
                          "jobs": self._jobs_of(protocol)})
        return {"items": items, "budget": budget, "code_sha256": code_sha256(),
                "stop_rules": {"retries": MAX_TRIES - 1, "infra_errors_in_a_row": MAX_INFRA_IN_A_ROW,
                               "concurrency": 1, "stop_on_small_p": False}}

    def preview(self, protocol_ids: list, budget: dict) -> dict:
        manifest = self.manifest(protocol_ids, budget)
        return {"manifest": manifest, "approval_digest": spec.digest(manifest)}

    def _keys(self, protocol: dict) -> tuple:
        """(trial key: the same computation; hypothesis key: the same question whatever the seed)."""
        return spec.computation_key(protocol), spec.computation_key(protocol, without=("seed",))

    def _succeeded(self, trial_key: str):
        with self.store._db() as db:
            row = db.execute("SELECT id FROM lab_attempts WHERE trial_key=? AND status='succeeded' "
                             "ORDER BY created LIMIT 1", (trial_key,)).fetchone()
        return None if row is None else row[0]

    def submit(self, protocol_ids: list, budget: dict, approval_digest: str, key: str) -> dict:
        payload = spec.digest([protocol_ids, budget, approval_digest])
        earlier = self._by_key(key)
        if earlier is None:
            shown = self.preview(protocol_ids, budget)
            if shown["approval_digest"] != approval_digest:
                raise Conflict("Persetujuan tidak cocok dengan manifest saat ini; periksa ulang lalu setujui lagi.")
            plan_id = uuid.uuid4().hex[:12]
            protocols = [self.lab.ledger.protocol(p) for p in protocol_ids]
            done = {}
            for protocol in protocols:
                if protocol.get("frozen"):
                    trial = self._keys(protocol)[0]
                    done[trial] = self._succeeded(trial)
            with self.store._db() as db:
                db.execute("BEGIN IMMEDIATE")  # one writer: a concurrent submit sees this reservation or we see theirs
                if db.execute("SELECT 1 FROM lab_plans WHERE idempotency_key=?", (key,)).fetchone() is None:
                    self._reserve(db, plan_id, shown, protocols, done, budget)
                    record = {"id": plan_id, "manifest": shown["manifest"], "approval_digest": approval_digest,
                              "created": int(time.time() * 1000), "stopped_because": None,
                              "spent": {"jobs": 0, "cpu_seconds": 0.0, "elapsed_seconds": 0.0}}
                    db.execute("INSERT INTO lab_plans VALUES (?,?,?,?,?,?)",
                               (plan_id, key, payload, time.time(), "approved", json.dumps(record)))
            earlier = self._by_key(key)
        if earlier[1] != payload:
            raise Conflict("Idempotency-Key ini sudah dipakai untuk permintaan lain.")
        return self.view(earlier[0])

    def _reserve(self, db, plan_id, shown, protocols, done, budget):
        taken = {r[0]: r[1] for r in db.execute(
            "SELECT trial_key, plan_id FROM lab_plan_items WHERE status IN ('reserved','running')")}
        reserved, mine = 0, {}
        for position, (protocol, item) in enumerate(zip(protocols, shown["manifest"]["items"])):
            self._event(db, plan_id, position, "proposed", {"protocol_id": protocol["id"]})
            data = {"protocol_id": protocol["id"], "jobs": item["jobs"], "tries": 0, "reason": None, "dedup_of": None,
                    "attempt_id": None, "hypothesis_key": None}
            trial, status = None, "reserved"
            if not protocol.get("frozen"):
                status, data["reason"] = "rejected", "belum dibekukan"
            else:
                trial, data["hypothesis_key"] = self._keys(protocol)
                if trial in mine:
                    status, data["dedup_of"] = "duplicate", "item %d" % mine[trial]
                elif done.get(trial):
                    status, data["dedup_of"] = "duplicate", done[trial]
                elif trial in taken:
                    status, data["dedup_of"] = "duplicate", "plan %s" % taken[trial]
                elif reserved + item["jobs"] > budget["jobs"]:
                    status, data["reason"] = "rejected", "budget job habis"
                else:
                    reserved += item["jobs"]
                    mine[trial] = position
            db.execute("INSERT INTO lab_plan_items VALUES (?,?,?,?,NULL,?)",
                       (plan_id, position, trial, status, json.dumps(data)))
            self._event(db, plan_id, position, status, {"reason": data["reason"], "dedup_of": data["dedup_of"]})

    # ---- storage

    def _event(self, db, plan_id, position, event, detail=None):
        db.execute("INSERT INTO lab_plan_events (plan_id, position, ts, event, detail) VALUES (?,?,?,?,?)",
                   (plan_id, position, time.time(), event, json.dumps(detail or {})))

    def _by_key(self, key: str):
        with self.store._db() as db:
            return db.execute("SELECT id, payload_sha256 FROM lab_plans WHERE idempotency_key=?", (key,)).fetchone()

    def _plan(self, plan_id: str) -> dict:
        with self.store._db() as db:
            row = db.execute("SELECT status, data FROM lab_plans WHERE id=?", (plan_id,)).fetchone()
        if not row:
            raise NotFound("Rencana tidak ditemukan.")
        return dict(json.loads(row[1]), status=row[0])

    def _items(self, plan_id: str) -> list:
        with self.store._db() as db:
            return [dict(json.loads(r[2]), position=r[0], status=r[1]) for r in db.execute(
                "SELECT position, status, data FROM lab_plan_items WHERE plan_id=? ORDER BY position", (plan_id,))]

    def claim_item(self, plan_id: str, position: int):
        """Take a reserved item: the try and its jobs are on disk before anything is computed."""
        token = uuid.uuid4().hex
        with self.store._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM lab_plan_items WHERE plan_id=? AND position=? AND status='reserved'",
                             (plan_id, position)).fetchone()
            if row is None:
                return None
            data = json.loads(row[0])
            data["tries"] += 1
            db.execute("UPDATE lab_plan_items SET status='running', token=?, data=? WHERE plan_id=? AND position=?",
                       (token, json.dumps(data), plan_id, position))
            self._charge(db, plan_id, data["jobs"])
            self._event(db, plan_id, position, "running", {"try": data["tries"]})
        return token

    def _charge(self, db, plan_id, jobs):
        plan = json.loads(db.execute("SELECT data FROM lab_plans WHERE id=?", (plan_id,)).fetchone()[0])
        plan["spent"]["jobs"] += jobs
        db.execute("UPDATE lab_plans SET data=? WHERE id=?", (json.dumps(plan), plan_id))

    def release_item(self, plan_id: str, position: int, token: str, reason: str, refund: bool = False):
        """Back to the queue: for a retry (the try stays counted) or because nothing could run (refunded)."""
        with self.store._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM lab_plan_items WHERE plan_id=? AND position=? AND token=? "
                             "AND status='running'", (plan_id, position, token)).fetchone()
            if row is None:
                return
            data = dict(json.loads(row[0]), reason=reason)
            if refund:
                data["tries"] -= 1
                self._charge(db, plan_id, -data["jobs"])
            db.execute("UPDATE lab_plan_items SET status='reserved', token=NULL, data=? WHERE plan_id=? AND position=?",
                       (json.dumps(data), plan_id, position))
            self._event(db, plan_id, position, "busy" if refund else "retry", {"reason": reason})

    def commit_item(self, plan_id: str, position: int, token: str, status: str, change: dict) -> bool:
        """Only the holder of the current token may move a running item on."""
        with self.store._db() as db:
            row = db.execute("SELECT data FROM lab_plan_items WHERE plan_id=? AND position=? AND token=? "
                             "AND status='running'", (plan_id, position, token)).fetchone()
            if row is None:
                return False
            data = dict(json.loads(row[0]), **change)
            db.execute("UPDATE lab_plan_items SET status=?, token=NULL, data=? WHERE plan_id=? AND position=?",
                       (status, json.dumps(data), plan_id, position))
            self._event(db, plan_id, position, status, {k: change.get(k) for k in ("reason", "attempt_id")})
        return True

    def _save(self, plan: dict, status: str, expected=("running",)) -> bool:
        data = {k: v for k, v in plan.items() if k != "status"}
        marks = ",".join("?" * len(expected))
        with self.store._db() as db:
            return db.execute("UPDATE lab_plans SET status=?, data=? WHERE id=? AND status IN (%s)" % marks,
                              (status, json.dumps(data), plan["id"]) + tuple(expected)).rowcount == 1

    def _close_open(self, plan_id: str, status: str, reason: str):
        with self.store._db() as db:
            for position, data in db.execute("SELECT position, data FROM lab_plan_items WHERE plan_id=? AND "
                                             "status IN ('reserved','running')", (plan_id,)).fetchall():
                db.execute("UPDATE lab_plan_items SET status=?, token=NULL, data=? WHERE plan_id=? AND position=?",
                           (status, json.dumps(dict(json.loads(data), reason=reason)), plan_id, position))
                self._event(db, plan_id, position, status, {"reason": reason})

    # ---- running

    def cancel(self, plan_id: str) -> dict:
        plan = self._plan(plan_id)
        if self._save(plan, "cancelled", ("approved", "running", "interrupted")):
            self._close_open(plan_id, "cancelled", "dibatalkan pemilik")
            control = self._running.get(plan_id)
            if control:
                control.event.set()
        return self.view(plan_id)

    def run(self, plan_id: str, ctl) -> dict:
        plan = self._plan(plan_id)
        if not self._save(plan, "running", ("approved", "interrupted")):
            raise Conflict("Rencana ini sedang atau sudah selesai dijalankan (%s)." % self._plan(plan_id)["status"])
        budget, spent = plan["manifest"]["budget"], plan["spent"]
        started, before_elapsed = time.monotonic(), spent["elapsed_seconds"]
        elapsed = lambda: before_elapsed + time.monotonic() - started
        stop, infra = None, 0
        try:
            if spec.digest(self.manifest([i["protocol_id"] for i in plan["manifest"]["items"]], budget)) \
                    != plan["approval_digest"]:
                stop = "manifest berubah sejak disetujui"
            items = [i for i in self._items(plan_id) if i["status"] == "reserved"]
            for number, item in enumerate(items):
                ctl.progress(number, len(items), "Menjalankan antrean")
                while stop is None and self._plan(plan_id)["status"] == "running":
                    ctl.check()
                    if elapsed() >= budget["elapsed_seconds"]:
                        stop = "budget waktu habis"
                    elif spent["cpu_seconds"] >= budget["cpu_seconds"]:
                        stop = "budget CPU habis"
                    elif spent["jobs"] + item["jobs"] > budget["jobs"]:
                        stop = "budget job habis"
                    if stop:
                        break
                    outcome = self._attempt(plan_id, item, ctl, budget["elapsed_seconds"] - elapsed(), spent)
                    spent["jobs"] = self._plan(plan_id)["spent"]["jobs"]
                    spent["elapsed_seconds"] = elapsed()
                    self._save(plan, "running")
                    if outcome in ("retry", "infra"):  # every physical failure counts, retried or not
                        infra += 1
                        if infra >= MAX_INFRA_IN_A_ROW:
                            stop = "%d error infrastruktur beruntun" % infra
                        elif outcome == "retry":
                            continue
                    elif outcome == "denied":
                        stop = "akses ditolak (segel periode atau input berubah)"
                    elif outcome == "timeout":
                        stop = "budget waktu habis"
                    elif outcome == "ok":
                        infra = 0
                    break
                if stop:
                    break
        except Cancelled:
            self.cancel(plan_id)
            raise
        if stop:
            self._close_open(plan_id, "expired", stop)
        plan["stopped_because"] = stop
        states = [i["status"] for i in self._items(plan_id)]
        status = ("stopped" if stop else "interrupted" if "reserved" in states  # a busy protocol: run again later
                  else "failed" if {"failed", "expired"} & set(states)
                  else "incomplete" if "rejected" in states else "succeeded")
        self._save(plan, status)  # a plan cancelled meanwhile stays cancelled
        return self.view(plan_id)

    def _attempt(self, plan_id, item, ctl, time_left, spent) -> str:
        """One physical attempt of one item -> "ok" | "retry" | "infra" | "failed" | "denied" | "timeout" | "lost"
        | "busy"."""
        position = item["position"]
        control = Control()
        self._running[plan_id] = control  # before the claim, so a cancel can never miss the attempt
        finished = threading.Event()
        try:
            token = self.claim_item(plan_id, position)
            if token is None:
                return "lost"
            tries = next(i for i in self._items(plan_id) if i["position"] == position).get("tries")
            if tries is None or self._plan(plan_id)["status"] != "running":
                return "lost"  # cancelled between the claim and the start: the cancel already closed the item
            protocol = self.lab.ledger.protocol(item["protocol_id"])
            published = self._succeeded(self._keys(protocol)[0])
            if published:  # computed before a crash, or by hand meanwhile: not computed again
                self.commit_item(plan_id, position, token, "succeeded", {"attempt_id": published,
                                                                         "dedup_of": published})
                return "ok"
            if tries > MAX_TRIES:
                self.commit_item(plan_id, position, token, "failed", {"reason": "jatah percobaan habis"})
                return "failed"
            return self._execute(plan_id, item, token, tries, ctl, control, finished, time_left, spent)
        finally:
            finished.set()
            self._running.pop(plan_id, None)

    def _execute(self, plan_id, item, token, tries, ctl, control, finished, time_left, spent) -> str:
        position = item["position"]
        deadline = time.monotonic() + time_left

        def watch():  # the outer job's cancel and the time budget stop the child too
            while not finished.wait(0.1):
                if ctl.event.is_set() or time.monotonic() > deadline:
                    control.event.set()

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        used = cpu_seconds()
        try:
            view = self.lab.run(item["protocol_id"], "plan-%s-%d-%d" % (plan_id, position, tries), control, "plan")
            ok = view["attempt"]["status"] == "succeeded"
            self.commit_item(plan_id, position, token, "succeeded" if ok else "failed",
                             {"attempt_id": view["attempt"]["id"]})
            return "ok" if ok else "failed"
        except Cancelled:
            ctl.check()
            if time.monotonic() > deadline:
                self.commit_item(plan_id, position, token, "expired", {"reason": "budget waktu habis"})
                return "timeout"
            return "lost"
        except HTTPException as error:
            self.commit_item(plan_id, position, token, "failed", {"reason": str(error.detail)})
            return "denied"
        except Exception as error:
            text = str(getattr(error, "detail", error))[-500:]
            if isinstance(error, Conflict) and "sedang berjalan" in text:  # someone is running it by hand
                self.release_item(plan_id, position, token, text, refund=True)
                return "busy"
            infra = isinstance(error, OSError) or (isinstance(error, BadRequest) and any(m in text for m in INFRA_MARKS))
            if infra and tries < MAX_TRIES:
                self.release_item(plan_id, position, token, text)
                return "retry"
            self.commit_item(plan_id, position, token, "failed", {"reason": text})
            return "infra" if infra else "denied" if isinstance(error, Conflict) else "failed"
        finally:
            spent["cpu_seconds"] += cpu_seconds() - used
            finished.set()
            watcher.join(timeout=2)

    # ---- reading

    def list(self) -> list:
        with self.store._db() as db:
            ids = [r[0] for r in db.execute("SELECT id FROM lab_plans ORDER BY created DESC")]
        return [self.view(i) for i in ids]

    def _reviewable(self, attempt_id: str) -> bool:
        """Complete is not enough to promote: the evidence itself has to reach "review"."""
        try:
            return self.lab.view(attempt_id)["evidence"]["verdict"]["outcome"] == "review"
        except HTTPException:  # sealed since: nothing of it may be used
            return False

    def view(self, plan_id: str) -> dict:
        plan, items = self._plan(plan_id), self._items(plan_id)
        with self.store._db() as db:
            events = [{"seq": r[0], "position": r[1], "ts": r[2], "event": r[3], "detail": json.loads(r[4])}
                      for r in db.execute("SELECT seq, position, ts, event, detail FROM lab_plan_events "
                                          "WHERE plan_id=? ORDER BY seq", (plan_id,))]
        protocol_ids = [i["protocol_id"] for i in items]
        attempts = self.lab.ledger.attempts(protocol_ids)
        counts = {"proposed": len(items),
                  "rejected": sum(i["status"] == "rejected" for i in items),
                  "duplicate": sum(i["status"] == "duplicate" for i in items),
                  "failed": sum(i["status"] == "failed" for i in items),
                  "unique_hypotheses": len({i["hypothesis_key"] for i in items if i["hypothesis_key"]}),
                  "physical_attempts": len(attempts),
                  "manual_attempts": sum(a.get("origin") == "manual" for a in attempts),
                  "confirmatory_tests": len({spec.computation_key(self.lab.ledger.protocol(p))
                                             for p in {a["protocol_id"] for a in attempts}})}
        # a duplicate only counts when the computation it points to really exists
        with self.store._db() as db:
            keys = dict(db.execute("SELECT position, trial_key FROM lab_plan_items WHERE plan_id=?", (plan_id,)))
        complete = all(i["status"] == "succeeded"
                       or (i["status"] == "duplicate" and self._succeeded(keys[i["position"]])) for i in items)
        # the reason of a failure is free text: not repeated once the item's data may not be read
        closed = {i["position"] for i in items if not self.lab.is_open(i["protocol_id"])}
        items = [dict(i, reason=HIDDEN_ERROR) if i["position"] in closed and i.get("reason") else i for i in items]
        events = [dict(e, detail=dict(e["detail"], reason=HIDDEN_ERROR))
                  if e["position"] in closed and e["detail"].get("reason") else e for e in events]
        return dict(plan, items=items, events=events, counts=counts,
                    reserved_jobs=sum(i["jobs"] for i in items if i["status"] not in ("rejected", "duplicate")),
                    complete=complete, inference=stats.inference(),
                    promotable=plan["status"] == "succeeded" and complete and stats.CALIBRATED
                    and all(self._reviewable(i["attempt_id"] or self._succeeded(keys[i["position"]]))
                            for i in items))
