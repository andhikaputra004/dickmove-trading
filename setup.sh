#!/bin/sh
# One-time installation (needs python3 and node).
set -e
cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r server/requirements.txt
(cd web && npm install && npx playwright install chromium)
