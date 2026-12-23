"""Wave 0 parity & scaffold tests (K0.1, K0.2, K0.3) for the Rust engine bridge."""
import io
import json
import threading

import numpy as np
import pandas as pd
import pytest

from app import aggregate as agg_mod
from app import (
    backtest,
    diagnosis,
    entry_exit,
    experiments,
    findings,
    importer,
    instruments,
    market,
    overlay,
    portfolio_xray,
    replay_sl,
    rust_bridge,
    scripts,
    validation,
    worker,
)
from app.control import Cancelled, Control
from diag_scenarios import COSTS, result_of, scenarios, walk
from rust_baseline import GOLDEN, STRATEGIES_DIR, _dst_m1_bars, _load_strategy, compute_all


def _assert_close(actual, expected, path="root", rtol=1e-12, atol=1e-9):
    """Compare nested JSON structures: exact for discrete values, tight tolerance for floats."""
    if isinstance(expected, dict):
        assert isinstance(actual, dict), f"{path}: expected dict, got {type(actual).__name__}"
        assert set(actual.keys()) == set(expected.keys()), f"{path}: key mismatch"
        for key in expected:
            _assert_close(actual[key], expected[key], f"{path}.{key}", rtol, atol)
    elif isinstance(expected, list):
        assert isinstance(actual, list), f"{path}: expected list, got {type(actual).__name__}"
        assert len(actual) == len(expected), f"{path}: len {len(actual)} != {len(expected)}"
        for i, (a, e) in enumerate(zip(actual, expected)):
            _assert_close(a, e, f"{path}[{i}]", rtol, atol)
    elif isinstance(expected, bool) or expected is None or isinstance(expected, str):
        assert actual == expected and type(actual) is type(expected), f"{path}: {actual!r} != {expected!r}"
    elif isinstance(expected, int):
        if isinstance(actual, float) and path.endswith((".risk", ".target_r", ".weight")):
            assert actual == pytest.approx(float(expected), rel=rtol, abs=atol), f"{path}: {actual} != {expected}"
        else:
            assert isinstance(actual, int) and not isinstance(actual, bool), f"{path}: expected int, got {actual!r}"
            assert actual == expected, f"{path}: {actual} != {expected}"
    elif isinstance(expected, float):
        assert isinstance(actual, (int, float)) and not isinstance(actual, bool), f"{path}: expected float, got {actual!r}"
        assert actual == pytest.approx(expected, rel=rtol, abs=atol), f"{path}: {actual} != {expected}"
    else:
        assert actual == expected, f"{path}: {actual!r} != {expected!r}"


# ---- K0.1: Native PyO3 module (_dickmove_rs) build & metadata --------------------------------------------

def test_native_module_imports_and_reports_healthcheck():
    rust_bridge._reset_cache()
    native = rust_bridge.load_native()
    assert native is not None, f"_dickmove_rs failed to import: {rust_bridge._cached_error}"
    assert native.engine_version() == backtest.ENGINE_VERSION == "3"
    assert isinstance(native.core_version(), str) and len(native.core_version()) > 0
    info = native.healthcheck()
    assert info["ok"] is True
    assert info["engine_version"] == "3"
    assert info["abi"] == "abi3-py39"
    assert isinstance(info["ready_modules"], list)
    # Must be strict-JSON safe
    json.dumps(info, allow_nan=False)


# ---- K0.2: Kill-switch & safe fallback bridge ------------------------------------------------------------

def test_rust_bridge_global_and_module_switches(monkeypatch):
    rust_bridge._reset_cache()
    for env in [rust_bridge.GLOBAL_ENV, *rust_bridge.MODULE_ENVS.values()]:
        monkeypatch.delenv(env, raising=False)

    # Default auto: native is installed in .venv -> enabled
    assert rust_bridge.global_mode() == "auto"
    assert rust_bridge.is_available() is True
    assert rust_bridge.module_enabled("aggregate") is True
    assert rust_bridge.get_native("backtest") is not None
    status = rust_bridge.health()
    assert status["backend"] == "rust"
    json.dumps(status, allow_nan=False)

    # Global kill-switch = 0 overrides per-module = 1
    monkeypatch.setenv(rust_bridge.GLOBAL_ENV, "0")
    monkeypatch.setenv("DICKMOVE_RUST_BACKTEST", "1")
    assert rust_bridge.module_enabled("backtest") is False
    assert rust_bridge.get_native() is None
    assert rust_bridge.get_native("backtest") is None
    assert rust_bridge.health()["backend"] == "python"

    # Global = 1 with single module disabled = 0
    monkeypatch.setenv(rust_bridge.GLOBAL_ENV, "1")
    monkeypatch.setenv("DICKMOVE_RUST_BACKTEST", "0")
    assert rust_bridge.module_enabled("backtest") is False
    assert rust_bridge.module_enabled("aggregate") is True


