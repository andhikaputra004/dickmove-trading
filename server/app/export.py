"""Export of one stored run: full trades/equity CSV, strict JSON and a self-contained HTML report.

Everything here is text built from stored data. CSV cells that a spreadsheet could read as a formula are
neutralised, JSON is strict (non-finite numbers become null) and every value put in the HTML goes through
`html.escape`. The report has no JavaScript, no external resource and a CSP that forbids both.
"""
import csv
import io
import json
import math
from datetime import datetime, timezone
from html import escape

from .validation import finite_safe

TRADE_COLUMNS = ["trade_no", "side", "lots", "entry_time_utc", "entry_time", "entry_price", "exit_time_utc", "exit_time",
                 "exit_price", "sl", "tp", "initial_sl", "reason", "commission", "swap", "pnl", "r_multiple", "stops",
                 "trade_id", "position_id", "risk_price", "risk_money", "mfe_price", "mae_price", "mfe_r", "mae_r",
                 "spread_cost", "slippage_cost", "costs_total", "flags"]
EQUITY_COLUMNS = ["timestamp", "time_utc", "equity", "drawdown"]
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
CHART_POINTS = 1000
CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'"


def utc(ms) -> str:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def cell(value) -> str:
    """One CSV cell: empty for missing or non-finite, formula-looking text prefixed with an apostrophe."""
    if value is None or isinstance(value, bool):
        return "" if value is None else str(value)
    if isinstance(value, (int, float)):
        return "" if isinstance(value, float) and not math.isfinite(value) else repr(value)
    text = str(value)
    return "'" + text if text.startswith(FORMULA_START) else text


def _csv(columns, rows) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([cell(v) for v in row])
    return out.getvalue()


def trades_csv(run: dict) -> str:
    def rows():
        for n, t in enumerate(run.get("trades", []), 1):
            stops = ";".join("%s:%s" % (utc(s[0]), cell(s[1])) for s in t.get("stops") or [])
            yield [n, t.get("side"), t.get("lots"), utc(t.get("entry_time")), t.get("entry_time"), t.get("entry_price"),
                   utc(t.get("exit_time")), t.get("exit_time"), t.get("exit_price"), t.get("sl"), t.get("tp"),
                   t.get("initial_sl"), t.get("reason"), t.get("commission"), t.get("swap"), t.get("pnl"),
                   t.get("r_multiple"), stops, t.get("id"), t.get("position_id"), t.get("risk_price"),
                   t.get("risk_money"), t.get("mfe_price"), t.get("mae_price"), t.get("mfe_r"), t.get("mae_r"),
                   t.get("spread_cost"), t.get("slippage_cost"), t.get("costs_total"), ";".join(t.get("flags") or [])]
    return _csv(TRADE_COLUMNS, rows())


def equity_csv(run: dict) -> str:
    return _csv(EQUITY_COLUMNS, ([p["timestamp"], utc(p["timestamp"]), p.get("equity"), p.get("drawdown")]
                                 for p in run.get("equity", [])))


def run_json(run: dict) -> str:
    return json.dumps(finite_safe(run), allow_nan=False, indent=1)


# ---- HTML report

def esc(value) -> str:
    return escape("" if value is None else str(value), quote=True)


def num(value, digits=2) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return "–"
    return "{:,.{d}f}".format(value, d=digits)


def pct(value, digits=2) -> str:
    return "–" if num(value) == "–" else num(value, digits) + "%"


def curve(title: str, values: list, color: str) -> str:
    values = [v for v in values if isinstance(v, (int, float)) and math.isfinite(v)]
    if len(values) < 2:
        return "<p class=note>%s: tidak cukup data.</p>" % esc(title)
    step = max(1, len(values) // CHART_POINTS)
    shown = values[::step]
    low, high = min(shown), max(shown)
    span = (high - low) or 1.0
    points = " ".join("%.1f,%.1f" % (i / (len(shown) - 1) * 1000, 98 - (v - low) / span * 96) for i, v in enumerate(shown))
    return ('<figure><figcaption>%s: %s … %s</figcaption><svg viewBox="0 0 1000 100" preserveAspectRatio="none" role="img" '
            'aria-label="%s"><polyline points="%s" fill="none" stroke="%s" stroke-width="1.5" vector-effect="non-scaling-stroke"/>'
            "</svg></figure>" % (esc(title), num(low), num(high), esc(title), points, color))


def table(headers, rows, label="") -> str:
    head = "".join("<th>%s</th>" % esc(h) for h in headers)
    body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % c for c in row) for row in rows)
    return "<table aria-label=\"%s\"><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (esc(label), head, body)


