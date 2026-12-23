"""DIAGNOSIS 05: rule based findings with evidence, sample size, uncertainty and a testable hypothesis.

A finding is only ever a statement about the run it came from. A recommendation is attached only when the evidence is
strong (enough trades and an interval that stays on one side of zero); otherwise it is withheld and the reason is given.
"""
import math
import os
import zlib

import numpy as np

from . import rust_bridge
from .entry_exit import trade_efficiency

VERSION = 1
MIN_FINDING = 5          # fewer trades than this: not even an observation
MIN_STRONG = 30          # trades needed before a recommendation can be made
LEVEL = 0.95
RESAMPLES = 1000
EVIDENCE_IDS = 30        # trade ids listed per finding (the full count is in `n`)
GROUPS_SHOWN = 5
COST_SHARE = 30.0
STOP_HIT_RATE = 50.0
STOP_LOWER_BOUND = 0.4
GIVEBACK_EFFICIENCY = 0.3
GIVEBACK_R = 1.0
EXCLUDABLE = ("session", "weekday", "hour", "direction")
LABELS = {"session": "sesi", "weekday": "hari", "hour": "jam", "direction": "arah", "regime": "tren/range",
          "volatility": "volatilitas", "htf_trend": "tren HTF"}


def enabled() -> bool:
    return os.environ.get("DICKMOVE_DIAG_EXPERIMENTS", "1") != "0"


def finding_seed(seed, finding_id) -> int:
    return (int(seed) + zlib.crc32(finding_id.encode())) % (2 ** 32)


def bootstrap_mean_ci(values, seed, level=LEVEL, resamples=RESAMPLES):
    native = rust_bridge.get_native("diag_bootstrap")
    if native is not None:
        return native.diag_bootstrap_mean_ci(values, int(seed) & 0xFFFFFFFFFFFFFFFF, float(level), int(resamples))
    values = np.asarray(values, dtype="float64")
    if len(values) < 2:
        return None
    rng = np.random.default_rng(seed)
    means = values[rng.integers(0, len(values), (resamples, len(values)))].mean(axis=1)
    tail = (1 - level) / 2 * 100
    return float(np.percentile(means, tail)), float(np.percentile(means, 100 - tail))


def wilson(hits, n, z=1.959964):
    if n == 0:
        return None
    p = hits / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def _uncertainty(method, interval, note=None):
    low, high = (None, None) if interval is None else interval
    return {"method": method, "level": LEVEL, "low": low, "high": high, "note": note}


def _finding(fid, rule, title, statement, trade_ids, n, metrics, uncertainty, hypothesis, strong, recommendation, why_not):
    return {"id": fid, "rule": rule, "title": title, "statement": statement,
            "evidence": {"trade_ids": list(trade_ids)[:EVIDENCE_IDS], "trade_count": len(trade_ids), "metrics": metrics},
            "sample_size": n, "uncertainty": uncertainty, "hypothesis": hypothesis,
            "strength": "strong" if strong else "weak",
            "recommendation": recommendation if strong else None,
            "withheld_reason": None if strong else why_not}


def _why_weak(n, interval_ok, need_label):
    reasons = []
    if n < MIN_STRONG:
        reasons.append("sampel kecil (n=%d, minimum %d)" % (n, MIN_STRONG))
    if not interval_ok:
        reasons.append("interval kepercayaan %s" % need_label)
    return "; ".join(reasons) or "bukti belum cukup"


