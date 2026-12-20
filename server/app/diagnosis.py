"""DIAGNOSIS 02: group a run's trades by the conditions that were known when each trade was entered.

Everything is derived from the run (trades with the fields of the capture, see capture.py) and the M1 data it ran on.
Only base bars before the entry bar are read; a higher-timeframe or strategy-timeframe candle counts only when it was
fully closed and all its minutes were already seen (the same rule as `ctx.tf`).
"""
import math
import os

import numpy as np
import pandas as pd

from . import rust_bridge
from .aggregate import TIMEFRAMES, aggregate

VERSION = 1
MIN_SAMPLE = 10
ER_PERIOD = 20
ER_TREND = 0.30
ATR_PERIOD = 14
ATR_WINDOW = 100
VOL_LOW, VOL_HIGH = 100 / 3, 200 / 3
HTF_SMA = 20
SESSIONS = (("asia", "Asia/Tokyo", 9, 18), ("london", "Europe/London", 8, 17), ("newyork", "America/New_York", 8, 17))
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ORDER = {
    "session": ("asia", "asia+london", "london", "london+newyork", "newyork", "asia+newyork", "asia+london+newyork", "off"),
    "weekday": WEEKDAYS, "hour": tuple(range(24)), "direction": ("long", "short"),
    "regime": ("trend", "range", "unknown"), "volatility": ("low", "mid", "high", "unknown"),
    "htf_trend": ("aligned", "counter", "unknown"),
}
DEFINITIONS = {
    "session": "Sesi aktif saat entry, jam lokal dengan DST otomatis: Asia = Asia/Tokyo 09:00-18:00, London = Europe/London "
               "08:00-17:00, New York = America/New_York 08:00-17:00 (awal termasuk, akhir tidak). Kelompok = himpunan sesi aktif "
               "(contoh london+newyork); lebih dari satu sesi = tumpang tindih; tanpa sesi = off.",
    "weekday": "Hari dagang menurut batas hari run (default New York 17:00): Minggu malam setelah batas masuk Senin.",
    "hour": "Jam lokal 0-23 di zona batas hari run (default America/New_York).",
    "direction": "Arah posisi: long atau short.",
    "regime": "Efficiency Ratio %d candle timeframe strategi = |close_t - close_t-%d| / jumlah |selisih close|. >= %.2f = trend, "
              "selain itu range; kurang dari %d candle tertutup = unknown." % (ER_PERIOD, ER_PERIOD, ER_TREND, ER_PERIOD + 1),
    "volatility": "ATR(%d, rata-rata sederhana true range) candle timeframe strategi; peringkat persentil terhadap %d ATR terakhir. "
                  "< 33.3 = low, >= 66.7 = high, di antaranya mid; riwayat kurang dari %d ATR = unknown." % (ATR_PERIOD, ATR_WINDOW, ATR_WINDOW),
    "htf_trend": "Tanda (close - SMA%d) candle HTF tertutup terakhir (D1; W1 bila timeframe strategi >= D1) dibanding arah trade: "
                 "aligned = searah, counter = berlawanan, unknown = kurang dari %d candle HTF." % (HTF_SMA, HTF_SMA),
    "stats": "avg_r = rata-rata pnl / risk_money (R bersih, sudah termasuk spread, slippage, komisi, swap; hanya trade dengan risiko). "
             "profit_factor = total untung / total rugi (null tanpa rugi). small_sample = n < min_sample.",
}


class DatasetChanged(ValueError):
    pass


def tab_enabled() -> bool:
    return os.environ.get("DICKMOVE_DIAG_TAB", "1") != "0"


def _local(times, zone):
    return pd.DatetimeIndex(np.asarray(times, dtype="int64").astype("datetime64[ms]")).tz_localize("UTC").tz_convert(zone)


def session_labels(times):
    """([label], [overlap]) for UTC milliseconds."""
    native = rust_bridge.get_native("diagnosis")
    if native is not None:
        return native.diag_session_labels(times)
    active = []
    for _name, zone, opens, closes in SESSIONS:
        local = _local(times, zone)
        minutes = np.asarray(local.hour) * 60 + np.asarray(local.minute)
        active.append((minutes >= opens * 60) & (minutes < closes * 60))
    labels, overlaps = [], []
    for i in range(len(times)):
        names = [SESSIONS[k][0] for k in range(len(SESSIONS)) if active[k][i]]
        labels.append("+".join(names) or "off")
        overlaps.append(len(names) > 1)
    return labels, overlaps


def day_and_hour(times, day_tz, day_hour):
    native = rust_bridge.get_native("diagnosis")
    if native is not None:
        return native.diag_day_and_hour(times, str(day_tz), int(day_hour))
    local = _local(times, day_tz)
    shifted = local + pd.Timedelta(hours=(24 - day_hour) % 24)
    return [WEEKDAYS[d] for d in shifted.weekday], [int(h) for h in local.hour]


