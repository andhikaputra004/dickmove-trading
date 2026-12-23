"""DIAGNOSIS 03: what price did after a stop-loss. Read-only: it never touches the run, the trades or the signals.

For every trade that ended on its stop, the M1 bars after the exit are scanned for `N` candles of the run's timeframe
(calendar time), never past the end of the data the run itself used (`run["last"]`, which also holds back the test
part of a train/test split). The question is only whether the original target level was touched and how far price
went, not what a new trade would have earned.
"""
import math
import os

import numpy as np

from . import rust_bridge
from .aggregate import TIMEFRAMES

DEFAULT_N = 20
MAX_N = 1000
MIN_EVALUABLE = 10
MINUTE_MS = 60_000
STATUSES = ("hit", "miss", "truncated", "no_target", "ambiguous_order", "no_risk")


def enabled() -> bool:
    return os.environ.get("DICKMOVE_DIAG_REPLAY", "1") != "0"


def _percentile(values, q):
    return float(np.percentile(values, q)) if values else None


def replay(run, base, n=DEFAULT_N, include_trail=False):
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_N:
        raise ValueError("N harus bilangan bulat 1 sampai %d." % MAX_N)
    native = rust_bridge.get_native("replay_sl")
    if native is not None:
        times = np.ascontiguousarray(base["time"], dtype=np.int64)
        high = np.ascontiguousarray(base["high"], dtype=np.float64)
        low = np.ascontiguousarray(base["low"], dtype=np.float64)
        close = np.ascontiguousarray(base["close"], dtype=np.float64)
        spread = float((run.get("config") or {}).get("spread", 0.0))
        last_time = int(run["last"]) if run.get("last") is not None else None
        raw = native.replay_sl_rust(
            list(run.get("trades") or []), times, high, low, close,
            run["timeframe"], spread, last_time, int(n), bool(include_trail),
        )
        return {"version": 1, "run_id": run.get("id"), "n": n, "timeframe": run["timeframe"], "include_trail": include_trail,
                "cases": raw["cases"], "summary": raw["summary"],
                "definitions": {"window": "N candle timeframe run (kalender) setelah menit bar exit, dibatasi data run (run.last).",
                                "target": "tp awal trade; long: high >= tp, short: low + spread <= tp.",
                                "status": "hit = target tersentuh; miss = jendela penuh tanpa target; truncated = jendela terpotong akhir data run "
                                          "dan target belum tersentuh (tidak bisa dinilai); no_target = tanpa tp; ambiguous_order = bar exit "
                                          "sendiri sudah menyentuh target; no_risk = tanpa risiko awal.",
                                "r": "Gerakan lanjutan dari harga exit, dalam risiko awal (risk_price)."}}
    reasons = ("sl", "trail") if include_trail else ("sl",)
    times = np.asarray(base["time"])
    high, low, close = base["high"], base["low"], base["close"]
    spread = float((run.get("config") or {}).get("spread", 0.0))
    size = n * TIMEFRAMES[run["timeframe"]] * 1000
    last_time = int(run["last"]) if run.get("last") is not None else int(times[-1])
    stop = int(np.searchsorted(times, last_time, side="right"))  # bars of the run's own period only
    cases = []
    for trade in run.get("trades") or []:
        if trade.get("reason") not in reasons:
            continue
        case = {"trade_id": trade["id"], "side": trade["side"], "exit_time": trade["exit_time"], "status": None,
                "truncated": False, "window_minutes": 0, "target_r": None, "minutes_to_target": None,
                "max_favorable_r": None, "max_adverse_r": None, "final_move_r": None}
        cases.append(case)
        direction, risk, target = trade["direction"], trade.get("risk_price"), trade.get("tp")
        if not risk:
            case["status"] = "no_risk"
            continue
        if target is None:
            case["status"] = "no_target"
            continue
        case["target_r"] = abs(target - trade["entry_price"]) / risk
        exit_bar = trade["exit_index"]
        add = spread if direction < 0 else 0.0
        best_of = lambda h, l: (h if direction > 0 else l + add)  # noqa: E731 - favorable extreme on the exit side
        if (best_of(high[exit_bar], low[exit_bar]) - target) * direction >= 0:
            case["status"] = "ambiguous_order"  # the stop bar itself already touched the target
            continue
        start = exit_bar + 1
        window_end = int(times[exit_bar]) + MINUTE_MS + size
        end = min(int(np.searchsorted(times, window_end, side="left")), stop)
        cut = window_end > last_time + MINUTE_MS
        case["window_minutes"] = max(0, (min(window_end, last_time + MINUTE_MS) - (int(times[exit_bar]) + MINUTE_MS)) // MINUTE_MS)
        bars = slice(start, max(start, end))
        h, l, c = high[bars], low[bars], close[bars]
        if len(h):
            favorable = (h - trade["exit_price"]) if direction > 0 else (trade["exit_price"] - (l + add))
            adverse = (trade["exit_price"] - l) if direction > 0 else ((h + add) - trade["exit_price"])
            touched = (h >= target) if direction > 0 else (l + add <= target)
            case["max_favorable_r"] = float(max(0.0, favorable.max()) / risk)
            case["max_adverse_r"] = float(max(0.0, adverse.max()) / risk)
            case["final_move_r"] = float((c[-1] - trade["exit_price"]) * direction / risk)
            if touched.any():
                first = int(np.argmax(touched))
                case["minutes_to_target"] = int((int(times[start + first]) - int(times[exit_bar])) // MINUTE_MS)
                case["status"], case["truncated"] = "hit", bool(cut)
                continue
        case["status"] = "truncated" if cut else "miss"
    return {"version": 1, "run_id": run.get("id"), "n": n, "timeframe": run["timeframe"], "include_trail": include_trail,
            "cases": cases, "summary": summarize(cases),
            "definitions": {"window": "N candle timeframe run (kalender) setelah menit bar exit, dibatasi data run (run.last).",
                            "target": "tp awal trade; long: high >= tp, short: low + spread <= tp.",
                            "status": "hit = target tersentuh; miss = jendela penuh tanpa target; truncated = jendela terpotong akhir data run "
                                      "dan target belum tersentuh (tidak bisa dinilai); no_target = tanpa tp; ambiguous_order = bar exit "
                                      "sendiri sudah menyentuh target; no_risk = tanpa risiko awal.",
                            "r": "Gerakan lanjutan dari harga exit, dalam risiko awal (risk_price)."}}


def summarize(cases):
    by_status = {status: 0 for status in STATUSES}
    for case in cases:
        by_status[case["status"]] += 1
    evaluable = by_status["hit"] + by_status["miss"]
    waits = [c["minutes_to_target"] for c in cases if c["status"] == "hit"]
    moves = [c["max_favorable_r"] for c in cases if c["status"] in ("hit", "miss")]
    return {"cases": len(cases), "by_status": by_status, "evaluable": evaluable,
            "hit_rate": 100.0 * by_status["hit"] / evaluable if evaluable else None,
            "median_minutes_to_target": _percentile(waits, 50), "p25_minutes_to_target": _percentile(waits, 25),
            "p75_minutes_to_target": _percentile(waits, 75),
            "avg_max_favorable_r": math.fsum(moves) / len(moves) if moves else None,
            "small_sample": evaluable < MIN_EVALUABLE}


CSV_COLUMNS = ["trade_id", "side", "exit_time", "status", "truncated", "window_minutes", "target_r", "minutes_to_target",
               "max_favorable_r", "max_adverse_r", "final_move_r"]


def csv_rows(report):
    for c in report["cases"]:
        yield [c[name] for name in CSV_COLUMNS]
