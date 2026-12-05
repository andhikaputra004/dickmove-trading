import pytest
from fastapi.testclient import TestClient

from app.main import create_app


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
