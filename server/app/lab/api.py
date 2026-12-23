"""HTTP routes of the Quant Lab. DICKMOVE_LAB=0 switches all of them off."""
import csv
import io
import json
import os
from typing import List, Literal, Optional

from fastapi import Header, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from ..control import NO_CONTROL
from ..storage import NotFound, body_is_final
from . import factors
from .assistant import Assistant
from .loop import Plans
from .service import HIDDEN_ERROR, Conflict, Lab
from .studies import Studies

ENV = "DICKMOVE_LAB"
EVENT_COLUMNS = ("fold", "arm", "setup_id", "seq", "type", "observed_at", "available_at", "decision_at", "htf_end",
                 "reason", "order_id", "trade_id", "direction", "level", "wick", "htf_high", "htf_low", "pivot_price",
                 "pivot_at", "stop", "price", "pnl")
DAILY_COLUMNS = ("fold", "arm", "cost_case", "session_date", "equity_close", "net_delta", "costs", "exposure", "quality")


def enabled() -> bool:
    return os.environ.get(ENV, "1") != "0"


class RunRequest(BaseModel):
    protocol_id: str
    idempotency_key: str = Field(min_length=1, max_length=80)


class AttemptRequest(BaseModel):
    idempotency_key: str = Field(min_length=1, max_length=80)


class FactorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    protocol_id: str
    idempotency_key: str = Field(min_length=1, max_length=80)
    features: List[Literal["sweep_depth", "atr_relative"]] = Field(list(factors.FEATURES), min_length=1)
    horizons: List[int] = Field(list(factors.HORIZONS), min_length=1, max_length=6)
    axis: Literal["time_series", "cross_section"] = "time_series"
    block_days: int = Field(5, ge=1, le=60)
    replicates: int = Field(2000, ge=200, le=20_000)
    seed: int = Field(1729, ge=0, le=2 ** 32 - 1)

    @field_validator("horizons")
    @classmethod
    def sensible(cls, value):
        if any(not 1 <= h <= 96 for h in value) or len(set(value)) != len(value):
            raise ValueError("Horizon harus unik, 1..96 bar M15.")
        return sorted(value)


