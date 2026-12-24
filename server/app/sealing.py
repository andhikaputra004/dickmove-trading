"""The one gate every read of a result goes through (audit A, B).

A seal closes a period of a market. Anything computed from data of that period is a result of it, however and
whenever it was made: a stored run, a cached job result, an export, a comparison built from two runs. So the gate
is asked at the moment of reading, before anything is computed or written, and lists are censored row by row."""
import numpy as np
from fastapi import HTTPException

from . import selection
from .aggregate import FIELDS, TIMEFRAMES, BadRequest, aggregate, check_day
from .storage import NotFound

# what a censored run still says: which run it is, never what came out of it
RUN_IDENTITY = ("id", "created", "kind", "strategy", "symbol", "dataset_id", "timeframe", "day_tz", "day_hour",
                "start", "end", "part", "higher_timeframes")
SEALED_NOTE = "Periode final disegel: hasil disembunyikan."


HOUR = 3_600_000
# what the audit of a selection study may still say once its development data is sealed
AUDIT_WITHOUT_RESULTS = ("created", "criteria_saved", "access_denied")


def candle_end(opened, timeframe, day_tz, day_hour):
    """The last minute a candle that opens at `opened` can hold, or None when that cannot be told."""
    if opened is None or timeframe not in TIMEFRAMES:
        return None
    if TIMEFRAMES[timeframe] <= TIMEFRAMES["H1"]:
        return int(opened) + TIMEFRAMES[timeframe] * 1000 - 1
    if day_tz is None or day_hour is None:
        return None
    try:
        check_day(day_tz, int(day_hour))
    except (BadRequest, TypeError, ValueError):
        return None
    one = {field: np.array([int(opened)] if field == "time" else [1.0], dtype="int64" if field == "time" else "float64")
           for field in FIELDS}
    return int(aggregate(one, timeframe, day_tz, int(day_hour))["end"][0]) - 1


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

    def history_floor(self, symbol, start, unseal=None):
        """The first minute a computation that begins at `start` may look back to: a period sealed before it is not
        history to it (warmup, ctx.tf). None: the beginning of the data."""
        if start is None:
            return None
        ends = [seal["final_end"] for seal in self.store.seals(symbol)
                if seal["study_id"] != unseal and seal["final_end"] < start]
        return max(ends) + 1 if ends else None

    def data_start(self, run: dict):
        """The first minute the result was computed from: `start`, or where its history began when it could look back
        (ctx.tf; a record that does not say is taken to have looked). None: the beginning of the data."""
        looked = run.get("higher_timeframes")
        if looked is not None and not looked:
            return run.get("start")
        return self.look_back_start(run)

    def look_back_start(self, run: dict):
        """The earliest minute there was to look back to: the floor the run was given, else the first bar of the data."""
        if run.get("history_from") is not None:
            return run["history_from"]
        info = self.store.dataset_optional(run.get("dataset_id"))
        return info.get("start") if info else None

    def request_end(self, dataset_id, end):
        """The last minute a request up to `end` reads: a coarse base bar that opens by then reaches past it."""
        span = None if end is None else self._bar_span({"dataset_id": dataset_id})
        if span is None:
            return end
        times = self.store.base(dataset_id)["time"]
        at = int(np.searchsorted(times, end, side="right")) - 1
        return end if at < 0 else max(int(end), int(times[at]) + span)

    def data_end(self, run: dict):
        """The last minute the result of a run was computed from. `end` is only the OPEN of its last candle; `last` is
        the last base minute it used. A list summary of an older run has no `last`, so the whole record is read; a
        record without one is bounded by the end of its last candle (and by the end that was asked for, where the data
        was cut). None: it cannot be told, so the range is open ended and any later seal closes it."""
        last = run.get("last")
        if last is None and run.get("id"):
            try:
                run = dict(run, **self.store.run(run["id"]))
                last = run.get("last")
            except NotFound:
                pass
        end, span = run.get("end"), self._bar_span(run)
        if last is not None and span is not None:
            return max(int(last) + span, int(end if end is not None else last))
        bound = candle_end(end, run.get("timeframe"), run.get("day_tz"), run.get("day_hour"))
        if last is not None:  # the dataset is gone: the candle holds every bar, whatever its length
            return None if bound is None else max(bound, int(last))
        asked = ((run.get("snapshot") or {}).get("request") or {}).get("end")
        if bound is None or asked is None or span is None:
            return bound
        return min(bound, max(int(asked), int(end)) + span)

    def _bar_span(self, run: dict):
        """Minutes a base bar holds after its open time: a bar of coarse data reaches far past `last`."""
        info = self.store.dataset_optional(run.get("dataset_id"))
        if not info or not info.get("base_seconds"):
            return None
        slack = HOUR if info["base_seconds"] >= TIMEFRAMES["H4"] else 0  # a day of a clock change is an hour longer
        return int(info["base_seconds"]) * 1000 - 1 + slack

    def development_start(self, study: dict):
        """The same for the start of a study's development data: its windows may have looked back past it (ctx.tf)."""
        history = (study.get("overfitting") or {}).get("history")
        if history is not None and not history["looked"]:
            return (study.get("development") or {}).get("start")
        return self.look_back_start({"dataset_id": study.get("dataset_id"), "history_from": history and history["from"]})

    def development_end(self, study: dict):
        """The same for the development period of a selection study, whose windows stop before the final period."""
        development, final = study.get("development") or {}, study.get("final_period") or {}
        bound = candle_end(development.get("end"), study.get("timeframe"), study.get("day_tz"), study.get("day_hour"))
        if bound is None or final.get("start") is None:
            return bound
        return max(int(development["end"]), min(bound, int(final["start"]) - 1))

    def guard_run(self, run: dict, what: str) -> dict:
        self.guard(self.symbol_of(run), self.data_start(run), self.data_end(run), what)
        self.guard_choice(run, what)
        return run

    def _chose(self, run_id) -> list:
        """The studies whose final run this is: its params are what their development data chose."""
        return [study for study in self.store.studies() if run_id and (study.get("final") or {}).get("run_id") == run_id]

    def guard_choice(self, run: dict, what: str):
        for study in self._chose(run.get("id")):
            self.guard(study.get("symbol"), self.development_start(study), self.development_end(study), what, study["id"])

    def guard_look_back(self, run: dict, what: str) -> dict:
        """For a report that reads the bars before an entry, whether or not the strategy did."""
        self.guard(self.symbol_of(run), self.look_back_start(run), self.data_end(run), what)
        self.guard_choice(run, what)
        return run

    def run_sealed(self, summary: dict) -> bool:
        try:
            symbol = self.symbol_of(summary)
        except (KeyError, NotFound):
            return True  # a run that cannot say which market it is from stays closed
        return self.sealed(symbol, self.data_start(summary), self.data_end(summary)) \
            or any(self.development_sealed(study) for study in self._chose(summary.get("id")))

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

    def development_sealed(self, study: dict) -> bool:
        """Under a seal of somebody else, over the data the ranking was computed from."""
        return self.sealed(study.get("symbol"), self.development_start(study), self.development_end(study), study.get("id"))

    def censor_audit(self, study: dict, rows: list) -> list:
        if not self.development_sealed(study):
            return rows
        return [row if row["action"] in AUDIT_WITHOUT_RESULTS else dict(row, detail={}) for row in rows]

    def censor_study(self, view: dict) -> dict:
        """A selection study under a seal of somebody else (a later Lab holdout, a later study)."""
        out, symbol, own = dict(view), view.get("symbol"), view.get("id")
        final = view.get("final_period") or {}
        closed = []
        if view.get("ranking") and self.development_sealed(view):
            out.update(ranking=None, overfitting=None, locked=None)  # which candidate was chosen is a result too
            if view.get("final"):
                # what was chosen, and every figure of the run that used the choice: that run is closed as well
                hidden = dict.fromkeys(("candidate", "params", "run_id", "metrics", "expectancy",
                                        "development_expectancy", "gap", "error"))
                view = dict(view, final=dict(view["final"], **hidden))
                out["final"] = view["final"]
            closed.append("ranking")
        if view.get("final") and self.sealed(symbol, final.get("start"), final.get("end"), own):
            out["final"] = None
            closed.append("final")
        if closed:
            out.update(sealed=True, sealed_note=SEALED_NOTE)
        return out
