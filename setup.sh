#!/bin/sh
# One-time installation (needs python3 and node).
set -e
cd "$(dirname "$0")"
native_failed=
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r server/requirements.txt
# the native engine; the app also runs without it (pure Python), ./test.sh does not
if command -v cargo >/dev/null 2>&1; then
  if ! { .venv/bin/pip install -q "maturin>=1.7,<2.0" &&
         VIRTUAL_ENV="$PWD/.venv" .venv/bin/maturin develop --release -m rust/dickmove-py/Cargo.toml; }; then
    echo "setup.sh: mesin Rust GAGAL dibangun (lihat pesan di atas); aplikasi tetap dipasang." >&2
    echo "          ./test.sh butuh modul yang baru; modul lama yang masih terpasang bisa basi." >&2
    native_failed=1
  fi
else
  echo "setup.sh: cargo tidak ditemukan; mesin Rust tidak dibangun. Aplikasi jalan dengan Python murni," >&2
  echo "          tetapi ./test.sh butuh Rust: pasang dari https://rustup.rs lalu jalankan ./setup.sh lagi." >&2
fi
(cd web && npm install && npx playwright install chromium)
[ -z "$native_failed" ] || echo "setup.sh: selesai TANPA mesin Rust yang baru (lihat pesan di atas)." >&2
