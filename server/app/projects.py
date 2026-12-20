"""RESEARCH-PROJECTS: local research project organization, progress/lock summary and guard-safe views.

100% additive on top of existing tables (`runs`, `experiments`, `selection_studies`, `locks`, `seals`).
`DICKMOVE_RESEARCH_PROJECTS=0` switches all project endpoints off cleanly without touching stored data.
"""
import difflib
import os
import time
import uuid
from typing import Callable, Optional

from . import selection, validation
from .aggregate import BadRequest

VERSION = 1
STATUSES = ("active", "paused", "completed", "archived")
ITEM_KINDS = ("run", "experiment", "selection_study")
MAX_NAME = 120
MAX_THESIS = 2000
MAX_GOAL = 2000
MAX_HYPOTHESIS_TITLE = 160
MAX_HYPOTHESIS_BODY = 20000
MAX_CHANGE_NOTE = 300
EXPORT_VERSION = 1


def enabled() -> bool:
    return os.environ.get("DICKMOVE_RESEARCH_PROJECTS", "1") != "0"


def clean_name(value) -> str:
    if not isinstance(value, str):
        raise BadRequest("Nama proyek wajib berupa teks.")
    text = value.strip()
    if not text:
        raise BadRequest("Nama proyek wajib diisi.")
    if len(text) > MAX_NAME:
        raise BadRequest("Nama proyek maksimal %d karakter." % MAX_NAME)
    return text


