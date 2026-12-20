"""Seed a throwaway data folder for the diagnosis GUI test: synthetic XAUUSD (25 days of M1) and one OLD run made without capture."""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "server"))
sys.path.insert(0, str(root / "server" / "tests"))
from app.main import create_app  # noqa: E402
from diag_scenarios import walk  # noqa: E402

data = Path(sys.argv[1])
base = walk(21, 24 * 60 * 25, step=0.4)
start = datetime(2024, 1, 2, tzinfo=timezone.utc)
rows = ["time,open,high,low,close,volume"] + ["%s,%.4f,%.4f,%.4f,%.4f,1" % (
    (start + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M"), base["open"][i], base["high"][i], base["low"][i], base["close"][i])
    for i in range(len(base["close"]))]
with TestClient(create_app(data, root / "web" / "e2e" / "strategies", root / "indicators", script_timeout=120)) as client:
    ds = client.post("/api/datasets", data={"symbol": "XAUUSD"}, files={"file": ("d.csv", "\n".join(rows) + "\n", "text/csv")}).json()["id"]
    os.environ["DICKMOVE_DIAG_CAPTURE"] = "0"   # an old run: no ids, no initial risk, no MFE/MAE
    old = client.post("/api/backtests", json={"dataset_id": ds, "strategy": "diag_e2e", "timeframe": "M15",
                                              "config": {"contract_size": 100.0, "lots": 0.1, "leverage": 0, "spread": 0.1}})
    assert old.status_code == 200, old.text
    print("seeded", ds, old.json()["id"])
