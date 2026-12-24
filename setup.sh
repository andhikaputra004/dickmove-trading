#!/bin/sh
# One-time installation (needs python3 and node).
set -e
cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r server/requirements.txt
# the native engine; the app also runs without it (pure Python), ./test.sh does not
if command -v cargo >/dev/null 2>&1; then
  .venv/bin/pip install -q "maturin>=1.7,<2.0"
  VIRTUAL_ENV="$PWD/.venv" .venv/bin/maturin develop --release -m rust/dickmove-py/Cargo.toml
else
  echo "setup.sh: cargo tidak ditemukan; mesin Rust tidak dibangun. Aplikasi jalan dengan Python murni," >&2
  echo "          tetapi ./test.sh butuh Rust: pasang dari https://rustup.rs lalu jalankan ./setup.sh lagi." >&2
fi
(cd web && npm install && npx playwright install chromium)
