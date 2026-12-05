from backtest_helpers import SCRIPTED, backtest, flat, load, write
from helpers import ms

DOUBLE = '''
PARAMS = {"factor": 2}
PANE = "sub"


def compute(data, params):
    return {"scaled": data["close"] * params["factor"], "total": data["close"].cumsum()}
'''


def test_a_new_file_shows_up_with_its_parameters(client, dirs):
    assert client.get("/api/scripts/strategies").json() == []
    write(dirs, "scripted", SCRIPTED)
    listed = client.get("/api/scripts/strategies").json()
    assert listed[0]["name"] == "scripted"
    assert listed[0]["params"]["enter_at"] == 0 and listed[0]["error"] is None


def test_syntax_error_is_shown_in_the_list(client, dirs):
    write(dirs, "broken", "x = = 1\n")
    listed = client.get("/api/scripts/strategies").json()
    assert "baris 1" in listed[0]["error"].lower()


def test_script_error_is_reported_and_server_keeps_running(client, dirs):
    write(dirs, "boom", "def on_bar(ctx):\n    raise RuntimeError('kaboom')\n")
    response = backtest(client, load(client, flat(1, 2)), strategy="boom")
    assert response.status_code == 400
    assert "kaboom" in response.json()["detail"] and "boom.py" in response.json()["detail"]
    assert client.get("/api/datasets").status_code == 200


def test_endless_script_times_out(dirs):
    from fastapi.testclient import TestClient
    from app.main import create_app

    write(dirs, "forever", "def on_bar(ctx):\n    while True:\n        pass\n")
    client = TestClient(create_app(dirs / "data", dirs / "strategies", dirs / "indicators", script_timeout=3))
    response = backtest(client, load(client, flat(1, 2)), strategy="forever")
    assert response.status_code == 400
    assert "timeout" in response.json()["detail"].lower()


def test_script_may_print_without_breaking_the_result(client, dirs):
    write(dirs, "chatty", "def on_bar(ctx):\n    print('hello')\n")
    assert backtest(client, load(client, flat(1, 2)), strategy="chatty").status_code == 200


def compute(client, ds, **body):
    return client.post("/api/indicators/double", json=dict({"dataset_id": ds, "timeframe": "M1"}, **body))


def test_indicator_series_with_changed_parameter(client, dirs):
    write(dirs, "double", DOUBLE, folder="indicators")
    result = compute(client, load(client, flat(1, 2, 3)), params={"factor": 10}).json()
    assert result["pane"] == "sub"
    assert result["series"]["scaled"] == [10, 20, 30]
    assert result["timestamps"][0] == ms("2024-01-02 10:00")


def test_indicator_during_replay_only_uses_data_up_to_the_cursor(client, dirs):
    write(dirs, "double", DOUBLE, folder="indicators")
    write(dirs, "future", "def compute(data, params):\n    return {'next': data['close'].shift(-1)}\n", folder="indicators")
    ds = load(client, flat(1, 2, 3, 4, 5, 6, 7))
    result = compute(client, ds, timeframe="M5", until=ms("2024-01-02 10:05")).json()
    assert result["series"]["scaled"] == [10, 12]
    peek = client.post("/api/indicators/future", json={"dataset_id": ds, "timeframe": "M1", "until": ms("2024-01-02 10:02")}).json()
    assert peek["series"]["next"] == [2, 3, None]