def test_rust_bridge_fallback_and_fail_closed_when_native_missing(monkeypatch):
    for env in [rust_bridge.GLOBAL_ENV, *rust_bridge.MODULE_ENVS.values()]:
        monkeypatch.delenv(env, raising=False)

    def broken_import(_name):
        raise ImportError("simulated missing _dickmove_rs")

    monkeypatch.setattr(rust_bridge.importlib, "import_module", broken_import)
    rust_bridge._reset_cache()

    # auto -> safe fallback to Python
    assert rust_bridge.is_available() is False
    assert rust_bridge.module_enabled("aggregate") is False
    assert rust_bridge.get_native() is None
    assert rust_bridge.health()["backend"] == "python"

    # global=1 -> fail closed
    monkeypatch.setenv(rust_bridge.GLOBAL_ENV, "1")
    with pytest.raises(rust_bridge.RustEngineUnavailable):
        rust_bridge.get_native()
    with pytest.raises(rust_bridge.RustEngineUnavailable):
        rust_bridge.module_enabled("backtest")

    # auto + per-module=1 -> fail closed for that module only
    monkeypatch.setenv(rust_bridge.GLOBAL_ENV, "auto")
    monkeypatch.setenv("DICKMOVE_RUST_VALIDATION", "1")
    assert rust_bridge.module_enabled("aggregate") is False
    with pytest.raises(rust_bridge.RustEngineUnavailable):
        rust_bridge.module_enabled("validation")

    # global=0 -> never raises even when native missing
    monkeypatch.setenv(rust_bridge.GLOBAL_ENV, "0")
    assert rust_bridge.module_enabled("validation") is False
    assert rust_bridge.get_native() is None
    rust_bridge._reset_cache()


def test_rust_bridge_rejects_invalid_env_and_unknown_module(monkeypatch):
    monkeypatch.setenv(rust_bridge.GLOBAL_ENV, "maybe")
    with pytest.raises(ValueError):
        rust_bridge.global_mode()
    monkeypatch.delenv(rust_bridge.GLOBAL_ENV, raising=False)
    with pytest.raises(ValueError):
        rust_bridge.module_mode("nonexistent")


# ---- K0.3: Golden baseline parity fixture on diag-06 45d9c2a ---------------------------------------------

def test_golden_rust_baseline_fixture_matches_current_engine():
    assert GOLDEN.is_file(), f"Missing golden fixture: {GOLDEN}"
    expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
    actual = compute_all()
    if rust_bridge.module_enabled("validation"):
        # Per source.md Asumsi #2, Rust MC/Bootstrap uses its own deterministic per-seed PRNG stream
        # (Xoshiro256++), so exact-compare observed/deterministic fields and drop RNG-stream quantiles here.
        act_v = actual["validation_xray"]["validation"]
        exp_v = expected["validation_xray"]["validation"]
        for key in ("n_simulations", "n_trades", "seed", "observed_sharpe", "observed_max_dd_percent"):
            _assert_close(act_v["mc_meta"][key], exp_v["mc_meta"][key], f"mc_meta.{key}")
        for key in ("confidence", "n_bootstrap", "n_returns", "seed"):
            _assert_close(act_v["bootstrap"][key], exp_v["bootstrap"][key], f"bootstrap.{key}")
        act_v = dict(act_v, mc_meta=None, bootstrap=None)
        exp_v = dict(exp_v, mc_meta=None, bootstrap=None)
        actual = dict(actual, validation_xray=dict(actual["validation_xray"], validation=act_v))
        expected = dict(expected, validation_xray=dict(expected["validation_xray"], validation=exp_v))
    _assert_close(actual, expected)
    # Sanity checks that all 15 strategies and Diagnosis hooks are covered
    assert len(actual["backtest_diag"]["strategies_15"]) == 15
    assert actual["backtest_diag"]["diag_capture_on"]["bracket_m1"]["capture"]["version"] == 1
    assert actual["backtest_diag"]["diag_capture_off"]["bracket_m1"]["capture"] is None
    assert actual["backtest_diag"]["diag_overlay"]["bracket_no_short"]["trades_count"] > 0


# ---- Wave 1 (K1.1–K1.3): Instruments, Aggregate M1..W1 + DST, rollover_nights, day_deadline -------------

