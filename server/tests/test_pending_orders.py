"""EXT-5: pending limit/stop orders with calendar expiry (audit F05 and F09), fills without look-ahead."""
import numpy as np
import pytest

from app.aggregate import aggregate
from app.backtest import ENGINE_VERSION, run_backtest
from helpers import ms

MIN = 60_000
T0 = ms("2024-01-02 10:00")


def base_of(quads, start=T0, gaps=()):
    """M1 bars from `start`; `gaps` = [(after_index, minutes)] inserts calendar holes before that index."""
    times, t = [], start
    for i in range(len(quads)):
        for after, minutes in gaps:
            if after == i:
                t += minutes * MIN
        times.append(t)
        t += MIN
    arr = np.array(quads, dtype="float64")
    return {"time": np.array(times, dtype="int64"), "open": arr[:, 0], "high": arr[:, 1], "low": arr[:, 2],
            "close": arr[:, 3], "volume": np.ones(len(times))}


def flat(price, n):
    return [(price, price, price, price)] * n


def run(quads, place, config=None, gaps=(), timeframe="M1", start=T0):
    """`place(ctx)` is called once, on bar 0, unless it returns after the first call; extra on_bar via place."""
    base = base_of(quads, start, gaps)
    bars = aggregate(base, timeframe)
    return run_backtest(base, bars, place, {}, dict({"leverage": 0, "lots": 1.0}, **(config or {})), "XAUUSD", timeframe)


def once(call):
    state = {"done": False}

    def on_bar(ctx):
        if ctx.index == 0 and not state["done"]:
            state["done"] = True
            call(ctx)
    return on_bar


def order_of(result, n=0):
    return result["orders"][n]


# --- fills ---------------------------------------------------------------------------------------------------

def test_buy_limit_fills_at_its_price_inside_a_bar():
    quads = flat(100, 3) + [(100, 100, 98.5, 99.5)] + flat(100, 3)
    result = run(quads, once(lambda c: c.buy_limit(99, sl=98, tp=101, expires_minutes=60)))
    order = order_of(result)
    assert order["status"] == "filled" and order["fill_price"] == 99
    assert order["status_time"] == T0 + 3 * MIN


def test_orders_are_listed_with_kind_side_and_expiry():
    quads = flat(100, 3) + [(100, 100, 98.5, 99.5)]
    result = run(quads, once(lambda c: c.buy_limit(99, sl=98, expires_minutes=60)))
    order = order_of(result)
    assert (order["side"], order["kind"], order["price"]) == ("long", "limit", 99)
    assert order["placed_at"] == T0 + MIN and order["expires_at"] == T0 + MIN + 60 * MIN


def test_buy_limit_gap_down_fills_at_the_open_not_at_the_limit():
    quads = flat(100, 2) + [(98.5, 99.0, 98.0, 98.8)] + flat(99, 2)
    result = run(quads, once(lambda c: c.buy_limit(99, sl=97, tp=105, expires_minutes=60)))
    assert order_of(result)["fill_price"] == 98.5
    assert order_of(result)["status_time"] == T0 + 2 * MIN


def test_buy_stop_gap_up_fills_at_the_open_not_at_the_stop():
    quads = flat(100, 2) + [(102, 103, 101.5, 102.5)] + flat(102, 2)
    result = run(quads, once(lambda c: c.buy_stop(101, sl=99, tp=110, expires_minutes=60)))
    assert order_of(result)["fill_price"] == 102


def test_sell_limit_and_sell_stop_mirror_the_long_side():
    up = flat(100, 2) + [(100, 101.5, 100, 101)] + flat(101, 2)
    result = run(up, once(lambda c: c.sell_limit(101, sl=103, tp=95, expires_minutes=60)))
    assert order_of(result)["fill_price"] == 101
    gap = flat(100, 2) + [(98, 98.5, 97, 97.5)] + flat(98, 2)
    result = run(gap, once(lambda c: c.sell_stop(99, sl=101, tp=90, expires_minutes=60)))
    assert order_of(result)["fill_price"] == 98


