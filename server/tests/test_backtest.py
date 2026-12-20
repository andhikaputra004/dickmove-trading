import pytest

from backtest_helpers import SCRIPTED, backtest, flat, load, run, write
from helpers import ms


@pytest.fixture(autouse=True)
def scripted(dirs):
    write(dirs, "scripted", SCRIPTED)


def only_trade(result):
    assert len(result["trades"]) == 1, result["trades"]
    return result["trades"][0]


def test_market_orders_fill_at_the_next_open(client):
    ds = load(client, flat(10, 11, 12, 13, 14))
    trade = only_trade(run(client, ds, params={"enter_at": 0, "close_at": 2}))
    assert (trade["side"], trade["entry_time"], trade["entry_price"]) == ("long", ms("2024-01-02 10:01"), 11)
    assert (trade["exit_time"], trade["exit_price"], trade["reason"], trade["pnl"]) == (ms("2024-01-02 10:03"), 13, "signal", 2)


def test_open_position_is_closed_at_the_end_and_late_orders_are_dropped(client):
    ds = load(client, [(10, 10, 10, 10), (11, 15, 11, 14)])
    trade = only_trade(run(client, ds))
    assert (trade["reason"], trade["exit_price"]) == ("end", 14)
    assert run(client, ds, params={"enter_at": 1})["trades"] == []


def test_strategy_cannot_read_future_bars(client, dirs):
    write(dirs, "peek", '''
import numpy as np

def on_bar(ctx):
    for series in (ctx.times, ctx.opens, ctx.highs, ctx.lows, ctx.closes, ctx.volumes):
        assert len(series) == ctx.index + 1
        hidden = series if series.base is None else series.base
        assert not (np.nan_to_num(hidden[ctx.index + 1:]) != 0).any(), "future visible"
''')
    run(client, load(client, flat(10, 11, 12, 13)), strategy="peek")


def test_changing_later_data_does_not_change_earlier_results(client, dirs):
    write(dirs, "momentum", '''
def on_bar(ctx):
    if ctx.index and ctx.closes[-1] > ctx.closes[-2]:
        ctx.buy()
    elif ctx.index and ctx.closes[-1] < ctx.closes[-2]:
        ctx.close()
''')
    first = run(client, load(client, flat(10, 11, 10, 10, 12, 9, 9, 10)), strategy="momentum")
    other = run(client, load(client, flat(10, 11, 10, 10, 12, 50, 1, 70)), strategy="momentum")
    cut = ms("2024-01-02 10:04")
    closed = lambda result: [t for t in result["trades"] if t["exit_time"] <= cut]
    assert closed(first) and closed(first) == closed(other)
    assert [e for e in first["equity"] if e["timestamp"] <= cut] == [e for e in other["equity"] if e["timestamp"] <= cut]


def test_stop_wins_when_stop_and_target_are_hit_inside_one_base_bar(client):
    ds = load(client, [(10, 10, 10, 10), (10, 20, 5, 10)])
    trade = only_trade(run(client, ds, params={"sl": 8, "tp": 15}))
    assert (trade["reason"], trade["exit_price"]) == ("sl", 8)


def test_base_bars_decide_which_level_was_hit_first(client):
    # One M5 candle contains both levels; M1 shows the target came first.
    quads = [(10, 10, 10, 10)] * 5 + [(10, 10, 10, 10), (10, 16, 10, 12), (12, 12, 5, 6)]
    trade = only_trade(run(client, load(client, quads), timeframe="M5", params={"sl": 8, "tp": 15}))
    assert (trade["reason"], trade["exit_price"], trade["exit_time"]) == ("tp", 15, ms("2024-01-02 10:06"))


def test_gap_through_a_level_fills_at_the_open(client):
    ds = load(client, [(10, 10, 10, 10), (10, 10, 10, 10), (5, 6, 4, 5)])
    trade = only_trade(run(client, ds, params={"sl": 8}))
    assert (trade["reason"], trade["exit_price"]) == ("sl", 5)
    ds = load(client, [(10, 10, 10, 10), (10, 10, 10, 10), (20, 21, 19, 20)])
    trade = only_trade(run(client, ds, params={"tp": 15}))
    assert (trade["reason"], trade["exit_price"]) == ("tp", 20)


def test_short_stop_is_triggered_on_the_ask(client):
    # Bid high 11.8 + spread 0.5 reaches the stop at 12.
    ds = load(client, [(10, 10, 10, 10), (10, 11.8, 10, 11)])
    trade = only_trade(run(client, ds, params={"side": "sell", "sl": 12}, config={"spread": 0.5}))
    assert (trade["entry_price"], trade["exit_price"], trade["reason"]) == (10, 12, "sl")
    assert trade["pnl"] == pytest.approx(-2)


