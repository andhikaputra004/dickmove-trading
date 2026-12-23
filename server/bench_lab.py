"""Q5: Quant Lab benchmark and method check, on synthetic data only.

    python bench_lab.py bench    --minutes 100000 1000000 --reps 20 --warmup 3
    python bench_lab.py coverage --sims 1000

`bench` runs one whole attempt (2 arms x 5 folds x 3 cost cases) in a fresh process per backend, so peak memory is
that backend's own, and compares what the two backends produced: ids, times, reasons and counts exactly, account
values and statistics within 1e-8. Needs the release build (`maturin develop --release`).
"""
import argparse
import hashlib
import json
import math
import os
import platform
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent


def synthetic(minutes: int, seed: int = 11) -> pd.DataFrame:
    """A week-day M1 random walk (`minutes` bars after the weekends are cut out)."""
    rng = np.random.default_rng(seed)
    times = 1704668400000 + 60_000 * np.arange(int(minutes * 1.45), dtype="int64")
    day, hour = (times // 86_400_000 + 4) % 7, (times // 3_600_000) % 24
    times = times[~((day == 6) | ((day == 5) & (hour >= 22)) | ((day == 0) & (hour < 22)))][:minutes]
    n = len(times)
    close = 2000 + np.cumsum(rng.normal(0, 0.25, n))
    opened = np.r_[close[0], close[:-1]]
    return pd.DataFrame({"time": times, "open": opened.round(2),
                         "high": (np.maximum(opened, close) + rng.uniform(0, 0.3, n)).round(2),
                         "low": (np.minimum(opened, close) - rng.uniform(0, 0.3, n)).round(2),
                         "close": close.round(2), "volume": np.ones(n)})


def job_for(folder: Path, minutes: int) -> dict:
    from app.lab import spec
    from app.snapshot import file_sha256
    path = folder / ("bench-%d.parquet" % minutes)
    frame = synthetic(minutes)
    frame.to_parquet(path, index=False)
    draft = spec.Draft(name="bench", hypothesis="bench", dataset_id="bench",
                       costs={"spread": 0.2, "slippage": 0.05}, account={"lots": 1, "contract_size": 1}).model_dump()
    return {"partition": str(path), "partition_sha256": file_sha256(path), "symbol": "XAUUSD", "tick": 0.01,
            "holdout_start": int(frame["time"].iloc[-1]) + 60_000, "spec": draft}


def peak_rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1 << 20) if sys.platform == "darwin" else peak / 1024


def worker(job_file: str, out_file: str, reps: int, warmup: int, events: bool):
    from app.lab import runner
    if not events:
        runner.trade_events = lambda *args: None
    job = json.loads(Path(job_file).read_text())
    walls, parts, result = [], [], None
    for _ in range(warmup + reps):
        started = time.perf_counter()
        result = runner.run_attempt(job)
        walls.append(time.perf_counter() - started)
        parts.append(result["seconds"])
    started = time.perf_counter()
    blob = json.dumps(result, allow_nan=False)
    serialise = time.perf_counter() - started
    Path(out_file).write_text(json.dumps({
        "cold": walls[0], "walls": walls[warmup:], "rss_mb": peak_rss_mb(), "serialise": serialise,
        "parts": {k: statistics.median(p[k] for p in parts[warmup:]) for k in parts[0]},
        "events": len(result["events"]), "bytes": len(blob),
        "result": {k: result[k] for k in ("folds", "events", "daily", "evidence")}}))


def same(a, b, path="", worst=None):
    """Exact for everything but floats, which may differ by 1e-8 (absolute)."""
    worst = [0.0] if worst is None else worst
    if isinstance(a, float) and isinstance(b, float):
        worst[0] = max(worst[0], abs(a - b))
        assert math.isclose(a, b, rel_tol=0, abs_tol=1e-8), "%s: %r != %r" % (path, a, b)
    elif isinstance(a, dict):
        assert set(a) == set(b), "%s: keys %s" % (path, set(a) ^ set(b))
        for key in a:
            same(a[key], b[key], path + "." + key, worst)
    elif isinstance(a, list):
        assert len(a) == len(b), "%s: length %d != %d" % (path, len(a), len(b))
        for i, (x, y) in enumerate(zip(a, b)):
            same(x, y, "%s[%d]" % (path, i), worst)
    else:
        assert a == b, "%s: %r != %r" % (path, a, b)
    return worst[0]


