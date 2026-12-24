import pytest
from fastapi.testclient import TestClient

from app import rust_bridge
from app.main import create_app


def pytest_sessionstart(session):
    """A Rust run without the native module would quietly skip the Rust tests; it has to stop instead."""
    if rust_bridge.global_mode() == "1" and not rust_bridge.is_available():
        pytest.exit("DICKMOVE_RUST_ENGINE=1 tetapi modul _dickmove_rs tidak ada. Bangun dulu: pasang Rust (cargo), lalu "
                    'jalankan ./setup.sh, atau VIRTUAL_ENV="$PWD/.venv" .venv/bin/maturin develop --release '
                    "-m rust/dickmove-py/Cargo.toml", returncode=1)


@pytest.fixture
def dirs(tmp_path):
    for name in ("data", "strategies", "indicators"):
        (tmp_path / name).mkdir()
    return tmp_path


@pytest.fixture
def client(dirs):
    app = create_app(dirs / "data", dirs / "strategies", dirs / "indicators", script_timeout=20)
    with TestClient(app) as c:
        yield c
