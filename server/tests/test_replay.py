from helpers import candles, csv, ms, upload

ROWS = [("2024-01-02 10:%02d" % m, 100 + m, 101 + m, 99 + m, 100.5 + m, 1) for m in range(15)]


def load(client, rows=ROWS, symbol="XAUUSD"):
    return upload(client, csv(rows), symbol=symbol).json()["id"]


def step(client, ds, **params):
    response = client.get("/api/datasets/%s/replay/step" % ds, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_nothing_after_the_cursor_is_returned_and_higher_candle_is_partial(client):
    ds = load(client)
    result = candles(client, ds, timeframe="M5", until=ms("2024-01-02 10:07"))
    assert result == [
        {"timestamp": ms("2024-01-02 10:00"), "open": 100, "high": 105, "low": 99, "close": 104.5, "volume": 5},
        {"timestamp": ms("2024-01-02 10:05"), "open": 105, "high": 108, "low": 104, "close": 107.5, "volume": 3},
    ]


def test_replay_candles_equal_aggregation_of_truncated_data(client):
    full = load(client)
    for minute in range(15):
        cut = load(client, ROWS[: minute + 1], symbol="CUT%d" % minute)
        for timeframe in ("M1", "M5", "H1", "H4", "D1"):
            assert candles(client, full, timeframe=timeframe, until=ms("2024-01-02 10:%02d" % minute)) == candles(
                client, cut, timeframe=timeframe)


def test_step_by_base_bar_grows_the_current_candle(client):
    ds = load(client)
    result = step(client, ds, cursor=ms("2024-01-02 10:06"), timeframe="M5", interval="M1")
    assert result["cursor"] == ms("2024-01-02 10:07")
    assert [c["timestamp"] for c in result["candles"]] == [ms("2024-01-02 10:05")]
    assert result["candles"][-1]["close"] == 107.5
    assert result["at_end"] is False


def test_step_by_chart_timeframe_completes_the_candle_then_adds_the_next(client):
    ds = load(client)
    result = step(client, ds, cursor=ms("2024-01-02 10:06"), timeframe="M5", interval="M5")
    assert result["cursor"] == ms("2024-01-02 10:09")  # finish the open candle first
    again = step(client, ds, cursor=result["cursor"], timeframe="M5", interval="M5")
    assert again["cursor"] == ms("2024-01-02 10:14")
    assert [c["timestamp"] for c in again["candles"]] == [ms("2024-01-02 10:05"), ms("2024-01-02 10:10")]
    assert again["at_end"] is True


def test_step_at_the_end_stays_put(client):
    ds = load(client)
    result = step(client, ds, cursor=ms("2024-01-02 10:14"), timeframe="M1", interval="M1")
    assert (result["cursor"], result["at_end"]) == (ms("2024-01-02 10:14"), True)