def test_spread_slippage_commission_and_contract_size(client):
    ds = load(client, flat(10, 11, 12, 13, 14))
    result = run(client, ds, params={"close_at": 2},
                 config={"spread": 0.5, "slippage": 0.1, "commission": 7, "contract_size": 100, "lots": 2})
    trade = only_trade(result)
    assert (trade["entry_price"], trade["exit_price"]) == (pytest.approx(11.6), pytest.approx(12.9))
    assert trade["pnl"] == pytest.approx(246)  # 1.3 * 2 * 100 - 14
    assert result["metrics"]["net_profit"] == pytest.approx(246)


def test_position_size_from_risk_per_trade(client):
    ds = load(client, flat(10, 11, 12, 8, 8))
    trade = only_trade(run(client, ds, params={"sl": 9}, config={"capital": 10000, "risk_percent": 1, "contract_size": 100}))
    assert trade["lots"] == 0.5  # risking 100 over 2.0 * 100 per lot
    assert trade["pnl"] == pytest.approx(-150)  # gapped to 8


def test_orders_that_cannot_be_sized_are_counted_as_skipped(client):
    ds = load(client, flat(10, 8, 8))
    result = run(client, ds, params={"sl": 9}, config={"risk_percent": 1})
    assert result["trades"] == [] and result["skipped_orders"] == 1


def test_metrics_equity_and_drawdown(client, dirs):
    write(dirs, "twice", '''
def on_bar(ctx):
    if ctx.index in (0, 3):
        ctx.buy()
    if ctx.index in (1, 4):
        ctx.close()
''')
    result = run(client, load(client, flat(10, 10, 16, 20, 20, 18)), strategy="twice")
    assert [t["pnl"] for t in result["trades"]] == [6, -2]
    metrics = result["metrics"]
    assert metrics["trades"] == 2
    assert metrics["net_profit"] == 4
    assert metrics["win_rate"] == 50
    assert metrics["profit_factor"] == 3
    assert metrics["expectancy"] == 2
    assert metrics["max_drawdown"] == 2
    assert metrics["max_drawdown_percent"] == pytest.approx(2 / 10006 * 100)
    assert [e["equity"] for e in result["equity"]] == [10000, 10000, 10006, 10006, 10006, 10004]
    assert result["equity"][-1]["drawdown"] == 2


def test_metrics_without_trades_or_without_losses(client):
    ds = load(client, flat(10, 11, 12, 13))
    empty = run(client, ds, params={"enter_at": 99})["metrics"]
    assert (empty["trades"], empty["net_profit"], empty["win_rate"], empty["profit_factor"], empty["expectancy"]) == (0, 0, None, None, None)
    winning = run(client, ds)["metrics"]
    assert winning["win_rate"] == 100 and winning["profit_factor"] is None


def test_backtest_can_be_limited_to_a_range(client):
    ds = load(client, flat(10, 11, 12, 13, 14, 15))
    trade = only_trade(run(client, ds, start=ms("2024-01-02 10:02"), end=ms("2024-01-02 10:04")))
    assert (trade["entry_price"], trade["exit_price"]) == (13, 14)


def test_runs_are_saved_with_parameters_and_can_be_reopened(client):
    ds = load(client, flat(10, 11, 12, 13))
    result = run(client, ds, params={"close_at": 2}, config={"spread": 0.5})
    listed = client.get("/api/backtests").json()
    assert [r["id"] for r in listed] == [result["id"]]
    assert listed[0]["params"]["close_at"] == 2 and listed[0]["config"]["spread"] == 0.5
    assert client.get("/api/backtests/%s" % result["id"]).json()["trades"] == result["trades"]
    assert client.delete("/api/backtests/%s" % result["id"]).status_code == 200
    assert client.get("/api/backtests").json() == []


def test_unknown_strategy_is_404(client):
    assert backtest(client, load(client, flat(1, 2)), strategy="nope").status_code == 404
    assert backtest(client, load(client, flat(1, 2)), strategy="../scripted").status_code == 404


def test_result_names_the_last_base_bar_of_the_range(client, dirs):
    write(dirs, "scripted", SCRIPTED)
    ds = load(client, flat(*range(10, 22)))
    whole = run(client, ds, timeframe="M5")
    assert whole["last"] - whole["start"] == 11 * 60_000
    part = run(client, ds, timeframe="M5", end=whole["start"] + 5 * 60_000)
    # `end` cuts the base minutes before aggregation (PR-1B): the last candle stops at the end minute itself
    assert part["last"] - part["start"] == 5 * 60_000