def build(run, diagnosis, replay=None, efficiency=None, bridge=None, seed=42) -> dict:
    trades = {t["id"]: t for t in run.get("trades") or []}
    findings = []
    overall = [t["pnl"] / t["risk_money"] for t in trades.values() if t.get("risk_money")]
    # F-GROUP
    candidates = []
    for dimension, body in (diagnosis.get("dimensions") or {}).items():
        for group in body["groups"]:
            if group["avg_r"] is not None and group["avg_r"] < 0 and group["n_r"] >= MIN_FINDING:
                candidates.append((group["avg_r"], dimension, group))
    for _, dimension, group in sorted(candidates, key=lambda c: (c[0], c[1], str(c[2]["key"])))[:GROUPS_SHOWN]:
        fid = "group:%s:%s" % (dimension, group["key"])
        rs = [trades[i]["pnl"] / trades[i]["risk_money"] for i in group["trade_ids"] if trades[i].get("risk_money")]
        interval = bootstrap_mean_ci(rs, finding_seed(seed, fid))
        strong = group["n_r"] >= MIN_STRONG and interval is not None and interval[1] < 0
        label = "%s = %s" % (LABELS[dimension], group["key"])
        experiment = ({"type": "exclude", "dimension": dimension, "values": [group["key"]]} if dimension in EXCLUDABLE else None)
        findings.append(_finding(
            fid, "F-GROUP", "Kelompok rugi: %s" % label,
            "Transaksi dengan %s rata-rata %.2f R bersih (n=%d, PF %s)." % (label, group["avg_r"], group["n_r"],
                                                                         "–" if group["profit_factor"] is None else "%.2f" % group["profit_factor"]),
            group["trade_ids"], group["n_r"], {"avg_r": group["avg_r"], "profit_factor": group["profit_factor"],
                                              "win_rate": group["win_rate"], "net_pnl": group["net_pnl"],
                                              "overall_avg_r": sum(overall) / len(overall) if overall else None},
            _uncertainty("bootstrap rata-rata R", interval),
            {"text": "Menghindari entry saat %s menaikkan expectancy bersih strategi." % label, "experiment": experiment,
             "note": None if experiment else "Dimensi ini belum punya tuas eksperimen otomatis."},
            strong, "Uji eksperimen: kecualikan %s, bandingkan dengan baseline." % label,
            _why_weak(group["n_r"], interval is not None and interval[1] < 0, "mencakup nol (belum terbukti negatif)")))
    # F-STOP
    if replay and replay["summary"]["evaluable"] >= MIN_FINDING and (replay["summary"]["hit_rate"] or 0) >= STOP_HIT_RATE:
        s = replay["summary"]
        hits = s["by_status"]["hit"]
        interval = wilson(hits, s["evaluable"])
        strong = s["evaluable"] >= MIN_STRONG and interval[0] >= STOP_LOWER_BOUND
        ids = [c["trade_id"] for c in replay["cases"] if c["status"] in ("hit", "miss")]
        findings.append(_finding(
            "stop:tight", "F-STOP", "SL sering kena lalu target tercapai",
            "%.0f%% dari %d trade kena SL (yang bisa dinilai) menyentuh target awal dalam %d candle setelahnya." % (s["hit_rate"], s["evaluable"], replay["n"]),
            ids, s["evaluable"], {"hit_rate": s["hit_rate"], "median_minutes_to_target": s["median_minutes_to_target"]},
            _uncertainty("Wilson proporsi", interval),
            {"text": "SL yang lebih lebar (atau entry yang lebih baik) mengurangi stop yang diikuti target.", "experiment": None,
             "note": "Ubah parameter SL strategi lewat eksperimen satu parameter."},
            strong, "Uji pelebaran SL lewat eksperimen parameter tunggal.",
            _why_weak(s["evaluable"], interval[0] >= STOP_LOWER_BOUND, "terlalu lebar (batas bawah < %.0f%%)" % (STOP_LOWER_BOUND * 100))))
    # F-COST
    if bridge and bridge["gross"] > 0 and (bridge["cost_share_pct"] or 0) >= COST_SHARE:
        strong = bridge["trades"] >= MIN_STRONG
        findings.append(_finding(
            "cost:drag", "F-COST", "Biaya memakan bagian besar keuntungan bruto",
            "Biaya (spread, slippage, komisi, swap) = %.0f%% dari keuntungan bruto %.2f." % (bridge["cost_share_pct"], bridge["gross"]),
            list(trades), bridge["trades"], {"cost_share_pct": bridge["cost_share_pct"], "gross": bridge["gross"], "net": bridge["net"]},
            _uncertainty("deterministik", None, "Angka biaya berasal dari mesin; ketidakpastian ada di asumsi biaya, uji dengan stress biaya."),
            {"text": "Mengurangi jumlah trade atau memperlebar target relatif biaya menaikkan neto.", "experiment": None,
             "note": "Pakai stress biaya untuk melihat titik impas."},
            strong, "Jalankan stress biaya dan kurangi frekuensi atau perlebar target.",
            _why_weak(bridge["trades"], True, "")))
    # F-GIVEBACK
    if efficiency and efficiency["metrics"]["exit_efficiency"]["n"] >= MIN_FINDING:
        eff, unreal = efficiency["metrics"]["exit_efficiency"], efficiency["metrics"]["unrealized_r"]
        if (eff["median"] is not None and eff["median"] < GIVEBACK_EFFICIENCY) or (unreal["mean"] is not None and unreal["mean"] >= GIVEBACK_R):
            values = [m for m in (trade_efficiency(t)["unrealized_r"] for t in trades.values()) if m is not None]
            interval = bootstrap_mean_ci(values, finding_seed(seed, "giveback:exit")) if values else None
            strong = unreal["n"] >= MIN_STRONG and interval is not None and interval[0] >= GIVEBACK_R
            findings.append(_finding(
                "giveback:exit", "F-GIVEBACK", "Keuntungan yang terlihat tidak dipertahankan",
                "Median efisiensi exit %s dan profit tak terealisasi rata-rata %s R." % (
                    "–" if eff["median"] is None else "%.2f" % eff["median"], "–" if unreal["mean"] is None else "%.2f" % unreal["mean"]),
                list(trades), unreal["n"], {"exit_efficiency_median": eff["median"], "unrealized_r_mean": unreal["mean"]},
                _uncertainty("bootstrap rata-rata R", interval),
                {"text": "Exit yang lebih awal atau trailing stop menangkap lebih banyak dari MFE.", "experiment": None,
                 "note": "Uji lewat eksperimen parameter tunggal (trailing/target)."},
                strong, "Uji exit lebih awal atau trailing lewat eksperimen parameter tunggal.",
                _why_weak(unreal["n"], interval is not None and interval[0] >= GIVEBACK_R, "mencakup nilai di bawah 1R")))
    # F-NORISK
    unprotected = [t["id"] for t in trades.values() if "no_risk" in (t.get("flags") or [])]
    if len(unprotected) >= MIN_FINDING:
        findings.append(_finding(
            "norisk:data", "F-NORISK", "Trade tanpa SL: R tidak bisa dihitung",
            "%d dari %d trade tidak punya SL awal; mereka dikeluarkan dari semua angka R." % (len(unprotected), len(trades)),
            unprotected, len(unprotected), {"share_pct": 100.0 * len(unprotected) / len(trades)},
            _uncertainty("deterministik", None, "Cacat data/strategi, bukan sampling."),
            {"text": "Menambahkan SL ke strategi membuat diagnosis berbasis R lengkap.", "experiment": None, "note": None},
            False, None, "temuan ini tentang kelengkapan data, bukan tentang kinerja"))
    return {"version": VERSION, "run_id": run.get("id"), "seed": seed, "trades": len(trades), "findings": findings,
            "thresholds": {"min_finding": MIN_FINDING, "min_strong": MIN_STRONG, "level": LEVEL, "resamples": RESAMPLES,
                           "cost_share_pct": COST_SHARE, "stop_hit_rate_pct": STOP_HIT_RATE, "giveback_efficiency": GIVEBACK_EFFICIENCY},
            "note": ("Tidak ada trade: tidak ada temuan." if not trades else
                     "Temuan hanya menggambarkan run ini. Rekomendasi muncul bila n >= %d dan interval kepercayaan %d%% di satu sisi." % (MIN_STRONG, LEVEL * 100))}
