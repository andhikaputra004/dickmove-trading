"""Q1: the physical development partition. Only this file is ever handed to the lab's child process.

The holdout boundary comes from the dataset's metadata (first and last minute), so nothing of the holdout is read to
find it, and the copy is made with the slice-before-load reader."""
import os
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from .. import rust_bridge
from ..aggregate import FIELDS, BadRequest

DAY_TZ, DAY_HOUR = "America/New_York", 17


def holdout_boundary(start: int, end: int, fraction: float) -> int:
    """The first NY 17:00 at or after the point where the last `fraction` of [start, end] begins."""
    raw = pd.Timestamp(int(start + (1 - fraction) * (end - start)), unit="ms", tz="UTC").tz_convert(DAY_TZ)
    local = raw.tz_localize(None)
    boundary = local.normalize() + pd.Timedelta(hours=DAY_HOUR)
    if boundary < local:
        boundary += pd.Timedelta(days=1)
    stamp = int(boundary.tz_localize(DAY_TZ).tz_convert("UTC").value // 1_000_000)
    if not start < stamp <= end:
        raise BadRequest("Data terlalu pendek untuk menyisihkan holdout.")
    return stamp


def read_before(source: Path, boundary: int) -> dict:
    """Base bars with time < boundary; rows at or after it are not materialized."""
    native = rust_bridge.get_native("worker")
    if native is not None:
        return native.read_parquet_ohlcv(str(source), int(boundary) - 1)
    frame = pd.read_parquet(source, filters=[("time", "<", int(boundary))])
    return {field: frame[field].to_numpy() for field in FIELDS}


def write_partition(source: Path, target: Path, boundary: int) -> dict:
    bars = read_before(source, boundary)
    if not len(bars["time"]):
        raise BadRequest("Tidak ada data sebelum batas holdout.")
    if int(np.max(bars["time"])) >= boundary:
        raise AssertionError("Partisi pengembangan menyentuh holdout.")
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=target.stem + "-", suffix=".tmp", dir=target.parent)  # of this call only
    os.close(handle)
    temporary = Path(name)
    try:
        pd.DataFrame({field: bars[field] for field in FIELDS}).to_parquet(temporary, index=False)
        os.chmod(temporary, 0o444)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)  # gone already when the replace happened
    return {"rows": int(len(bars["time"])), "start": int(bars["time"][0]), "end": int(bars["time"][-1])}
