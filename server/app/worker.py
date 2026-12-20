"""Child process that runs one user script: python -m app.worker job.json out.json"""
import importlib.util
import json
import sys
import traceback

import numpy as np
import pandas as pd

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


def perform(job):
    frame = pd.read_parquet(job["candles"])
    base = {field: frame[field].to_numpy() for field in FIELDS}
    module = load_script(job["script"])
    params = dict(getattr(module, "PARAMS", {}), **job["params"])
    timeframe, day = job["timeframe"], (job["day_tz"], job["day_hour"])
    # Cut the base minutes at `end` before aggregating, so minutes after it never reach the last candle.
    requested_end = job.get("end")
    if requested_end is not None:
        keep = int(np.searchsorted(base["time"], requested_end, side="right"))
        if keep == 0:
            raise ValueError("Tidak ada candle pada rentang yang dipilih.")
        base = {field: values[:keep] for field, values in base.items()}
    full = aggregate(base, timeframe, *day)

    if job["kind"] == "backtest":
        times = full["time"]
        low = 0 if job["start"] is None else int(np.searchsorted(times, job["start"], side="left"))
        high = len(times) if job["end"] is None else int(np.searchsorted(times, job["end"], side="right"))
        if job.get("part"):
            cut = low + int(round((high - low) * float(job.get("split") or 0.7)))
            low, high = (low, cut) if job["part"] == "train" else (cut, high)
        if low >= high:
            raise ValueError("Tidak ada candle pada rentang yang dipilih.")
        bars = {key: value[low:high] for key, value in full.items()}
        stop = int(full["first"][high]) if high < len(times) else len(base["time"])
        sliced = {field: base[field][:stop] for field in FIELDS}
        on_bar = required(module, "on_bar")
        if job.get("overlay"):
            on_bar = wrap(on_bar, job["overlay"], day)
        result = run_backtest(sliced, bars, on_bar, params, job["config"],
                              job.get("symbol", ""), timeframe, day)
        result.update(params=params, start=int(bars["time"][0]), end=int(bars["time"][-1]), candles=high - low,
                      last=int(sliced["time"][-1]), part=job.get("part"),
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


if __name__ == "__main__":
    main(*sys.argv[1:3])