def facts(pairs) -> str:
    return '<div class=stats>%s</div>' % "".join("<div><small>%s</small><b>%s</b></div>" % (esc(k), esc(v)) for k, v in pairs)


def validation_section(validation) -> str:
    if not validation:
        return "<h2>Validasi</h2><p class=note>Belum divalidasi. Jalankan validasi di aplikasi lalu ekspor lagi.</p>"
    out = ["<h2>Validasi</h2>", facts([
        ("PSR", num(validation.get("psr"), 3)), ("DSR", num(validation.get("dsr"), 3)),
        ("Percobaan (n_trials)", "%s (%s)" % (validation.get("n_trials", "–"), validation.get("n_trials_source", "–"))),
        ("Pengamatan harian", validation.get("daily_observations", "–"))])]
    mc, bs = validation.get("monte_carlo") or {}, validation.get("bootstrap") or {}
    if "error" in mc:
        out.append("<p class=note>Monte Carlo: %s</p>" % esc(mc["error"]))
    elif mc:
        out.append(facts([("MC p-value Sharpe", num(mc.get("p_value_sharpe"), 3)), ("MC p-value max DD", num(mc.get("p_value_max_dd"), 3)),
                          ("Sharpe P5 / P95", "%s / %s" % (num(mc.get("sharpe_p5")), num(mc.get("sharpe_p95")))),
                          ("Max DD% P95", num(mc.get("max_dd_percent_p95"))), ("Simulasi", mc.get("n_simulations", "–"))]))
    if "error" in bs:
        out.append("<p class=note>Bootstrap: %s</p>" % esc(bs["error"]))
    elif bs:
        out.append(facts([("CI Sharpe %s%%" % num((bs.get("confidence") or 0) * 100, 0), "%s … %s" % (num(bs.get("ci_lower")), num(bs.get("ci_upper")))),
                          ("Median Sharpe", num(bs.get("median_sharpe"))), ("P(Sharpe > 0)", num(bs.get("prob_positive"), 3))]))
    return "".join(out)


