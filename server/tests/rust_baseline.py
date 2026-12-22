"""Deterministic synthetic golden baseline for RUST-ENGINE parity (K0.3 / U-1 / U-4).

All inputs are seeded synthetic data (no real or blind market data). Run
`python tests/rust_baseline.py write` to (re)generate `fixtures/golden_rust_baseline.json`
from the Python reference engine on `Andhika/diag-06-walk-forward-lock` (`45d9c2a`).
"""
import importlib.util
import io
import json
import os
import sys
from pathlib import Path

import numpy as np

from app import importer, instruments, overlay, portfolio_xray, validation
from app.aggregate import FIELDS, aggregate, truncated
from app.backtest import rollover_nights, run_backtest
from app.validation import finite_safe
from diag_scenarios import COSTS, result_of, scenarios, walk

GOLDEN = Path(__file__).parent / "fixtures" / "golden_rust_baseline.json"
STRATEGIES_DIR = Path(__file__).resolve().parents[2] / "strategies"
ADDED_LATER = {"ls_entry"}  # not part of the frozen golden fixture (15 strategies)
MIN = 60_000
HOUR = 3_600_000


def _dst_m1_bars():
    """Synthetic M1 bars spanning both US DST transitions (2024-03-08..12 & 2024-11-01..05) with weekend gaps."""
    rng = np.random.default_rng(202403)
    # 2024-03-08 20:00 UTC (Fri) -> 2024-03-08 21:59 UTC (2h before weekend),
    # then 2024-03-10 21:00 UTC (Sun, EDT active) -> 2024-03-12 02:00 UTC (29h),
    # then 2024-11-01 20:00 UTC (Fri) -> 2024-11-01 21:59 UTC (2h),
    # then 2024-11-03 22:00 UTC (Sun, EST active) -> 2024-11-05 02:00 UTC (28h).
    blocks = [
        (1709928000000, 120),   # 2024-03-08 20:00 UTC, 120 min
        (1710104400000, 1740),  # 2024-03-10 21:00 UTC, 29 h (crosses NY 17:00 EDT)
        (1730491200000, 120),   # 2024-11-01 20:00 UTC, 120 min
        (1730671200000, 1680),  # 2024-11-03 22:00 UTC, 28 h (crosses NY 17:00 EST)
    ]
    times = np.concatenate([start + np.arange(n, dtype="int64") * MIN for start, n in blocks])
    count = len(times)
    close = 1.0900 + np.cumsum(rng.normal(0, 0.0002, count))
    open_ = np.r_[1.0900, close[:-1]]
    high = np.maximum(open_, close) + np.abs(rng.normal(0, 0.0001, count))
    low = np.minimum(open_, close) - np.abs(rng.normal(0, 0.0001, count))
    volume = np.round(rng.uniform(10.0, 250.0, count), 2)
    return {"time": times, "open": open_, "high": high, "low": low, "close": close, "volume": volume}


