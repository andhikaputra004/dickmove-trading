"""Run snapshot: what exactly was executed, with SHA-256 of the strategy file and the dataset.

A stored run can only be replayed (cost sensitivity) while both hashes still match: fail closed.
"""
import hashlib
from pathlib import Path

RESEARCH_MODES = ("explore", "strict", "locked")
REQUEST_FIELDS = ("timeframe", "params", "start", "end", "day_tz", "day_hour", "part", "split")


class SnapshotMismatch(Exception):
    """The strategy file or the dataset changed since the run was stored."""


def file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(Path(path), "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def build(request, strategy_path, dataset_path) -> dict:
    """`request` is a BacktestRequest; the range is the one asked for, not the effective one."""
    asked = {key: getattr(request, key) for key in REQUEST_FIELDS}
    if getattr(request, "overlay", None):  # only experiments carry one, so older snapshots (and trial keys) stay as they were
        asked["overlay"] = request.overlay
    return {
        "research_mode": request.research_mode,
        "study_id": request.study_id,
        "strategy": {"name": request.strategy, "sha256": file_sha256(strategy_path)},
        "dataset": {"id": request.dataset_id, "sha256": file_sha256(dataset_path)},
        "request": asked,
        "config": dict(request.config),
    }


def trial_key(snapshot: dict) -> str:
    """Same strategy file, dataset, settings and range = the same trial."""
    parts = [snapshot["strategy"]["sha256"], snapshot["dataset"]["sha256"], snapshot["request"], snapshot["config"]]
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def lock_key(snapshot: dict) -> tuple:
    request = snapshot["request"]
    return (snapshot["strategy"]["sha256"], snapshot["dataset"]["sha256"], request["start"], request["end"])


def verify(snapshot: dict, strategy_path, dataset_path):
    """Raise SnapshotMismatch unless both files still hash to what was stored."""
    for label, path, expected in (("strategi", strategy_path, snapshot["strategy"]["sha256"]),
                                  ("dataset", dataset_path, snapshot["dataset"]["sha256"])):
        try:
            actual = file_sha256(path)
        except OSError:
            raise SnapshotMismatch("File %s tidak bisa dibaca; replay ditolak." % label)
        if actual != expected:
            raise SnapshotMismatch("SHA-256 %s berubah sejak run disimpan; replay ditolak." % label)
