"""Loader and kill-switch control for the optional native Rust engine (`_dickmove_rs`).

Environment variables:
- `DICKMOVE_RUST_ENGINE`: global control (`auto` default, `1` force Rust / fail-closed, `0` force Python).
- Per-module kill-switches (each accepts `auto`, `1`, `0`):
  - `DICKMOVE_RUST_AGGREGATE`
  - `DICKMOVE_RUST_VALIDATION`
  - `DICKMOVE_RUST_BACKTEST`
  - `DICKMOVE_RUST_IMPORTER`
  - `DICKMOVE_RUST_WORKER`
  - `DICKMOVE_RUST_DIAGNOSIS`
  - `DICKMOVE_RUST_REPLAY_SL`
  - `DICKMOVE_RUST_ENTRY_EXIT`
  - `DICKMOVE_RUST_DIAG_BOOTSTRAP`

When `DICKMOVE_RUST_ENGINE=0`, every module is forced to Python regardless of per-module settings.
When a module (or the global switch) is forced to `1` and `_dickmove_rs` cannot be imported, `RustEngineUnavailable`
is raised (fail-closed) instead of silently falling back to Python.
"""
import importlib
import os
from typing import Any, Dict, Optional

NATIVE_MODULE = "_dickmove_rs"
GLOBAL_ENV = "DICKMOVE_RUST_ENGINE"
MODULE_ENVS: Dict[str, str] = {
    "aggregate": "DICKMOVE_RUST_AGGREGATE",
    "validation": "DICKMOVE_RUST_VALIDATION",
    "backtest": "DICKMOVE_RUST_BACKTEST",
    "importer": "DICKMOVE_RUST_IMPORTER",
    "worker": "DICKMOVE_RUST_WORKER",
    "diagnosis": "DICKMOVE_RUST_DIAGNOSIS",
    "replay_sl": "DICKMOVE_RUST_REPLAY_SL",
    "entry_exit": "DICKMOVE_RUST_ENTRY_EXIT",
    "diag_bootstrap": "DICKMOVE_RUST_DIAG_BOOTSTRAP",
}

_TRUE_VALUES = {"1", "true", "on", "yes"}
_FALSE_VALUES = {"0", "false", "off", "no"}
_AUTO_VALUES = {"", "auto"}

_cached_loaded = False
_cached_module: Any = None
_cached_error: Optional[str] = None


class RustEngineUnavailable(RuntimeError):
    """Raised when Rust execution is explicitly required (`=1`) but `_dickmove_rs` is not available."""


def _parse_flag(env_name: str, raw: Optional[str]) -> str:
    value = "" if raw is None else raw.strip().lower()
    if value in _AUTO_VALUES:
        return "auto"
    if value in _TRUE_VALUES:
        return "1"
    if value in _FALSE_VALUES:
        return "0"
    raise ValueError(
        "Nilai %s tidak valid (%r); pilih 'auto', '1', atau '0'." % (env_name, raw)
    )


def global_mode() -> str:
    """Return normalized global switch: `'auto'`, `'1'`, or `'0'`."""
    return _parse_flag(GLOBAL_ENV, os.environ.get(GLOBAL_ENV))


def module_mode(name: str) -> str:
    """Return normalized per-module switch (`'auto'`, `'1'`, or `'0'`)."""
    if name not in MODULE_ENVS:
        raise ValueError("Modul Rust tidak dikenal: %r. Pilihan: %s." % (name, ", ".join(MODULE_ENVS)))
    env_name = MODULE_ENVS[name]
    return _parse_flag(env_name, os.environ.get(env_name))


def _reset_cache() -> None:
    """Reset cached native import state (intended for tests)."""
    global _cached_loaded, _cached_module, _cached_error
    _cached_loaded = False
    _cached_module = None
    _cached_error = None


def load_native() -> Any:
    """Attempt to import `_dickmove_rs` once and cache the result; returns None on ImportError."""
    global _cached_loaded, _cached_module, _cached_error
    if not _cached_loaded:
        try:
            _cached_module = importlib.import_module(NATIVE_MODULE)
            _cached_error = None
        except Exception as error:
            _cached_module = None
            _cached_error = "%s: %s" % (type(error).__name__, error)
        _cached_loaded = True
    return _cached_module


def is_available() -> bool:
    """True when `_dickmove_rs` is installed and importable."""
    return load_native() is not None


def _require_native(reason: str) -> Any:
    native = load_native()
    if native is None:
        raise RustEngineUnavailable(
            "Engine Rust diwajibkan (%s), tetapi modul %s tidak tersedia (%s). "
            "Build dengan `maturin develop` atau matikan lewat %s=0."
            % (reason, NATIVE_MODULE, _cached_error or "tidak ditemukan", GLOBAL_ENV)
        )
    return native


def module_enabled(name: str) -> bool:
    """Decide whether module `name` should use the Rust backend (fail-closed if forced to `1` and missing)."""
    gmode = global_mode()
    mmode = module_mode(name)
    if gmode == "0" or mmode == "0":
        return False
    if gmode == "1" or mmode == "1":
        reason = "%s=1" % (MODULE_ENVS[name] if mmode == "1" else GLOBAL_ENV)
        _require_native(reason)
        return True
    return is_available()


def get_native(name: Optional[str] = None) -> Any:
    """Return `_dickmove_rs` when Rust is enabled for `name` (or globally), else None."""
    if name is None:
        gmode = global_mode()
        if gmode == "0":
            return None
        if gmode == "1":
            return _require_native("%s=1" % GLOBAL_ENV)
        return load_native()
    return load_native() if module_enabled(name) else None


def health() -> dict:
    """Strict-JSON-safe status report of the Rust bridge and per-module switches."""
    gmode = global_mode()
    native = load_native()
    available = native is not None
    modules = {}
    for name in MODULE_ENVS:
        mmode = module_mode(name)
        active = False
        if gmode != "0" and mmode != "0":
            active = available
        modules[name] = {"env": MODULE_ENVS[name], "mode": mmode, "active": active}
    return {
        "mode": gmode,
        "available": available,
        "backend": "rust" if (gmode != "0" and available) else "python",
        "native": native.healthcheck() if available else None,
        "error": _cached_error,
        "modules": modules,
    }