def test_spread_is_paid_on_buys_and_the_limit_is_an_ask_level():
    quads = flat(100, 2) + [(100, 100, 98.9, 99.5)]
    cfg = {"spread": 0.2}
    # ask = bid + 0.2: the low of 98.9 means an ask of 99.1 > 99 -> not touched
    result = run(quads, once(lambda c: c.buy_limit(99, sl=97, expires_minutes=60)), cfg)
    assert order_of(result)["status"] == "open_at_end"
    quads = flat(100, 2) + [(100, 100, 98.7, 99.5)]
    result = run(quads, once(lambda c: c.buy_limit(99, sl=97, expires_minutes=60)), cfg)
    assert order_of(result)["status"] == "filled" and order_of(result)["fill_price"] == 99


# --- no look-ahead -------------------------------------------------------------------------------------------

def test_the_bar_that_places_the_order_cannot_fill_it():
    quads = [(100, 100, 98, 99)] + flat(100, 3)  # bar 0 touches 99 but the order exists only after it closed
    result = run(quads, once(lambda c: c.buy_limit(99, sl=97, expires_minutes=60)))
    assert order_of(result)["status"] == "open_at_end"


def test_fill_does_not_depend_on_data_after_the_fill():
    full = flat(100, 3) + [(100, 100, 98.5, 99.5)] + [(99, 120, 80, 100)] * 5
    short = full[:4]
    a = run(full, once(lambda c: c.buy_limit(99, sl=90, expires_minutes=600)))
    b = run(short, once(lambda c: c.buy_limit(99, sl=90, expires_minutes=600)))
    for key in ("status", "fill_price", "status_time"):
        assert order_of(a)[key] == order_of(b)[key]


def test_strategy_sees_the_pending_order_only_as_data():
    seen = []

    def on_bar(ctx):
        if ctx.index == 0:
            ctx.buy_limit(90, sl=80, expires_minutes=60)
        seen.append(ctx.pending)
    run(flat(100, 3), on_bar)
    assert seen[0] is None and seen[1]["price"] == 90 and seen[1]["kind"] == "limit"


# --- expiry (F09) --------------------------------------------------------------------------------------------

def test_expiry_boundary_minute_before_fills_and_the_boundary_minute_expires():
    # placed after bar 0 (decision T0+1m); expires_minutes=3 -> deadline T0+4m; bar at T0+3m still counts
    before = flat(100, 3) + [(100, 100, 98.5, 99.5)]
    result = run(before, once(lambda c: c.buy_limit(99, sl=97, expires_minutes=3)))
    assert order_of(result)["status"] == "filled"
    on_boundary = flat(100, 4) + [(100, 100, 98.5, 99.5)]
    result = run(on_boundary, once(lambda c: c.buy_limit(99, sl=97, expires_minutes=3)))
    order = order_of(result)
    assert order["status"] == "expired" and order["status_time"] == T0 + 4 * MIN
    assert order["fill_price"] is None and not result["trades"]


def test_absolute_expires_at():
    quads = flat(100, 5) + [(100, 100, 98.5, 99.5)]
    deadline = T0 + 5 * MIN
    result = run(quads, once(lambda c: c.buy_limit(99, sl=97, expires_at=deadline)))
    assert order_of(result)["status"] == "expired" and order_of(result)["expires_at"] == deadline
    result = run(quads, once(lambda c: c.buy_limit(99, sl=97, expires_at=deadline + MIN)))
    assert order_of(result)["status"] == "filled"


def test_calendar_expiry_ignores_missing_minutes_f09():
    # 180 calendar minutes; a 600 minute hole after bar 4 means the touch comes 600+ minutes later
    quads = flat(100, 5) + [(100, 100, 98.5, 99.5)] + flat(100, 3)
    gaps = [(5, 600)]
    result = run(quads, once(lambda c: c.buy_limit(99, sl=97, expires_minutes=180)), gaps=gaps)
    assert order_of(result)["status"] == "expired"
    assert order_of(result)["status_time"] == T0 + MIN + 180 * MIN  # recorded at the deadline, not at the next bar
    assert not result["trades"]


