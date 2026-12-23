"""Child process of a study: `python -m app.lab.research job.json out.json`.

It is given partition paths and their hashes, never a dataset."""
import json
import sys
import traceback

from ..snapshot import file_sha256
from ..worker import load_base
from . import factors, portfolio, robustness
from .runner import Market

KINDS = {"factors": factors.study, "robustness": robustness.study,
         "portfolio": portfolio.study}


def load(item: dict) -> Market:
    if file_sha256(item["partition"]) != item["partition_sha256"]:
        raise ValueError("Hash partisi pengembangan berubah; studi diblokir.")
    market = Market(load_base(item["partition"]))
    if int(market.base["time"][-1]) >= item["holdout_start"]:
        raise AssertionError("Partisi pengembangan menyentuh holdout.")
    return market


def main(job_file, out_file):
    with open(job_file) as handle:
        job = json.load(handle)
    try:
        markets = [load(item) for item in job["protocols"]]
        progress = lambda done, total: print("PROGRESS %d %d" % (done, total), flush=True)
        output = json.dumps({"result": KINDS[job["kind"]](markets, job, progress)}, allow_nan=False)
    except BaseException:
        output = json.dumps({"error": traceback.format_exc(limit=-3)})
    with open(out_file, "w") as handle:
        handle.write(output)


if __name__ == "__main__":
    main(*sys.argv[1:3])
