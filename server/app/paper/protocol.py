"""P0: what is frozen before observation. protocol_id = SHA-256 of the canonical JSON of the manifest.

The client sends a draft; the server adds everything it can know itself (code, dependencies, calendar data). There is
no field for a path, a URL or a dataset: paper input only arrives as uploaded bytes."""
import hashlib
from functools import lru_cache
from pathlib import Path
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..lab import detector
from ..lab.spec import Rule, canonical, digest
from . import calendar

ENGINE_FILES = ("calendar.py", "protocol.py", "broker.py", "reducer.py", "../lab/detector.py", "../lab/spec.py")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Window(Strict):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)

    @model_validator(mode="after")
    def ordered(self):
        if self.end_ms <= self.start_ms:
            raise ValueError("Akhir jendela harus sesudah awalnya.")
        return self


class Costs(Strict):
    """Ticks of price; money in millionths of the account currency."""
    slippage_ticks: int = Field(1, ge=0, le=1000)
    max_spread_ticks: int = Field(50, ge=0, le=10_000)
    commission_micro_per_1000: int = Field(0, ge=0)
    commission_min_micro: int = Field(0, ge=0)
    swap_long_micro_per_1000: int = 0  # per night, signed
    swap_short_micro_per_1000: int = 0
    swap_triple_day: int = Field(2, ge=0, le=4)


class Account(Strict):
    currency: Literal["USD", "EUR"] = "USD"
    capital: int = Field(10_000, ge=1, le=10 ** 9)
    units: int = Field(1000, ge=1, le=10_000_000)  # EUR per order
    max_units: int = Field(100_000, ge=1, le=10_000_000)
    leverage: int = Field(30, ge=1, le=500)
    stop_out_percent: int = Field(50, ge=0, le=100)


class Feed(Strict):
    source: str = Field(min_length=1, max_length=200)
    rights: str = Field(min_length=1, max_length=500)
    price_basis: Literal["m1_bid_ask"] = "m1_bid_ask"


class Analysis(Strict):
    endpoint: Literal["daily_paired_bp"] = "daily_paired_bp"
    delta_bp: float = Field(0.0, ge=0)
    seed: int = Field(1729, ge=0)
    inference: Literal["descriptive"] = "descriptive"


class Draft(Strict):
    family: str = Field(min_length=1, max_length=120)
    parent: Optional[str] = Field(None, pattern="^[0-9a-f]{64}$")
    hypothesis: str = Field(min_length=1, max_length=1000)
    symbol: Literal["EURUSD"] = "EURUSD"
    mode: Literal["file_append"] = "file_append"
    rule: Rule = Rule()
    costs: Costs = Costs()
    account: Account = Account()
    feed: Feed
    window: Window
    holidays: List[str] = Field(default_factory=list, max_length=400)
    max_missing_minutes: int = Field(5, ge=0, le=60)
    latency_ms: int = Field(100, ge=0, le=60_000)
    delivery_schedule: str = Field("harian sesudah 17:00 New York", max_length=200)
    analysis: Analysis = Analysis()
    warmup_segments: List[str] = Field(default_factory=list, max_length=100)


@lru_cache(maxsize=1)
def code_sha256() -> str:
    here = Path(__file__).parent
    h = hashlib.sha256()
    for name in ENGINE_FILES:
        h.update(name.encode() + b"\0" + (here / name).read_bytes())
    return h.hexdigest()


def build() -> dict:
    from ..lab.service import deps

    return {"code_sha256": code_sha256(), "detector_version": detector.VERSION, "deps": deps()}


def freeze(raw: dict, now_ms: int) -> dict:
    """Validate, complete and digest. A window that already began cannot be prospective evidence."""
    body = Draft.model_validate(raw).model_dump()
    body.update(version=1, tick="0.00001", build=build(),
                calendar={"day_tz": calendar.DAY_TZ, "day_hour": calendar.DAY_HOUR,
                          "tzdata": calendar.tzdata_version()})
    return {"protocol_id": digest(body), "manifest": body, "frozen_at": int(now_ms),
            "mode": "prospective" if body["window"]["start_ms"] > now_ms else "exploration"}


__all__ = ["freeze", "digest", "canonical", "Draft", "code_sha256", "build"]
