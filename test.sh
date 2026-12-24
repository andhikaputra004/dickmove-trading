#!/bin/sh
# Every check, the same ones CI runs: invariants, Rust, API tests (Rust engine and pure Python), type check, unit
# tests, build, browser tests. It fails when a tracked file differs afterwards.
set -e
cd "$(dirname "$0")"
# what differs from the last commit before the run; on a clean tree this check is `git diff --exit-code`
# (new untracked files count too; ignored ones do not)
state() { { git diff HEAD --binary; git status --porcelain --untracked-files=all; } | git hash-object --stdin; }
before=$(state)
.venv/bin/python scripts/check_invariants.py
cargo test --workspace --locked
# Rust mode is asked for by name: without _dickmove_rs (./setup.sh builds it) conftest.py stops the run
DICKMOVE_RUST_ENGINE=1 .venv/bin/pytest -q server
DICKMOVE_RUST_ENGINE=0 .venv/bin/pytest -q server
(
  cd web
  npm run typecheck
  npx vitest run
  npx vite build
  npx playwright test
  npx playwright test -c playwright.diag.config.ts
)
if [ "$(state)" != "$before" ]; then
  git status --short
  echo "test.sh: tes mengubah file terlacak" >&2
  exit 1
fi
