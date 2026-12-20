"""EXT-13: ctx.tf("H4"/"D1"/"W1") shows only HTF candles that were fully closed when the active bar closed."""
import numpy as np
import pytest

from app.aggregate import TIMEFRAMES, aggregate
from app.backtest import ENGINE_VERSION, run_backtest
from helpers import candles, csv, ms, upload

MIN = 60_000


def m1(start, stop, seed=1, gaps=()):
    """M1 bars [start, stop) in UTC, skipping minutes inside any (from, to) in `gaps` (to excluded)."""
    t0, t1 = ms(start), ms(stop)
    times = np.arange(t0, t1, MIN, dtype="int64")
    for lo, hi in gaps:
        times = times[(times < ms(lo)) | (times >= ms(hi))]
    rng = np.random.default_rng(seed)
    close = 100 + np.cumsum(rng.normal(0, 0.3, len(times)))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + rng.random(len(times)) * 0.2
    low = np.minimum(open_, close) - rng.random(len(times)) * 0.2
    return {"time": times, "open": open_, "high": high, "low": low, "close": close, "volume": np.ones(len(times))}


def snapshots(base, timeframe, names=("H4", "D1", "W1"), until=None):
    """Run a recorder strategy; returns one dict per strategy bar: its time and what ctx.tf(name) showed."""
    bars = aggregate(base, timeframe)
    seen = []

    def on_bar(ctx):
        row = {"bar": int(ctx.times[-1])}
        for name in names:
            view = ctx.tf(name)
            row[name] = (len(view), view.times.tolist(), view.opens.tolist(), view.highs.tolist(),
                         view.lows.tolist(), view.closes.tolist(), view.volumes.tolist())
        seen.append(row)

    run_backtest(base, bars, on_bar, {}, {}, "XAUUSD", timeframe)
    return seen, bars


def row_at(seen, text):
    return next(r for r in seen if r["bar"] == ms(text))


def last_time(row, name):
    times = row[name][1]
    return times[-1] if times else None


# --- aggregation: W1 and candle ends ------------------------------------------------------------------------

def test_w1_is_anchored_to_sunday_17_new_york_winter():
    # January: 17:00 New York = 22:00 UTC. 2024-01-07 is a Sunday.
    base = m1("2024-01-05 20:00", "2024-01-05 22:00")  # Friday, ends right at the 17:00 NY close
    base2 = m1("2024-01-07 22:00", "2024-01-07 23:00")
    both = {k: np.concatenate([base[k], base2[k]]) for k in base}
    weekly = aggregate(both, "W1")
    assert weekly["time"].tolist() == [ms("2023-12-31 22:00"), ms("2024-01-07 22:00")]
    assert weekly["end"].tolist() == [ms("2024-01-07 22:00"), ms("2024-01-14 22:00")]


def test_w1_boundary_minute_before_and_after_sunday_open():
    one = {"time": np.array([ms("2024-01-07 21:59"), ms("2024-01-07 22:00")], dtype="int64")}
    for field in ("open", "high", "low", "close", "volume"):
        one[field] = np.array([1.0, 2.0])
    weekly = aggregate(one, "W1")
    assert weekly["time"].tolist() == [ms("2023-12-31 22:00"), ms("2024-01-07 22:00")]
    assert weekly["close"].tolist() == [1.0, 2.0]


def test_w1_follows_summer_time():
    # 2024-03-10 is the US DST switch: from then on 17:00 New York = 21:00 UTC.
    base = {"time": np.array([ms("2024-03-10 20:59"), ms("2024-03-10 21:00"), ms("2024-03-15 20:59")], dtype="int64")}
    for field in ("open", "high", "low", "close", "volume"):
        base[field] = np.array([1.0, 2.0, 3.0])
    weekly = aggregate(base, "W1")
    assert weekly["time"].tolist() == [ms("2024-03-03 22:00"), ms("2024-03-10 21:00")]
    assert weekly["end"].tolist() == [ms("2024-03-10 21:00"), ms("2024-03-17 21:00")]
    assert weekly["close"].tolist() == [1.0, 3.0]