def child(job_file, folder, rust, reps, warmup, events=True):
    out = Path(folder, "out-%s-%s.json" % (rust, events))
    env = dict(os.environ, DICKMOVE_RUST_ENGINE=rust)
    subprocess.run([sys.executable, str(HERE / "bench_lab.py"), "worker", str(job_file), str(out),
                    str(reps), str(warmup), str(int(events))], check=True, env=env, cwd=str(HERE))
    return json.loads(out.read_text())


def cold_process(job_file, folder, rust, reps, warmup):
    """What a user waits for: the product starts a fresh `app.lab.runner` process for every attempt."""
    env = dict(os.environ, DICKMOVE_RUST_ENGINE=rust)
    command = [sys.executable, "-m", "app.lab.runner", str(job_file), str(Path(folder, "cold.json"))]
    walls, _ = timed(lambda: subprocess.run(command, check=True, env=env, cwd=str(HERE), stdout=subprocess.DEVNULL),
                     reps, warmup)
    return walls


def timed(function, reps, warmup):
    walls, value = [], None
    for _ in range(warmup + reps):
        started = time.perf_counter()
        value = function()
        walls.append(time.perf_counter() - started)
    return walls[warmup:], value


def summary(walls) -> str:
    return "%.4f | %.4f" % (statistics.median(walls), float(np.percentile(walls, 95)))


def kernels(minutes, reps, warmup):
    """Detector and bootstrap on their own, same inputs, same process."""
    from app.aggregate import FIELDS
    from app.lab import runner, spec, stats
    frame = synthetic(minutes)
    market = runner.Market({k: frame[k].to_numpy() for k in FIELDS})
    rule = spec.Rule().model_dump()
    rows = []
    found = {}
    for backend in ("python", "rust"):
        walls, found[backend] = timed(lambda: market.detect(rule, 0, len(market), backend=backend), reps, warmup)
        rows.append(("detektor", backend, walls))
    assert found["python"] == found["rust"], "detector parity"
    days = len(np.unique(market.day))
    values = np.random.default_rng(5).normal(0, 7, days)
    means = {}
    for backend in ("python", "rust"):
        walls, means[backend] = timed(lambda: stats.bootstrap_means(values, [days], 5, 10_000, 1729, backend),
                                      reps, warmup)
        rows.append(("bootstrap B=10000, %d hari" % days, backend, walls))
    assert np.array_equal(means["python"], means["rust"]), "bootstrap parity"
    return rows, len(found["python"])


