"""Moving stops, targets in R, risk per order, yearly metrics and the train/test split."""
import pytest

from backtest_helpers import load, run, write
from helpers import csv, ms, upload

MANAGED = '''
PARAMS = {"side": "buy", "sl": 5.0, "target_r": 0.0, "risk": 0.0, "stop_at": -1, "new_stop": 0.0}


def on_bar(ctx):
    p = ctx.params
    if ctx.index == 0:
        getattr(ctx, p["side"])(sl=p["sl"], target_r=p["target_r"] or None, risk=p["risk"] or None)
    if ctx.index == p["stop_at"]:
        ctx.move_stop(p["new_stop"])
    if ctx.index == 1:
        ctx.warn("cek %s %s" % (ctx.symbol, ctx.timeframe))
'''


@pytest.fixture(autouse=True)
def managed(dirs):
    write(dirs, "managed", MANAGED)


def managed_run(client, quads, config=None, **params):
    return run(client, load(client, quads), strategy="managed", params=params, config=config or {})


def test_a_moved_stop_applies_from_the_next_candle_and_is_recorded(client):
    #            fill at 10        low 9.5: stop still 5     low 9: moved stop 10 is hit
    quads = [(10, 10, 10, 10), (10, 11, 10, 11), (11, 12, 9.5, 11), (11, 11, 9, 9), (9, 9, 9, 9)]
    result = managed_run(client, quads, stop_at=2, new_stop=10.0)
    trade, = result["trades"]
    assert (trade["initial_sl"], trade["sl"], trade["exit_price"], trade["reason"]) == (5, 10, 10, "trail")
    assert trade["stops"] == [[ms("2024-01-02 10:02"), 10]]
    assert trade["r_multiple"] == 0
    assert result["warnings"] == ["cek XAUUSD M1"]


def test_a_stop_moved_inside_the_same_candle_waits_for_the_next(client):
    quads = [(10, 10, 10, 10), (10, 11, 10, 11), (11, 12, 9, 11), (11, 12, 11, 12)]
    trade, = managed_run(client, quads, stop_at=2, new_stop=10.0)["trades"]
    assert trade["reason"] == "end"


def test_a_target_in_r_is_measured_from_the_fill_price(client):
    # long fills at the ask 10 + 1 = 11; 1R = 11 - 5 = 6, so the target is 17
    quads = [(10, 10, 10, 10), (10, 10, 10, 10), (10, 16, 10, 16), (16, 17, 16, 17), (17, 17, 17, 17)]
    trade, = managed_run(client, quads, config={"spread": 1}, target_r=1.0)["trades"]
    assert (trade["entry_price"], trade["tp"], trade["exit_price"], trade["reason"], trade["r_multiple"]) == (11, 17, 17, "tp", 1)


def test_a_short_target_in_r_lies_below(client):
    quads = [(10, 10, 10, 10), (10, 10, 10, 10), (10, 10, 4, 4), (4, 4, 4, 4)]
    trade, = managed_run(client, quads, side="sell", sl=13.0, target_r=2.0)["trades"]
    assert (trade["tp"], trade["exit_price"], trade["r_multiple"]) == (4, 4, 2)


def test_risk_given_with_the_order_sizes_the_position(client):
    quads = [(10, 10, 10, 10), (10, 10, 10, 10), (10, 10, 10, 10)]
    config = {"capital": 10000, "contract_size": 1, "risk_percent": 0, "lots": 3}
    assert managed_run(client, quads, config=config, risk=1.0)["trades"][0]["lots"] == 20
    assert managed_run(client, quads, config=config)["trades"][0]["lots"] == 3


def daily(rows):
    return csv([(day + " 00:00", p, p, p, p, 1) for day, p in rows])


def test_return_cagr_and_yearly_returns(client):
    rows = [("2023-01-02", 100), ("2023-01-03", 100), ("2023-12-29", 200), ("2024-12-31", 150)]
    ds = upload(client, daily(rows)).json()["id"]
    config = {"capital": 1000, "lots": 1, "contract_size": 1}
    metrics = run(client, ds, strategy="managed", timeframe="D1", day_tz="UTC", day_hour=0,
                  params={"sl": 0.0}, config=config)["metrics"]
    assert metrics["total_return_percent"] == pytest.approx(5)
    years = (ms("2024-12-31 00:00") - ms("2023-01-02 00:00")) / (365.25 * 86400_000)
    assert metrics["cagr"] == pytest.approx((1.05 ** (1 / years) - 1) * 100)
    assert metrics["return_to_drawdown"] == pytest.approx(5 / (50 / 1100 * 100))
    assert [(y["year"], round(y["return_percent"], 4)) for y in metrics["yearly"]] == [(2023, 10), (2024, round(-50 / 1100 * 100, 4))]


def test_cagr_is_left_out_for_less_than_a_month(client):
    metrics = managed_run(client, [(10, 10, 10, 10)] * 3)["metrics"]
    assert metrics["cagr"] is None


def test_train_and_test_parts_split_the_range_by_candles(client):
    ds = load(client, [(10, 10, 10, 10)] * 10)
    train = run(client, ds, strategy="managed", part="train")
    test = run(client, ds, strategy="managed", part="test")
    assert (train["candles"], train["start"], train["part"]) == (7, ms("2024-01-02 10:00"), "train")
    assert (test["candles"], test["start"], test["part"]) == (3, ms("2024-01-02 10:07"), "test")
    half = run(client, ds, strategy="managed", part="test", split=0.5, start=ms("2024-01-02 10:02"))
    assert (half["candles"], half["start"]) == (4, ms("2024-01-02 10:06"))