def test_h4_and_d1_end_follow_the_next_boundary():
    base = m1("2024-01-02 17:00", "2024-01-03 03:00")
    assert aggregate(base, "H4")["end"].tolist() == [ms("2024-01-02 18:00"), ms("2024-01-02 22:00"),
                                                         ms("2024-01-03 02:00"), ms("2024-01-03 06:00")]
    assert aggregate(base, "D1")["end"].tolist() == [ms("2024-01-02 22:00"), ms("2024-01-03 22:00")]
    assert aggregate(base, "M15")["end"][0] == ms("2024-01-02 17:15")


def test_week_open_label_is_the_sunday_even_without_sunday_data():
    base = m1("2024-01-09 10:00", "2024-01-09 11:00")  # a Tuesday
    assert aggregate(base, "W1")["time"].tolist() == [ms("2024-01-07 22:00")]
    assert "W1" in TIMEFRAMES


# --- ctx.tf: closing boundaries -----------------------------------------------------------------------------

def test_d1_is_visible_only_once_the_active_bar_closes_at_or_after_the_ny_close():
    base = m1("2024-01-01 22:00", "2024-01-04 00:00")
    seen, _ = snapshots(base, "M15", names=("D1",))
    day1 = ms("2024-01-01 22:00")  # candle closes 2024-01-02 22:00
    # M15 bar 21:30 closes at 21:45: the D1 candle is still open.
    assert last_time(row_at(seen, "2024-01-02 21:30"), "D1") is None
    # M15 bar 21:45 closes at exactly 22:00 together with the D1 candle: it is complete now.
    assert last_time(row_at(seen, "2024-01-02 21:45"), "D1") == day1
    # The first bar of the next day still sees only that candle (the new one is running).
    assert last_time(row_at(seen, "2024-01-02 22:00"), "D1") == day1
    row = row_at(seen, "2024-01-02 21:45")
    first, last = ms("2024-01-01 22:00"), ms("2024-01-02 21:59")
    window = (base["time"] >= first) & (base["time"] <= last)
    assert row["D1"][3][0] == pytest.approx(base["high"][window].max())
    assert row["D1"][4][0] == pytest.approx(base["low"][window].min())
    assert row["D1"][5][0] == pytest.approx(base["close"][window][-1])
    assert row["D1"][6][0] == window.sum()


def test_h4_boundary_minute_before_and_after():
    base = m1("2024-01-02 14:00", "2024-01-03 06:00")
    seen, _ = snapshots(base, "M5", names=("H4",))
    # H4 [18:00, 22:00) closes 22:00: M5 bar 21:50 closes at 21:55 (open), 21:55 at 22:00 (closed).
    assert last_time(row_at(seen, "2024-01-02 21:50"), "H4") == ms("2024-01-02 14:00")
    assert last_time(row_at(seen, "2024-01-02 21:55"), "H4") == ms("2024-01-02 18:00")
    assert last_time(row_at(seen, "2024-01-02 22:00"), "H4") == ms("2024-01-02 18:00")
    assert last_time(row_at(seen, "2024-01-03 01:55"), "H4") == ms("2024-01-02 22:00")


def test_h4_boundary_after_summer_time_switch():
    # July: 17:00 New York = 21:00 UTC, so H4 candles open at 17:00, 21:00, 01:00 UTC.
    base = m1("2024-07-02 13:00", "2024-07-03 03:00")
    seen, _ = snapshots(base, "M15", names=("H4",))
    assert last_time(row_at(seen, "2024-07-02 20:30"), "H4") == ms("2024-07-02 13:00")
    assert last_time(row_at(seen, "2024-07-02 20:45"), "H4") == ms("2024-07-02 17:00")