def _tf_series(bars):
    close, high, low = bars["close"], bars["high"], bars["low"]
    count = len(close)
    path = np.r_[0.0, np.cumsum(np.abs(np.diff(close)))] if count else np.zeros(0)
    er = np.full(count, np.nan)
    if count > ER_PERIOD:
        change = np.abs(close[ER_PERIOD:] - close[:-ER_PERIOD])
        span = path[ER_PERIOD:] - path[:-ER_PERIOD]
        er[ER_PERIOD:] = np.where(span > 0, change / np.where(span > 0, span, 1), 0.0)
    tr = np.full(count, np.nan)
    if count > 1:
        tr[1:] = np.maximum(high[1:] - low[1:], np.maximum(np.abs(high[1:] - close[:-1]), np.abs(low[1:] - close[:-1])))
    atr = np.full(count, np.nan)
    if count > ATR_PERIOD:
        total = np.cumsum(np.nan_to_num(tr))
        atr[ATR_PERIOD:] = (total[ATR_PERIOD:] - total[:-ATR_PERIOD]) / ATR_PERIOD
    return er, atr


def _closed(bars, last, time, index):
    """Number of candles of `bars` that were closed, with every minute already seen, at an entry on base bar `index`."""
    return min(int(np.searchsorted(bars["end"], time, side="right")), int(np.searchsorted(last, index, side="left")))


def _with_last(bars, size):
    return np.r_[bars["first"][1:], size] - 1


def _base_arrays(base):
    return (
        np.ascontiguousarray(base["time"], dtype=np.int64),
        np.ascontiguousarray(base["open"], dtype=np.float64),
        np.ascontiguousarray(base["high"], dtype=np.float64),
        np.ascontiguousarray(base["low"], dtype=np.float64),
        np.ascontiguousarray(base["close"], dtype=np.float64),
        np.ascontiguousarray(base["volume"], dtype=np.float64),
    )


def entry_features(run, base, htf=None):
    """One dict per trade with the value of every dimension, from information available at its entry."""
    trades = run.get("trades") or []
    if not trades:
        return []
    zone, hour = run.get("day_tz") or "America/New_York", int(run.get("day_hour", 17))
    timeframe = run["timeframe"]
    native = rust_bridge.get_native("diagnosis")
    if native is not None:
        t, o, h, l, c, v = _base_arrays(base)
        try:
            return native.diag_entry_features(trades, t, o, h, l, c, v, timeframe, zone, hour, htf)
        except ValueError as err:
            msg = str(err)
            if msg.startswith("DATASET_CHANGED:"):
                raise DatasetChanged(msg[len("DATASET_CHANGED:"):]) from None
            raise
    times = np.asarray(base["time"])
    for t in trades:
        i = t["entry_index"]
        if not 0 <= i < len(times) or int(times[i]) != int(t["entry_time"]):
            raise DatasetChanged("Data dataset tidak lagi cocok dengan run ini (waktu entry berbeda); jalankan ulang backtest.")
    bars = aggregate(base, timeframe, zone, hour)
    high_name = htf or ("W1" if TIMEFRAMES[timeframe] >= TIMEFRAMES["D1"] else "D1")
    higher = aggregate(base, high_name, zone, hour)
    last, higher_last = _with_last(bars, len(times)), _with_last(higher, len(times))
    er, atr = _tf_series(bars)
    sma = np.full(len(higher["close"]), np.nan)
    if len(higher["close"]) >= HTF_SMA:
        total = np.r_[0.0, np.cumsum(higher["close"])]
        sma[HTF_SMA - 1:] = (total[HTF_SMA:] - total[:-HTF_SMA]) / HTF_SMA
    entry_times = [t["entry_time"] for t in trades]
    sessions, overlaps = session_labels(entry_times)
    days, hours = day_and_hour(entry_times, zone, hour)
    out = []
    for n, t in enumerate(trades):
        index, when = t["entry_index"], t["entry_time"]
        direction = t.get("direction") or (1 if t.get("side") == "long" else -1)
        regime = volatility = trend = "unknown"
        count = _closed(bars, last, when, index)
        if count and not math.isnan(er[count - 1]):
            regime = "trend" if er[count - 1] >= ER_TREND else "range"
        if count >= ATR_WINDOW + ATR_PERIOD:
            window = atr[count - ATR_WINDOW:count]
            if not np.isnan(window).any():
                rank = 100.0 * float(np.sum(window <= window[-1])) / ATR_WINDOW
                volatility = "low" if rank < VOL_LOW else "high" if rank >= VOL_HIGH else "mid"
        seen = _closed(higher, higher_last, when, index)
        if seen and not math.isnan(sma[seen - 1]):
            side = np.sign(higher["close"][seen - 1] - sma[seen - 1])
            trend = "unknown" if side == 0 else "aligned" if side == direction else "counter"
        out.append({"session": sessions[n], "overlap": overlaps[n], "weekday": days[n], "hour": hours[n],
                    "direction": "long" if direction > 0 else "short", "regime": regime, "volatility": volatility,
                    "htf_trend": trend})
    return out