def test_wave1_instruments_parity(monkeypatch):
    fx_series = {
        "pair": "USD/JPY",
        "time": np.array([1000, 2000, 3000], dtype=np.int64),
        "close": np.array([140.0, 150.0, 160.0], dtype=np.float64),
    }
    cases = [
        ("EURUSD", "USD", 1.1, None, None, None),
        ("USD/JPY", "USD", 150.0, None, None, None),
        ("GBPJPY", "USD", 190.0, 2500, 0.0, fx_series),
        ("GBPJPY", "USD", 190.0, 500, 0.0, fx_series),
        ("GBPJPY", "USD", 190.0, None, 0.0067, None),
        ("xau_usd", "USD", 2400.0, None, None, None),
        ("XAGUSD", "USD", 30.0, None, None, None),
        ("BTCUSD", "USD", 65000.0, None, None, None),
    ]
    for sym, acct, price, t, fxr, fxs in cases:
        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
        py_pair = instruments.parse_pair(sym)
        py_spec = instruments.spec_for(sym)
        py_rate = instruments.quote_to_account_rate(sym, acct, price, t, fxr, fxs)

        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
        monkeypatch.setenv("DICKMOVE_RUST_AGGREGATE", "1")
        rs_pair = instruments.parse_pair(sym)
        rs_spec = instruments.spec_for(sym)
        rs_rate = instruments.quote_to_account_rate(sym, acct, price, t, fxr, fxs)

        assert rs_pair == py_pair
        assert rs_spec == py_spec
        assert rs_rate == pytest.approx(py_rate, rel=1e-15, abs=1e-15)

    # Fail-closed cross without rate
    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
    with pytest.raises(instruments.UnsupportedConversion):
        instruments.quote_to_account_rate("GBPJPY", "USD", 190.0)


