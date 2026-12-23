"""P0: calendar and frozen manifest."""
import numpy as np
import pytest

from app.aggregate import aggregate
from app.paper import calendar, protocol
from paper_helpers import MIN, draft, ms, walk


@pytest.mark.parametrize("start", ["2027-03-12T00:00", "2027-03-28T00:00", "2027-11-05T00:00", "2027-01-10T22:00"])
def test_buckets_equal_the_chart_aggregation_across_dst(start):
    rows = walk(start, minutes=4 * 1440)
    base = {"time": np.array([r[0] for r in rows], dtype="int64")}
    for name in ("open", "high", "low", "close", "volume"):
        base[name] = np.ones(len(rows))
    for tf in ("M15", "H1", "H4"):
        candles = aggregate(base, tf, "America/New_York", 17)
        expected = sorted(set(zip(candles["time"].tolist(), candles["end"].tolist())))
        assert sorted({calendar.bucket(r[0], tf) for r in rows}) == expected, tf


def test_weekend_holiday_and_session_date():
    assert calendar.is_open(ms("2027-01-15T21:59"))          # Friday 16:59 New York
    assert not calendar.is_open(ms("2027-01-15T22:00"))      # Friday 17:00
    assert not calendar.is_open(ms("2027-01-17T21:59"))
    assert calendar.is_open(ms("2027-01-17T22:00"))          # Sunday 17:00
    assert calendar.session_date(ms("2027-01-17T22:00")) == "2027-01-18"
    assert not calendar.is_open(ms("2027-01-17T22:00"), ("2027-01-18",))
    # summer: the day turns at 21:00 UTC
    assert calendar.session_date(ms("2027-07-05T20:59")) == "2027-07-05"
    assert calendar.session_date(ms("2027-07-05T21:00")) == "2027-07-06"


def test_missing_minutes_counts_only_open_market():
    assert calendar.missing_minutes(ms("2027-01-12T10:00"), ms("2027-01-12T10:01")) == 0
    assert calendar.missing_minutes(ms("2027-01-12T10:00"), ms("2027-01-12T10:11")) == 10
    assert calendar.missing_minutes(ms("2027-01-15T21:59"), ms("2027-01-17T22:00")) == 0
    assert calendar.missing_minutes(ms("2027-01-12T10:00"), ms("2027-02-12T10:00"), limit=30) == 31


def test_rollover_nights_once_per_session_triple_wednesday():
    nights = calendar.rollovers(ms("2027-01-11T12:00"), ms("2027-01-18T12:00"))
    assert nights == [("2027-01-11", 1), ("2027-01-12", 1), ("2027-01-13", 3), ("2027-01-14", 1), ("2027-01-15", 1)]
    for a, b in (("2027-03-12T12:00", "2027-03-16T12:00"), ("2027-11-05T12:00", "2027-11-09T12:00")):
        assert [d for d, _ in calendar.rollovers(ms(a), ms(b))] == [a[:10], b[:8] + "%02d" % (int(b[8:10]) - 1)]


def test_protocol_id_is_the_sha_of_canonical_bytes():
    a = protocol.freeze(draft(), now_ms=ms("2027-01-01T00:00"))
    b = protocol.freeze(dict(reversed(list(draft().items()))), now_ms=ms("2027-01-02T00:00"))
    assert a["protocol_id"] == b["protocol_id"] and len(a["protocol_id"]) == 64
    assert a["protocol_id"] == protocol.digest(a["manifest"])
    assert a["mode"] == "prospective"
    assert protocol.freeze(draft(latency_ms=200), now_ms=0)["protocol_id"] != a["protocol_id"]
    assert a["manifest"]["build"]["code_sha256"] and a["manifest"]["calendar"]["tzdata"]


def test_window_that_already_began_is_only_exploration():
    assert protocol.freeze(draft(), now_ms=ms("2027-01-12T00:00"))["mode"] == "exploration"


@pytest.mark.parametrize("bad", [
    {"symbol": "XAUUSD"}, {"url": "http://example.invalid"}, {"feed": {"path": "/etc/passwd"}},
    {"account": {"currency": "JPY"}}, {"window": {"end_ms": 0}},
])
def test_manifest_is_strict(bad):
    with pytest.raises(ValueError):
        protocol.freeze(draft(**bad), now_ms=0)
