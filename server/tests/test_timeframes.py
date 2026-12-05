from helpers import candles, csv, ms, upload


def load(client, rows):
    response = upload(client, csv(rows))
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_m5_is_aggregated_from_base_bars_without_filling_gaps(client):
    ds = load(client, [
        ("2024-01-02 10:00", 100, 105, 99, 101, 10),
        ("2024-01-02 10:04", 101, 110, 100, 108, 5),
        ("2024-01-02 10:05", 108, 109, 90, 95, 7),
        ("2024-01-02 10:20", 95, 96, 94, 95, 1),
    ])
    assert candles(client, ds, timeframe="M5") == [
        {"timestamp": ms("2024-01-02 10:00"), "open": 100, "high": 110, "low": 99, "close": 108, "volume": 15},
        {"timestamp": ms("2024-01-02 10:05"), "open": 108, "high": 109, "low": 90, "close": 95, "volume": 7},
        {"timestamp": ms("2024-01-02 10:20"), "open": 95, "high": 96, "low": 94, "close": 95, "volume": 1},
    ]


def test_daily_and_h4_default_to_new_york_17_close(client):
    # January: 17:00 New York = 22:00 UTC.
    ds = load(client, [
        ("2024-01-02 21:59", 1, 2, 1, 2, 1),
        ("2024-01-02 22:00", 3, 4, 3, 4, 1),
        ("2024-01-03 01:59", 4, 6, 4, 5, 1),
        ("2024-01-03 02:00", 5, 5, 5, 5, 1),
    ])
    assert [c["timestamp"] for c in candles(client, ds, timeframe="D1")] == [ms("2024-01-01 22:00"), ms("2024-01-02 22:00")]
    h4 = candles(client, ds, timeframe="H4")
    assert [c["timestamp"] for c in h4] == [ms("2024-01-02 18:00"), ms("2024-01-02 22:00"), ms("2024-01-03 02:00")]
    assert h4[1]["high"] == 6


def test_day_boundary_follows_summer_time_and_can_be_changed(client):
    # July: 17:00 New York = 21:00 UTC.
    ds = load(client, [("2024-07-02 20:59", 1, 1, 1, 1, 1), ("2024-07-02 21:00", 2, 2, 2, 2, 1)])
    assert [c["timestamp"] for c in candles(client, ds, timeframe="D1")] == [ms("2024-07-01 21:00"), ms("2024-07-02 21:00")]
    utc = candles(client, ds, timeframe="D1", day_tz="UTC", day_hour=0)
    assert [c["timestamp"] for c in utc] == [ms("2024-07-02 00:00")]


def test_older_history_is_loaded_in_pages(client):
    ds = load(client, [("2024-01-02 10:%02d" % m, m + 1, m + 1, m + 1, m + 1, 1) for m in range(10)])
    latest = client.get("/api/datasets/%s/candles" % ds, params={"timeframe": "M1", "limit": 4}).json()
    assert [c["open"] for c in latest["candles"]] == [7, 8, 9, 10]
    assert latest["has_older"] is True
    older = client.get("/api/datasets/%s/candles" % ds,
                       params={"timeframe": "M1", "limit": 10, "before": latest["candles"][0]["timestamp"]}).json()
    assert [c["open"] for c in older["candles"]] == [1, 2, 3, 4, 5, 6]
    assert older["has_older"] is False


def test_a_timeframe_finer_than_the_data_is_rejected(client):
    ds = load(client, [("2024-01-02 10:00", 1, 1, 1, 1, 1), ("2024-01-02 11:00", 1, 1, 1, 1, 1)])
    assert client.get("/api/datasets/%s/candles" % ds, params={"timeframe": "M1"}).status_code == 400


def test_newer_pages_can_be_loaded_after_jumping_back_in_history(client):
    ds = load(client, [("2024-01-02 10:%02d" % m, m + 1, m + 1, m + 1, m + 1, 1) for m in range(10)])
    page = client.get("/api/datasets/%s/candles" % ds,
                      params={"timeframe": "M1", "limit": 4, "after": ms("2024-01-02 10:02")}).json()
    assert [c["open"] for c in page["candles"]] == [4, 5, 6, 7]
    assert page["has_newer"] is True
