"""Background jobs: a small thread pool that runs the heavy endpoints with progress and cooperative cancel.

A job runs the very same function as the synchronous endpoint, so its result is identical. Backtest and walk-forward
jobs keep only the id of the stored run; sweep and cost-sensitivity keep their result inline. Every job ends in a
visible state: succeeded, failed (with the message) or cancelled; a job a crashed server left half done becomes failed.
"""
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from fastapi import HTTPException

from .aggregate import BadRequest
from .control import Cancelled, Control
from .storage import NotFound

FINISHED = ("succeeded", "failed", "cancelled")
MAX_JOBS_KEPT = 200


class JobManager:
    def __init__(self, store, runners: dict, run_backed=(), workers: int = 2):
        self.store, self.runners, self.run_backed = store, runners, set(run_backed)
        self._lock = threading.RLock()
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="job")
        self._jobs, self._controls = {}, {}
        for job in store.jobs():
            if job["status"] not in FINISHED:  # the server stopped while it was working: say so, never leave it hanging
                job.update(status="failed", finished=time.time(),
                           error={"status": 500, "message": "Server berhenti saat job berjalan; job dihentikan."})
                store.save_job(job)
            self._jobs[job["id"]] = job

    def _save(self, job):
        self.store.save_job({k: v for k, v in job.items() if k != "result"})

    def submit(self, kind: str, request, scope=None, sources=None) -> dict:
        job = {"id": uuid.uuid4().hex[:12], "kind": kind, "status": "queued", "created": time.time(), "started": None,
               "finished": None, "progress": {"done": 0, "total": 0, "message": "Antre"}, "cancel_requested": False,
               "error": None, "run_id": None, "scope": scope, "sources": sources}
        control = Control(lambda done, total, message: self._progress(job, done, total, message))
        with self._lock:
            self._jobs[job["id"]], self._controls[job["id"]] = job, control
            self._trim()
            self._save(job)
        self._pool.submit(self._run, job, control, request)
        return self.view(job)

    def _trim(self):
        finished = sorted((j for j in self._jobs.values() if j["status"] in FINISHED), key=lambda j: j["created"])
        for old in finished[:max(0, len(self._jobs) - MAX_JOBS_KEPT)]:
            del self._jobs[old["id"]]

    def _progress(self, job, done, total, message):
        with self._lock:
            job["progress"] = {"done": done, "total": total, "message": message}

    def _finish(self, job, status, **fields):
        with self._lock:
            job.update(status=status, finished=time.time(), **fields)
            self._controls.pop(job["id"], None)
            self._save(job)

    def _run(self, job, control, request):
        with self._lock:
            if job["status"] != "queued":  # cancelled while waiting
                return
            job.update(status="running", started=time.time())
            job["progress"]["message"] = "Berjalan"
            self._save(job)
        try:
            control.check()
            result = self.runners[job["kind"]](request, control)
        except Cancelled:
            self._finish(job, "cancelled")
        except (BadRequest, NotFound, HTTPException) as error:
            status = getattr(error, "status_code", 404 if isinstance(error, NotFound) else 400)
            self._finish(job, "failed", error={"status": status, "message": str(getattr(error, "detail", error))})
        except Exception as error:  # a bug must still surface as a failed job, not vanish with the thread
            self._finish(job, "failed", error={"status": 500, "message": "%s: %s" % (type(error).__name__, error)})
        else:
            if job["kind"] in self.run_backed:
                job["run_id"] = result["id"]
            else:
                job["result"] = result
            with self._lock:
                job["progress"] = dict(job["progress"], done=job["progress"]["total"], message="Selesai")
            self._finish(job, "succeeded")

    def view(self, job) -> dict:
        with self._lock:
            return {k: v for k, v in job.items() if k not in ("result", "run_id", "scope", "sources")}

    def get(self, job_id: str) -> dict:
        job = self._jobs.get(job_id)
        if job is None:
            raise NotFound("Job tidak ditemukan.")
        return job

    def list(self) -> list:
        with self._lock:
            return [self.view(j) for j in sorted(self._jobs.values(), key=lambda j: j["created"], reverse=True)]

    def result(self, job_id: str) -> dict:
        job = self.get(job_id)
        if job["status"] != "succeeded":
            raise HTTPException(409, "Job belum selesai atau tidak berhasil (status: %s)." % job["status"])
        return self.store.run(job["run_id"]) if job["run_id"] else job["result"]

    def cancel(self, job_id: str) -> dict:
        job = self.get(job_id)
        with self._lock:
            if job["status"] == "queued":
                self._finish(job, "cancelled")
            elif job["status"] == "running":
                job["cancel_requested"] = True
                self._controls[job_id].event.set()
        return self.view(job)

    def shutdown(self):
        with self._lock:
            for control in self._controls.values():
                control.event.set()
            for job in self._jobs.values():
                if job["status"] == "queued":
                    self._finish(job, "cancelled")
        self._pool.shutdown(wait=True, cancel_futures=True)
