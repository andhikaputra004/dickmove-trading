"""Synthetic benchmark for RUST-DIAGNOSIS (median 3 isolated runs + peak RSS, zero blind data).

Usage:
    DICKMOVE_RUST_ENGINE=0 .venv/bin/python server/bench_diag_rust.py
    DICKMOVE_RUST_ENGINE=1 .venv/bin/python server/bench_diag_rust.py
"""
import argparse
import json
import os
import resource
import statistics
import subprocess
import sys
import time
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SERVER_DIR))

T0 = 1704189600000  # 2024-01-02 10:00 UTC
MIN = 60_000


def _peak_rss_mb() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return usage / (1024 * 1024) if sys.platform == "darwin" else usage / 1024.0


def _make_m1(count: int, seed: int = 801):
    import numpy as np

    rng = np.random.default_rng(seed)
    close = 2000.0 + np.cumsum(rng.normal(0.0, 0.45, count))
    open_ = np.r_[2000.0, close[:-1]]
    spread = np.abs(rng.normal(0.0, 0.25, (2, count)))
    high = np.maximum(open_, close) + spread[0]
    low = np.minimum(open_, close) - spread[1]
    times = T0 + np.arange(count, dtype="int64") * MIN
    return {"time": times, "open": open_, "high": high, "low": low, "close": close, "volume": np.ones(count)}


def _make_run(count: int = 200_000, timeframe: str = "M15", seed: int = 801):
    from app.aggregate import aggregate
    from app.backtest import run_backtest

    base = _make_m1(count, seed=seed)
    bars = aggregate(base, timeframe, "America/New_York", 17)

    def on_bar(ctx):
        if ctx.position is None and ctx.index % 6 == 0:
            c = float(ctx.closes[-1])
            if (ctx.index // 6) % 2 == 0:
                ctx.buy(sl=c - 2.0, tp=c + 2.5)
            else:
                ctx.sell(sl=c + 2.0, tp=c - 2.5)

    cfg = {"spread": 0.2, "slippage": 0.05, "commission": 1.5, "contract_size": 100.0,
           "capital": 10000.0, "lots": 0.1, "leverage": 0.0}
    res = run_backtest(base, bars, on_bar, {}, cfg, "XAUUSD", timeframe, ("America/New_York", 17))
    run = dict(res, id="bench", symbol="XAUUSD", timeframe=timeframe,
               day_tz="America/New_York", day_hour=17, last=int(base["time"][-1]))
    return base, run


def _bench_diagnosis_200k():
    from app import diagnosis

    base, run = _make_run(200_000, "M15", seed=801)
    t0 = time.perf_counter()
    rep = diagnosis.diagnose(run, base)
    elapsed = time.perf_counter() - t0
    assert rep["reconciliation"]["ok"] is True
    return elapsed


def _bench_replay_sl_200k():
    from app import replay_sl

    base, run = _make_run(200_000, "M15", seed=802)
    t0 = time.perf_counter()
    rep = replay_sl.replay(run, base, n=60, include_trail=True)
    elapsed = time.perf_counter() - t0
    assert rep["summary"]["cases"] > 0
    return elapsed


def _bench_overlay_session_2k():
    from app import diagnosis

    base = _make_m1(40_000, seed=803)
    stamps = [int(t) for t in base["time"][::20]]
    t0 = time.perf_counter()
    for t in stamps:
        diagnosis.session_labels([t])
    return time.perf_counter() - t0


def _bench_entry_variants_300():
    from app import entry_exit

    base, run = _make_run(100_000, "M15", seed=804)
    t0 = time.perf_counter()
    rep = entry_exit.entry_variants(run, base, max_trades=300)
    elapsed = time.perf_counter() - t0
    assert rep["trades_considered"] == 300
    return elapsed


def _bench_entry_timing_eff_bridge():
    from app import entry_exit

    base, run = _make_run(200_000, "M15", seed=805)
    t0 = time.perf_counter()
    t = entry_exit.entry_timing(run, base)
    e = entry_exit.efficiency(run["trades"])
    b = entry_exit.cost_bridge(run)
    elapsed = time.perf_counter() - t0
    assert len(t) == e["trades"] == b["trades"] > 0
    return elapsed


def _bench_diag_bootstrap_10k():
    import numpy as np
    from app import experiments, findings

    rng = np.random.default_rng(806)
    vals = rng.normal(-0.3, 1.0, 10_000).tolist()
    a = rng.normal(5.0, 20.0, 10_000).tolist()
    b = rng.normal(12.0, 20.0, 10_000).tolist()
    t0 = time.perf_counter()
    ci1 = findings.bootstrap_mean_ci(vals, seed=42, resamples=1000)
    ci2 = experiments.bootstrap_difference_ci(a, b, seed=42, resamples=1000)
    elapsed = time.perf_counter() - t0
    assert ci1 is not None and ci2 is not None
    return elapsed


BENCHMARKS = {
    "diagnosis_200k_m15": ("Diagnosis 7-dimensi (200k M1, M15, ~1.4k trade)", _bench_diagnosis_200k),
    "replay_sl_200k_n60": ("Replay SL pasca-stop (200k M1, M15, N=60)", _bench_replay_sl_200k),
    "overlay_session_2k": ("Overlay TZ lookup per-sinyal (2.000 single-call session_labels)", _bench_overlay_session_2k),
    "entry_variants_300": ("Entry variants 300 trade x 5 (1.500 micro-backtest M15)", _bench_entry_variants_300),
    "entry_timing_eff_bridge": ("Entry timing + Efficiency + Cost bridge (200k M1, ~1.4k trade)", _bench_entry_timing_eff_bridge),
    "diag_bootstrap_10k": ("Streaming Bootstrap CI (findings + experiments, N=10k, 1.000 resample)", _bench_diag_bootstrap_10k),
}


def _run_child(name: str):
    fn = BENCHMARKS[name][1]
    elapsed = fn()
    print(json.dumps({"seconds": elapsed, "peak_rss_mb": _peak_rss_mb()}))


def run_all(repeats: int = 3) -> list:
    rows = []
    env = dict(os.environ, PYTHONPATH=str(SERVER_DIR))
    for name, (label, _) in BENCHMARKS.items():
        secs, rss = [], []
        for _ in range(repeats):
            proc = subprocess.run(
                [sys.executable, __file__, "--single", name],
                capture_output=True, text=True, check=True, env=env,
            )
            sample = json.loads(proc.stdout.strip().splitlines()[-1])
            secs.append(sample["seconds"])
            rss.append(sample["peak_rss_mb"])
        rows.append({
            "name": name,
            "label": label,
            "repeats": repeats,
            "median_s": round(statistics.median(secs), 4),
            "min_s": round(min(secs), 4),
            "max_s": round(max(secs), 4),
            "peak_rss_mb": round(statistics.median(rss), 1),
        })
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--single", choices=list(BENCHMARKS.keys()))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.single:
        _run_child(args.single)
        return
    rows = run_all(args.repeats)
    if args.json:
        print(json.dumps(rows, indent=2))
        return
    print("| Benchmark | Median (dtk) | Min–Max (dtk) | Puncak RSS (MB) |")
    print("|---|---:|---:|---:|")
    for r in rows:
        print(f"| {r['label']} | {r['median_s']:.4f} | {r['min_s']:.4f}–{r['max_s']:.4f} | {r['peak_rss_mb']:.1f} |")


if __name__ == "__main__":
    main()