class Budget(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    jobs: int = Field(500, ge=1, le=10_000)
    cpu_seconds: float = Field(7200.0, gt=0, le=86_400)
    elapsed_seconds: float = Field(3600.0, gt=0, le=86_400)


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    protocol_ids: List[str] = Field(min_length=1, max_length=50)
    budget: Budget = Budget()


class PlanSubmit(PlanRequest):
    approval_digest: str = Field(min_length=64, max_length=64)


class PlanRunRequest(BaseModel):
    plan_id: str


class DraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parent_id: str
    intent: Literal["shorter_wait", "longer_wait"]
    evidence_ids: List[str] = Field([], max_length=10)
    engine: Literal["rules", "local-model"] = "rules"


class StudyJobRequest(BaseModel):
    """A study as a background job: progress and cancel. `body` is that study's own request."""
    model_config = ConfigDict(extra="forbid")
    study: Literal["factors", "robustness", "portfolios"]
    body: dict

    @model_validator(mode="after")
    def valid_body(self):
        STUDY_MODELS[self.study].model_validate(self.body)
        return self


class RobustnessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attempt_id: str
    idempotency_key: str = Field(min_length=1, max_length=80)
    lengths: List[int] = Field([], max_length=4)
    replicates: int = Field(10_000, ge=200, le=50_000)
    seed: int = Field(1729, ge=0, le=2 ** 32 - 2)

    @field_validator("lengths")
    @classmethod
    def sensible(cls, value):
        if any(not 1 <= n <= 60 for n in value):
            raise ValueError("Panjang blok 1..60 sesi.")
        return value


class PortfolioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    protocol_ids: List[str] = Field(min_length=2, max_length=4)
    idempotency_key: str = Field(min_length=1, max_length=80)
    capital: float = Field(10_000.0, gt=0)
    stop_out_level: float = Field(0.5, ge=0)
    sizing: Literal["fixed", "risk"] = "fixed"
    risk_percent: float = Field(1.0, gt=0, le=20)
    allocation: Literal["equal", "min_variance"] = "equal"
    kappa: float = Field(0.0, ge=0)
    cap: float = Field(1.0, gt=0, le=1)
    replicates: int = Field(10_000, ge=200, le=50_000)
    seed: int = Field(1729, ge=0, le=2 ** 32 - 1)

    @model_validator(mode="after")
    def consistent(self):
        if len(set(self.protocol_ids)) != len(self.protocol_ids):
            raise ValueError("Protokol ganda.")
        if self.allocation == "min_variance" and self.sizing != "risk":
            raise ValueError("Alokasi min_variance butuh sizing risk; bobot tidak berpengaruh pada lot tetap.")
        if self.cap * len(self.protocol_ids) < 1:
            raise ValueError("Cap bobot terlalu kecil untuk jumlah aset.")
        return self


STUDY_MODELS = {"factors": FactorRequest, "robustness": RobustnessRequest, "portfolios": PortfolioRequest}


def _table(rows, columns) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def register(app, store, guard):
    """Add the routes; returns the runners of the background jobs."""
    lab = Lab(store, guard)

    def call(function, *args, **kwargs):
        if not enabled():
            raise NotFound("Quant Lab dimatikan (%s=0)." % ENV)
        try:
            return function(*args, **kwargs)
        except Conflict as error:
            raise HTTPException(409, str(error))
        except ValidationError as error:
            raise HTTPException(422, "; ".join("%s: %s" % (".".join(map(str, e["loc"])), e["msg"])
                                               for e in error.errors()))

    def body(value):
        return value if isinstance(value, Response) else JSONResponse(jsonable_encoder(value))

    def ready(function, *args):
        """An answer with numbers: read and turned into its final body under the seal lock, so no freeze can finish
        between the check of the seals and the last byte of the body."""
        with lab.store.seal_lock():
            out = body(call(function, *args))
            body_is_final()
        return out

    def download(text, media, name):
        return Response(text, media_type=media, headers={"Content-Disposition": 'attachment; filename="%s"' % name})

    @app.get("/api/lab/protocols")
    def protocols():
        return call(lambda: [dict(p, attempts=[lab.shown_attempt(a) for a in lab.ledger.attempts([p["id"]])])
                             for p in lab.ledger.protocols()])

    @app.post("/api/lab/protocols")
    def create(draft: dict):
        return call(lab.create, draft)

    @app.put("/api/lab/protocols/{protocol_id}")
    def update(protocol_id: str, draft: dict):
        return call(lab.update, protocol_id, draft)

    @app.post("/api/lab/protocols/{protocol_id}/duplicate")
    def duplicate(protocol_id: str):
        return call(lab.duplicate, protocol_id)

    @app.post("/api/lab/protocols/{protocol_id}/migrate")
    def migrate(protocol_id: str):
        return call(lab.migrate, protocol_id)

    @app.get("/api/lab/protocols/{protocol_id}/preview")
    def preview(protocol_id: str):
        return call(lab.preview, protocol_id)

    @app.post("/api/lab/protocols/{protocol_id}/freeze")
    def freeze(protocol_id: str):
        return call(lab.freeze, protocol_id)


    @app.post("/api/lab/protocols/{protocol_id}/attempts")
    def attempt(protocol_id: str, request: AttemptRequest):
        made = call(lab.run, protocol_id, request.idempotency_key, NO_CONTROL)
        return ready(lab.view, made["attempt"]["id"])  # computed without the lock, handed out under it

    @app.get("/api/lab/attempts/{attempt_id}")
    def view(attempt_id: str):
        return ready(lab.view, attempt_id)

    @app.get("/api/lab/attempts/{attempt_id}/events")
    def events(attempt_id: str, as_of_ms: Optional[int] = None, fold: Optional[int] = None,
               arm: Optional[str] = None, reason: Optional[str] = None):
        return ready(lab.events, attempt_id, as_of_ms, fold, arm, reason)

    @app.get("/api/lab/attempts/{attempt_id}/manifest.json")
    def manifest(attempt_id: str):
        return ready(lambda: download(json.dumps(lab.manifest(attempt_id), indent=1, allow_nan=False),
                                      "application/json", "lab-%s.json" % attempt_id))

    @app.get("/api/lab/attempts/{attempt_id}/events.csv")
    def events_csv(attempt_id: str):
        return ready(lambda: download(_table(lab.events(attempt_id), EVENT_COLUMNS), "text/csv",
                                      "events-%s.csv" % attempt_id))

    @app.get("/api/lab/attempts/{attempt_id}/daily.csv")
    def daily_csv(attempt_id: str):
        return ready(lambda: download(_table(lab.daily(attempt_id), DAILY_COLUMNS), "text/csv",
                                      "daily-%s.csv" % attempt_id))

    studies = Studies(lab)

    @app.get("/api/lab/studies")
    def study_list():
        return ready(studies.list)

    @app.get("/api/lab/studies/{study_id}/rows")
    def study_rows(study_id: str, as_of_ms: int):
        """The factor rows as they could be known at `as_of_ms`; what was not yet settled is unknown."""
        return ready(lambda: factors.as_of(studies.view(study_id)["result"].get("rows") or [], as_of_ms))

    @app.get("/api/lab/studies/{study_id}")
    def study_view(study_id: str):
        return ready(studies.view, study_id)

    def factors_run(request: FactorRequest, ctl):
        params = request.model_dump(exclude={"protocol_id", "idempotency_key"})
        return call(studies.run, "factors", [request.protocol_id], params, request.idempotency_key, ctl)

    @app.post("/api/lab/factors")
    def factor_study(request: FactorRequest):
        return ready(studies.view, factors_run(request, NO_CONTROL)["study"]["id"])

    def robustness_run(request: RobustnessRequest, ctl):
        params = request.model_dump(exclude={"attempt_id", "idempotency_key"})
        return call(studies.robustness, request.attempt_id, params, request.idempotency_key, ctl)

    @app.post("/api/lab/robustness")
    def robustness_study(request: RobustnessRequest):
        return ready(studies.view, robustness_run(request, NO_CONTROL)["study"]["id"])

    def portfolios_run(request: PortfolioRequest, ctl):
        params = request.model_dump(exclude={"protocol_ids", "idempotency_key"})
        return call(studies.portfolio, request.protocol_ids, params, request.idempotency_key, ctl)

    @app.post("/api/lab/portfolios")
    def portfolio_study(request: PortfolioRequest):
        return ready(studies.view, portfolios_run(request, NO_CONTROL)["study"]["id"])

    runs = {"factors": factors_run, "robustness": robustness_run, "portfolios": portfolios_run}

    assistant = Assistant(lab)

    @app.get("/api/lab/protocols/{protocol_id}/audit")
    def audit(protocol_id: str):
        return call(lambda: (lab.ledger.protocol(protocol_id), assistant.audit_rows(protocol_id, body))[1])

    @app.get("/api/lab/evidence")
    def evidence_catalog(protocol_id: str):
        return call(assistant.evidence, protocol_id, body)

    @app.post("/api/lab/drafts")
    def assist(request: DraftRequest):
        return call(assistant.draft, request.parent_id, request.intent, request.evidence_ids, request.engine, body)

    @app.get("/api/lab/drafts")
    def assist_log():
        return call(assistant.log, body)

    @app.post("/api/lab/drafts/{draft_id}/save")
    def assist_save(draft_id: str):
        return call(assistant.save, draft_id, body)

    plans = Plans(lab)
    app.state.plans = plans

    @app.post("/api/lab/plans/preview")
    def plan_preview(request: PlanRequest):
        return call(plans.preview, request.protocol_ids, request.budget.model_dump())

    @app.post("/api/lab/plans")
    def plan_submit(request: PlanSubmit, idempotency_key: str = Header(min_length=1, max_length=80)):
        made = call(plans.submit, request.protocol_ids, request.budget.model_dump(), request.approval_digest,
                    idempotency_key)
        return ready(plans.view, made["id"])  # reasons of failures: judged and written under the lock

    @app.get("/api/lab/plans")
    def plan_list():
        return call(plans.list)

    @app.get("/api/lab/plans/{plan_id}")
    def plan_view(plan_id: str):
        return call(plans.view, plan_id)

    @app.post("/api/lab/plans/{plan_id}/run")
    def plan_run(plan_id: str):
        call(plans.run, plan_id, NO_CONTROL)
        return ready(plans.view, plan_id)

    @app.post("/api/lab/plans/{plan_id}/cancel")
    def plan_cancel(plan_id: str):
        call(plans.cancel, plan_id)
        return ready(plans.view, plan_id)

    def job_sources(kind, request):
        """The protocols a lab job computes from, kept with the job so that its error text can be judged later."""
        try:
            if kind == "lab":
                return [request.protocol_id]
            if kind == "lab-plan":
                return [item["protocol_id"] for item in plans.view(request.plan_id)["items"]]
            if kind == "lab-study":
                study = STUDY_MODELS[request.study].model_validate(request.body)
                if request.study == "robustness":
                    return [lab.ledger.attempt(study.attempt_id)["protocol_id"]]
                return [study.protocol_id] if request.study == "factors" else list(study.protocol_ids)
        except Exception:  # the job will fail for the same reason; an unknown source hides its message
            return []
        return None

    def shown_job(view, sources):
        if not view["error"] or not view["kind"].startswith("lab") or (sources and all(map(lab.is_open, sources))):
            return view
        return dict(view, error=dict(view["error"], message=HIDDEN_ERROR))

    app.state.lab_jobs = (job_sources, shown_job)

    # a job keeps its result in memory and serves it without asking the seals, so it only names what it made
    return {
        "lab": lambda request, ctl: {"attempt_id": call(lab.run, request.protocol_id, request.idempotency_key,
                                                        ctl)["attempt"]["id"]},
        # only the id: the numbers are read again through the seals
        "lab-study": lambda request, ctl: {"study_id": runs[request.study](
            STUDY_MODELS[request.study].model_validate(request.body), ctl)["study"]["id"]},
        "lab-plan": lambda request, ctl: {"plan_id": call(plans.run, request.plan_id, ctl)["id"]},
    }
