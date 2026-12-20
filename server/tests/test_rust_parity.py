"""Wave 0 parity & scaffold tests (K0.1, K0.2, K0.3) for the Rust engine bridge."""
import json

import pytest

from app import backtest, rust_bridge
from rust_baseline import GOLDEN, compute_all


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