def test_expires_bars_is_calendar_time_of_whole_candles_not_a_count_of_available_bars():
    quads = flat(100, 5) + [(100, 100, 98.5, 99.5)]
    result = run(quads, once(lambda c: c.buy_limit(99, sl=97, expires_bars=3)), timeframe="M1", gaps=[(5, 60)])
    assert order_of(result)["status"] == "expired" and order_of(result)["expires_at"] == T0 + 4 * MIN


def test_expires_days_follows_the_new_york_close_winter_and_summer():
    # winter: 17:00 New York = 22:00 UTC. decision 14:01 UTC
    start = ms("2024-01-03 14:00")
    result = run(flat(100, 10), once(lambda c: c.buy_limit(99, sl=97, expires_days=1)), start=start)
    order = order_of(result)
    assert order["expires_at"] == ms("2024-01-03 22:00")
    # summer: 17:00 EDT = 21:00 UTC
    start = ms("2024-07-03 14:00")
    result = run(flat(100, 10), once(lambda c: c.buy_limit(99, sl=97, expires_days=1)), start=start)
    assert order_of(result)["expires_at"] == ms("2024-07-03 21:00")
    result = run(flat(100, 10), once(lambda c: c.buy_limit(99, sl=97, expires_days=2)), start=start)
    assert order_of(result)["expires_at"] == ms("2024-07-04 21:00")


def test_expires_days_after_the_close_rolls_to_the_next_day():
    start = ms("2024-01-03 22:30")  # after the 17:00 NY close: belongs to the next trading day
    result = run(flat(100, 5), once(lambda c: c.buy_limit(99, sl=97, expires_days=1)), start=start)
    assert order_of(result)["expires_at"] == ms("2024-01-04 22:00")


def test_the_earliest_of_several_expiries_wins():
    result = run(flat(100, 5), once(lambda c: c.buy_limit(99, sl=97, expires_minutes=30, expires_bars=2)))
    assert order_of(result)["expires_at"] == T0 + MIN + 2 * MIN


def test_an_order_without_expiry_is_refused():
    with pytest.raises(ValueError, match="expiry"):
        run(flat(100, 3), once(lambda c: c.buy_limit(99, sl=97)))
    with pytest.raises(ValueError, match="expiry"):
        run(flat(100, 3), once(lambda c: c.buy_limit(99, sl=97, expires_minutes=0)))


def test_stop_loss_on_the_wrong_side_of_the_price_is_refused():
    with pytest.raises(ValueError, match="sl"):
        run(flat(100, 3), once(lambda c: c.buy_limit(99, sl=100, expires_minutes=5)))
    with pytest.raises(ValueError, match="sl"):
        run(flat(100, 3), once(lambda c: c.sell_stop(99, sl=98, expires_minutes=5)))


# --- stop on the fill bar (F05) ------------------------------------------------------------------------------

def test_limit_filled_in_a_bar_that_also_reaches_the_stop_exits_at_the_stop_in_that_bar():
    quads = flat(100, 3) + [(100, 100.5, 98.9, 99.2)] + flat(100, 3)
    result = run(quads, once(lambda c: c.buy_limit(99.5, sl=99, tp=102, expires_minutes=60)))
    trade = result["trades"][0]
    assert trade["entry_time"] == trade["exit_time"] == T0 + 3 * MIN
    assert trade["reason"] == "sl" and trade["exit_price"] == 99
    assert trade["r_multiple"] == pytest.approx(-1.0)


def test_f05_holds_for_sells_too():
    quads = flat(100, 3) + [(100, 101.1, 99.8, 100.5)] + flat(100, 3)
    result = run(quads, once(lambda c: c.sell_limit(100.5, sl=101, tp=98, expires_minutes=60)))
    trade = result["trades"][0]
    assert trade["exit_time"] == T0 + 3 * MIN and trade["reason"] == "sl" and trade["r_multiple"] == pytest.approx(-1.0)


