//! Pure-Rust core engine for `dickmove-trading`.
//!
//! This crate has zero Python or PyO3 dependencies so that it can be reused directly by
//! Python bindings (`dickmove-py`), a Tauri desktop shell, or standalone CLI tools.

pub mod aggregate;
pub mod broker;
pub mod diag_bootstrap;
pub mod diagnosis;
pub mod entry_exit;
pub mod importer;
pub mod instruments;
pub mod lab;
pub mod lab_account;
pub mod lab_research;
pub mod market;
pub mod metrics;
pub mod parquet_io;
pub mod portfolio_xray;
pub mod replay_sl;
pub mod time_tz;
pub mod validation;

/// Engine semantics version (kept aligned with `server/app/backtest.py::ENGINE_VERSION`).
pub const ENGINE_VERSION: &str = "3";

/// Semantic version of the `dickmove-core` Rust crate.
pub const CORE_VERSION: &str = env!("CARGO_PKG_VERSION");

/// Static build and runtime capability metadata returned by [`healthcheck`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BuildInfo {
    pub core_version: &'static str,
    pub engine_version: &'static str,
    pub arch: &'static str,
    pub os: &'static str,
    pub debug: bool,
    pub modules: &'static [&'static str],
}

/// Implemented Rust engine modules ready to serve production paths.
/// Populated progressively across waves 01..05.
pub const READY_MODULES: &[&str] = &[
    "aggregate",
    "validation",
    "backtest",
    "importer",
    "worker",
    "diagnosis",
    "replay_sl",
    "entry_exit",
    "diag_bootstrap",
];

/// Return health and build metadata for the Rust core engine.
pub fn healthcheck() -> BuildInfo {
    BuildInfo {
        core_version: CORE_VERSION,
        engine_version: ENGINE_VERSION,
        arch: std::env::consts::ARCH,
        os: std::env::consts::OS,
        debug: cfg!(debug_assertions),
        modules: READY_MODULES,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn healthcheck_reports_expected_metadata() {
        let info = healthcheck();
        assert_eq!(info.engine_version, "3");
        assert!(!info.core_version.is_empty());
        assert!(!info.arch.is_empty());
        assert!(!info.os.is_empty());
        assert!(info.modules.contains(&"backtest"));
    }
}
