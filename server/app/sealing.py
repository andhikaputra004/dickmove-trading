"""The one gate every read of a result goes through (audit A, B).

A seal closes a period of a market. Anything computed from data of that period is a result of it, however and
whenever it was made: a stored run, a cached job result, an export, a comparison built from two runs. So the gate
is asked at the moment of reading, before anything is computed or written, and lists are censored row by row."""
from fastapi import HTTPException

from . import selection
from .storage import NotFound

# what a censored run still says: which run it is, never what came out of it
RUN_IDENTITY = ("id", "created", "kind", "strategy", "symbol", "dataset_id", "timeframe", "day_tz", "day_hour",
                "start", "end", "part", "higher_timeframes")
SEALED_NOTE = "Periode final disegel: hasil disembunyikan."


class Gate:
    def __init__(self, store):
        self.store = store

    def _seal(self, symbol, start, end, unseal=None):
        for seal in self.store.seals(symbol):
            if seal["study_id"] != unseal and selection.intersects(start, end, seal["final_start"], seal["final_end"]):
                return seal
        return None

    def sealed(self, symbol, start, end, unseal=None) -> bool:
        return self._seal(symbol, start, end, unseal) is not None

    def guard(self, symbol, start, end, what, unseal=None):
        """The final period of a selection study is sealed per symbol: nothing may read [start, end] if it touches it."""
        seal = self._seal(symbol, start, end, unseal)
        if seal:
            self.store.audit_add(seal["study_id"], "access_denied", {"path": what, "start": start, "end": end})
            raise HTTPException(403, "Periode final study %s disegel sampai evaluasi final selesai: %s ditolak. "
                                     "Batasi rentang (end) sebelum periode final." % (seal["study_id"], what))

    def symbol_of(self, run: dict) -> str:
        return run.get("symbol") or self.store.dataset(run["dataset_id"])["symbol"]

    def symbol_or_none(self, run: dict):
        try:
            return self.symbol_of(run)
        except (KeyError, NotFound):
            return None

    def guard_run(self, run: dict, what: str) -> dict:
        self.guard(self.symbol_of(run), run.get("start"), run.get("end"), what)
        return run

    def run_sealed(self, summary: dict) -> bool:
        try:
            symbol = self.symbol_of(summary)
        except (KeyError, NotFound):
            return True  # a run that cannot say which market it is from stays closed
        return self.sealed(symbol, summary.get("start"), summary.get("end"))

    def censor_run(self, summary: dict) -> dict:
        if not self.run_sealed(summary):
            return summary
        out = {key: summary.get(key) for key in RUN_IDENTITY if key in summary}
        return dict(out, sealed=True, sealed_note=SEALED_NOTE, metrics=None, params={}, config={})

    def experiment_sealed(self, record: dict) -> bool:
        """Sealed when the baseline, the variant or the range that was asked for reaches into a sealed period, or
        when one of the two runs cannot be checked and the record does not say which data both used."""
        unknown = False
        for run_id in (record.get("baseline_run_id"), record.get("variant_run_id")):
            meta = self.store.run_meta(run_id) if run_id else None
            if meta is None:
                unknown = True
            elif self.run_sealed(meta[0]):
                return True
        asked, dataset = record.get("request") or {}, (record.get("dataset") or {}).get("id")
        info = self.store.dataset_optional(dataset) if dataset else None
        if info:
            return self.sealed(info.get("symbol"), asked.get("start"), asked.get("end"))
        # nothing left to check against: numbers that cannot be placed in time are not shown
        return unknown and record.get("comparison") is not None

    def censor_experiment(self, record: dict) -> dict:
        if not self.experiment_sealed(record):
            return record
        return dict(record, sealed=True, sealed_note=SEALED_NOTE, comparison=None)

    def censor_study(self, view: dict) -> dict:
        """A selection study under a seal of somebody else (a later Lab holdout, a later study)."""
        out, symbol, own = dict(view), view.get("symbol"), view.get("id")
        development, final = view.get("development") or {}, view.get("final_period") or {}
        closed = []
        if view.get("ranking") and self.sealed(symbol, development.get("start"), development.get("end"), own):
            out.update(ranking=None, overfitting=None)
            closed.append("ranking")
        if view.get("final") and self.sealed(symbol, final.get("start"), final.get("end"), own):
            out["final"] = None
            closed.append("final")
        if closed:
            out.update(sealed=True, sealed_note=SEALED_NOTE)
        return out
