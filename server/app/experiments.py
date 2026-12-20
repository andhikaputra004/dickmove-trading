"""DIAGNOSIS 05: controlled experiments (one change against the baseline) and their comparison."""
import math
import os

import numpy as np

from . import overlay, rust_bridge

VERSION = 1
MIN_TRADES = 30
RESAMPLES = 1000
LEVEL = 0.95
STATUSES = ("succeeded", "failed", "rejected", "no_signals")


class ChangeRejected(ValueError):
    pass


def enabled() -> bool:
    return os.environ.get("DICKMOVE_DIAG_EXPERIMENTS", "1") != "0"


def validate_change(change, params) -> dict:
    """Exactly one change: one parameter, or one dimension's exclusion. Anything else is refused with the reason."""
    if isinstance(change, (list, tuple)):
        raise ChangeRejected("Satu eksperimen = satu perubahan; daftar perubahan ditolak (%d diberikan)." % len(change))
    if not isinstance(change, dict) or change.get("type") not in ("param", "exclude"):
        raise ChangeRejected("Perubahan harus berupa objek dengan type 'param' atau 'exclude'.")
    if change["type"] == "param":
        if set(change) != {"type", "name", "value"}:
            raise ChangeRejected("Perubahan param harus tepat berisi type, name, value (satu parameter).")
        if change["name"] not in params:
            raise ChangeRejected("Parameter %r tidak ada pada strategi/run ini (ada: %s)." % (change["name"], ", ".join(sorted(params)) or "–"))
        value = change["value"]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ChangeRejected("Nilai parameter harus angka terbatas.")
        if value == params[change["name"]]:
            raise ChangeRejected("Nilai baru sama dengan nilai baseline: tidak ada perubahan untuk diuji.")
        return {"type": "param", "name": change["name"], "value": value}
    if set(change) != {"type", "dimension", "values"}:
        raise ChangeRejected("Perubahan exclude harus tepat berisi type, dimension, values (satu dimensi).")
    try:
        spec = overlay.validate({"dimension": change["dimension"], "values": change["values"]})
    except ValueError as error:
        raise ChangeRejected(str(error))
    return dict(spec, type="exclude")


def bootstrap_difference_ci(a, b, seed, level=LEVEL, resamples=RESAMPLES):
    """CI of mean(b) - mean(a) from independent bootstrap resamples (deterministic for a seed)."""
    native = rust_bridge.get_native("diag_bootstrap")
    if native is not None:
        return native.diag_bootstrap_difference_ci(a, b, int(seed) & 0xFFFFFFFFFFFFFFFF, float(level), int(resamples))
    if len(a) < 2 or len(b) < 2:
        return None
    rng = np.random.default_rng(seed)
    a, b = np.asarray(a, dtype="float64"), np.asarray(b, dtype="float64")
    means_a = a[rng.integers(0, len(a), (resamples, len(a)))].mean(axis=1)
    means_b = b[rng.integers(0, len(b), (resamples, len(b)))].mean(axis=1)
    diff = means_b - means_a
    tail = (1 - level) / 2 * 100
    return float(np.percentile(diff, tail)), float(np.percentile(diff, 100 - tail))


def _summary(run):
    m, trades = run["metrics"], run.get("trades") or []
    rs = [t["pnl"] / t["risk_money"] for t in trades if t.get("risk_money")]
    return {"trades": m["trades"], "net_profit": m["net_profit"], "expectancy": m["expectancy"], "profit_factor": m["profit_factor"],
            "win_rate": m["win_rate"], "max_drawdown_percent": m["max_drawdown_percent"],
            "avg_r": sum(rs) / len(rs) if rs else None}


def compare(baseline, variant, seed) -> dict:
    base, new = _summary(baseline), _summary(variant)
    delta = {key: None if base[key] is None or new[key] is None else new[key] - base[key]
             for key in ("trades", "net_profit", "expectancy", "profit_factor", "win_rate", "max_drawdown_percent", "avg_r")}
    pnl_a = [t["pnl"] for t in baseline.get("trades") or []]
    pnl_b = [t["pnl"] for t in variant.get("trades") or []]
    out = {"baseline": base, "variant": new, "delta": delta, "seed": seed, "min_trades": MIN_TRADES,
           "ci_expectancy_delta": None, "verdict": "inconclusive", "reason": None, "no_signals": not pnl_a or not pnl_b}
    if not pnl_a or not pnl_b:
        out["reason"] = "Salah satu sisi tanpa sinyal/trade (baseline %d, varian %d): tidak bisa dibandingkan." % (len(pnl_a), len(pnl_b))
        return out
    interval = bootstrap_difference_ci(pnl_a, pnl_b, seed)
    out["ci_expectancy_delta"] = None if interval is None else {"low": interval[0], "high": interval[1], "level": LEVEL,
                                                                "method": "bootstrap selisih rata-rata PnL per trade"}
    if min(len(pnl_a), len(pnl_b)) < MIN_TRADES:
        out["verdict"] = "insufficient_evidence"
        out["reason"] = "Trade terlalu sedikit (baseline %d, varian %d; minimum %d): selisih tidak bisa dipercaya." % (len(pnl_a), len(pnl_b), MIN_TRADES)
    elif interval is None:
        out["reason"] = "Interval tidak bisa dihitung."
    elif interval[0] > 0:
        out["verdict"], out["reason"] = "better", "Interval selisih expectancy seluruhnya di atas nol."
    elif interval[1] < 0:
        out["verdict"], out["reason"] = "worse", "Interval selisih expectancy seluruhnya di bawah nol."
    else:
        out["reason"] = "Interval selisih expectancy mencakup nol."
    return out
