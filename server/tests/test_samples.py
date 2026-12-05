"""The scripts shipped with the app must work as delivered."""
import shutil
from pathlib import Path

from backtest_helpers import flat, load, run

ROOT = Path(__file__).resolve().parents[2]


def test_sample_moving_average_cross(client, dirs):
    shutil.copy(ROOT / "strategies" / "ma_cross.py", dirs / "strategies")
    # fast(2) rises above slow(3) on the 6th candle and falls below it on the 9th.
    ds = load(client, flat(10, 9, 8, 7, 6, 10, 12, 13, 5, 4, 3, 3))
    result = run(client, ds, strategy="ma_cross", params={"fast": 2, "slow": 3, "stop_distance": 0, "allow_short": False})
    assert [(t["entry_price"], t["exit_price"]) for t in result["trades"]] == [(12, 4)]


def test_sample_indicator(client, dirs):
    shutil.copy(ROOT / "indicators" / "bollinger.py", dirs / "indicators")
    ds = load(client, flat(1, 2, 3, 4))
    body = client.post("/api/indicators/bollinger", json={"dataset_id": ds, "timeframe": "M1", "params": {"length": 3, "width": 2}}).json()
    assert body["series"]["basis"] == [None, None, 2, 3]
