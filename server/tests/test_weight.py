"""Orders sized by weight (notional / equity) and re-sized on the same side."""
import pytest

from backtest_helpers import load, run, write

WEIGHTED = '''
PARAMS = {"plan": "1:buy:1.0"}


def on_bar(ctx):
    for step in ctx.params["plan"].split(","):
        index, side, weight = step.split(":")
        if int(index) == ctx.index:
            if side == "close":
                ctx.close()
            else:
                getattr(ctx, side)(weight=float(weight))
'''


@pytest.fixture(autouse=True)
def weighted(dirs):
    write(dirs, "weighted", WEIGHTED)


def weighted_run(client, quads, plan, config=None):
    config = dict({"capital": 1000}, **(config or {}))
    return run(client, load(client, quads), strategy="weighted", params={"plan": plan}, config=config)


def test_a_weight_sizes_the_notional_against_the_equity(client):
    quads = [(10, 10, 10, 10)] * 2 + [(10, 10, 10, 10), (10, 12, 10, 12)]
    trade, = weighted_run(client, quads, "0:buy:2.0")["trades"]
    # 2 x 1000 / (10 x contract 1) = 200 lots
    assert (trade["lots"], trade["entry_price"], trade["pnl"]) == (200, 10, 400)


def test_a_new_weight_on_the_same_side_resizes_at_the_next_open(client):
    quads = [(10, 10, 10, 10), (10, 10, 10, 10), (10, 20, 10, 20), (20, 20, 20, 20), (20, 20, 20, 20)]
    # 100 lots from 10 to 20 = +1000; equity 2000 -> 0.5 x 2000 / 20 = 50 lots: only the 50 lots that go are closed
    first, second = weighted_run(client, quads, "0:buy:1.0,2:buy:0.5")["trades"]
    assert (first["lots"], first["exit_price"], first["reason"], first["pnl"]) == (50, 20, "resize", 500)
    assert (second["lots"], second["entry_price"], second["reason"]) == (50, 10, "end")


def test_the_same_size_keeps_the_position(client):
    quads = [(10, 10, 10, 10)] * 5
    trade, = weighted_run(client, quads, "0:buy:1.0,2:buy:1.0")["trades"]
    assert (trade["lots"], trade["reason"]) == (100, "end")


def test_a_weight_reverses_and_a_zero_size_is_skipped(client):
    quads = [(10, 10, 10, 10)] * 5
    result = weighted_run(client, quads, "0:buy:1.0,2:sell:0.00001")
    trade, = result["trades"]
    assert (trade["side"], trade["reason"]) == ("long", "signal")
    assert result["skipped_orders"] == 1
