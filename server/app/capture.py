"""DIAGNOSIS 01: per-trade capture (cost split, initial risk, MFE/MAE, flags) and the run-level capture summary.

Everything here is computed after the fact from the base bars and the trade the engine already decided on; nothing in
this module feeds back into execution. `DICKMOVE_DIAG_CAPTURE=0` switches the whole capture off (trades are then exactly
what the engine produced before this module existed).
"""
import os

import numpy as np

VERSION = 1
FLAGS = ("no_risk", "intrabar_ambiguous", "resized", "partial_exit")
EPSILON = 1e-9


def enabled() -> bool:
    return os.environ.get("DICKMOVE_DIAG_CAPTURE", "1") != "0"


def exit_mode(reason, side, bar_open, spread, sl, tp, entry_mode, same_bar) -> str:
    """How the exit bar may contribute: "open" (the exit happened at the open: only the exit price counts), "level"
    (the exit happened somewhere inside the bar: only the exit price counts, the other side is unknown) or "bar"."""
    if reason == "end":
        return "bar"
    if reason in ("signal", "resize"):
        return "open"
    if reason == "stop_out" or (same_bar and entry_mode != "open"):
        return "level"
    sign = 1 if side == "long" else -1
    shown = bar_open + (spread if sign < 0 else 0.0)
    if reason in ("sl", "trail") and sl is not None and (shown - sl) * sign <= 0:
        return "open"
    if reason == "tp" and tp is not None and (shown - tp) * sign >= 0:
        return "open"
    return "level"


def excursions(side, entry_price, spread, bars, exit_price, reason, entry_mode, sl, tp):
    """(mfe, mae, ambiguous): best and worst distance from `entry_price` while the position was open.

    `bars` = (open, high, low) arrays of the base bars from the entry bar to the exit bar. Prices are bids; a short is
    compared at the ask (+ spread), like the engine's own level checks. A part of a bar whose time order against the
    entry or the exit is unknown is left out, and that is reported as ambiguous when it could have changed the result."""
    open_, high, low = (np.asarray(a, dtype="float64") for a in bars)
    sign = 1 if side == "long" else -1
    if sign > 0:
        best, worst = high - entry_price, entry_price - low
    else:
        best, worst = entry_price - (low + spread), (high + spread) - entry_price
    count = len(open_)
    fav_ok, adv_ok = np.ones(count, bool), np.ones(count, bool)  # may this bar's extreme count?
    fav_unknown, adv_unknown = np.zeros(count, bool), np.zeros(count, bool)  # does leaving it out make the result unsure?
    if entry_mode == "limit":  # the way down to a buy limit may have passed the favorable extreme first
        fav_ok[0], fav_unknown[0] = False, True
    elif entry_mode == "stop":
        adv_ok[0], adv_unknown[0] = False, True
    mode = exit_mode(reason, side, float(open_[-1]), spread, sl, tp, entry_mode, count == 1)
    if mode != "bar":
        fav_ok[-1] = adv_ok[-1] = False
    if mode == "level":  # only the side opposite to the exit level is unknown; beyond the level the bar is irrelevant
        if reason == "tp":
            adv_unknown[-1] = True
        else:
            fav_unknown[-1] = True
    move = (exit_price - entry_price) * sign
    mfe = max(0.0, move, float(best[fav_ok].max()) if fav_ok.any() else 0.0)
    mae = max(0.0, -move, float(worst[adv_ok].max()) if adv_ok.any() else 0.0)
    ambiguous = bool((best[fav_unknown] > mfe + EPSILON).any() or (worst[adv_unknown] > mae + EPSILON).any())
    return float(mfe), float(mae), ambiguous


def summary(run: dict) -> dict:
    """Run-level view of what was captured. A run stored before capture existed is marked `legacy`, never recomputed."""
    trades = run.get("trades") or []
    stored = run.get("capture")
    if isinstance(stored, dict) and stored.get("version"):
        return stored
    legacy = any("id" not in t for t in trades)
    counts = {}
    if not legacy:
        for trade in trades:
            for flag in trade.get("flags") or []:
                counts[flag] = counts.get(flag, 0) + 1
    note = ("Run lama tanpa data capture (ID, risiko awal, MFE/MAE, biaya per trade): tidak dihitung ulang. "
            "Jalankan ulang backtest untuk diagnosis." if legacy else "")
    return {"version": 0 if legacy else VERSION, "legacy": legacy, "trades": len(trades), "flagged": counts, "note": note}
