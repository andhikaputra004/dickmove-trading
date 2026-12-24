"""Child process that runs user scripts:
- Single mode: `python -m app.worker job.json out.json`
- Batch mode : `python -m app.worker --batch` (NDJSON on stdin/stdout, caches Parquet & aggregates across jobs).
"""
import importlib.util
import json
import sys
import traceback

import numpy as np
import pandas as pd

from . import rust_bridge
from .aggregate import FIELDS, aggregate, truncated
from .backtest import run_backtest
from .overlay import wrap

WARMUP = 1000


def load_script(path):
    spec = importlib.util.spec_from_file_location("user_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def required(module, name):
    function = getattr(module, name, None)
    if not callable(function):
        raise AttributeError("Script harus punya fungsi %s()." % name)
    return function


def load_base(candles_path: str, requested_end=None):
    """Load base M1 bars from Parquet, cutting at `requested_end` before materializing when Rust worker is active."""
    native = rust_bridge.get_native("worker")
    if native is not None:
        cut = None if requested_end is None else int(requested_end)
        base = native.read_parquet_ohlcv(str(candles_path), cut)
        if requested_end is not None and not len(base["time"]):
            raise ValueError("Tidak ada candle pada rentang yang dipilih.")
        return base
    frame = pd.read_parquet(candles_path)
    base = {field: frame[field].to_numpy() for field in FIELDS}
    if requested_end is not None:
        keep = int(np.searchsorted(base["time"], requested_end, side="right"))
        if keep == 0:
            raise ValueError("Tidak ada candle pada rentang yang dipilih.")
        base = {field: values[:keep] for field, values in base.items()}
    return base


def since(base, floor):
    """Drop the history before `floor`: it belongs to a sealed period or lies behind one."""
    if floor is None:
        return base
    drop = int(np.searchsorted(base["time"], floor, side="left"))
    if drop == len(base["time"]):
        raise ValueError("Tidak ada candle pada rentang yang dipilih.")
    return {field: values[drop:] for field, values in base.items()}


def perform(job, cache=None):
    floor = job.get("history_from")
    requested_end = job.get("end")
    candles_path = job["candles"]
    script_path = job["script"]
    timeframe, day = job["timeframe"], (job["day_tz"], job["day_hour"])

    if cache is not None:
        base_key = ("base", candles_path, requested_end, floor)
        base = cache.get(base_key)
        if base is None:
            base = since(load_base(candles_path, requested_end), floor)
            if len(cache) > 16:
                cache.clear()
            cache[base_key] = base
        mod_key = ("script", script_path)
        module = cache.get(mod_key)
        if module is None:
            module = load_script(script_path)
            cache[mod_key] = module
        agg_key = ("agg", candles_path, requested_end, floor, timeframe, day[0], day[1])
        full = cache.get(agg_key)
        if full is None:
            full = aggregate(base, timeframe, *day)
            cache[agg_key] = full
    else:
        base = since(load_base(candles_path, requested_end), floor)
        module = load_script(script_path)
        full = aggregate(base, timeframe, *day)

    params = dict(getattr(module, "PARAMS", {}), **job["params"])

    if job["kind"] == "backtest":
        times = full["time"]
        low = 0 if job["start"] is None else int(np.searchsorted(times, job["start"], side="left"))
        high = len(times) if job["end"] is None else int(np.searchsorted(times, job["end"], side="right"))
        if job.get("part"):
            cut = low + int(round((high - low) * float(job.get("split") or 0.7)))
            low, high = (low, cut) if job["part"] == "train" else (cut, high)
        if low >= high:
            raise ValueError("Tidak ada candle pada rentang yang dipilih.")
        if job.get("decision_log") and high - low > job["max_rows"]:
            raise ValueError("Catatan keputusan dibatasi %d candle; rentang ini %d candle. Persempit rentang."
                             % (job["max_rows"], high - low))
        bars = {key: value[low:high] for key, value in full.items()}
        stop = int(full["first"][high]) if high < len(times) else len(base["time"])
        sliced = {field: base[field][:stop] for field in FIELDS}
        on_bar = required(module, "on_bar")
        if job.get("overlay"):
            on_bar = wrap(on_bar, job["overlay"], day)
        result = run_backtest(sliced, bars, on_bar, params, job["config"],
                              job.get("symbol", ""), timeframe, day, decision_log=job.get("decision_log", False))
        result.update(params=params, start=int(bars["time"][0]), end=int(bars["time"][-1]), candles=high - low,
                      last=int(sliced["time"][-1]), part=job.get("part"), history_from=floor,
                      requested_end=requested_end, effective_end=int(base["time"][-1]))
        return result

    bars = truncated(base, full, job["until"], timeframe, *day)
    times = bars["time"]
    first = 0 if job["start"] is None else int(np.searchsorted(times, job["start"], side="left"))
    high = len(times) if job["end"] is None else int(np.searchsorted(times, job["end"], side="right"))
    low = max(0, first - WARMUP)
    data = pd.DataFrame({field: bars[field][low:high] for field in FIELDS})
    output = required(module, "compute")(data.copy(), params)
    series = {}
    for name, values in output.items():
        values = np.asarray(values, dtype="float64")
        if len(values) != len(data):
            raise ValueError("Seri %r panjangnya %d, seharusnya %d." % (name, len(values), len(data)))
        series[str(name)] = [float(v) if np.isfinite(v) else None for v in values[first - low:]]
    return {"timestamps": [int(t) for t in times[first:high]], "series": series,
            "pane": getattr(module, "PANE", "main")}


def main(job_file, out_file):
    with open(job_file) as handle:
        job = json.load(handle)
    try:
        output = json.dumps({"result": perform(job)}, allow_nan=False)
    except BaseException:
        output = json.dumps({"error": traceback.format_exc(limit=-5)})
    with open(out_file, "w") as handle:
        handle.write(output)


def main_batch():
    """Run multiple jobs in one isolated child process via NDJSON over stdin/stdout."""
    proto_out = sys.stdout
    sys.stdout = sys.stderr  # keep strategy prints from polluting the JSON protocol stream
    cache = {}
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            job = json.loads(line)
            payload = json.dumps({"result": perform(job, cache=cache)}, allow_nan=False)
        except BaseException:
            payload = json.dumps({"error": traceback.format_exc(limit=-5)})
        proto_out.write(payload + "\n")
        proto_out.flush()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--batch"]:
        main_batch()
    else:
        main(*sys.argv[1:3])