def report_html(run: dict) -> str:
    m = run.get("metrics") or {}
    equity = run.get("equity") or []
    stop_outs = run.get("stop_outs") or []
    snap = run.get("snapshot") or {}
    engine = "ENGINE v%s" % run["engine_version"] if run.get("engine_version") else "ENGINE lama"
    var = "–" if m.get("var_95") is None else "%s / %s" % (pct(m["var_95"] * 100), pct((m.get("cvar_95") or 0) * 100))
    figures = [
        ("Total return", pct(m.get("total_return_percent"))), ("CAGR", pct(m.get("cagr"))), ("Net profit", num(m.get("net_profit"))),
        ("Max drawdown", "%s (%s)" % (num(m.get("max_drawdown")), pct(m.get("max_drawdown_percent"), 1))),
        ("Win rate", pct(m.get("win_rate"), 1)), ("Profit factor", num(m.get("profit_factor"))), ("Trade", m.get("trades", "–")),
        ("Expectancy", num(m.get("expectancy"))), ("Sharpe (MTM)", num(m.get("sharpe"))), ("Sortino", num(m.get("sortino"))),
        ("Calmar", num(m.get("calmar"))), ("VaR / CVaR 95%", var), ("Stop-out", len(stop_outs))]
    episodes = [[esc(utc(e.get("start"))), esc(utc(e.get("trough"))), esc(utc(e.get("recovery")) or "belum pulih"),
                 esc(pct(e.get("depth_pct"))), esc(e.get("duration_bars"))] for e in m.get("drawdown_episodes") or []]
    swap = (run.get("fills_report") or {}).get("swap")
    mode = ""
    if snap.get("research_mode"):
        mode = "%s%s" % (snap["research_mode"], " · %s" % snap["study_id"] if snap.get("study_id") else "")
    parts = [
        "<h1>%s · %s %s</h1>" % (esc(run.get("strategy")), esc(run.get("symbol")), esc(run.get("timeframe"))),
        "<p><b class=badge>%s</b>%s%s</p>" % (esc(engine), "<b class='badge loss'>%d stop-out</b>" % len(stop_outs) if stop_outs else "",
                                               "<b class=badge>%s</b>" % esc(mode) if mode else ""),
        "<p class=note>Run %s · data %s – %s UTC · dibuat %s UTC</p>" % (esc(run.get("id")), esc(utc(run.get("start"))), esc(utc(run.get("end"))), esc(utc(run.get("created")))),
        "<h2>Ringkasan metrik</h2>", facts(figures),
        "<p class=note>Swap total: %s</p>" % esc(num(swap)) if swap is not None else "",
        "".join("<p class=warn>%s</p>" % esc(w) for w in run.get("warnings") or []),
        "<h2>Kurva ekuitas</h2>", curve("Equity", [p.get("equity") for p in equity], "#15803d"),
        curve("Drawdown", [-p["drawdown"] for p in equity if isinstance(p.get("drawdown"), (int, float))], "#b91c1c"),
        "<h2>Episode drawdown</h2>",
        table(["Mulai", "Dasar", "Pulih", "Kedalaman", "Durasi (bar)"], episodes, "Episode drawdown") if episodes else "<p class=note>Tidak ada episode.</p>",
        validation_section(run.get("validation")),
        "<h2>Parameter dan konfigurasi</h2>",
        table(["Kunci", "Nilai"], [[esc(k), esc(v)] for k, v in sorted((run.get("params") or {}).items())] +
              [[esc("config." + k), esc(v)] for k, v in sorted((run.get("config") or {}).items())], "Parameter"),
        "<h2>Snapshot</h2>",
        table(["Item", "Nilai"], [[esc("Strategi SHA-256"), esc((snap.get("strategy") or {}).get("sha256") or "–")],
                                  [esc("Dataset SHA-256"), esc((snap.get("dataset") or {}).get("sha256") or "–")],
                                  [esc("Jumlah trade"), esc(len(run.get("trades") or []))]], "Snapshot"),
        "<p class=note>Daftar trade lengkap ada di file CSV, bukan di laporan ini.</p>"]
    style = ("body{font:14px/1.5 system-ui,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;color:#111;background:#fff}"
             "h1{font-size:1.4rem}h2{font-size:1.1rem;margin-top:1.6rem}.note{color:#555;font-size:.85rem}.warn{color:#92400e}"
             ".stats{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:.5rem}"
             ".stats div{border:1px solid #ddd;border-radius:6px;padding:.4rem .6rem}.stats small{display:block;color:#555}"
             ".badge{border:1px solid #999;border-radius:4px;padding:0 .4rem;margin-right:.4rem}.loss{color:#b91c1c;border-color:#b91c1c}"
             "table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid #eee;padding:.25rem .5rem;text-align:left}"
             "svg{width:100%;height:120px;background:#fafafa;border:1px solid #eee}figcaption{font-size:.85rem;color:#555}")
    return ("<!doctype html><html lang=id><head><meta charset=utf-8>"
            "<meta http-equiv=\"Content-Security-Policy\" content=\"%s\"><meta name=viewport content=\"width=device-width,initial-scale=1\">"
            "<title>Laporan %s</title><style>%s</style></head><body>%s</body></html>" % (CSP, esc(run.get("strategy")), style, "".join(parts)))


# ---- Research Project exports (Markdown & strict JSON)

def _md_cell(value) -> str:
    if value is None:
        return "–"
    return str(value).replace("|", "\\|").replace("\r\n", " ").replace("\n", " ").replace("\r", " ")


