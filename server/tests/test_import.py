from helpers import candles, csv, ms, upload

ROWS = [
    ("2024-01-02 10:00", 100, 105, 99, 101, 10),
    ("2024-01-02 10:01", 101, 102, 98, 99, 20),
]


def test_standard_csv_appears_as_candles(client):
    response = upload(client, csv(ROWS))
    assert response.status_code == 200, response.text
    assert response.json()["rows"] == 2

    assert candles(client, response.json()["id"], timeframe="M1") == [
        {"timestamp": ms("2024-01-02 10:00"), "open": 100, "high": 105, "low": 99, "close": 101, "volume": 10},
        {"timestamp": ms("2024-01-02 10:01"), "open": 101, "high": 102, "low": 98, "close": 99, "volume": 20},
    ]


def test_file_without_price_columns_is_rejected_with_a_clear_message(client):
    response = upload(client, "foo,bar\n1,2\n")
    assert response.status_code == 400
    assert "kolom" in response.json()["detail"].lower()
    assert client.get("/api/datasets").json() == []


def test_unreadable_value_names_the_line(client):
    response = upload(client, csv(ROWS + [("2024-01-02 10:02", "abc", 1, 1, 1, 1)]))
    assert response.status_code == 400
    assert "baris 4" in response.json()["detail"].lower()


def test_metatrader_export_without_header_is_detected(client):
    text = "2004.06.11,05:18,384.00,384.10,384.00,384.00,3\r\n2004.06.11,05:19,384.10,384.20,384.00,384.10,2\r\n"
    response = upload(client, text)
    assert response.status_code == 200, response.text
    first = candles(client, response.json()["id"], timeframe="M1")[0]
    assert first["timestamp"] == ms("2004-06-11 05:18")
    assert first["volume"] == 3
