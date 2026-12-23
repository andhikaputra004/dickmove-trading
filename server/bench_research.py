"""Q6, Q7 and Q10: Python reference against the Rust release build, and the Q7 null calibration. Synthetic data only.

    python bench_research.py bench    --reps 20 --warmup 3
    python bench_research.py coverage --sims 1000

`bench` times each kernel on the same inputs in the same process and compares what the two backends produced: ids,
times, reasons and counts exactly, money and statistics within 1e-8. Needs the release build
(`maturin develop --release`).
"""
import argparse
import math
import os
import platform
import statistics
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bench_lab import same, synthetic, timed, wilson  # noqa: E402


def diff(a, b) -> float:
    """Largest float difference of two arrays; shapes and the places without a value must be identical."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    assert a.shape == b.shape and np.array_equal(np.isnan(a), np.isnan(b)), "bentuk atau nilai kosong berbeda"
    worst = float(np.max(np.abs(a - b)[~np.isnan(a)], initial=0.0))
    assert worst <= 1e-8, "beda %g > 1e-8" % worst
    return worst


def row(name, size, run, compare, args):
    """One line per backend; -> (Python median / Rust median, largest float difference)."""
    walls, out = {}, {}
    for backend in ("python", "rust"):
        walls[backend], out[backend] = timed(lambda: run(backend), args.reps, args.warmup)
    worst = compare(out["python"], out["rust"])
    medians = {k: statistics.median(v) for k, v in walls.items()}
    for backend in ("python", "rust"):
        print("| %s | %s | %s | %.4f | %.4f |" % (name, size, backend, medians[backend],
                                                  float(np.percentile(walls[backend], 95))), flush=True)
    print("| %s | %s | Python/Rust | %.1fx | beda terbesar %.1e |"
          % (name, size, medians["python"] / medians["rust"], worst), flush=True)


def account_sleeves(symbols: int, minutes: int) -> list:
    """One sleeve per market, with the intents of the real detector and schedule (control arm)."""
    from app.aggregate import FIELDS
    from app.lab import portfolio, runner, spec
    rule = spec.Rule().model_dump()
    config = spec.Draft(name="bench", hypothesis="bench", dataset_id="bench",
                        costs={"spread": 0.2, "slippage": 0.05, "commission": 3.0, "swap_long": -4.0,
                               "swap_short": 1.5},
                        account={"lots": 1, "contract_size": 1}).model_dump()
    cfg = {**config["account"], **config["costs"]}
    sleeves = []
    for j in range(symbols):
        frame = synthetic(minutes, seed=11 + j)
        market = runner.Market({k: frame[k].to_numpy() for k in FIELDS})
        found = market.detect(rule, 0, len(market))
        entries, exits, _ = runner.schedule(market, found, "control", rule, 0.01, len(market))
        sleeves.append(portfolio.sleeve(market, "S%02d" % j, cfg, rule, entries, exits, 0, len(market),
                                        weight=1.0 / symbols))
    return sleeves


def bench(args):
    from app import rust_bridge
    from app.lab import account, kernels
    native = rust_bridge.load_native()
    assert native is not None and not native.healthcheck()["debug"], "butuh build Rust release"
    print("CPU %s (%s core), %s, Python %s, numpy %s, %d warmup + %d ukur\n"
          % (platform.processor() or platform.machine(), os.cpu_count(), platform.platform(),
             platform.python_version(), np.__version__, args.warmup, args.reps))
    print("| Kernel | Ukuran | Jalur | median s | p95 s |\n|---|---|---|---|---|")

    rng = np.random.default_rng(5)
    for rows, days in ((2_000, 250), (20_000, 750)):
        x, y = rng.normal(0, 1, rows).round(2), rng.normal(0, 1, rows).round(2)  # rounding makes ties
        day = np.sort(rng.integers(0, days, rows))
        domains = [days // 5] * 5
        row("Q6 IC blok, B=2000", "%d baris, %d hari" % (rows, days),
            lambda b: kernels.block_ic(x, y, day, domains, 5, 2_000, 1729, b), diff, args)

    def paths(a, b):
        return max(diff(a[k], b[k]) for k in ("mean", "drawdown", "underwater"))

    for days in (250, 1_000):
        values = rng.normal(0, 40, (days, 3))
        folds = [days // 5] * 5
        row("Q7 jalur Monte Carlo, R=10000", "%d hari x 3 kolom" % days,
            lambda b: kernels.path_stats(values, folds, folds, 5, 10_000, 1729, 10_000.0, b), paths, args)

    for symbols, minutes in ((1, 100_000), (2, 100_000), (10, 100_000), (1, 1_000_000), (2, 1_000_000),
                             (10, 1_000_000)):
        sleeves = account_sleeves(symbols, minutes)
        config = {"capital": 100_000.0, "sizing": "risk", "risk_percent": 1.0}
        trades = []

        def run(backend):
            out = account.simulate(sleeves, config, backend=backend)
            trades[:] = [len(out["trades"])]
            return out

        row("Q10 rekening bersama", "%d simbol x %d M1" % (symbols, minutes), run, same, args)
        print("<!-- %d simbol x %d: %d trade -->" % (symbols, minutes, trades[0]), flush=True)


def coverage(args):
    """Q7's test (paired daily difference, batch means, Holm; the registered run is calibrate_inference.py) on a null with AR(1) and clustered
    volatility: the true mean is 0, so every rejection is false."""
    from app.lab import stats
    rng = np.random.default_rng(2025)

    def series(phi, days, mean):
        out, level, variance = np.empty(days), 0.0, 1.0
        for i in range(-200, days):  # GARCH(1,1) shocks, unit long-run variance, 200 days of burn-in
            shock = math.sqrt(variance) * rng.standard_normal()
            variance = 0.05 + 0.10 * shock * shock + 0.85 * variance
            level = phi * level + math.sqrt(1 - phi * phi) * shock
            if i >= 0:
                out[i] = 10 * level + mean
        return out

    print("| AR(1) phi, GARCH(0.10, 0.85) | hari per fold x 5 | cakupan CI 95% (MC 95%) | galat keluarga Holm m=3 "
          "(MC 95%) | daya, mean 2 bp |\n|---|---|---|---|---|")
    for phi in (0.0, 0.2, 0.5):
        for per_fold in (100, 250):
            domains, covered, family, power = [per_fold] * 5, 0, 0, 0
            for sim in range(args.sims):
                runs = [stats.estimate(series(phi, per_fold * 5, 0.0), domains, 0.0, 5, args.replicates, sim * 7 + k,
                                       folds=domains) for k in range(3)]
                covered += runs[0]["ci_low"] <= 0 <= runs[0]["ci_high"]
                family += min(stats.holm([r["p"] for r in runs])) <= 0.05
                real = stats.estimate(series(phi, per_fold * 5, 2.0), domains, 0.0, 5, args.replicates, sim,
                                      folds=domains)
                power += real["p"] <= 0.05
            print("| %.1f | %d | %s | %s | %.3f |" % (phi, per_fold, wilson(covered, args.sims),
                                                      wilson(family, args.sims), power / args.sims), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("bench", "coverage"))
    parser.add_argument("--reps", type=int, default=20)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--sims", type=int, default=1000)
    parser.add_argument("--replicates", type=int, default=2000)
    parsed = parser.parse_args()
    (bench if parsed.mode == "bench" else coverage)(parsed)