def test_w1_friday_close_is_not_visible_until_the_week_really_ends():
    # Friday 2024-01-12 ends 21:59 UTC (16:59 NY); the market is shut until Sunday 22:00 UTC.
    base = m1("2024-01-07 22:00", "2024-01-14 23:00", gaps=(("2024-01-12 22:00", "2024-01-14 22:00"),))
    seen, _ = snapshots(base, "H1", names=("D1", "W1"))
    week = ms("2024-01-07 22:00")
    # Friday's last H1 bar (21:00-22:00, NY 16:00-17:00) closes at the NY close: D1 is complete, W1 is not.
    friday = row_at(seen, "2024-01-12 21:00")
    assert last_time(friday, "D1") == ms("2024-01-11 22:00")
    assert last_time(friday, "W1") is None
    # First bar of the new week (Sunday 22:00 UTC): the old week is closed and visible, the new one is not.
    sunday = row_at(seen, "2024-01-14 22:00")
    assert last_time(sunday, "W1") == week
    assert len(sunday["W1"][1]) == 1
    # W1 high/low cover Sunday evening to Friday close and nothing else.
    window = (base["time"] >= week) & (base["time"] < ms("2024-01-14 22:00"))
    assert sunday["W1"][3][0] == pytest.approx(base["high"][window].max())
    assert sunday["W1"][5][0] == pytest.approx(base["close"][window][-1])
    # Bars in the middle of the week never see the running week.
    assert last_time(row_at(seen, "2024-01-10 12:00"), "W1") is None


def test_friday_d1_candle_belongs_to_its_own_trading_day_and_sunday_opens_a_new_one():
    base = m1("2024-01-11 22:00", "2024-01-14 23:00", gaps=(("2024-01-12 22:00", "2024-01-14 22:00"),))
    seen, _ = snapshots(base, "H1", names=("D1",))
    sunday = row_at(seen, "2024-01-14 22:00")
    assert sunday["D1"][1] == [ms("2024-01-11 22:00")]  # the Friday candle only; Sunday's is running


def test_equal_timeframe_returns_the_candles_closed_so_far_including_the_active_one():
    base = m1("2024-01-02 10:00", "2024-01-02 12:00")
    seen, bars = snapshots(base, "M15", names=("M15",))
    row = row_at(seen, "2024-01-02 10:30")
    assert row["M15"][1][-1] == ms("2024-01-02 10:30") and len(row["M15"][1]) == 3


# --- ctx.tf: no look-ahead ----------------------------------------------------------------------------------

def test_changing_future_data_never_changes_what_ctx_tf_shows():
    base = m1("2024-01-07 22:00", "2024-01-31 00:00", seed=5, gaps=(("2024-01-12 22:00", "2024-01-14 22:00"),
                                                                    ("2024-01-19 22:00", "2024-01-21 22:00")))
    cut = ms("2024-01-17 09:00")
    other = {k: v.copy() for k, v in base.items()}
    future = other["time"] > cut
    for field in ("open", "high", "low", "close"):
        other[field][future] = other[field][future] * 3 + 50  # wild, including in the running HTF candles
    other["volume"][future] = 999
    a, bars_a = snapshots(base, "M15")
    b, bars_b = snapshots(other, "M15")
    checked = 0
    for ra, rb in zip(a, b):
        if ra["bar"] + 15 * MIN <= cut:  # the bar closed before the first changed minute
            assert ra == rb
            checked += 1
    assert checked > 500
    # Sanity: after the change the numbers do differ, so the comparison is meaningful.
    assert any(ra != rb for ra, rb in zip(a, b))


def test_dropping_all_future_data_gives_the_same_view():
    base = m1("2024-01-07 22:00", "2024-01-20 00:00", seed=9, gaps=(("2024-01-12 22:00", "2024-01-14 22:00"),))
    cut = ms("2024-01-16 12:00")
    keep = base["time"] <= cut
    short = {k: v[keep] for k, v in base.items()}
    a, _ = snapshots(base, "H1")
    b, _ = snapshots(short, "H1")
    by_bar = {r["bar"]: r for r in a}
    for rb in b[:-1]:  # the last bar of the short run may sit in a candle cut in half
        assert rb == by_bar[rb["bar"]]


