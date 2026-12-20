"""Synthetic baseline benchmark for RUST-ENGINE (K0.3 / U-4 / U-6).

Measures median wall-clock duration over 3 isolated runs and peak RSS (MB) per component
using strictly seeded synthetic data (zero real or blind market data).

Usage:
    .venv/bin/python server/bench_rust_baseline.py
    .venv/bin/python server/bench_rust_baseline.py --json
"""
import argparse
import io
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
    # macOS reports bytes; Linux reports KiB
    return usage / (1024 * 1024) if sys.platform == "darwin" else usage / 1024.0


def _make_m1(count: int, seed: int = 1234):
    import numpy as np

    rng = np.random.default_rng(seed)
    close = 2000.0 + np.cumsum(rng.normal(0.0, 0.35, count))
    open_ = np.r_[2000.0, close[:-1]]
    spread = np.abs(rng.normal(0.0, 0.2, (2, count)))
    high = np.maximum(open_, close) + spread[0]
    low = np.minimum(open_, close) - spread[1]
    times = T0 + np.arange(count, dtype="int64") * MIN
    return {"time": times, "open": open_, "high": high, "low": low, "close": close, "volume": np.ones(count)}


def _bench_aggregate_1m():
    from app.aggregate import aggregate

    base = _make_m1(1_000_000, seed=101)
    t0 = time.perf_counter()
    aggregate(base, "H1", "America/New_York", 17)
    aggregate(base, "D1", "America/New_York", 17)
    aggregate(base, "W1", "America/New_York", 17)
    return time.perf_counter() - t0


def _bench_backtest_m5_mtf_pending():
    from app.aggregate import aggregate
    from app.backtest import run_backtest

    base = _make_m1(250_000, seed=202)
    bars = aggregate(base, "M5", "America/New_York", 17)
    config = {"spread": 0.3, "slippage": 0.05, "commission": 2.0, "contract_size": 100.0,
              "capital": 10000.0, "lots": 0.1, "leverage": 30.0, "stop_out_level": 0.5,
              "swap_long": -2.5, "swap_short": -1.0}

    def on_bar(ctx):
        htf = ctx.tf("H1")
        if len(htf) < 5 or ctx.index < 20:
            return
        close = float(ctx.closes[-1])
        if ctx.position is None and ctx.pending is None and ctx.index % 25 == 0:
            if float(htf.closes[-1]) >= float(htf.closes[-5]):
                ctx.buy_limit(close - 1.0, sl=close - 4.0, tp=close + 6.0, risk=1.0, expires_minutes=120)
            else:
                ctx.sell_stop(close - 1.0, sl=close + 3.0, tp=close - 6.0, risk=1.0, expires_minutes=120)

    t0 = time.perf_counter()
    res = run_backtest(base, bars, on_bar, {}, config, "XAUUSD", "M5")
    elapsed = time.perf_counter() - t0
    assert res["engine_version"] == "3"
    return elapsed


def _bench_validation_mc_bootstrap():
    import numpy as np
    from app import validation

    rng = np.random.default_rng(303)
    pnl = rng.normal(40.0, 140.0, 250).tolist()
    eq = 10000.0 * np.cumprod(1.0 + rng.normal(0.0005, 0.009, 1000))
    t0 = time.perf_counter()
    validation.monte_carlo_permutation(pnl, 10000.0, n_simulations=5000, seed=42)
    validation.bootstrap_sharpe_ci(eq, n_bootstrap=5000, seed=42)
    return time.perf_counter() - t0


def _bench_portfolio_xray():
    import numpy as np
    from app import portfolio_xray

    rng = np.random.default_rng(404)
    days = 1000
    times = T0 + np.arange(days, dtype="int64") * 86400_000
    runs = []
    base_r = rng.normal(0.0004, 0.01, days)
    for k in range(4):
        r = 0.35 * base_r + rng.normal(0.0002, 0.009, days)
        eq = 10000.0 * np.cumprod(1.0 + r)
        runs.append({
            "id": f"r{k}",
            "symbol": f"PAIR{k}",
            "config": {"capital": 10000.0},
            "equity": [{"timestamp": int(t), "equity": float(e)} for t, e in zip(times, eq)],
        })
    t0 = time.perf_counter()
    portfolio_xray.xray(runs, regime_window=20)
    return time.perf_counter() - t0


