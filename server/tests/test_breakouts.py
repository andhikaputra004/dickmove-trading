"""strategies/london_breakout.py and strategies/dual_thrust.py (ported from je-suis-tm/quant-trading)."""
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backtest_helpers import run
from helpers import csv, upload

ROOT = Path(__file__).resolve().parents[2]
CONFIG = {"contract_size": 1, "capital": 10000}


def day_rows(day, steps, base=100.0):
    """M1 rows for one UTC day; `steps` maps 'HH:MM' to the flat price from that minute on (or (price, high, low)
    for that minute only)."""
    rows, price, first = [], base, datetime.strptime(day, "%Y-%m-%d")
    for i in range(1440):
        stamp = first + timedelta(minutes=i)
        step = steps.get(stamp.strftime("%H:%M"))
        high = low = None
        if isinstance(step, tuple):
            close, high, low = step
        elif step is not None:
            price = step
        close = price if not isinstance(step, tuple) else close
        rows.append((stamp.strftime("%Y-%m-%d %H:%M"), close, high or close, low or close, close, 1))
    return rows


def backtest(client, dirs, name, rows, **params):
    shutil.copy(ROOT / "strategies" / ("%s.py" % name), dirs / "strategies")
    response = upload(client, csv(rows), symbol="GBPUSD")
    assert response.status_code == 200, response.text
    return run(client, response.json()["id"], strategy=name, timeframe="M5", params=params, config=CONFIG)


def utc(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")


def summary(result):
    return [(t["side"], utc(t["entry_time"]), t["entry_price"], utc(t["exit_time"]), t["exit_price"], t["reason"])
            for t in result["trades"]]


# London is on UTC in January.

def test_london_breakout_buys_the_break_of_the_hour_before_london_and_takes_profit(client, dirs):
    rows = day_rows("2024-01-02", {"07:30": (100.0, 100.2, 99.8), "08:10": 100.3, "09:00": (100.3, 100.7, 100.3)})
    trades = summary(backtest(client, dirs, "london_breakout", rows))
    # Range 99.8-100.2; the 08:10 candle closes at 100.3; target 100.3 + 0.7% / 2 of the price.
    assert trades == [("long", "2024-01-02 08:15", 100.3, "2024-01-02 09:00", 100.3 * 1.0035, "tp")]


def test_london_breakout_closes_at_five_in_the_afternoon(client, dirs):
    rows = day_rows("2024-01-02", {"07:30": (100.0, 100.2, 99.8), "08:20": 99.7})
    trades = summary(backtest(client, dirs, "london_breakout", rows))
    assert trades == [("short", "2024-01-02 08:25", 99.7, "2024-01-02 17:00", 99.7, "signal")]


def test_london_breakout_skips_a_break_too_far_but_takes_a_later_one_in_the_window(client, dirs):
    rows = day_rows("2024-01-02", {"07:30": (100.0, 100.2, 99.8), "08:05": 101.5, "08:15": 100.3})
    trades = summary(backtest(client, dirs, "london_breakout", rows))
    assert [t[:3] for t in trades] == [("long", "2024-01-02 08:20", 100.3)]


def test_london_breakout_ignores_breaks_after_the_window(client, dirs):
    rows = day_rows("2024-01-02", {"07:30": (100.0, 100.2, 99.8), "08:40": 100.3})
    assert backtest(client, dirs, "london_breakout", rows)["trades"] == []


def test_dual_thrust_breaks_out_of_the_range_of_earlier_sessions_and_reverses(client, dirs):
    # Five sessions with a high of 101, a low of 99 and a close of 100: range = max(101 - 100, 100 - 99) = 1.
    rows = []
    for day in range(1, 6):
        rows += day_rows("2024-01-%02d" % day, {"10:00": (100.0, 101.0, 100.0), "11:00": (100.0, 100.0, 99.0)})
    # Sixth session opens at 100: upper 100.5, lower 99.5. Its own spikes must not change today's levels.
    rows += day_rows("2024-01-06", {"08:30": (100.0, 103.0, 97.0), "09:00": 100.6, "12:00": 99.4})
    trades = summary(backtest(client, dirs, "dual_thrust", rows))
    assert trades == [
        ("long", "2024-01-06 09:05", 100.6, "2024-01-06 12:00", 99.4, "sl"),  # gap through the stop at 99.5
        ("short", "2024-01-06 12:05", 99.4, "2024-01-06 17:00", 99.4, "signal"),
    ]


def test_dual_thrust_waits_for_enough_sessions(client, dirs):
    rows = []
    for day in range(1, 4):
        rows += day_rows("2024-01-%02d" % day, {"09:00": 105.0, "17:00": 100.0})
    assert backtest(client, dirs, "dual_thrust", rows)["trades"] == []