def bench(args):
    from app import rust_bridge
    native = rust_bridge.load_native()
    assert native is not None and not native.healthcheck()["debug"], "butuh build Rust release"
    print("CPU %s (%s core), %s, Python %s, numpy %s, pandas %s, seed data 11, seed bootstrap 1729, "
          "%d warmup + %d ukur\n" % (platform.processor() or platform.machine(), os.cpu_count(), platform.platform(),
                                    platform.python_version(), np.__version__, pd.__version__, args.warmup, args.reps))
    print("| M1 | Ukuran | Jalur | median s | p95 s | run pertama s | peak RSS MB |")
    print("|---|---|---|---|---|---|---|")
    notes = []
    for minutes in args.minutes:
        with tempfile.TemporaryDirectory() as folder:
            job_file = Path(folder, "job.json")
            job_file.write_text(json.dumps(job_for(Path(folder), minutes)))
            runs = {name: child(job_file, folder, flag, args.reps, args.warmup)
                    for name, flag in (("Python", "0"), ("Rust release", "1"))}
            silent = child(job_file, folder, "1", args.reps, args.warmup, events=False)
            whole = {name: cold_process(job_file, folder, flag, args.reps, args.warmup)
                     for name, flag in (("Python", "0"), ("Rust release", "1"))}
        for name, run in runs.items():
            print("| %d | proses anak utuh (yang dirasakan pengguna) | %s | %s | - | - |"
                  % (minutes, name, summary(whole[name])))
            print("| %d | hitung saja, proses sudah hangat | %s | %s | %.3f | %.0f |"
                  % (minutes, name, summary(run["walls"]), run["cold"], run["rss_mb"]))
        python, rust = runs["Python"], runs["Rust release"]
        drift = same(python["result"], rust["result"])
        kernel_rows, sweeps = kernels(minutes, args.reps, args.warmup)
        for what, backend, walls in kernel_rows:
            print("| %d | %s | %s | %s | - | - |" % (minutes, what, backend, summary(walls)))
        median = lambda run: statistics.median(run["walls"])
        notes.append(
            "- %d M1: paritas percobaan LULUS (beda float terbesar %.1e; %d event, %d sweep detektor). Python/Rust "
            "%.2fx hitung saja, %.2fx proses utuh. Pencatatan event: median %+.1f%%, RSS %+.1f%% dibanding tanpa. %.0f byte/event, serialisasi %.3f s. "
            "Median per bagian (Rust): %s."
            % (minutes, drift, rust["events"], sweeps, median(python) / median(rust),
               statistics.median(whole["Python"]) / statistics.median(whole["Rust release"]),
               100 * (median(rust) / median(silent) - 1), 100 * (rust["rss_mb"] / silent["rss_mb"] - 1),
               rust["bytes"] / max(rust["events"], 1), rust["serialise"],
               ", ".join("%s %.3f s" % (k, v) for k, v in rust["parts"].items())))
    print("\n" + "\n".join(notes))


def wilson(hits, n):
    """95% Monte Carlo interval of a proportion."""
    p, z = hits / n, 1.96
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return "%.3f [%.3f, %.3f]" % (p, centre - half, centre + half)


def coverage(args):
    """CI coverage and family-wise error under an AR(1) null (mean 0), and power for a small real effect."""
    from app.lab import stats
    rng = np.random.default_rng(2024)

    def series(phi, days, mean):
        noise = rng.normal(0, math.sqrt(1 - phi * phi), days) * 10
        out = np.empty(days)
        out[0] = rng.normal(0, 10)
        for i in range(1, days):
            out[i] = phi * out[i - 1] + noise[i]
        return out + mean

    print("| AR(1) phi | hari per fold x 5 | cakupan CI 95% (MC 95%) | galat keluarga Holm m=3 (MC 95%) | daya, mean 2 bp |")
    print("|---|---|---|---|---|")
    for phi in (0.0, 0.2, 0.5):
        for per_fold in (100, 250):
            domains, covered, family, power = [per_fold] * 5, 0, 0, 0
            for sim in range(args.sims):
                runs = [stats.estimate(series(phi, per_fold * 5, 0.0), domains, 0.0, 5, args.replicates, sim * 7 + k)
                        for k in range(3)]
                covered += runs[0]["ci_low"] <= 0 <= runs[0]["ci_high"]
                family += min(stats.holm([r["p"] for r in runs])) <= 0.05
                real = stats.estimate(series(phi, per_fold * 5, 2.0), domains, 0.0, 5, args.replicates, sim)
                power += real["p"] <= 0.05
            print("| %.1f | %d | %s | %s | %.3f |" % (phi, per_fold, wilson(covered, args.sims),
                                                    wilson(family, args.sims), power / args.sims))


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    if sys.argv[1:2] == ["worker"]:
        job_file, out_file, reps, warmup, events = sys.argv[2:7]
        worker(job_file, out_file, int(reps), int(warmup), bool(int(events)))
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument("mode", choices=("bench", "coverage"))
        parser.add_argument("--minutes", type=int, nargs="+", default=[100_000, 1_000_000])
        parser.add_argument("--reps", type=int, default=20)
        parser.add_argument("--warmup", type=int, default=3)
        parser.add_argument("--sims", type=int, default=1000)
        parser.add_argument("--replicates", type=int, default=2000)
        parsed = parser.parse_args()
        (bench if parsed.mode == "bench" else coverage)(parsed)
