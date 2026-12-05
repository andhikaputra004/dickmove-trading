from datetime import datetime, timedelta

from backtest_helpers import SCRIPTED, backtest, flat, load, run, write
from helpers import candles, csv, ms, upload


def test_repeated_wall_clock_hour_at_dst_end_keeps_all_bars(client):
    rows = [("2024-11-03 %s" % t, 1, 1, 1, 1, 1) for t in ("01:00", "01:30", "01:00", "01:30")]
    body = upload(client, csv(rows), timezone="America/New_York").json()
    assert [c["timestamp"] for c in candles(client, body["id"], timeframe="M30")] == [
        ms("2024-11-03 05:00"), ms("2024-11-03 05:30"), ms("2024-11-03 06:00"), ms("2024-11-03 06:30")]


def test_day_starts_at_the_boundary_even_if_the_clock_changed_before_the_first_bar(client):
    # 10 March 2024: New York switches to summer time. The day opened on 9 March 17:00, still winter time.
    rows = [("2024-03-10 16:00", 1, 1, 1, 1, 1), ("2024-03-10 16:01", 1, 1, 1, 1, 1)]
    ds = upload(client, csv(rows)).json()["id"]
    assert candles(client, ds, timeframe="D1")[0]["timestamp"] == ms("2024-03-09 22:00")


def test_mixed_utc_offsets_in_one_file(client):
    text = csv([("2024-03-30T10:00:00+01:00", 1, 1, 1, 1, 1), ("2024-03-31T10:00:00+02:00", 1, 1, 1, 1, 1)])
    response = upload(client, text)
    assert response.status_code == 200, response.text
    assert (response.json()["start"], response.json()["end"]) == (ms("2024-03-30 09:00"), ms("2024-03-31 08:00"))


def test_one_stray_row_does_not_change_the_base_resolution(client):
    start = datetime(2024, 1, 2)
    rows = [((start + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S"), 1, 1, 1, 1, 1) for i in range(2000)]
    rows.append(("2024-01-02 00:00:01", 1, 1, 1, 1, 1))
    assert upload(client, csv(rows)).json()["report"]["base_seconds"] == 60


def test_symbol_characters_that_break_addresses_are_removed(client):
    assert upload(client, csv([("2024-01-02 10:00", 1, 1, 1, 1, 1)]), symbol="eur/usd?").json()["symbol"] == "EURUSD"


def test_other_websites_cannot_post_to_the_local_server(client):
    files = {"file": ("a.csv", csv([("2024-01-02 10:00", 1, 1, 1, 1, 1)]), "text/csv")}
    response = client.post("/api/datasets", data={"symbol": "X"}, files=files, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert client.get("/api/datasets").json() == []
    ok = client.post("/api/datasets", data={"symbol": "X"}, files=files, headers={"Origin": "http://127.0.0.1:5173"})
    assert ok.status_code == 200


def test_zero_capital_or_contract_size_is_rejected(client, dirs):
    write(dirs, "scripted", SCRIPTED)
    ds = load(client, flat(1, 2, 3))
    for config in ({"capital": 0}, {"contract_size": 0}):
        response = backtest(client, ds, config=config)
        assert response.status_code == 400 and "tidak valid" in response.json()["detail"]


def test_orders_without_a_stop_are_reported_when_risk_sizing_is_on(client, dirs):
    write(dirs, "scripted", SCRIPTED)
    result = run(client, load(client, flat(1, 2, 3)), config={"risk_percent": 1})
    assert result["fixed_lot_orders"] == 1 and result["trades"][0]["lots"] == 1


def test_a_page_can_be_asked_to_reach_back_to_a_moment(client):
    ds = upload(client, csv([("2024-01-02 10:%02d" % m, 1, 1, 1, 1, 1) for m in range(10)])).json()["id"]
    page = candles(client, ds, timeframe="M1", limit=3, since=ms("2024-01-02 10:02"))
    assert page[0]["timestamp"] <= ms("2024-01-02 10:02") and page[-1]["timestamp"] == ms("2024-01-02 10:09")
    assert len(candles(client, ds, timeframe="M1", limit=3, since=ms("2024-01-02 10:09"))) == 3