def _md_table(headers: list, rows: list) -> list:
    out = [
        "| " + " | ".join(_md_cell(h) for h in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        out.append("| " + " | ".join(_md_cell(c) for c in row) + " |")
    return out


def _describe_change(change) -> str:
    if isinstance(change, dict):
        if change.get("type") == "param":
            return "param %s=%s" % (change.get("name"), change.get("value"))
        if change.get("type") == "exclude":
            vals = ", ".join(str(v) for v in (change.get("values") or []))
            return "exclude %s: %s" % (change.get("dimension"), vals)
    return json.dumps(change, ensure_ascii=False)


def project_json(payload: dict) -> str:
    """Strict JSON export of a research project (non-finite floats become null)."""
    return json.dumps(finite_safe(payload), allow_nan=False, indent=1)


def project_markdown(payload: dict, include_diff: bool = False) -> str:
    """Self-contained Markdown export of a research project (metadata, hypotheses/revisions, runs, experiments, studies, locks)."""
    from . import projects as projects_mod  # local import avoids circular dependency

    proj = payload["project"]
    summary = payload["summary"]
    counts = summary["counts"]
    items = summary["items"]
    hypotheses = payload.get("hypotheses") or []

    lines = [
        "# Proyek Riset: %s" % proj.get("name", ""),
        "",
        "- **ID:** `%s`" % proj.get("id", ""),
        "- **Status:** `%s`" % proj.get("status", ""),
        "- **Dibuat (UTC):** %s" % (utc(proj.get("created_at")) or "–"),
        "- **Diperbarui (UTC):** %s" % (utc(proj.get("updated_at")) or "–"),
    ]
    if proj.get("archived_at"):
        lines.append("- **Diarsipkan (UTC):** %s" % utc(proj["archived_at"]))
    lines.append("- **Diekspor (UTC):** %s" % (utc(payload.get("exported_at")) or "–"))
    if summary.get("symbols"):
        lines.append("- **Simbol:** %s" % ", ".join(summary["symbols"]))
    if summary.get("strategies"):
        lines.append("- **Strategi:** %s" % ", ".join(summary["strategies"]))
    dr = summary.get("date_range")
    if dr:
        lines.append("- **Rentang data (terbuka):** %s – %s UTC" % (utc(dr.get("start")), utc(dr.get("end"))))

    lines.extend(["", "## Tesis & Tujuan", ""])
    lines.append("**Tesis:** %s" % (proj.get("thesis") or "–"))
    lines.append("")
    lines.append("**Tujuan:** %s" % (proj.get("goal") or "–"))

    lines.extend(["", "## Ringkasan Progres & Lock", ""])
    lines.extend(_md_table(
        ["Kategori", "Jumlah", "Rincian"],
        [
            ["Runs", counts.get("runs", 0),
             "backtest=%d, walk-forward=%d, terhapus=%d, tersegel=%d" % (
                 counts.get("runs_backtest", 0), counts.get("runs_walk_forward", 0),
                 counts.get("runs_deleted", 0), counts.get("runs_sealed", 0))],
            ["Eksperimen", counts.get("experiments", 0),
             json.dumps(counts.get("experiments_by_verdict") or counts.get("experiments_by_status") or {}, ensure_ascii=False)],
            ["Selection Studies", counts.get("selection_studies", 0),
             "segel aktif=%d, status=%s" % (
                 counts.get("active_seals", 0),
                 json.dumps(counts.get("selection_studies_by_status") or {}, ensure_ascii=False))],
            ["Locks (mode locked)", counts.get("locks", 0), "terlacak dari tabel locks"],
            ["Catatan Hipotesis", counts.get("hypotheses", 0), "revisi append-only"],
        ],
    ))

    lines.extend(["", "## Catatan Hipotesis Bertanggal", ""])
    if not hypotheses:
        lines.append("_Belum ada catatan hipotesis._")
    else:
        for note in hypotheses:
            revs = note.get("revisions") or []
            latest = revs[-1] if revs else note.get("latest_revision")
            lines.append("### %s (`%s`, rev %s)" % (note.get("title", ""), note.get("id", ""), note.get("latest_rev", 1)))
            lines.append("")
            lines.append("- Dibuat: %s UTC · Diperbarui: %s UTC · Total revisi: %d" % (
                utc(note.get("created_at")), utc(note.get("updated_at")), len(revs)))
            lines.append("")
            if latest:
                lines.append("#### Isi terbaru (rev %d)" % latest["rev"])
                lines.append("")
                lines.append(latest.get("body") or "")
                lines.append("")
            if revs:
                rev_rows = []
                for r in revs:
                    refs = []
                    if r.get("linked_run_id"):
                        refs.append("run:%s" % r["linked_run_id"])
                    if r.get("linked_experiment_id"):
                        refs.append("exp:%s" % r["linked_experiment_id"])
                    rev_rows.append(["rev %d" % r["rev"], utc(r.get("created_at")), r.get("change_note") or "–", ", ".join(refs) or "–"])
                lines.extend(_md_table(["Revisi", "Tanggal (UTC)", "Catatan perubahan", "Tautan"], rev_rows))
                lines.append("")
            if include_diff and len(revs) >= 2:
                lines.append("#### Diff antar revisi")
                lines.append("")
                for prev_rev, cur_rev in zip(revs[:-1], revs[1:]):
                    d = projects_mod.diff_revisions(note, prev_rev, cur_rev)
                    lines.append("**rev %d -> rev %d** (+%d / -%d baris)" % (
                        prev_rev["rev"], cur_rev["rev"], d["summary"]["added_lines"], d["summary"]["removed_lines"]))
                    lines.append("")
                    lines.append("```diff")
                    lines.append(d["unified_diff"] or "(tidak ada perubahan teks)")
                    lines.append("```")
                    lines.append("")

    lines.extend(["", "## Daftar Run Terlampir", ""])
    runs_items = items.get("runs") or []
    if not runs_items:
        lines.append("_Belum ada run terlampir._")
    else:
        run_rows = []
        for r in runs_items:
            tags = []
            if r.get("deleted"):
                tags.append("terhapus")
            if r.get("sealed"):
                tags.append("tersegel")
            if r.get("locked"):
                tags.append("locked")
            if r.get("legacy"):
                tags.append("legacy")
            m = r.get("metrics") or {}
            if r.get("deleted"):
                run_rows.append([r["id"], "–", "–", "–", "–", "–", "–", "–", "–", ", ".join(tags)])
            elif r.get("sealed"):
                run_rows.append([r["id"], r.get("kind"), r.get("strategy"), r.get("symbol"), r.get("timeframe"),
                                 "disembunyikan", "disembunyikan", "disembunyikan", "disembunyikan", ", ".join(tags)])
            else:
                run_rows.append([
                    r["id"], r.get("kind"), r.get("strategy"), r.get("symbol"), r.get("timeframe"),
                    num(m.get("net_profit")), num(m.get("profit_factor")), num(m.get("sharpe")),
                    m.get("trades", "–"), ", ".join(tags) or "ok",
                ])
        lines.extend(_md_table(
            ["Run ID", "Jenis", "Strategi", "Simbol", "TF", "Net Profit", "PF", "Sharpe", "Trade", "Status"],
            run_rows,
        ))

    lines.extend(["", "## Eksperimen", ""])
    exp_items = items.get("experiments") or []
    if not exp_items:
        lines.append("_Belum ada eksperimen terlampir._")
    else:
        exp_rows = []
        for e in exp_items:
            if e.get("deleted"):
                exp_rows.append([e["id"], "–", "–", "terhapus", "–", "–"])
            elif e.get("sealed"):
                exp_rows.append([e["id"], utc(e.get("created")), _describe_change(e.get("change")),
                                 e.get("status"), "tersegel", "disembunyikan"])
            else:
                comp = e.get("comparison") or {}
                delta_exp = (comp.get("delta") or {}).get("expectancy")
                exp_rows.append([
                    e["id"], utc(e.get("created")), _describe_change(e.get("change")),
                    e.get("status"), comp.get("verdict") or "–", num(delta_exp),
                ])
        lines.extend(_md_table(["ID", "Tanggal (UTC)", "Perubahan", "Status", "Verdict", "Δ Expectancy"], exp_rows))

    lines.extend(["", "## Selection Studies", ""])
    study_items = items.get("selection_studies") or []
    if not study_items:
        lines.append("_Belum ada selection study terlampir._")
    else:
        st_rows = []
        for s in study_items:
            if s.get("deleted"):
                st_rows.append([s["id"], "–", "–", "–", "terhapus", "–", "–", "–"])
                continue
            locked = s.get("locked")
            locked_text = ("cand #%s" % locked["candidate"]) if isinstance(locked, dict) and "candidate" in locked else "–"
            final = s.get("final") if s.get("status") == "final_evaluated" else None
            if final:
                final_text = "%s (exp=%s)" % (final.get("status"), num(final.get("expectancy")))
            else:
                final_text = "disegel" if s.get("seal_active") else "belum dievaluasi"
            st_rows.append([
                s["id"], s.get("name") or "–", s.get("symbol"), s.get("strategy"),
                s.get("status"), "aktif" if s.get("seal_active") else "lepas", locked_text, final_text,
            ])
        lines.extend(_md_table(
            ["Study ID", "Nama", "Simbol", "Strategi", "Status", "Segel", "Kandidat Terkunci", "Hasil Final"],
            st_rows,
        ))

    lines.extend(["", "## Locks (Mode Locked)", ""])
    lock_items = items.get("locks") or []
    if not lock_items:
        lines.append("_Belum ada lock terlampir._")
    else:
        lk_rows = []
        for lk in lock_items:
            rng = "%s – %s" % (utc(lk.get("start")) or "awal", utc(lk.get("end")) or "akhir")
            st = "run terhapus" if lk.get("run_deleted") else ("tersegel" if lk.get("sealed") else "aktif")
            lk_rows.append([
                lk["run_id"], lk.get("strategy") or "–", lk.get("symbol") or "–", rng, st,
                (lk.get("strategy_sha256") or "")[:12], (lk.get("dataset_sha256") or "")[:12],
            ])
        lines.extend(_md_table(
            ["Run ID", "Strategi", "Simbol", "Rentang (UTC)", "Status Run", "Strategy SHA", "Dataset SHA"],
            lk_rows,
        ))

    lines.append("")
    return "\n".join(lines)
