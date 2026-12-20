"""Wave 0 parity & scaffold tests (K0.1, K0.2, K0.3) for the Rust engine bridge."""
import json

import numpy as np
import pytest

from app import aggregate as agg_mod
from app import backtest, instruments, rust_bridge
from rust_baseline import GOLDEN, _dst_m1_bars, compute_all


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

