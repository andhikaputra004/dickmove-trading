"""Q1/Q2: what a protocol says, and the rules that make it comparable once frozen.

The control arm is always the treatment without the BOS condition: there is exactly one difference between them."""
import hashlib
import json
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

SYMBOL_TICKS = (("XAU", 0.01), ("XAG", 0.001))


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Rule(Strict):
    lookback_h1: int = Field(20, ge=2, le=500)
    pivot_wing: int = Field(2, ge=1, le=10)
    pivot_window: int = Field(40, ge=5, le=500)
    wait_bars: int = Field(8, ge=1, le=96)
    lockout_bars: int = Field(24, ge=1, le=500)
    hold_bars: int = Field(24, ge=2, le=500)
    target_r: float = Field(1.0, gt=0, le=20)

    @model_validator(mode="after")
    def consistent(self):
        if self.wait_bars >= self.hold_bars:
            raise ValueError("wait_bars harus lebih kecil dari hold_bars.")
        if self.lockout_bars < self.hold_bars:
            raise ValueError("lockout_bars minimal sama dengan hold_bars, supaya posisi tidak menumpuk.")
        return self


class Costs(Strict):
    """Price units for spread and slippage; account currency for the rest."""
    spread: float = Field(0.0, ge=0)
    slippage: float = Field(0.0, ge=0)
    commission: float = Field(0.0, ge=0)
    swap_long: float = 0.0
    swap_short: float = 0.0
    swap_triple_day: int = Field(2, ge=0, le=6)


class Account(Strict):
    capital: float = Field(10_000.0, gt=0)
    lots: float = Field(1.0, gt=0)
    contract_size: float = Field(1.0, gt=0)
    leverage: float = Field(30.0, ge=0)
    stop_out_level: float = Field(0.5, ge=0)
    account_currency: str = Field("USD", min_length=3, max_length=3)
    fx_rate: float = Field(0.0, ge=0)


class Folds(Strict):
    n_folds: int = Field(5, ge=1, le=12)
    train_ratio: float = Field(0.7, gt=0, lt=1)
    embargo_bars: int = Field(24, ge=24, le=10_000)


class Criteria(Strict):
    delta_bp: float = Field(0.0, ge=0)  # smallest effect worth having, bp of capital per trading day
    max_drawdown_percent: float = Field(20.0, gt=0, le=100)
    min_fills: int = Field(30, ge=1)
    block_days: int = Field(5, ge=1, le=60)
    replicates: int = Field(10_000, ge=200, le=50_000)
    seed: int = Field(1729, ge=0, le=2 ** 32 - 1)


class Draft(Strict):
    name: str = Field(min_length=1, max_length=120)
    hypothesis: str = Field(min_length=1, max_length=1000)
    dataset_id: str
    rule: Rule = Rule()
    tick: Optional[float] = Field(None, gt=0)
    costs: Costs = Costs()
    account: Account = Account()
    folds: Folds = Folds()
    criteria: Criteria = Criteria()
    holdout_fraction: float = Field(0.2, ge=0.05, le=0.5)
    calendar: Literal["ny17"] = "ny17"


NOT_SEMANTIC = ("name", "hypothesis")


def default_tick(symbol: str) -> float:
    for prefix, tick in SYMBOL_TICKS:
        if symbol.startswith(prefix):
            return tick
    return 0.001 if symbol.endswith("JPY") else 0.00001


def semantic(draft: dict) -> dict:
    return {key: value for key, value in draft.items() if key not in NOT_SEMANTIC}


def flatten(value, prefix="") -> dict:
    if not isinstance(value, dict):
        return {prefix: value}
    out = {}
    for key, item in value.items():
        out.update(flatten(item, "%s.%s" % (prefix, key) if prefix else key))
    return out


def differences(parent: dict, child: dict) -> list:
    """Names of the semantic fields that differ."""
    a, b = flatten(semantic(parent)), flatten(semantic(child))
    return sorted(key for key in set(a) | set(b) if a.get(key) != b.get(key))


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def computation_key(protocol: dict, without=()) -> str:
    """What a frozen protocol computes, whatever the dataset was imported as (audit G): the effective rules, the
    content of the data, the period and the versions. The dataset id only says where the data came from."""
    frozen = protocol["frozen"]
    plan, kept = frozen["plan"], frozen["snapshot"]
    draft = {k: v for k, v in semantic(protocol["draft"]).items() if k not in ("dataset_id", "tick")}
    draft["criteria"] = {k: v for k, v in draft["criteria"].items() if k not in without}
    return digest([draft, plan["symbol"], plan["tick"], plan["holdout_start"], kept["dataset_sha256"],
                   kept["partition_sha256"], kept["engine_sha256"], kept["deps"]])
