"""PR-1B: M1 cutoff before aggregation, bad-tick and offset detectors, gap classification."""
import io

import numpy as np
import pandas as pd

from app import importer, market
from backtest_helpers import SCRIPTED, backtest, flat, load, run, write
from helpers import csv, ms, upload

MIN = 60_000


def test_end_cuts_base_minutes_before_aggregation(client, dirs):
    write(dirs, "scripted", SCRIPTED)
    # minutes 0-9 form one M15 candle; the price jumps to 200 after minute 5.
    ds = load(client, flat(*([100] * 6 + [200] * 4)))
    body = run(client, ds, timeframe="M15", params={"enter_at": 0}, end=ms("2024-01-02 10:05"))
    assert body["metrics"]["net_profit"] == 0
    assert body["requested_end"] == ms("2024-01-02 10:05")
    assert body["effective_end"] == ms("2024-01-02 10:05")


def test_without_end_all_minutes_are_used(client, dirs):
    write(dirs, "scripted", SCRIPTED)
    ds = load(client, flat(*([100] * 6 + [200] * 4)))
    body = run(client, ds, timeframe="M15", params={"enter_at": 0})
    assert body["requested_end"] is None
    assert body["effective_end"] == ms("2024-01-02 10:09")


def _frame(rows):
    return importer.read(io.StringIO(csv(rows)), None, "UTC")


def test_bad_tick_is_reported_not_removed():
    rows = [("2024-01-02 10:%02d" % i, 100, 100.1, 99.9, 100, 50) for i in range(5)]
    rows[2] = ("2024-01-02 10:02", 100, 110, 90, 100.1, 1)
    bars, report = _frame(rows)
    assert len(bars) == 5
    found = report["anomalies"]
    assert [a["time"] for a in found] == [ms("2024-01-02 10:02")]
    assert found[0]["kind"] == "bad_tick"


def test_wide_bar_that_closes_away_or_has_volume_is_not_a_bad_tick():
    rows = [("2024-01-02 10:%02d" % i, 100, 100.1, 99.9, 100, 50) for i in range(6)]
    rows[1] = ("2024-01-02 10:01", 100, 110, 90, 105, 1)     # real move: close far from open
    rows[3] = ("2024-01-02 10:03", 100, 110, 90, 100.1, 500)  # busy bar
    assert _frame(rows)[1]["anomalies"] == []


def _week(close_hour_utc, step=30):
    """Two trading weeks of 30m bars, Sunday open to Friday close at `close_hour_utc`."""
    times = []
    for week in (0, 7):
        day = pd.Timestamp("2024-01-07", tz="UTC") + pd.Timedelta(days=week)  # a Sunday
        end = day + pd.Timedelta(days=5, hours=close_hour_utc)
        times.append(np.arange((day + pd.Timedelta(hours=22)).value // 10**6, end.value // 10**6, step * MIN))
    return np.concatenate(times).astype("int64")


def test_friday_close_matches_new_york_5pm_in_winter():
    estimate = market.friday_close(_week(22))  # 17:00 NY in January = 22:00 UTC
    assert estimate["hour_utc"] == 22 and estimate["expected_utc"] == 22
    assert estimate["offset_hours"] == 0


def test_friday_close_offset_is_flagged():
    estimate = market.friday_close(_week(21))
    assert estimate["offset_hours"] == -1


def test_offset_warning_in_import_report():
    rows = []
    for t in _week(21):
        stamp = pd.Timestamp(int(t), unit="ms").strftime("%Y-%m-%d %H:%M")
        rows.append((stamp, 100, 100.1, 99.9, 100, 10))
    report = _frame(rows)[1]
    assert report["friday_close"]["offset_hours"] == -1
    assert any(a["kind"] == "offset" for a in report["anomalies"])


def test_gaps_split_into_scheduled_and_outage():
    # Friday 22:00 UTC close -> Sunday 22:00 open (weekend), plus a 3h outage on Tuesday.
    times = np.concatenate([[ms("2024-01-05 21:58"), ms("2024-01-05 21:59")],   # last Friday bars
                            np.arange(ms("2024-01-07 22:00"), ms("2024-01-09 10:00") + MIN, MIN),
                            [ms("2024-01-09 13:00"), ms("2024-01-09 13:01")]]).astype("int64")
    summary = market.market_gaps(times, MIN)
    assert summary["scheduled"]["count"] == 1
    assert summary["outages"]["count"] == 1
    assert summary["outages"]["minutes"] == 179
    assert summary["outages"]["largest"][0]["from"] == ms("2024-01-09 10:00")
    assert importer._clean(pd.DataFrame({"time": times, "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0,
                                         "volume": 1.0}))[1]["market_gaps"] == summary