def clean_text(value, label: str, limit: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise BadRequest("%s harus berupa teks." % label)
    text = value.strip()
    if len(text) > limit:
        raise BadRequest("%s maksimal %d karakter." % (label, limit))
    return text


def validate_status(status) -> str:
    if not isinstance(status, str) or status not in STATUSES:
        raise BadRequest("Status proyek tidak valid: %r. Pilihan: %s." % (status, ", ".join(STATUSES)))
    return status


def validate_kind(kind) -> str:
    if not isinstance(kind, str) or kind not in ITEM_KINDS:
        raise BadRequest("Jenis item tidak valid: %r. Pilihan: %s." % (kind, ", ".join(ITEM_KINDS)))
    return kind


def new_project(name: str, thesis: Optional[str] = "", goal: Optional[str] = "",
                status: str = "active", now_ms: Optional[int] = None) -> dict:
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    clean_st = validate_status(status)
    return {
        "id": uuid.uuid4().hex[:12],
        "version": VERSION,
        "name": clean_name(name),
        "thesis": clean_text(thesis, "Tesis", MAX_THESIS),
        "goal": clean_text(goal, "Tujuan", MAX_GOAL),
        "status": clean_st,
        "created_at": now,
        "updated_at": now,
        "archived_at": now if clean_st == "archived" else None,
    }


def apply_patch(current: dict, changes: dict, now_ms: Optional[int] = None) -> dict:
    updated = dict(current)
    if "name" in changes:
        updated["name"] = clean_name(changes["name"])
    if "thesis" in changes:
        updated["thesis"] = clean_text(changes["thesis"], "Tesis", MAX_THESIS)
    if "goal" in changes:
        updated["goal"] = clean_text(changes["goal"], "Tujuan", MAX_GOAL)
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    if "status" in changes:
        new_status = validate_status(changes["status"])
        prev_status = current.get("status")
        updated["status"] = new_status
        if new_status == "archived" and prev_status != "archived":
            updated["archived_at"] = now
        elif new_status != "archived":
            updated["archived_at"] = None
    updated["updated_at"] = now
    return updated


def study_view(study: dict) -> dict:
    """Keep development ranking and final result strictly apart until `final_evaluated`."""
    view = {key: value for key, value in study.items() if key != "final"}
    if study.get("status") == "final_evaluated":
        view["final"] = study.get("final")
    return view


def _is_sealed_range(store, symbol: Optional[str], start: Optional[int], end: Optional[int]) -> bool:
    if not symbol:
        return False
    for seal in store.seals(symbol):
        if selection.intersects(start, end, seal["final_start"], seal["final_end"]):
            return True
    return False


def clean_hypothesis_title(value) -> str:
    if not isinstance(value, str):
        raise BadRequest("Judul catatan hipotesis wajib berupa teks.")
    text = value.strip()
    if not text:
        raise BadRequest("Judul catatan hipotesis wajib diisi.")
    if len(text) > MAX_HYPOTHESIS_TITLE:
        raise BadRequest("Judul catatan hipotesis maksimal %d karakter." % MAX_HYPOTHESIS_TITLE)
    return text


def clean_hypothesis_body(value) -> str:
    if not isinstance(value, str):
        raise BadRequest("Isi catatan hipotesis wajib berupa teks.")
    if not value.strip():
        raise BadRequest("Isi catatan hipotesis wajib diisi.")
    if len(value) > MAX_HYPOTHESIS_BODY:
        raise BadRequest("Isi catatan hipotesis maksimal %d karakter." % MAX_HYPOTHESIS_BODY)
    return value.rstrip("\r\n")


def clean_change_note(value) -> str:
    return clean_text(value, "Catatan perubahan", MAX_CHANGE_NOTE)


def clean_optional_ref(value, label: str) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise BadRequest("%s harus berupa teks." % label)
    text = value.strip()
    if not text:
        return None
    if len(text) > 128:
        raise BadRequest("%s terlalu panjang." % label)
    return text


def new_hypothesis(project_id: str, title: str, body: str, change_note: Optional[str] = "",
                   linked_run_id: Optional[str] = None, linked_experiment_id: Optional[str] = None,
                   now_ms: Optional[int] = None) -> tuple:
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    note_id = uuid.uuid4().hex[:12]
    note = {
        "id": note_id,
        "project_id": project_id,
        "title": clean_hypothesis_title(title),
        "created_at": now,
        "updated_at": now,
        "latest_rev": 1,
    }
    first_rev = {
        "hypothesis_id": note_id,
        "rev": 1,
        "created_at": now,
        "body": clean_hypothesis_body(body),
        "change_note": clean_change_note(change_note),
        "linked_run_id": clean_optional_ref(linked_run_id, "linked_run_id"),
        "linked_experiment_id": clean_optional_ref(linked_experiment_id, "linked_experiment_id"),
    }
    return note, first_rev


def diff_revisions(note: dict, rev_from: dict, rev_to: dict) -> dict:
    """Deterministic line-by-line diff between two immutable revisions using stdlib difflib."""
    old_lines = (rev_from.get("body") or "").splitlines()
    new_lines = (rev_to.get("body") or "").splitlines()
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    lines = []
    added = removed = unchanged = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                lines.append({
                    "kind": "equal",
                    "old_line": i1 + offset + 1,
                    "new_line": j1 + offset + 1,
                    "text": old_lines[i1 + offset],
                })
                unchanged += 1
        elif tag in ("replace", "delete"):
            for idx in range(i1, i2):
                lines.append({"kind": "removed", "old_line": idx + 1, "new_line": None, "text": old_lines[idx]})
                removed += 1
            if tag == "replace":
                for idx in range(j1, j2):
                    lines.append({"kind": "added", "old_line": None, "new_line": idx + 1, "text": new_lines[idx]})
                    added += 1
        elif tag == "insert":
            for idx in range(j1, j2):
                lines.append({"kind": "added", "old_line": None, "new_line": idx + 1, "text": new_lines[idx]})
                added += 1
    unified = "\n".join(difflib.unified_diff(
        old_lines, new_lines,
        fromfile="rev %d" % rev_from["rev"],
        tofile="rev %d" % rev_to["rev"],
        lineterm="",
    ))
    return {
        "hypothesis_id": note["id"],
        "project_id": note["project_id"],
        "title": note["title"],
        "from_rev": rev_from["rev"],
        "to_rev": rev_to["rev"],
        "from_created_at": rev_from["created_at"],
        "to_created_at": rev_to["created_at"],
        "changed": (added > 0 or removed > 0),
        "summary": {"added_lines": added, "removed_lines": removed, "unchanged_lines": unchanged},
        "lines": lines,
        "unified_diff": unified,
    }


def compact_counts(store, project_id: str) -> dict:
    """Fast counts for project list view without loading full trade arrays."""
    links = store.project_items(project_id)
    run_ids = [link["item_id"] for link in links if link["item_kind"] == "run"]
    exp_ids = [link["item_id"] for link in links if link["item_kind"] == "experiment"]
    study_ids = [link["item_id"] for link in links if link["item_kind"] == "selection_study"]
    locks = store.locks_for_runs(run_ids) if run_ids else []
    return {
        "runs": len(run_ids),
        "experiments": len(exp_ids),
        "selection_studies": len(study_ids),
        "locks": len(locks),
        "hypotheses": store.hypothesis_count(project_id),
    }


def summarize_project(project: dict, store,
                      is_sealed_fn: Optional[Callable[[Optional[str], Optional[int], Optional[int]], bool]] = None) -> dict:
    """Build guard-safe progress & lock summary plus attached item snapshots for one project."""
    check_sealed = is_sealed_fn or (lambda sym, s, e: _is_sealed_range(store, sym, s, e))
    links = store.project_items(project["id"])
    run_links = [link for link in links if link["item_kind"] == "run"]
    exp_links = [link for link in links if link["item_kind"] == "experiment"]
    study_links = [link for link in links if link["item_kind"] == "selection_study"]

    run_ids = [link["item_id"] for link in run_links]
    lock_rows = store.locks_for_runs(run_ids) if run_ids else []
    locked_run_ids = {row["run_id"] for row in lock_rows}

    runs_out = []
    run_info_map = {}
    symbols = set()
    strategies = set()
    starts, ends = [], []
    runs_backtest = runs_wf = runs_deleted = runs_sealed = 0
    latest_run = None

    for link in run_links:
        run_id = link["item_id"]
        meta = store.run_meta(run_id)
        if meta is None:
            runs_deleted += 1
            entry = {
                "id": run_id, "attached_at": link["attached_at"], "deleted": True, "sealed": False,
                "locked": run_id in locked_run_ids, "legacy": False, "kind": None, "strategy": None,
                "symbol": None, "timeframe": None, "start": None, "end": None, "created": None,
                "metrics": None, "research_mode": None, "study_id": None, "part": None, "higher_timeframes": [],
            }
            runs_out.append(entry)
            run_info_map[run_id] = entry
            continue
        summary, legacy = meta
        sym = summary.get("symbol")
        strat = summary.get("strategy")
        if sym:
            symbols.add(sym)
        if strat:
            strategies.add(strat)
        sealed = check_sealed(sym, summary.get("start"), summary.get("end"))
        kind = summary.get("kind") or "backtest"
        if kind == "walk-forward":
            runs_wf += 1
        else:
            runs_backtest += 1
        snap = summary.get("snapshot") or {}
        if sealed:
            runs_sealed += 1
            metrics = None
        else:
            metrics = summary.get("metrics")
            if summary.get("start") is not None:
                starts.append(summary["start"])
            if summary.get("end") is not None:
                ends.append(summary["end"])
        entry = {
            "id": run_id,
            "attached_at": link["attached_at"],
            "deleted": False,
            "sealed": sealed,
            "sealed_note": "Periode final disegel: metrik disembunyikan." if sealed else None,
            "locked": run_id in locked_run_ids,
            "legacy": legacy,
            "kind": kind,
            "strategy": strat,
            "symbol": sym,
            "dataset_id": summary.get("dataset_id"),
            "timeframe": summary.get("timeframe"),
            "start": summary.get("start"),
            "end": summary.get("end"),
            "created": summary.get("created"),
            "metrics": metrics,
            "research_mode": snap.get("research_mode"),
            "study_id": snap.get("study_id"),
            "part": summary.get("part"),
            "higher_timeframes": summary.get("higher_timeframes") or [],
        }
        runs_out.append(entry)
        run_info_map[run_id] = entry
        if not sealed:
            if latest_run is None or (entry.get("created") or 0) > (latest_run.get("created") or 0):
                latest_run = entry

    exp_out = []
    exp_by_status = {}
    exp_by_verdict = {}
    for link in exp_links:
        exp_id = link["item_id"]
        rec = store.experiment_optional(exp_id)
        if rec is None:
            exp_out.append({"id": exp_id, "attached_at": link["attached_at"], "deleted": True, "sealed": False})
            continue
        sealed = False
        for rid in (rec.get("baseline_run_id"), rec.get("variant_run_id")):
            if not rid:
                continue
            rm = store.run_meta(rid)
            if rm is not None:
                rs = rm[0]
                if check_sealed(rs.get("symbol"), rs.get("start"), rs.get("end")):
                    sealed = True
                    break
        if not sealed and rec.get("dataset") and rec.get("request"):
            ds_id = rec["dataset"].get("id")
            ds_info = store.dataset_optional(ds_id) if ds_id else None
            if ds_info and check_sealed(ds_info.get("symbol"), rec["request"].get("start"), rec["request"].get("end")):
                sealed = True
        status = rec.get("status") or "unknown"
        exp_by_status[status] = exp_by_status.get(status, 0) + 1
        comparison = None if sealed else rec.get("comparison")
        verdict = (comparison or {}).get("verdict")
        if verdict:
            exp_by_verdict[verdict] = exp_by_verdict.get(verdict, 0) + 1
        exp_out.append({
            "id": exp_id,
            "attached_at": link["attached_at"],
            "deleted": False,
            "sealed": sealed,
            "sealed_note": "Periode final disegel: hasil eksperimen disembunyikan." if sealed else None,
            "created": rec.get("created"),
            "status": status,
            "error": rec.get("error"),
            "baseline_run_id": rec.get("baseline_run_id"),
            "variant_run_id": rec.get("variant_run_id"),
            "finding_id": rec.get("finding_id"),
            "hypothesis": rec.get("hypothesis"),
            "change": rec.get("change"),
            "seed": rec.get("seed"),
            "comparison": comparison,
        })

    studies_out = []
    studies_by_status = {}
    active_seals = 0
    for link in study_links:
        study_id = link["item_id"]
        raw = store.study_optional(study_id)
        if raw is None:
            studies_out.append({"id": study_id, "attached_at": link["attached_at"], "deleted": True})
            continue
        view = study_view(raw)
        sym = view.get("symbol")
        strat = view.get("strategy")
        if sym:
            symbols.add(sym)
        if strat:
            strategies.add(strat)
        st = view.get("status") or "created"
        studies_by_status[st] = studies_by_status.get(st, 0) + 1
        seals_now = store.seals(sym) if sym else []
        seal_active = any(s["study_id"] == study_id for s in seals_now)
        if seal_active:
            active_seals += 1
        item = {
            "id": study_id,
            "attached_at": link["attached_at"],
            "deleted": False,
            "name": view.get("name"),
            "status": st,
            "symbol": sym,
            "strategy": strat,
            "timeframe": view.get("timeframe"),
            "created": view.get("created"),
            "development": view.get("development"),
            "final_period": view.get("final_period"),
            "seal_active": seal_active,
            "locked": view.get("locked"),
            "contamination": view.get("contamination") or [],
        }
        if st == "final_evaluated":
            item["final"] = view.get("final")
        studies_out.append(item)

    locks_out = []
    for row in lock_rows:
        info = run_info_map.get(row["run_id"])
        locks_out.append({
            "run_id": row["run_id"],
            "strategy_sha256": row["strategy_sha256"],
            "dataset_sha256": row["dataset_sha256"],
            "start": row["start"],
            "end": row["end"],
            "run_deleted": info["deleted"] if info else True,
            "sealed": info["sealed"] if info else False,
            "strategy": info.get("strategy") if info else None,
            "symbol": info.get("symbol") if info else None,
            "timeframe": info.get("timeframe") if info else None,
        })

    hypotheses_list = store.hypotheses(project["id"])
    latest_hypothesis = None
    if hypotheses_list:
        h = hypotheses_list[0]
        latest_hypothesis = {
            "id": h["id"],
            "title": h["title"],
            "latest_rev": h["latest_rev"],
            "updated_at": h["updated_at"],
        }

    return validation.finite_safe({
        "project_id": project["id"],
        "version": VERSION,
        "counts": {
            "runs": len(run_links),
            "runs_backtest": runs_backtest,
            "runs_walk_forward": runs_wf,
            "runs_deleted": runs_deleted,
            "runs_sealed": runs_sealed,
            "experiments": len(exp_links),
            "experiments_by_status": exp_by_status,
            "experiments_by_verdict": exp_by_verdict,
            "selection_studies": len(study_links),
            "selection_studies_by_status": studies_by_status,
            "active_seals": active_seals,
            "locks": len(locks_out),
            "hypotheses": len(hypotheses_list),
        },
        "symbols": sorted(symbols),
        "strategies": sorted(strategies),
        "date_range": {"start": min(starts), "end": max(ends)} if starts and ends else None,
        "latest_run": latest_run,
        "latest_hypothesis": latest_hypothesis,
        "items": {
            "runs": runs_out,
            "experiments": exp_out,
            "selection_studies": studies_out,
            "locks": locks_out,
        },
    })


def build_export_payload(project: dict, store) -> dict:
    """Guard-safe structured project export payload (summary + metadata + full hypothesis revisions)."""
    summary = summarize_project(project, store)
    hypotheses = store.hypotheses_with_revisions(project["id"])
    return validation.finite_safe({
        "export_version": EXPORT_VERSION,
        "exported_at": int(time.time() * 1000),
        "project": project,
        "summary": summary,
        "hypotheses": hypotheses,
    })
