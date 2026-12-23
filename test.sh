#!/bin/sh
# Every check: API tests, type check, unit tests, build, browser tests.
set -e
cd "$(dirname "$0")"
.venv/bin/pytest -q server
cd web
npm run typecheck
npx vitest run
npx vite build
npx playwright test
npx playwright test -c playwright.diag.config.ts
