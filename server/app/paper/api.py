"""HTTP routes of local paper trading. DICKMOVE_PAPER=0 switches all of them off.

Every route reads or appends to the local ledger. There is no route that sends anything anywhere."""
import os
import threading
from typing import Literal, Optional

from fastapi import File, Header, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..lab.spec import digest
from . import journal, service

ENV = "DICKMOVE_PAPER"


class AttemptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    protocol_id: str = Field(pattern="^[0-9a-f]{64}$")


class CommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["pause", "resume", "stop", "seal"]
    reason: str = Field(min_length=1, max_length=500)
    expected_seq: int = Field(ge=0)


def register(app, folder, sealed, lock, committed):
    made, opening = [], threading.Lock()

    def call(function):
        if os.environ.get(ENV, "1") == "0":
            raise HTTPException(404, "Paper dimatikan (%s=0)." % ENV)
        with opening:
            if not made:  # nothing is created on disk until Paper is used
                made.append(service.Paper(folder, sealed=sealed, lock=lock, committed=committed))
        try:
            return function(made[0])
        except service.Missing as error:
            raise HTTPException(404, str(error))
        except (service.Conflict, journal.Busy, journal.Corrupt) as error:
            raise HTTPException(409, str(error))
        except service.Sealed as error:
            raise HTTPException(403, str(error))
        except service.Refused as error:
            raise HTTPException(422, str(error))
        except ValidationError as error:
            raise HTTPException(422, "; ".join("%s: %s" % (".".join(map(str, e["loc"])), e["msg"])
                                               for e in error.errors()))

    key_header = Header(None, alias="Idempotency-Key", max_length=80)

    @app.get("/api/paper/protocols")
    def protocols():
        return call(lambda paper: paper.protocols())

    @app.post("/api/paper/protocols/freeze")
    def freeze(draft: dict, key: Optional[str] = key_header):
        return call(lambda paper: paper.idempotent(key, ["freeze", draft], lambda: paper.freeze(draft)))

    @app.get("/api/paper/attempts")
    def attempts():
        return call(lambda paper: paper.attempts())

    @app.post("/api/paper/attempts")
    def create(request: AttemptRequest, key: Optional[str] = key_header):
        return call(lambda paper: paper.idempotent(key, ["attempt", request.protocol_id],
                                                   lambda: paper.create_attempt(request.protocol_id)))

    @app.get("/api/paper/attempts/{attempt_id}")
    def attempt(attempt_id: str):
        return call(lambda paper: paper.view(attempt_id))

    @app.post("/api/paper/attempts/{attempt_id}/segments")
    def segments(attempt_id: str, file: UploadFile = File(...)):
        data = file.file.read(service.MAX_BYTES + 1)  # repeating a file is a no-op by its hash
        return call(lambda paper: paper.import_segment(attempt_id, data))

    @app.post("/api/paper/attempts/{attempt_id}/commands")
    def command(attempt_id: str, request: CommandRequest, key: Optional[str] = key_header):
        return call(lambda paper: paper.command(attempt_id, request.name, request.reason, request.expected_seq, key))

    @app.get("/api/paper/attempts/{attempt_id}/events")
    def events(attempt_id: str, after_seq: int = Query(0, ge=0), limit: int = Query(500, ge=1, le=5000),
               kind: Optional[str] = None):
        return call(lambda paper: paper.events(attempt_id, after_seq, limit, kind.split(",") if kind else None))

    @app.get("/api/paper/attempts/{attempt_id}/daily")
    def daily(attempt_id: str):
        return call(lambda paper: paper.daily(attempt_id))

    @app.get("/api/paper/attempts/{attempt_id}/reconciliation")
    def reconciliation(attempt_id: str):
        return call(lambda paper: paper.reconcile(attempt_id))

    @app.get("/api/paper/attempts/{attempt_id}/evidence")
    def evidence(attempt_id: str):
        """A digest-signed summary without any raw price."""
        def build(paper):
            view, check = paper.view(attempt_id), paper.reconcile(attempt_id)
            pending = view["last_seq"] - view["processed_seq"]  # ingested, not yet reduced (e.g. after a crash)
            body = {"attempt_id": attempt_id, "protocol_id": view["protocol_id"], "mode": view["mode"],
                    "status": view["status"], "state_digest": view["digest"], "inputs": view["processed_seq"],
                    "pending_inputs": pending,
                    "segments": [s["chain"] for s in view["segments"]],
                    "replay_consistent": not pending and check["consistent"],
                    "first_difference": check["first_difference"] and {
                        k: check["first_difference"][k] for k in ("seq", "ordinal", "kind", "class")},
                    "prospective_evidence_sufficient": False,  # descriptive mode: never claimed
                    "daily": paper.daily(attempt_id)}
            return dict(body, sha256=digest(body))

        return call(build)