def test_views_are_read_only_and_copy_free_of_engine_state():
    base = m1("2024-01-02 10:00", "2024-01-03 23:00")
    bars = aggregate(base, "M15")
    problems = []

    def on_bar(ctx):
        view = ctx.tf("H1")
        if len(view):
            with pytest.raises(ValueError):
                view.closes[0] = 1.0
            with pytest.raises(ValueError):
                view.closes.flags.writeable = True
            problems.append(len(view))

    run_backtest(base, bars, on_bar, {}, {}, "XAUUSD", "M15")
    assert problems and problems == sorted(problems)


def test_unknown_or_lower_timeframe_is_refused():
    base = m1("2024-01-02 10:00", "2024-01-02 12:00")
    bars = aggregate(base, "M15")
    with pytest.raises(ValueError, match="X9"):
        run_backtest(base, bars, lambda ctx: ctx.tf("X9"), {}, {}, "XAUUSD", "M15")
    with pytest.raises(ValueError, match="lebih rendah"):
        run_backtest(base, bars, lambda ctx: ctx.tf("M5"), {}, {}, "XAUUSD", "M15")


def test_strategy_without_tf_is_unchanged_and_engine_version_stays():
    base = m1("2024-01-02 10:00", "2024-01-02 12:00")
    bars = aggregate(base, "M15")
    result = run_backtest(base, bars, lambda ctx: None, {}, {}, "XAUUSD", "M15")
    assert result["engine_version"] == ENGINE_VERSION == "3"


# --- API ----------------------------------------------------------------------------------------------------

MTF = '''
PARAMS = {}


def on_bar(ctx):
    d1 = ctx.tf("D1")
    if len(d1) and ctx.index % 50 == 0:
        ctx.warn("d1=%d last=%d" % (len(d1), d1.times[-1]))
'''


def rows(start, stop):
    base = m1(start, stop)
    stamps = [__import__("datetime").datetime.utcfromtimestamp(t / 1000).strftime("%Y-%m-%d %H:%M") for t in base["time"]]
    return [(s, o, h, l, c, 1) for s, o, h, l, c in zip(stamps, base["open"], base["high"], base["low"], base["close"])]


def test_backtest_endpoint_runs_a_strategy_that_uses_ctx_tf(client, dirs):
    (dirs / "strategies" / "mtf.py").write_text(MTF)
    ds = upload(client, csv(rows("2024-01-07 22:00", "2024-01-11 00:00"))).json()["id"]
    body = {"dataset_id": ds, "strategy": "mtf", "timeframe": "M15", "params": {}, "config": {}}
    response = client.post("/api/backtests", json=body)
    assert response.status_code == 200, response.text
    notes = response.json()["warnings"]
    assert notes and all(n.startswith("d1=") for n in notes)


def test_weekly_candles_and_weekly_backtest_through_the_api(client, dirs):
    ds = upload(client, csv(rows("2024-01-07 22:00", "2024-01-21 00:00"))).json()["id"]
    weekly = candles(client, ds, timeframe="W1")
    assert [c["timestamp"] for c in weekly] == [ms("2024-01-07 22:00"), ms("2024-01-14 22:00")]
    (dirs / "strategies" / "noop.py").write_text("PARAMS = {}\n\ndef on_bar(ctx):\n    pass\n")
    body = {"dataset_id": ds, "strategy": "noop", "timeframe": "W1", "params": {}, "config": {}}
    assert client.post("/api/backtests", json=body).status_code == 200


def test_check_endpoint_flags_hand_rolled_higher_timeframe_access(client):
    source = '''
import pandas as pd


def on_bar(ctx):
    daily = pd.Series(ctx.closes).resample("1D").last()
    ctx.tf("X9")
    ctx.tf(name)
    ctx.tf("D1")
    pd.read_parquet("/x.parquet")
'''
    result = client.post("/api/strategies/check", json={"source": source}).json()
    codes = {w["code"] for w in result["warnings"]}
    assert {"manual_htf", "tf_unknown", "external_data"} <= codes
    clean = client.post("/api/strategies/check", json={"source": 'def on_bar(ctx):\n    ctx.tf("D1")\n'}).json()
    assert clean["warnings"] == []
