"""P1: the local virtual broker, one M1 bid/ask bar at a time. Hand-computed oracles."""
import pytest

from app.paper import broker, protocol
from paper_helpers import MIN, bar, draft, ms

T = ms("2027-01-12T12:00")


def cfg(**over):
    return protocol.freeze(draft(**over), now_ms=0)["manifest"]


def arm(**over):
    return broker.Arm("control", cfg(**over))


def order(a, **kw):
    base = dict(order_id="s:C:entry", setup="s", kind="market", side=1, units=1000, price=None, sl=109_800,
                target_r=1.0, tp=None, decision_at=T, eligible_at=T + 100, expires_at=None)
    base.update(kw)
    return a.submit(base)


def kinds(events):
    return [e["kind"] for e in events]


def test_market_fills_first_bar_at_or_after_eligible_at_ask_plus_slip():
    a = arm()
    order(a)
    assert kinds(a.on_bar(bar(T, 110_000))) == []  # opened before the order could be eligible
    events = a.on_bar(bar(T + MIN, 110_060))
    fill = next(e for e in events if e["kind"] == "fill")
    assert fill["price"] == 110_060 + 12 + 1
    assert a.position["tp"] == fill["price"] + (fill["price"] - 109_800)
    assert a.cash == 10_000_000_000 - 50_000  # commission of 1000 units, one side


def test_take_profit_needs_trade_through_and_books_the_hand_computed_net():
    a = arm(costs={"slippage_ticks": 1})
    order(a, sl=109_889, eligible_at=T)
    a.on_bar(bar(T, 110_126))  # fill 110139, R 250, TP 110389
    assert a.position["tp"] == 110_389
    assert kinds(a.on_bar(bar(T + MIN, 110_200, 110_389, 110_190, 110_200))) == []  # only touched
    events = a.on_bar(bar(T + 2 * MIN, 110_300, 110_391, 110_300, 110_380))
    exit_ = next(e for e in events if e["kind"] == "exit")
    assert (exit_["price"], exit_["reason"], exit_["gross"]) == (110_389, "tp", 2_500_000)
    assert a.cash - 10_000_000_000 == 2_500_000 - 100_000  # USD 2.40, spread already inside the fills


def test_gap_through_a_stop_fills_at_the_open_long_and_short():
    for side, sl, price, expected in ((1, 109_800, 109_500, 109_499), (-1, 110_200, 110_500, 110_500 + 12 + 1)):
        a = arm()
        order(a, side=side, sl=sl, eligible_at=T)
        a.on_bar(bar(T, 110_000))
        events = a.on_bar(bar(T + MIN, price))
        assert next(e for e in events if e["kind"] == "exit")["price"] == expected
        assert a.position is None


def test_both_levels_in_one_bar_take_the_stop_and_report_the_other_outcome():
    a = arm()
    order(a, eligible_at=T)
    a.on_bar(bar(T, 110_000))  # fill 110013, TP 110226
    events = a.on_bar(bar(T + MIN, 110_000, 110_400, 109_700, 110_000))
    exit_ = next(e for e in events if e["kind"] == "exit")
    assert exit_["reason"] == "sl" and exit_["ambiguous"] and exit_["tp_first_price"] == 110_226


@pytest.mark.parametrize("kind,price,bars,fill", [
    # buy limit: the ask must trade one tick through, fill at the limit
    ("limit", 110_000, [(110_000, 110_000, 109_988, 110_000), (110_000, 110_000, 109_987, 110_000)], 110_000),
    # buy stop: triggered by the ask, gap fills at the open ask plus slip
    ("stop", 110_100, [(110_000, 110_087, 110_000, 110_000), (110_200, 110_200, 110_200, 110_200)], 110_213),
])
def test_pending_orders(kind, price, bars, fill):
    a = arm()
    order(a, kind=kind, price=price, sl=109_700, eligible_at=T)
    assert kinds(a.on_bar(bar(T, *bars[0]))) == []
    events = a.on_bar(bar(T + MIN, *bars[1]))
    assert next(e for e in events if e["kind"] == "fill")["price"] == fill


def test_entry_is_cancelled_with_a_reason():
    for over, spread, kw, reason in (({}, 12, {"sl": 110_050}, "breached_sl"),
                                     ({}, 80, {}, "spread"),
                                     ({}, 12, {"units": 200_000}, "size"),
                                     ({"account": {"capital": 1, "units": 100_000}}, 12, {"units": 100_000}, "margin"),
                                     ({}, 12, {"expires_at": T}, "expired")):
        a = arm(**over)
        order(a, eligible_at=T, **kw)
        when = T + MIN if reason == "expired" else T
        events = a.on_bar(bar(when, 110_000, spread=spread))
        assert events == [dict(events[0], kind="order_cancelled", reason=reason)] and a.position is None


def test_swap_once_per_night_and_triple_on_wednesday():
    a = arm(costs={"swap_long_micro_per_1000": -70_000})
    order(a, eligible_at=T, sl=90_000, target_r=None)
    a.on_bar(bar(T, 110_000))
    events = a.on_bar(bar(ms("2027-01-14T12:00"), 110_000))  # Tuesday and Wednesday nights
    swaps = [(e["date"], e["amount"]) for e in events if e.get("component") == "swap"]
    assert swaps == [("2027-01-12", -70_000), ("2027-01-13", -210_000)]
    assert len({e["posting_id"] for e in events if e["kind"] == "posting"}) == 2


def test_eur_account_converts_profit_on_the_ask_and_loss_on_the_bid():
    a = arm(account={"currency": "EUR"}, costs={"slippage_ticks": 0})
    order(a, eligible_at=T, sl=109_000, target_r=None)
    a.on_bar(bar(T, 110_000))  # long at 110012
    a.exit_intent("time", T)
    events = a.on_bar(bar(T + MIN, 110_112))
    gross = next(e for e in events if e["kind"] == "exit")["gross"]
    assert gross == round(100 * 1000 * 10 * 100_000 / (110_112 + 12))  # USD 1.00 bought back at the ask
    assert broker.to_account(-1_000_000, "EUR", 110_000, 110_012) == -round(1_000_000 * 100_000 / 110_000)


def test_stop_out_is_forced_and_posted():
    a = arm(account={"capital": 40, "units": 1000, "leverage": 30, "stop_out_percent": 100})
    order(a, eligible_at=T, sl=100_000, target_r=None)
    a.on_bar(bar(T, 110_000))
    events = a.on_bar(bar(T + MIN, 110_000, 110_000, 105_000, 110_000))
    assert next(e for e in events if e["kind"] == "exit")["reason"] == "stop_out"
    assert a.cash == 40_000_000 + sum(e["amount"] for e in [*events] if e["kind"] == "posting") - 50_000


def test_state_round_trips():
    a = arm()
    order(a, eligible_at=T)
    a.on_bar(bar(T, 110_000))
    other = arm()
    other.load(a.dump())
    assert other.dump() == a.dump() and other.equity == a.equity
