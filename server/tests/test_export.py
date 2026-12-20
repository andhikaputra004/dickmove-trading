"""Export of one run: full trades CSV (no row cap), equity CSV, strict JSON and a self-contained HTML report."""
import csv as csvlib
import io
import json
import re

from app import export
from backtest_helpers import write
from helpers import csv, upload
from test_sweep import hourly_walk

CHURN = '''
def on_bar(ctx):
    if ctx.position:
        ctx.close()
    else:
        ctx.buy()
'''
EVIL = '<script>alert(1)</script>"&\''


def churn_run(client, dirs, days=70):
    write(dirs, "churn", CHURN)
    ds = upload(client, csv(hourly_walk(days)), symbol="XAUUSD").json()["id"]
    response = client.post("/api/backtests", json={"dataset_id": ds, "strategy": "churn", "timeframe": "H1",
                                                   "params": {}, "config": {"swap_long": -1.5}})
    assert response.status_code == 200, response.text
    return response.json()


def synthetic():
    trades = [
        {"side": "long", "lots": 0.1, "entry_time": 1_700_000_000_000, "entry_price": 100.0, "exit_time": 1_700_000_060_000,
         "exit_price": 99.0, "sl": 99.0, "tp": None, "reason": "stop_out", "commission": 0.5, "swap": -1.25, "pnl": -11.0,
         "initial_sl": 99.0, "stops": [], "r_multiple": -1.0},
        {"side": "short", "lots": 0.1, "entry_time": 1_700_000_100_000, "entry_price": 100.0, "exit_time": 1_700_000_160_000,
         "exit_price": 99.0, "sl": None, "tp": None, "reason": "=cmd|' /C calc'!A0", "commission": 0.0, "swap": 0.0, "pnl": 10.0,
         "initial_sl": None, "stops": [], "r_multiple": None},
    ]
    return {
        "id": "abc123def456", "strategy": EVIL, "symbol": "<b>XAU</b>", "timeframe": "H1", "dataset_id": "d", "engine_version": "3",
        "start": 1_700_000_000_000, "end": 1_700_000_200_000, "params": {"x": EVIL}, "config": {"capital": 10000.0, "swap_long": -1.5},
        "trades": trades, "stop_outs": [{"time": 1_700_000_060_000, "side": "long", "equity": 4000.0}],
        "equity": [{"timestamp": 1_700_000_000_000 + i * 60_000, "equity": 10000.0 + i, "drawdown": float(i % 3)} for i in range(10)],
        "warnings": [EVIL], "skipped_orders": 0, "fills_report": {"swap": -1.25},
        "metrics": {"trades": 2, "net_profit": -1.0, "sharpe": float("nan"), "sortino": 1.2, "var_95": 0.01, "cvar_95": 0.02,
                    "max_drawdown": 2.0, "max_drawdown_percent": 0.02, "profit_factor": float("inf"),
                    "drawdown_episodes": [{"start": 1_700_000_000_000, "trough": 1_700_000_060_000, "recovery": None,
                                           "depth_pct": 1.5, "duration_bars": 4}]},
        "snapshot": {"research_mode": "strict", "study_id": EVIL, "strategy": {"sha256": "a" * 64}, "dataset": {"sha256": "b" * 64}},
        "validation": {"n_trials": 3, "n_trials_source": "study", "daily_observations": 40, "psr": 0.9, "dsr": None,
                       "monte_carlo": {"error": EVIL}, "bootstrap": {"ci_lower": -0.1, "ci_upper": 1.0, "median_sharpe": 0.4,
                                                                      "prob_positive": 0.8, "confidence": 0.95, "n_bootstrap": 1000, "n_returns": 40}},
    }


def test_trades_csv_has_every_row_beyond_500_with_swap_and_reason(client, dirs):
    run = churn_run(client, dirs)
    assert len(run["trades"]) > 500
    response = client.get("/api/runs/%s/trades.csv" % run["id"])
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csvlib.DictReader(io.StringIO(response.text)))
    assert len(rows) == len(run["trades"])
    assert {"swap", "reason", "pnl", "commission", "entry_time_utc", "r_multiple"} <= set(rows[0])
    swaps = [float(r["swap"]) for r in rows]
    assert swaps == [t["swap"] for t in run["trades"]] and any(swaps)
    assert float(rows[-1]["pnl"]) == run["trades"][-1]["pnl"]