def _bench_importer_csv_250k():
    import numpy as np
    from app import importer

    count = 250_000
    rng = np.random.default_rng(505)
    close = 1.1000 + np.cumsum(rng.normal(0.0, 0.0002, count))
    open_ = np.r_[1.1000, close[:-1]]
    high = np.maximum(open_, close) + 0.0002
    low = np.minimum(open_, close) - 0.0002
    ts = (T0 // 1000) + np.arange(count, dtype="int64") * 60
    buf = io.StringIO()
    buf.write("time,open,high,low,close,volume\n")
    for t, o, h, l, c in zip(ts, open_, high, low, close):
        buf.write(f"{t},{o:.5f},{h:.5f},{l:.5f},{c:.5f},100\n")
    raw = buf.getvalue().encode("utf-8")
    del buf
    t0 = time.perf_counter()
    importer.read(io.BytesIO(raw), None, "UTC")
    return time.perf_counter() - t0


def _bench_parquet_slice_250k():
    import tempfile
    import pandas as pd
    from app import worker

    base = _make_m1(250_000, seed=606)
    cut = int(base["time"][50_000])
    with tempfile.TemporaryDirectory() as tmp:
        pq = Path(tmp) / "m1.parquet"
        pd.DataFrame(base).to_parquet(pq, index=False, row_group_size=25_000)
        del base
        t0 = time.perf_counter()
        bars = worker.load_base(str(pq), cut)
        elapsed = time.perf_counter() - t0
        assert len(bars["time"]) == 50_001
        return elapsed


def _bench_batch_sweep_15x():
    import tempfile
    import pandas as pd
    from app import scripts

    base = _make_m1(100_000, seed=707)
    with tempfile.TemporaryDirectory() as tmp:
        pq = Path(tmp) / "m1.parquet"
        pd.DataFrame(base).to_parquet(pq, index=False, row_group_size=25_000)
        del base
        strat = Path(tmp) / "sweep_strat.py"
        strat.write_text(
            "PARAMS = {'n': 10}\n"
            "def on_bar(ctx):\n"
            "    n = int(ctx.params['n'])\n"
            "    if ctx.index < n: return\n"
            "    c = float(ctx.closes[-1])\n"
            "    if ctx.position is None and ctx.index % n == 0:\n"
            "        ctx.buy(sl=c - 3.0, tp=c + 4.0)\n",
            encoding="utf-8",
        )
        t0 = time.perf_counter()
        with scripts.batch_session() as run_job:
            for n in range(10, 25):
                job = {
                    "kind": "backtest", "script": str(strat), "candles": str(pq),
                    "symbol": "XAUUSD", "timeframe": "H1", "day_tz": "America/New_York", "day_hour": 17,
                    "start": None, "end": None, "part": None, "split": 0.7,
                    "params": {"n": n}, "config": {"spread": 0.3, "lots": 0.1, "contract_size": 100.0},
                }
                res = run_job(job, 60.0)
                assert res["engine_version"] == "3"
        return time.perf_counter() - t0


BENCHMARKS = {
    "aggregate_1m_h1_d1_w1": ("Agregasi 1M bar M1 -> H1+D1+W1 (DST NY 17:00)", _bench_aggregate_1m),
    "backtest_250k_m5_mtf_pending": ("Backtest 250k M1 (M5 + MTF H1 + pending + swap + capture)", _bench_backtest_m5_mtf_pending),
    "validation_mc5k_bs5k": ("Validasi MC 5.000 sim (250 trade) + Bootstrap 5.000 (1k hari)", _bench_validation_mc_bootstrap),
    "portfolio_xray_4x1k": ("Portfolio X-Ray + FUSED regime (4 run x 1.000 hari)", _bench_portfolio_xray),
    "importer_csv_250k": ("Importer CSV + Market quality (250k baris M1)", _bench_importer_csv_250k),
    "parquet_slice_250k": ("Parquet slice-before-load (250k -> 50k bar M1)", _bench_parquet_slice_250k),
    "batch_sweep_15x": ("Sweep 15 kombinasi (100k M1 -> H1, isolated worker)", _bench_batch_sweep_15x),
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
