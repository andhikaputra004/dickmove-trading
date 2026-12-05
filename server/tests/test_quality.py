from helpers import candles, csv, ms, upload


def test_columns_can_be_mapped_and_volume_is_optional(client):
    text = "C;High;Low;Opened;When\n101;105;99;100;02/01/2024 10:00\n99;102;98;101;02/01/2024 10:01\n"
    mapping = {"delimiter": ";", "has_header": True, "datetime_format": "%d/%m/%Y %H:%M",
               "columns": {"time": [4], "close": 0, "high": 1, "low": 2, "open": 3}}
    response = upload(client, text, mapping=mapping)
    assert response.status_code == 200, response.text
    assert candles(client, response.json()["id"], timeframe="M1")[0] == {
        "timestamp": ms("2024-01-02 10:00"), "open": 100, "high": 105, "low": 99, "close": 101, "volume": 0}


def test_preview_shows_first_rows_and_detected_mapping(client):
    text = "2004.06.11,05:18,384.00,384.10,384.00,384.00,3\n"
    body = client.post("/api/preview", files={"file": ("a.csv", text, "text/csv")}).json()
    assert body["rows"][0][:2] == ["2004.06.11", "05:18"]
    assert body["mapping"]["has_header"] is False
    assert body["mapping"]["columns"] == {"time": [0, 1], "open": 2, "high": 3, "low": 4, "close": 5, "volume": 6}


def test_source_timezone_is_converted_to_utc_across_dst(client):
    # New York is UTC-5 on 8 March 2024 and UTC-4 on 11 March 2024.
    text = csv([("2024-03-08 09:%d" % m, 1, 1, 1, 1, 1) for m in (30, 31)] + [("2024-03-11 09:30", 1, 1, 1, 1, 1)])
    response = upload(client, text, timezone="America/New_York")
    assert [c["timestamp"] for c in candles(client, response.json()["id"], timeframe="M1")] == [
        ms("2024-03-08 14:30"), ms("2024-03-08 14:31"), ms("2024-03-11 13:30")]


def test_new_york_plus_7_broker_time(client):
    # Common MetaTrader server time: UTC+2 in winter, UTC+3 during US daylight saving.
    text = csv([("2024-03-08 09:0%d" % m, 1, 1, 1, 1, 1) for m in (0, 1)] + [("2024-03-11 09:00", 1, 1, 1, 1, 1)])
    response = upload(client, text, timezone="NY+7")
    assert [c["timestamp"] for c in candles(client, response.json()["id"], timeframe="M1")] == [
        ms("2024-03-08 07:00"), ms("2024-03-08 07:01"), ms("2024-03-11 06:00")]


def test_unknown_timezone_is_rejected(client):
    response = upload(client, csv([("2024-03-08 09:00", 1, 1, 1, 1, 1)]), timezone="Mars/Base")
    assert response.status_code == 400


def test_quality_report_lists_duplicates_disorder_bad_ohlc_and_gaps(client):
    text = csv([
        ("2024-01-02 10:00", 10, 11, 9, 10, 1),
        ("2024-01-02 10:02", 10, 11, 9, 10, 1),
        ("2024-01-02 10:01", 10, 11, 9, 10, 1),   # out of order
        ("2024-01-02 10:02", 10, 12, 9, 11, 1),   # duplicate, last one wins
        ("2024-01-02 10:03", 10, 8, 9, 10, 1),    # high below low
        ("2024-01-02 10:10", 10, 11, 9, 10, 1),   # gap after 10:02
    ])
    body = upload(client, text).json()
    report = body["report"]
    assert (report["duplicates"], report["out_of_order"], report["invalid_ohlc"]) == (1, 1, 1)
    assert report["gaps"] == 1
    assert report["largest_gaps"][0] == {"from": ms("2024-01-02 10:02"), "to": ms("2024-01-02 10:10"), "missing": 7}
    result = candles(client, body["id"], timeframe="M1")
    assert [c["timestamp"] for c in result] == [ms("2024-01-02 10:0%d" % m) for m in (0, 1, 2)] + [ms("2024-01-02 10:10")]
    assert result[2]["high"] == 12


def test_report_shows_where_coarser_history_ends(client):
    # Real exports often start with daily bars inside an M1 file.
    rows = [("2024-01-0%d 00:00" % d, 1, 1, 1, 1, 1) for d in (1, 2, 3)]
    rows += [("2024-01-04 10:%02d" % m, 1, 1, 1, 1, 1) for m in range(20)]
    report = upload(client, csv(rows)).json()["report"]
    assert report["base_seconds"] == 60
    assert report["dense_from"] == ms("2024-01-04 10:00")


def test_datasets_can_be_listed_and_deleted(client):
    dataset = upload(client, csv([("2024-01-02 10:00", 1, 1, 1, 1, 1)])).json()
    assert [d["symbol"] for d in client.get("/api/datasets").json()] == ["XAUUSD"]
    assert client.delete("/api/datasets/%s" % dataset["id"]).status_code == 200
    assert client.get("/api/datasets").json() == []
    assert client.get("/api/datasets/%s/candles" % dataset["id"], params={"timeframe": "M1"}).status_code == 404