@pytest.mark.parametrize("tf", list(agg_mod.TIMEFRAMES.keys()))
def test_wave1_aggregate_and_truncated_bit_exact_across_dst(monkeypatch, tf):
    base = _dst_m1_bars()
    mid = int(base["time"][len(base["time"]) // 2])

    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
    py_full = agg_mod.aggregate(base, tf, "America/New_York", 17)
    py_trunc = agg_mod.truncated(base, py_full, mid, tf, "America/New_York", 17)

    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
    monkeypatch.setenv("DICKMOVE_RUST_AGGREGATE", "1")
    rs_full = agg_mod.aggregate(base, tf, "America/New_York", 17)
    rs_trunc = agg_mod.truncated(base, rs_full, mid, tf, "America/New_York", 17)

    for rs, py in ((rs_full, py_full), (rs_trunc, py_trunc)):
        for k in ("time", "first", "end"):
            np.testing.assert_array_equal(rs[k], py[k])
        for k in ("open", "high", "low", "close"):
            np.testing.assert_array_equal(rs[k], py[k])
        np.testing.assert_allclose(rs["volume"], py["volume"], rtol=1e-12, atol=1e-12)


def test_wave1_rollover_nights_and_day_deadline_parity(monkeypatch):
    base = _dst_m1_bars()
    times = base["time"]

    for triple in (0, 2, 4):
        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
        py_nights = backtest.rollover_nights(times, "America/New_York", 17, triple)
        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
        monkeypatch.setenv("DICKMOVE_RUST_AGGREGATE", "1")
        rs_nights = backtest.rollover_nights(times, "America/New_York", 17, triple)
        np.testing.assert_array_equal(rs_nights, py_nights)

    # Context._day_deadline across DST spring-forward, fall-back, and standard days
    bars = agg_mod.aggregate(base, "H1", "America/New_York", 17)
    ctx = backtest.Context(bars, {}, "EURUSD", "H1", base, ("America/New_York", 17))
    samples = [int(times[0]), int(times[120]), int(times[600]), int(times[1900]), int(times[-1])]
    for decision in samples:
        for days in (1, 2, 5):
            monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
            py_dl = ctx._day_deadline(decision, days)
            monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
            rs_dl = ctx._day_deadline(decision, days)
            assert rs_dl == py_dl


# ---- Wave 2 (K2.1–K2.3): Validation metrics, MC/Bootstrap, Portfolio X-Ray + FUSED regime ---------------

def test_wave2_validation_deterministic_parity(monkeypatch):
    rng = np.random.default_rng(2026)
    days = 300
    t0 = 1704067200000
    times = t0 + np.arange(days, dtype="int64") * 86400_000 + 12 * 3600_000
    returns = rng.normal(0.0007, 0.011, days)
    equity = 10000.0 * np.cumprod(1.0 + returns)

    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
    py_mtm = validation.daily_mtm_metrics(times, equity, 10000.0)
    py_mom = validation.sharpe_moments(returns)
    py_psr = validation.probabilistic_sharpe_ratio(returns, 0.01)
    py_dsr1 = validation.deflated_sharpe_ratio(returns, 1)
    py_dsr25 = validation.deflated_sharpe_ratio(returns, 25)
    py_splits = validation.purged_walk_forward_splits(1000, 5, 0.7, 12)

    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
    monkeypatch.setenv("DICKMOVE_RUST_VALIDATION", "1")
    rs_mtm = validation.daily_mtm_metrics(times, equity, 10000.0)
    rs_mom = validation.sharpe_moments(returns)
    rs_psr = validation.probabilistic_sharpe_ratio(returns, 0.01)
    rs_dsr1 = validation.deflated_sharpe_ratio(returns, 1)
    rs_dsr25 = validation.deflated_sharpe_ratio(returns, 25)
    rs_splits = validation.purged_walk_forward_splits(1000, 5, 0.7, 12)

    _assert_close(rs_mtm, py_mtm, "daily_mtm")
    _assert_close(rs_mom, py_mom, "sharpe_moments")
    assert rs_psr == pytest.approx(py_psr, rel=1e-12, abs=1e-12)
    assert rs_dsr1 == pytest.approx(py_dsr1, rel=1e-12, abs=1e-12)
    assert rs_dsr25 == pytest.approx(py_dsr25, rel=1e-12, abs=1e-12)
    assert rs_splits == py_splits


def test_wave2_mc_bootstrap_determinism_and_statistical_parity(monkeypatch):
    rng = np.random.default_rng(4242)
    pnl = rng.normal(30.0, 110.0, 120).tolist()
    eq = 10000.0 * np.cumprod(1.0 + rng.normal(0.001, 0.009, 300))

    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
    py_mc = validation.monte_carlo_permutation(pnl, 10000.0, n_simulations=2000, seed=7)
    py_bs = validation.bootstrap_sharpe_ci(eq, n_bootstrap=2000, seed=7)

    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
    monkeypatch.setenv("DICKMOVE_RUST_VALIDATION", "1")
    rs_mc1 = validation.monte_carlo_permutation(pnl, 10000.0, n_simulations=2000, seed=7)
    rs_mc2 = validation.monte_carlo_permutation(pnl, 10000.0, n_simulations=2000, seed=7)
    rs_bs1 = validation.bootstrap_sharpe_ci(eq, n_bootstrap=2000, seed=7)
    rs_bs2 = validation.bootstrap_sharpe_ci(eq, n_bootstrap=2000, seed=7)

    assert rs_mc1 == rs_mc2
    assert rs_bs1 == rs_bs2
    assert rs_mc1["observed_sharpe"] == pytest.approx(py_mc["observed_sharpe"], rel=1e-12, abs=1e-12)
    assert rs_mc1["observed_max_dd_percent"] == pytest.approx(py_mc["observed_max_dd_percent"], rel=1e-12, abs=1e-12)
    assert rs_mc1["equity_path_index"] == py_mc["equity_path_index"]
    # Statistical agreement across 2000 simulations
    assert abs(rs_mc1["max_dd_percent_p95"] - py_mc["max_dd_percent_p95"]) < 1.5
    assert abs(rs_bs1["median_sharpe"] - py_bs["median_sharpe"]) < 0.25
    assert abs(rs_bs1["prob_positive"] - py_bs["prob_positive"]) < 0.05


def test_wave2_portfolio_xray_parity(monkeypatch):
    rng = np.random.default_rng(555)
    days = 150
    t0 = 1704067200000
    times = t0 + np.arange(days, dtype="int64") * 86400_000 + 12 * 3600_000
    base_r = rng.normal(0.0005, 0.01, days)
    runs = []
    for k, beta in enumerate((0.9, 0.85, -0.25)):
        r = beta * base_r + rng.normal(0.0002, 0.006, days)
        eq = 10000.0 * np.cumprod(1.0 + r)
        runs.append({
            "id": f"run{k}",
            "symbol": f"SYM{k}",
            "config": {"capital": 10000.0},
            "equity": [{"timestamp": int(t), "equity": float(e)} for t, e in zip(times, eq)],
        })

    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
    py_x = portfolio_xray.xray(runs, weights=[0.5, 0.3, 0.2], regime_window=15)
    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
    monkeypatch.setenv("DICKMOVE_RUST_VALIDATION", "1")
    rs_x = portfolio_xray.xray(runs, weights=[0.5, 0.3, 0.2], regime_window=15)

    _assert_close(rs_x, py_x, "portfolio_xray")


# ---- Wave 3 (K3.1–K3.5): Broker, inner M1 loop, Diagnosis capture & overlay, 15 strategies --------------

@pytest.mark.parametrize("capture_flag", ["1", "0"])
def test_wave3_diag_scenarios_backtest_parity(monkeypatch, capture_flag):
    monkeypatch.setenv("DICKMOVE_DIAG_CAPTURE", capture_flag)
    for name in scenarios():
        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
        py_res = result_of(name)

        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
        monkeypatch.setenv("DICKMOVE_RUST_BACKTEST", "1")
        rs_res = result_of(name)

        _assert_close(rs_res, py_res, f"diag[{name},cap={capture_flag}]")


def test_wave3_overlay_hook_parity(monkeypatch):
    monkeypatch.setenv("DICKMOVE_DIAG_CAPTURE", "1")
    for name, spec in (
        ("bracket_m1", {"dimension": "direction", "values": ["short"]}),
        ("pending_m1", {"dimension": "direction", "values": ["short"]}),
        ("bracket_m5_swap", {"dimension": "session", "values": ["ny"]}),
    ):
        base, tf, on_bar, cfg, sym = scenarios()[name]
        bars = agg_mod.aggregate(base, tf)
        wrapped_py = overlay.wrap(on_bar, spec, ("America/New_York", 17))
        wrapped_rs = overlay.wrap(on_bar, spec, ("America/New_York", 17))

        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
        py_res = validation.finite_safe(backtest.run_backtest(base, bars, wrapped_py, {}, cfg, sym, tf))

        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
        monkeypatch.setenv("DICKMOVE_RUST_BACKTEST", "1")
        rs_res = validation.finite_safe(backtest.run_backtest(base, bars, wrapped_rs, {}, cfg, sym, tf))

        _assert_close(rs_res, py_res, f"overlay[{name}]")


def test_wave3_all_15_strategies_parity(monkeypatch):
    monkeypatch.setenv("DICKMOVE_DIAG_CAPTURE", "1")
    base = walk(99, 12_000, start=2100.0, step=0.45)
    bars = agg_mod.aggregate(base, "H1")
    paths = sorted(STRATEGIES_DIR.glob("*.py"))
    assert len(paths) == 15
    for path in paths:
        mod = _load_strategy(path)
        params = dict(getattr(mod, "PARAMS", {}))

        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
        py_res = validation.finite_safe(backtest.run_backtest(base, bars, mod.on_bar, params, dict(COSTS), "XAUUSD", "H1"))

        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
        monkeypatch.setenv("DICKMOVE_RUST_BACKTEST", "1")
        rs_res = validation.finite_safe(backtest.run_backtest(base, bars, mod.on_bar, params, dict(COSTS), "XAUUSD", "H1"))

        _assert_close(rs_res, py_res, f"strategy[{path.stem}]")


# ---- Wave 4 (K4.1–K4.2): CSV Importer & Market Quality Detectors ----------------------------------------

def test_wave4_importer_and_market_parity(monkeypatch):
    # 1. MetaTrader no-header + NY+7 across DST + duplicate + bad OHLC + bad tick + outage gap
    mt_text = (
        "2024.03.08,09:00,100.0,100.5,99.5,100.1,50\r\n"
        "2024.03.08,09:01,100.1,100.4,99.9,100.2,50\r\n"
        "2024.03.08,09:02,100.2,108.0,99.0,100.2,5\r\n"   # bad tick
        "2024.03.08,09:03,100.2,100.5,99.9,100.3,50\r\n"
        "2024.03.08,09:03,100.2,100.6,99.9,100.4,60\r\n"   # duplicate, last wins
        "2024.03.08,09:04,100.0,99.0,101.0,100.0,50\r\n"   # invalid OHLC
        "2024.03.08,11:10,100.4,100.8,100.1,100.5,50\r\n"  # outage gap > 60m
        "2024.03.11,09:00,100.5,100.9,100.2,100.6,50\r\n"  # after US DST + weekend
    )
    for tz in ("UTC", "NY+7", "America/New_York"):
        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
        py_det = importer.detect(mt_text)
        py_df, py_rep = importer.read(io.BytesIO(mt_text.encode("utf-8")), None, tz)

        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
        monkeypatch.setenv("DICKMOVE_RUST_IMPORTER", "1")
        rs_det = importer.detect(mt_text)
        rs_df, rs_rep = importer.read(io.BytesIO(mt_text.encode("utf-8")), None, tz)

        assert rs_det == py_det
        for col in ("time", "open", "high", "low", "close", "volume"):
            np.testing.assert_allclose(rs_df[col].to_numpy(), py_df[col].to_numpy(), rtol=1e-12, atol=1e-12)
        _assert_close(rs_rep, py_rep, f"importer[{tz}]")

    # 2. Direct market.* parity on DST bars
    base = _dst_m1_bars()
    times = base["time"]
    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
    py_mg = market.market_gaps(times, 60_000)
    py_fc = market.friday_close(times, 60_000)
    py_rl = market.rollover(times, 60_000)

    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
    monkeypatch.setenv("DICKMOVE_RUST_IMPORTER", "1")
    rs_mg = market.market_gaps(times, 60_000)
    rs_fc = market.friday_close(times, 60_000)
    rs_rl = market.rollover(times, 60_000)

    _assert_close(rs_mg, py_mg, "market_gaps")
    _assert_close(rs_fc, py_fc, "friday_close")
    _assert_close(rs_rl, py_rl, "rollover")


# ---- Wave 5 (K5.1–K5.3): Native Parquet Slice-Before-Load & Isolated Batch Worker ----------------------

def test_wave5_parquet_read_and_slice_parity(monkeypatch, tmp_path):
    base = walk(505, 5000, start=2000.0, step=0.5)
    pq_path = tmp_path / "m1.parquet"
    pd.DataFrame(base).to_parquet(pq_path, index=False, row_group_size=500)
    cut = int(base["time"][1234])

    for end_ms in (None, cut):
        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
        py_bars = worker.load_base(str(pq_path), end_ms)

        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
        monkeypatch.setenv("DICKMOVE_RUST_WORKER", "1")
        rs_bars = worker.load_base(str(pq_path), end_ms)

        for field in agg_mod.FIELDS:
            np.testing.assert_array_equal(rs_bars[field], py_bars[field])


def test_wave5_batch_worker_parity_cancel_and_crash_isolation(monkeypatch, tmp_path):
    base = walk(506, 2000, start=2000.0, step=0.5)
    pq_path = tmp_path / "m1.parquet"
    pd.DataFrame(base).to_parquet(pq_path, index=False)

    strat = tmp_path / "s.py"
    strat.write_text(
        "PARAMS = {'step': 20}\n"
        "def on_bar(ctx):\n"
        "    if ctx.index == 0:\n"
        "        print('noisy stdout should not break batch protocol')\n"
        "    if ctx.index % int(ctx.params['step']) == 0:\n"
        "        if ctx.position is None: ctx.buy(sl=float(ctx.closes[-1]) - 3.0)\n"
        "        else: ctx.close()\n",
        encoding="utf-8",
    )
    crash_strat = tmp_path / "crash.py"
    crash_strat.write_text("import os\ndef on_bar(ctx): os._exit(9)\n", encoding="utf-8")

    def mk_job(script_path, step, ov=None):
        j = {
            "kind": "backtest", "script": str(script_path), "candles": str(pq_path),
            "symbol": "XAUUSD", "timeframe": "M5", "day_tz": "America/New_York", "day_hour": 17,
            "start": None, "end": None, "part": None, "split": 0.7,
            "params": {"step": step}, "config": dict(COSTS),
        }
        if ov:
            j["overlay"] = ov
        return j

    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
    monkeypatch.setenv("DICKMOVE_RUST_WORKER", "1")
    with scripts.batch_session() as run_batch:
        # 1. Exact parity against single-process execute (including overlay + noisy stdout)
        for step, ov in ((15, None), (25, {"dimension": "direction", "values": ["short"]})):
            job = mk_job(strat, step, ov)
            rs_res = run_batch(job, 30.0)
            py_res = scripts.execute(job, 30.0)
            _assert_close(rs_res, py_res, f"batch[step={step}]")

        # 2. Crash isolation: crashing script fails cleanly and worker respawns for next job
        with pytest.raises(agg_mod.BadRequest):
            run_batch(mk_job(crash_strat, 10), 10.0)
        recovered = run_batch(mk_job(strat, 20), 30.0)
        assert recovered["engine_version"] == "3"

        # 3. Cooperative cancel
        ev = threading.Event()
        ev.set()
        with pytest.raises(Cancelled):
            run_batch(mk_job(strat, 20), 30.0, ev)


# ---- RUST-DIAGNOSIS Wave 1 (KD1.1–KD1.2): diagnosis.py & replay_sl.py parity ---------------------------

def test_diag_wave1_session_day_hour_dst_parity(monkeypatch):
    base = _dst_m1_bars()
    # Sample every 15 minutes across spring-forward, fall-back, and standard weeks
    sample_times = base["time"][::15]
    sample_list = [int(t) for t in sample_times[:40]]

    for tz, dh in (("America/New_York", 17), ("Europe/London", 0), ("UTC", 0)):
        for inp in (sample_times, sample_list, []):
            monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
            py_sess = diagnosis.session_labels(inp)
            py_dh = diagnosis.day_and_hour(inp, tz, dh)

            monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
            monkeypatch.setenv("DICKMOVE_RUST_DIAGNOSIS", "1")
            rs_sess = diagnosis.session_labels(inp)
            rs_dh = diagnosis.day_and_hour(inp, tz, dh)

            assert rs_sess == py_sess
            assert rs_dh == py_dh


def test_diag_wave1_diagnosis_full_and_dataset_changed_parity(monkeypatch):
    from test_diagnosis import synthetic_run

    base, run = synthetic_run(seed=17, count=3 * 24 * 60 * 10, timeframe="M15", tp=1.0)
    assert len(run["trades"]) > 100

    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
    py_feat = diagnosis.entry_features(run, base)
    py_rep = diagnosis.diagnose(run, base)
    py_gs = diagnosis.group_stats(run["trades"][:25], min_sample=10)

    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
    monkeypatch.setenv("DICKMOVE_RUST_DIAGNOSIS", "1")
    rs_feat = diagnosis.entry_features(run, base)
    rs_rep = diagnosis.diagnose(run, base)
    rs_gs = diagnosis.group_stats(run["trades"][:25], min_sample=10)

    assert rs_feat == py_feat
    _assert_close(rs_gs, py_gs, "diag_group_stats")
    _assert_close(rs_rep, py_rep, "diag_diagnose")
    assert rs_rep["reconciliation"]["ok"] is True
    for dim in rs_rep["dimensions"].values():
        assert dim["reconciliation"] == {"n_diff": 0, "pnl_diff": 0.0}
        assert str(dim["reconciliation"]["pnl_diff"]) != "-0.0"

    # DatasetChanged must be preserved identically
    tampered = dict(base, time=base["time"].copy())
    tampered["time"][run["trades"][0]["entry_index"]] += 60_000
    with pytest.raises(diagnosis.DatasetChanged):
        diagnosis.diagnose(run, tampered)


def test_diag_wave1_replay_sl_all_statuses_parity(monkeypatch):
    from test_diagnosis import synthetic_run

    base, run = synthetic_run(seed=19, count=3 * 24 * 60 * 8, timeframe="M15", tp=1.2)
    # Inject synthetic edge trades covering no_risk, no_target, trail, and ambiguous_order
    extra = list(run["trades"])
    if extra:
        t0 = dict(extra[0])
        extra.append(dict(t0, id=90001, reason="sl", risk_price=None))
        extra.append(dict(t0, id=90002, reason="sl", tp=None))
        extra.append(dict(t0, id=90003, reason="trail"))
        # Force ambiguous_order on stop bar itself (long tp <= high[exit_index])
        eb = t0["exit_index"]
        extra.append(dict(t0, id=90004, reason="sl", direction=1, side="long", tp=float(base["high"][eb]) - 0.01))
    run_ext = dict(run, trades=extra, last=int(base["time"][-500]))

    for include_trail in (False, True):
        for n in (5, 20, 60):
            monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
            py_rep = replay_sl.replay(run_ext, base, n=n, include_trail=include_trail)

            monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
            monkeypatch.setenv("DICKMOVE_RUST_REPLAY_SL", "1")
            rs_rep = replay_sl.replay(run_ext, base, n=n, include_trail=include_trail)

            _assert_close(rs_rep, py_rep, f"replay_sl[trail={include_trail},n={n}]")

    # Verify all 6 statuses were exercised in the parity test
    assert all(rs_rep["summary"]["by_status"][k] > 0 for k in ("hit", "miss", "no_risk", "no_target", "ambiguous_order"))


# ---- RUST-DIAGNOSIS Wave 2 (KD2.1–KD2.2): entry_exit.py parity -----------------------------------------

def test_diag_wave2_entry_exit_golden_scenarios_and_synthetic_parity(monkeypatch):
    from test_diagnosis import synthetic_run

    # 1. All 7 diag_scenarios (same scenarios as golden_k14.json)
    for name, (base, timeframe, on_bar, config, symbol) in scenarios().items():
        monkeypatch.setenv("DICKMOVE_DIAG_CAPTURE", "1")
        res = result_of(name)
        run = dict(res, id=name, timeframe=timeframe, symbol=symbol,
                   last=int(base["time"][-1]), day_tz="America/New_York", day_hour=17)

        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
        py_eff = entry_exit.efficiency(run["trades"])
        py_br = entry_exit.cost_bridge(run)
        py_tim = entry_exit.entry_timing(run, base)
        py_var = entry_exit.entry_variants(run, base, max_trades=60)

        monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
        monkeypatch.setenv("DICKMOVE_RUST_ENTRY_EXIT", "1")
        rs_eff = entry_exit.efficiency(run["trades"])
        rs_br = entry_exit.cost_bridge(run)
        rs_tim = entry_exit.entry_timing(run, base)
        rs_var = entry_exit.entry_variants(run, base, max_trades=60)

        _assert_close(rs_eff, py_eff, f"efficiency[{name}]")
        _assert_close(rs_br, py_br, f"cost_bridge[{name}]")
        _assert_close(rs_tim, py_tim, f"entry_timing[{name}]")
        _assert_close(rs_var, py_var, f"entry_variants[{name}]")

    # 2. Larger synthetic_run parity
    base, run = synthetic_run(seed=23, count=3 * 24 * 60 * 6, timeframe="M15", tp=1.0)
    run = dict(run, symbol="XAUUSD", last=int(base["time"][-1]))
    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
    py_var = entry_exit.entry_variants(run, base, max_trades=50)
    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
    monkeypatch.setenv("DICKMOVE_RUST_ENTRY_EXIT", "1")
    rs_var = entry_exit.entry_variants(run, base, max_trades=50)
    _assert_close(rs_var, py_var, "entry_variants[synthetic]")

    # 3. MissingCapture preserved on legacy trades
    with pytest.raises(entry_exit.MissingCapture):
        entry_exit.cost_bridge({"trades": [{"pnl": 1.0}]})

    # 4. Cooperative cancel works during chunked Rust entry_variants
    ctl = Control()
    ctl.event.set()
    with pytest.raises(Cancelled):
        entry_exit.entry_variants(run, base, max_trades=50, ctl=ctl)


# ---- RUST-DIAGNOSIS Wave 3 (KD3.1): streaming bootstrap CI parity & determinism ------------------------

def test_diag_wave3_bootstrap_determinism_and_statistical_parity(monkeypatch):
    rng = np.random.default_rng(777)
    vals = rng.normal(-0.45, 0.8, 300).tolist()
    a = rng.normal(10.0, 25.0, 250).tolist()
    b = rng.normal(24.0, 25.0, 250).tolist()

    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "0")
    py_mean = findings.bootstrap_mean_ci(vals, seed=42, resamples=4000)
    py_diff = experiments.bootstrap_difference_ci(a, b, seed=42, resamples=4000)

    monkeypatch.setenv("DICKMOVE_RUST_ENGINE", "1")
    monkeypatch.setenv("DICKMOVE_RUST_DIAG_BOOTSTRAP", "1")
    rs_mean_1 = findings.bootstrap_mean_ci(vals, seed=42, resamples=4000)
    rs_mean_2 = findings.bootstrap_mean_ci(vals, seed=42, resamples=4000)
    rs_mean_other = findings.bootstrap_mean_ci(vals, seed=43, resamples=4000)
    rs_diff_1 = experiments.bootstrap_difference_ci(a, b, seed=42, resamples=4000)
    rs_diff_2 = experiments.bootstrap_difference_ci(a, b, seed=42, resamples=4000)
    rs_diff_other = experiments.bootstrap_difference_ci(a, b, seed=43, resamples=4000)

    assert rs_mean_1 == rs_mean_2 and rs_mean_1 != rs_mean_other
    assert rs_diff_1 == rs_diff_2 and rs_diff_1 != rs_diff_other
    # Tight statistical agreement at 4000 resamples + identical sign/side of zero
    assert abs(rs_mean_1[0] - py_mean[0]) < 0.03 and abs(rs_mean_1[1] - py_mean[1]) < 0.03
    assert rs_mean_1[1] < 0 and py_mean[1] < 0
    assert abs(rs_diff_1[0] - py_diff[0]) < 1.2 and abs(rs_diff_1[1] - py_diff[1]) < 1.2
    assert rs_diff_1[0] > 0 and py_diff[0] > 0

    # Edge cases & kill-switch fallback
    assert findings.bootstrap_mean_ci([1.0], seed=1) is None
    assert experiments.bootstrap_difference_ci([1.0], [2.0, 3.0], seed=1) is None
    monkeypatch.setenv("DICKMOVE_RUST_DIAG_BOOTSTRAP", "0")
    assert findings.bootstrap_mean_ci(vals, seed=42, resamples=4000) == py_mean
    assert experiments.bootstrap_difference_ci(a, b, seed=42, resamples=4000) == py_diff