def test_target_is_not_credited_in_the_fill_bar_but_in_the_next():
    # fills at 99.5 and the same bar reaches 103: order of events unknown -> the target waits for the next bar
    quads = flat(100, 3) + [(100, 103, 99.4, 102)] + [(102, 103, 101.9, 102.5)] + flat(100, 2)
    result = run(quads, once(lambda c: c.buy_limit(99.5, sl=98, tp=102.5, expires_minutes=60)))
    trade = result["trades"][0]
    assert trade["entry_time"] == T0 + 3 * MIN and trade["exit_time"] == T0 + 4 * MIN and trade["reason"] == "tp"


def test_gap_fill_bar_uses_the_normal_open_rules_target_allowed():
    # opens through the limit at 98.5 and the bar reaches the target: the open is the first price, so the target counts
    quads = flat(100, 2) + [(98.5, 101.2, 98.4, 101)] + flat(100, 2)
    result = run(quads, once(lambda c: c.buy_limit(99, sl=97, tp=101, expires_minutes=60)))
    trade = result["trades"][0]
    assert trade["entry_price"] == 98.5 and trade["exit_time"] == T0 + 2 * MIN and trade["reason"] == "tp"


def test_stop_slippage_applies_to_stop_orders_not_to_limit_orders():
    cfg = {"slippage": 0.1}
    stop = run(flat(100, 2) + [(100, 101.5, 100, 101)] + flat(101, 2), once(lambda c: c.buy_stop(101, sl=99, expires_minutes=60)), cfg)
    limit = run(flat(100, 2) + [(100, 100, 98.5, 99.5)] + flat(99, 2), once(lambda c: c.buy_limit(99, sl=97, expires_minutes=60)), cfg)
    assert stop["trades"][0]["entry_price"] == pytest.approx(101.1)
    assert limit["trades"][0]["entry_price"] == pytest.approx(99)


# --- margin, stop-out and swap still apply to filled orders (PR-1A) --------------------------------------------

def test_margin_is_checked_when_the_order_fills():
    quads = flat(100, 2) + [(100, 100, 98.5, 99.5)] + flat(99, 2)
    cfg = {"capital": 1000, "leverage": 30, "contract_size": 100, "lots": 1.0}  # margin 330 per lot at 99 > ... lots=1 -> 330
    ok = run(quads, once(lambda c: c.buy_limit(99, sl=97, expires_minutes=60)), cfg)
    assert order_of(ok)["status"] == "filled"
    cfg = {"capital": 100, "leverage": 30, "contract_size": 100, "lots": 1.0}
    bad = run(quads, once(lambda c: c.buy_limit(99, sl=97, expires_minutes=60)), cfg)
    order = order_of(bad)
    assert order["status"] == "rejected" and order["reason"] == "insufficient_margin"
    assert not bad["trades"] and bad["skipped_orders"] == 1
    assert bad["fills_report"]["skipped"] == {"insufficient_margin": 1}


def test_risk_sizing_uses_the_fill_price_and_the_balance_at_the_fill():
    quads = flat(100, 2) + [(98.5, 99, 98.4, 98.8)] + flat(99, 2)  # gap fill at 98.5 -> stop distance 1.5
    cfg = {"capital": 10000, "risk_percent": 1.0, "contract_size": 100, "leverage": 0}
    result = run(quads, once(lambda c: c.buy_limit(99, sl=97, expires_minutes=60)), cfg)
    assert result["trades"][0]["lots"] == pytest.approx(0.66, abs=0.011)  # 100 / (1.5 * 100) = 0.666 -> 0.66


def test_stop_out_applies_to_a_filled_pending_order():
    quads = flat(100, 2) + [(100, 100, 98.5, 99.5)] + flat(99, 2) + [(99, 99, 40, 40)] + flat(40, 2)
    cfg = {"capital": 1000, "leverage": 1.2, "contract_size": 10, "lots": 1.0, "stop_out_level": 0.5}
    result = run(quads, once(lambda c: c.buy_limit(99, expires_minutes=60)), cfg)
    assert result["trades"][0]["reason"] == "stop_out" and len(result["stop_outs"]) == 1