def _digest_bars(bars: dict) -> dict:
    """Compact exact digest of an aggregated Bars dict."""
    n = len(bars["time"])
    out = {"count": n}
    for key in ("time", "first", "end"):
        if key in bars:
            arr = bars[key]
            out[key] = [int(v) for v in arr] if n <= 40 else [int(arr[0]), int(arr[n // 2]), int(arr[-1])]
    for key in ("open", "high", "low", "close", "volume"):
        arr = bars[key]
        out[key + "_sum"] = float(np.sum(arr))
        out[key + "_edges"] = [float(arr[0]), float(arr[-1])] if n else []
    return out


def instruments_baseline() -> dict:
    cases = [
        ("EURUSD", "USD", 1.10, None),
        ("USDJPY", "USD", 150.0, None),
        ("GBPJPY", "USD", 190.0, 1.0 / 150.0),
        ("XAUUSD", "USD", 2400.0, None),
        ("XAGUSD", "USD", 30.0, None),
        ("BTCUSD", "USD", 65000.0, None),
    ]
    rows = []
    for sym, acct, price, fx in cases:
        spec = instruments.spec_for(sym)
        rows.append({
            "symbol": sym,
            "pair": list(instruments.parse_pair(sym)) if instruments.parse_pair(sym) else None,
            "pip_size": instruments.pip_size(sym),
            "contract_size": instruments.contract_size(sym),
            "rate": instruments.quote_to_account_rate(sym, acct, price=price, fx_rate=fx),
            "spec_symbol": spec.symbol if spec else None,
        })
    return {"cases": rows}


def aggregate_baseline() -> dict:
    base = _dst_m1_bars()
    out = {}
    for tf in ("M1", "M5", "H1", "H4", "D1", "W1"):
        out[tf] = _digest_bars(aggregate(base, tf, "America/New_York", 17))
    full_h4 = aggregate(base, "H4", "America/New_York", 17)
    mid = int(base["time"][len(base["time"]) // 2])
    out["truncated_h4"] = _digest_bars(truncated(base, full_h4, mid, "H4", "America/New_York", 17))
    nights = rollover_nights(base["time"], "America/New_York", 17, 2)
    nz = np.flatnonzero(nights)
    out["rollover_nights"] = [[int(i), int(nights[i])] for i in nz]
    return out


def validation_and_xray_baseline() -> dict:
    rng = np.random.default_rng(77)
    days = 200
    t0 = 1704067200000  # 2024-01-01 00:00 UTC
    times = t0 + np.arange(days, dtype="int64") * 86400_000 + 12 * HOUR
    returns_a = rng.normal(0.0008, 0.01, days)
    returns_b = 0.6 * returns_a + rng.normal(0.0003, 0.008, days)
    returns_c = -0.2 * returns_a + rng.normal(0.0005, 0.009, days)
    eq_a = 10000.0 * np.cumprod(1.0 + returns_a)
    eq_b = 10000.0 * np.cumprod(1.0 + returns_b)
    eq_c = 10000.0 * np.cumprod(1.0 + returns_c)
    trades_pnl = rng.normal(35.0, 120.0, 80).tolist()
    daily_r = validation.daily_returns(times, eq_a, 10000.0)
    val = {
        "daily_mtm_metrics": validation.daily_mtm_metrics(times, eq_a, 10000.0),
        "sharpe_moments": validation.sharpe_moments(daily_r),
        "psr": validation.probabilistic_sharpe_ratio(daily_r, 0.0),
        "dsr_10": validation.deflated_sharpe_ratio(daily_r, 10),
        "splits": validation.purged_walk_forward_splits(200, 4, 0.7, 5),
        "mc_meta": {
            k: v for k, v in validation.monte_carlo_permutation(trades_pnl, 10000.0, 200, seed=42).items()
            if k not in ("equity_paths", "equity_path_index")
        },
        "bootstrap": validation.bootstrap_sharpe_ci(validation.daily_equity(times, eq_a, 10000.0), 200, seed=42),
    }

    def mk_run(rid, sym, eq):
        return {
            "id": rid,
            "symbol": sym,
            "config": {"capital": 10000.0},
            "equity": [{"timestamp": int(t), "equity": float(e)} for t, e in zip(times, eq)],
        }

    xray = portfolio_xray.xray([mk_run("r1", "EURUSD", eq_a), mk_run("r2", "GBPUSD", eq_b), mk_run("r3", "XAUUSD", eq_c)],
                               weights=[0.5, 0.3, 0.2], regime_window=20)
    return {
        "validation": val,
        "xray": {
            "alignment": xray["alignment"],
            "concentration": xray["concentration"],
            "volatility": xray["volatility"],
            "metrics": xray["metrics"],
            "correlation": xray["correlation"],
            "regime_summary": {
                "crowded_share": xray["regime"]["crowded_share"],
                "crowded_now": xray["regime"]["crowded_now"],
                "segments": xray["regime"]["segments"],
            },
        },
    }


def _load_strategy(path: Path):
    spec = importlib.util.spec_from_file_location("strat_" + path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _trade_summary(result: dict) -> dict:
    trades = result["trades"]
    return {
        "engine_version": result["engine_version"],
        "trades_count": len(trades),
        "skipped_orders": result["skipped_orders"],
        "stop_outs_count": len(result["stop_outs"]),
        "orders_summary": result["fills_report"]["orders"],
        "metrics": {k: result["metrics"].get(k) for k in (
            "trades", "net_profit", "win_rate", "profit_factor", "max_drawdown_percent",
            "total_return_percent", "sharpe", "sortino", "calmar")},
        "capture": result.get("capture"),
        "capture_totals": {
            "spread_cost": float(sum(t.get("spread_cost", 0.0) for t in trades)),
            "slippage_cost": float(sum(t.get("slippage_cost", 0.0) for t in trades)),
            "costs_total": float(sum(t.get("costs_total", 0.0) for t in trades)),
            "mfe_sum": float(sum(t.get("mfe_price", 0.0) for t in trades)),
            "mae_sum": float(sum(t.get("mae_price", 0.0) for t in trades)),
        } if result.get("capture") else None,
        "first_trade": trades[0] if trades else None,
        "last_trade": trades[-1] if trades else None,
    }


def backtest_and_diagnosis_baseline() -> dict:
    old_cap = os.environ.get("DICKMOVE_DIAG_CAPTURE")
    try:
        os.environ["DICKMOVE_DIAG_CAPTURE"] = "1"
        cap_on = {name: _trade_summary(result_of(name)) for name in scenarios()}
        os.environ["DICKMOVE_DIAG_CAPTURE"] = "0"
        cap_off = {name: _trade_summary(result_of(name)) for name in ("bracket_m1", "pending_m1", "stop_out_m1")}

        # Overlay hook (DIAGNOSIS 05): block all shorts on bracket_m1 and pending_m1
        os.environ["DICKMOVE_DIAG_CAPTURE"] = "1"
        overlay_out = {}
        for name, spec in (("bracket_no_short", {"dimension": "direction", "values": ["short"]}),
                           ("pending_no_short", {"dimension": "direction", "values": ["short"]})):
            src = "bracket_m1" if name.startswith("bracket") else "pending_m1"
            base, tf, on_bar, cfg, sym = scenarios()[src]
            bars = aggregate(base, tf)
            wrapped = overlay.wrap(on_bar, spec, ("America/New_York", 17))
            res = run_backtest(base, bars, wrapped, {}, cfg, sym, tf)
            overlay_out[name] = _trade_summary(res)

        # All 15 strategies in strategies/*.py on a deterministic synthetic 12,000-minute series (~200 H1 / ~50 H4)
        base_15 = walk(99, 12_000, start=2100.0, step=0.45)
        bars_h1 = aggregate(base_15, "H1")
        strat_out = {}
        for path in sorted(STRATEGIES_DIR.glob("*.py")):
            if path.stem in ADDED_LATER:
                continue
            mod = _load_strategy(path)
            params = dict(getattr(mod, "PARAMS", {}))
            res = run_backtest(base_15, bars_h1, mod.on_bar, params, dict(COSTS), "XAUUSD", "H1")
            strat_out[path.stem] = {
                "trades_count": len(res["trades"]),
                "net_profit": res["metrics"]["net_profit"],
                "total_return_percent": res["metrics"]["total_return_percent"],
                "max_drawdown_percent": res["metrics"]["max_drawdown_percent"],
                "higher_timeframes": res["higher_timeframes"],
                "warnings_count": len(res["warnings"]),
            }
        return {
            "diag_capture_on": cap_on,
            "diag_capture_off": cap_off,
            "diag_overlay": overlay_out,
            "strategies_15": strat_out,
        }
    finally:
        if old_cap is None:
            os.environ.pop("DICKMOVE_DIAG_CAPTURE", None)
        else:
            os.environ["DICKMOVE_DIAG_CAPTURE"] = old_cap


def importer_and_market_baseline() -> dict:
    """Synthetic CSV covering header detection, duplicates, invalid OHLC, out-of-order, gap, and bad tick."""
    lines = ["time,open,high,low,close,volume"]
    # 2024-01-02 10:00 UTC .. 10:59 UTC (60 bars), then 90-min outage gap -> 12:30 .. 13:29 (60 bars)
    base_ts = 1704189600
    rows = []
    for i in range(60):
        p = 1.1000 + 0.0001 * (i % 7)
        rows.append((base_ts + i * 60, p, p + 0.0005, p - 0.0005, p + 0.0001, 100.0))
    for i in range(60):
        p = 1.1010 + 0.0001 * (i % 5)
        rows.append((base_ts + (150 + i) * 60, p, p + 0.0004, p - 0.0004, p, 100.0))
    # Inject a bad tick at row 30 (huge range >3%, tiny body, thin volume)
    t30, o30, _, _, _, _ = rows[30]
    rows[30] = (t30, o30, o30 * 1.05, o30 * 0.99, o30 * 1.0001, 10.0)
    # Inject a duplicate of row 5, an invalid OHLC row, and an out-of-order swap
    rows.append(rows[5])
    rows.append((base_ts + 250 * 60, 1.10, 1.05, 1.12, 1.10, 50.0))  # high < low -> invalid
    rows[10], rows[11] = rows[11], rows[10]
    for ts, o, h, l, c, v in rows:
        lines.append("%d,%.5f,%.5f,%.5f,%.5f,%.1f" % (ts, o, h, l, c, v))
    csv_text = "\n".join(lines) + "\n"
    detected = importer.detect(csv_text[:4096])
    frame, report = importer.read(io.BytesIO(csv_text.encode("utf-8")), None, "UTC")
    return {
        "detected": detected,
        "rows": int(len(frame)),
        "first_time": int(frame["time"].iloc[0]),
        "last_time": int(frame["time"].iloc[-1]),
        "report": report,
    }


def compute_all() -> dict:
    return json.loads(json.dumps(finite_safe({
        "basis_branch": "Andhika/diag-06-walk-forward-lock",
        "basis_sha": "45d9c2a3ee71261f3b4d89656fe9340a0a7c049e",
        "instruments": instruments_baseline(),
        "aggregate": aggregate_baseline(),
        "validation_xray": validation_and_xray_baseline(),
        "backtest_diag": backtest_and_diagnosis_baseline(),
        "importer_market": importer_and_market_baseline(),
    }), allow_nan=False))


if __name__ == "__main__":
    if sys.argv[1:] == ["write"]:
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(compute_all(), indent=1, sort_keys=True) + "\n")
        print("written", GOLDEN)