def group_stats(trades, min_sample=MIN_SAMPLE):
    native = rust_bridge.get_native("diagnosis")
    if native is not None:
        return native.diag_group_stats(list(trades), int(min_sample))
    pnls = [float(t["pnl"]) for t in trades]
    gains = math.fsum(p for p in pnls if p > 0)
    losses = -math.fsum(p for p in pnls if p < 0)
    ratios = [t["pnl"] / t["risk_money"] for t in trades if t.get("risk_money")]
    wins = sum(p > 0 for p in pnls)
    return {"n": len(trades), "wins": wins, "win_rate": 100.0 * wins / len(trades) if trades else None,
            "avg_r": math.fsum(ratios) / len(ratios) if ratios else None, "n_r": len(ratios),
            "n_without_r": len(trades) - len(ratios), "profit_factor": gains / losses if losses else None,
            "net_pnl": math.fsum(pnls), "small_sample": len(trades) < min_sample,
            "trade_ids": [t["id"] for t in trades]}


def diagnose(run, base, htf=None, min_sample=MIN_SAMPLE):
    trades = run.get("trades") or []
    native = rust_bridge.get_native("diagnosis")
    if native is not None:
        zone, hour = run.get("day_tz") or "America/New_York", int(run.get("day_hour", 17))
        t, o, h, l, c, v = _base_arrays(base)
        try:
            raw = native.diag_diagnose(trades, t, o, h, l, c, v, run["timeframe"], zone, hour, htf, int(min_sample))
        except ValueError as err:
            msg = str(err)
            if msg.startswith("DATASET_CHANGED:"):
                raise DatasetChanged(msg[len("DATASET_CHANGED:"):]) from None
            raise
        warnings = []
        if raw["has_session_overlap"]:
            warnings.append("Sesi tumpang tindih ditampilkan sebagai kelompok sendiri (contoh london+newyork), bukan dihitung dua kali.")
        return {"version": VERSION, "run_id": run.get("id"), "trades": raw["trades"], "empty": not trades,
                "min_sample": min_sample, "htf": raw["htf"], "definitions": DEFINITIONS,
                "dimensions": raw["dimensions"], "warnings": warnings,
                "reconciliation": {"ok": raw["ok"], "total_n": raw["trades"], "total_pnl": raw["total_pnl"]}}
    features = entry_features(run, base, htf)
    total_pnl = math.fsum(float(t["pnl"]) for t in trades)
    dimensions = {}
    for name, order in ORDER.items():
        members = {}
        for trade, feature in zip(trades, features):
            members.setdefault(feature[name], []).append(trade)
        keys = [k for k in order if k in members] + sorted((k for k in members if k not in order), key=str)
        groups = []
        for key in keys:
            group = dict(group_stats(members[key], min_sample), key=key)
            if name == "session":
                group["overlap"] = "+" in key
            groups.append(group)
        n_diff = len(trades) - sum(g["n"] for g in groups)
        pnl_diff = round(total_pnl - math.fsum(g["net_pnl"] for g in groups), 9) + 0.0
        dimensions[name] = {"exclusive": True, "groups": groups, "reconciliation": {"n_diff": n_diff, "pnl_diff": pnl_diff}}
    ok = all(d["reconciliation"] == {"n_diff": 0, "pnl_diff": 0.0} for d in dimensions.values())
    warnings = []
    if any(g.get("overlap") for g in dimensions["session"]["groups"]):
        warnings.append("Sesi tumpang tindih ditampilkan sebagai kelompok sendiri (contoh london+newyork), bukan dihitung dua kali.")
    return {"version": VERSION, "run_id": run.get("id"), "trades": len(trades), "empty": not trades,
            "min_sample": min_sample, "htf": htf or ("W1" if TIMEFRAMES[run["timeframe"]] >= TIMEFRAMES["D1"] else "D1"),
            "definitions": DEFINITIONS, "dimensions": dimensions, "warnings": warnings,
            "reconciliation": {"ok": ok, "total_n": len(trades), "total_pnl": total_pnl}}


CSV_COLUMNS = ["dimension", "group", "n", "wins", "win_rate", "avg_r", "n_r", "profit_factor", "net_pnl", "small_sample",
               "overlap", "trade_ids"]


def csv_rows(report):
    for name, dimension in report["dimensions"].items():
        for g in dimension["groups"]:
            yield [name, g["key"], g["n"], g["wins"], g["win_rate"], g["avg_r"], g["n_r"], g["profit_factor"], g["net_pnl"],
                   g["small_sample"], g.get("overlap", False), ";".join(str(i) for i in g["trade_ids"])]