def test_equity_csv_has_every_point(client, dirs):
    run = churn_run(client, dirs, days=30)
    rows = list(csvlib.DictReader(io.StringIO(client.get("/api/runs/%s/equity.csv" % run["id"]).text)))
    assert len(rows) == len(run["equity"]) and set(rows[0]) >= {"timestamp", "time_utc", "equity", "drawdown"}


def test_stop_out_reason_and_formula_cells_are_neutralised():
    rows = list(csvlib.DictReader(io.StringIO(export.trades_csv(synthetic()))))
    assert rows[0]["reason"] == "stop_out" and rows[0]["swap"] == "-1.25"
    assert rows[1]["reason"].startswith("'=")  # a spreadsheet must not run it as a formula
    assert rows[1]["r_multiple"] == ""


def test_json_export_is_strict_and_complete(client, dirs):
    run = churn_run(client, dirs, days=30)
    response = client.get("/api/runs/%s/export.json" % run["id"])
    assert response.status_code == 200 and "attachment" in response.headers["content-disposition"]
    body = json.loads(response.text, parse_constant=lambda c: (_ for _ in ()).throw(AssertionError(c)))
    assert len(body["trades"]) == len(run["trades"]) and len(body["equity"]) == len(run["equity"])
    assert body["engine_version"] == run["engine_version"]


def test_json_export_replaces_non_finite_numbers():
    text = export.run_json(synthetic())
    assert "NaN" not in text and "Infinity" not in text
    body = json.loads(text)
    assert body["metrics"]["sharpe"] is None and body["metrics"]["profit_factor"] is None


def test_report_escapes_everything_and_is_self_contained():
    page = export.report_html(synthetic())
    assert "<script" not in page.lower()  # not even the page's own: no JavaScript at all
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page and "&lt;b&gt;XAU&lt;/b&gt;" in page
    assert not re.search(r"(src|href)\s*=\s*[\"']?(https?:)?//", page, re.I) and "url(" not in page
    assert "Content-Security-Policy" in page and "default-src 'none'" in page


def test_report_carries_metrics_curves_episodes_and_validation():
    page = export.report_html(synthetic())
    for needle in ("Sharpe (MTM)", "Sortino", "VaR", "CVaR", "ENGINE v3", "stop-out", "Equity", "Drawdown", "<svg",
                   "Episode drawdown", "Validasi", "PSR", "DSR", "a" * 64):
        assert needle in page, needle


def test_report_without_validation_or_trades_still_renders():
    run = synthetic()
    for key in ("validation", "snapshot", "stop_outs", "engine_version"):
        run.pop(key)
    run["trades"], run["equity"] = [], []
    page = export.report_html(run)
    assert "ENGINE lama" in page and "Belum divalidasi" in page


def test_report_endpoint_and_headers(client, dirs):
    run = churn_run(client, dirs, days=30)
    response = client.get("/api/runs/%s/report.html" % run["id"])
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    assert "attachment" in response.headers["content-disposition"]
    assert "default-src 'none'" in response.headers["content-security-policy"]
    assert "<svg" in response.text


def test_walk_forward_and_unknown_runs_are_refused(client, dirs):
    assert client.get("/api/runs/nope/trades.csv").status_code == 404
    write(dirs, "churn", CHURN)
    ds = upload(client, csv(hourly_walk(40)), symbol="XAUUSD").json()["id"]
    wf = client.post("/api/backtests/walk-forward", json={"dataset_id": ds, "strategy": "churn", "timeframe": "H1", "n_folds": 2})
    assert wf.status_code == 200, wf.text
    for name in ("trades.csv", "equity.csv", "report.html"):
        assert client.get("/api/runs/%s/%s" % (wf.json()["id"], name)).status_code == 400