def test_swap_is_booked_for_a_filled_pending_order_across_the_rollover():
    start = ms("2024-01-04 21:50")  # Thursday: the 17:00 NY rollover is at 22:00 UTC, one night
    quads = flat(100, 4) + [(100, 100, 98.5, 99.5)] + flat(99, 20)
    cfg = {"swap_long": -2.0, "lots": 1.0}
    result = run(quads, once(lambda c: c.buy_limit(99, expires_minutes=60)), cfg, start=start)
    assert order_of(result)["status"] == "filled"
    assert result["fills_report"]["swap"] == pytest.approx(-2.0)
    assert result["trades"][0]["swap"] == pytest.approx(-2.0)


# --- cancel / replace / end of data / compatibility -----------------------------------------------------------

def test_cancel_orders_records_a_cancellation():
    def on_bar(ctx):
        if ctx.index == 0:
            ctx.buy_limit(90, sl=80, expires_minutes=60)
        if ctx.index == 2:
            ctx.cancel_orders()
    result = run(flat(100, 5), on_bar)
    order = order_of(result)
    assert order["status"] == "cancelled" and order["reason"] == "cancelled" and order["status_time"] == T0 + 3 * MIN


def test_a_new_pending_order_replaces_the_old_one():
    def on_bar(ctx):
        if ctx.index == 0:
            ctx.buy_limit(90, sl=80, expires_minutes=60)
        if ctx.index == 1:
            ctx.buy_limit(91, sl=80, expires_minutes=60)
    result = run(flat(100, 5), on_bar)
    assert [o["status"] for o in result["orders"]] == ["cancelled", "open_at_end"]
    assert result["orders"][0]["reason"] == "replaced"


def test_summary_counts_every_outcome():
    result = run(flat(100, 5) + [(100, 100, 98.5, 99.5)], once(lambda c: c.buy_limit(99, sl=97, expires_minutes=2)))
    assert result["fills_report"]["orders"] == {"filled": 0, "expired": 1, "cancelled": 0, "rejected": 0, "open_at_end": 0}


def test_market_only_strategy_is_unchanged():
    quads = flat(100, 5)
    result = run(quads, once(lambda c: c.buy(sl=90)))
    assert result["engine_version"] == ENGINE_VERSION == "3"
    assert result["orders"] == []
    assert result["fills_report"]["orders"] == {"filled": 0, "expired": 0, "cancelled": 0, "rejected": 0, "open_at_end": 0}


def test_pending_order_filled_while_a_position_of_the_other_side_is_open_flips_it():
    def on_bar(ctx):
        if ctx.index == 0:
            ctx.buy()
            ctx.sell_stop(99, sl=102, expires_minutes=60)
    quads = flat(100, 2) + [(100, 100, 98.5, 99)] + flat(99, 2)
    result = run(quads, on_bar)
    assert order_of(result)["status"] == "filled"
    assert [t["reason"] for t in result["trades"]] == ["signal", "end"]


# --- API ------------------------------------------------------------------------------------------------------

SCRIPT = '''
PARAMS = {}


def on_bar(ctx):
    if ctx.index == 0:
        ctx.buy_limit(99, sl=97, expires_minutes=30)
'''


def test_script_orders_reach_the_run_result_and_the_json_export(client, dirs):
    from backtest_helpers import backtest, load, write
    write(dirs, "pending", SCRIPT)
    dataset = load(client, flat(100, 3) + [(100, 100, 98.5, 99.5)] + flat(100, 3))
    response = backtest(client, dataset, strategy="pending")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [o["status"] for o in body["orders"]] == ["filled"]
    assert body["fills_report"]["orders"]["filled"] == 1
    exported = client.get("/api/runs/%s/export.json" % body["id"])
    assert exported.status_code == 200 and exported.json()["orders"][0]["kind"] == "limit"
