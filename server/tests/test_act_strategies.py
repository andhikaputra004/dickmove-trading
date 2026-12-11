"""Daily strategies ported from RitOnchain/awesome-claude-trading (sized by weight)."""
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backtest_helpers import run
from helpers import csv, upload

ROOT = Path(__file__).resolve().parents[2]
CONFIG = {"contract_size": 1, "capital": 10000}


def hourly_rows(first, last, price=lambda day, index: 100.0):
    """H1 rows on weekdays (UTC) from `first` to `last`; `price(day, index)` gives the flat price of each day."""
    rows, day, index = [], datetime.strptime(first, "%Y-%m-%d"), 0
    end = datetime.strptime(last, "%Y-%m-%d")
    while day <= end:
        if day.weekday() < 5:
            value = price(day, index)
            index += 1
            for hour in range(21 if day.weekday() == 4 else 24):  # the week ends 17:00 New York on Friday
                rows.append(((day + timedelta(hours=hour)).strftime("%Y-%m-%d %H:%M"), value, value, value, value, 1))
        day += timedelta(days=1)
    return rows


def backtest(client, dirs, name, rows, **params):
    shutil.copy(ROOT / "strategies" / ("%s.py" % name), dirs / "strategies")
    response = upload(client, csv(rows), symbol="GBPUSD")
    assert response.status_code == 200, response.text
    return run(client, response.json()["id"], strategy=name, timeframe="D1", params=params, config=CONFIG)


def held(result):
    """(side, entry trading day, exit trading day) where a D1 candle opens 17:00 New York the evening before."""
    day = lambda ms: (datetime.fromtimestamp(ms / 1000, timezone.utc) + timedelta(hours=12)).strftime("%m-%d")
    return [(t["side"], day(t["entry_time"]), day(t["exit_time"]), t["reason"]) for t in result["trades"]]


def test_turn_of_month_holds_the_last_day_and_the_first_three_days(client, dirs):
    result = backtest(client, dirs, "turn_of_month", hourly_rows("2024-01-08", "2024-02-20"))
    # Jan 31 is the last weekday of January: buy at the close of Jan 30 (fills at the open of Jan 31),
    # close at the close of the 3rd trading day of February (Mon Feb 5), filled at the open of Feb 6.
    assert held(result) == [("long", "01-31", "02-06", "signal")]


def test_halloween_is_long_from_november_to_april(client, dirs):
    result = backtest(client, dirs, "halloween", hourly_rows("2023-10-02", "2024-05-10"))
    assert held(result) == [("long", "11-01", "05-01", "signal")]


def test_weekly_reversal_sells_after_an_up_week(client, dirs):
    rising = lambda day, index: 100.0 + index
    result = backtest(client, dirs, "weekly_reversal", hourly_rows("2024-01-01", "2024-01-26", rising))
    sides = {t["side"] for t in result["trades"]}
    assert sides == {"short"}
    assert len(result["trades"]) == 1  # the same weight each Friday keeps the position


def test_trend_filter_goes_long_above_the_average_at_month_end(client, dirs):
    rising = lambda day, index: 100.0 + index
    result = backtest(client, dirs, "trend_filter", hourly_rows("2024-01-01", "2024-04-10", rising), ma=20)
    trade, = result["trades"]
    assert (trade["side"], trade["reason"]) == ("long", "end")


def test_ts_momentum_sizes_by_volatility(client, dirs):
    # alternating +-1% days: about 16% a year, so the 10% target gives a weight near 0.63
    zigzag = lambda day, index: 100.0 * (1.01 if index % 2 else 1.0) * (1 + index * 0.0005)
    result = backtest(client, dirs, "ts_momentum", hourly_rows("2023-01-02", "2023-12-29", zigzag),
                      lookback=100, vol_span=20)
    first = result["trades"][0]
    weight = first["lots"] * first["entry_price"] / 10000
    assert first["side"] == "long" and 0.5 < weight < 0.75
