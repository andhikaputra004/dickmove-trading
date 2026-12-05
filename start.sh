#!/bin/sh
# Build the web app and run it on http://127.0.0.1:8000 (this computer only).
set -e
cd "$(dirname "$0")"
(cd web && npx vite build)
cd server && exec ../.venv/bin/python -m app
