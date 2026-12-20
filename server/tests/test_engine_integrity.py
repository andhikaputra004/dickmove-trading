"""PR-1A: margin, stop-out, FX conversion, daily swap, delta resize and SL validation (engine v3)."""
import numpy as np
import pytest

from app import backtest as bt
from app import instruments
from app.backtest import run_backtest
from helpers import ms

MIN = 60_000


def make(rows, start="2024-01-02 10:00", step=MIN, times=None):
    """rows of (open, high, low, close) -> (base, bars) with one candle per base bar."""
    t0 = ms(start)
    count = len(rows)
    times = np.array(times if times is not None else [t0 + i * step for i in range(count)], dtype="int64")
    cols = list(zip(*rows))
    base = {"time": times, "open": np.array(cols[0], float), "high": np.array(cols[1], float),
            "low": np.array(cols[2], float), "close": np.array(cols[3], float), "volume": np.ones(count)}
    return base, dict(base, first=np.arange(count))


def flat(*prices):
    return [(p, p, p, p) for p in prices]


def go(rows, plan, config=None, symbol="", **kw):
    """plan: {candle index: (method, kwargs)}"""
    base, bars = make(rows, times=kw.pop("times", None))

    def on_bar(ctx):
        step = plan.get(ctx.index)
        if step:
            method, args = step
            getattr(ctx, method)(**args)

    return run_backtest(base, bars, on_bar, {}, config or {}, symbol, "M1", **kw)


# --- instruments ---------------------------------------------------------------------------------------------

def test_instrument_specs():
    assert instruments.pip_size("EURUSD") == 0.0001 and instruments.pip_size("GBPJPY") == 0.01
    assert instruments.contract_size("EURUSD") == 100_000 and instruments.contract_size("XAUUSD") == 100
    assert instruments.contract_size("XAGUSD") == 5_000 and instruments.pip_size("XAUUSD") == 0.10
    spec = instruments.spec_for("GBPJPY")
    assert (spec.base_ccy, spec.quote_ccy, spec.lot_step) == ("GBP", "JPY", 0.01)
    assert instruments.spec_for("US30") is None


def test_quote_to_account_rate_rules():
    q = instruments.quote_to_account_rate
    assert q("EURUSD", "USD") == 1.0
    assert q("USDJPY", "USD", price=150.0) == pytest.approx(1 / 150)
    assert q("GBPJPY", "USD", fx_rate=1 / 150) == pytest.approx(1 / 150)
    series = {"pair": "USDJPY", "time": np.array([0, 10]), "close": np.array([100.0, 200.0])}
    assert q("GBPJPY", "USD", time=5, fx_series=series) == pytest.approx(1 / 100)
    assert q("GBPJPY", "USD", time=10, fx_series=series) == pytest.approx(1 / 200)
    with pytest.raises(instruments.UnsupportedConversion):
        q("GBPJPY", "USD")


# --- engine version and defaults -----------------------------------------------------------------------------

def test_engine_version_and_defaults():
    assert bt.ENGINE_VERSION == "3"
    for key, value in dict(leverage=30.0, stop_out_level=0.5, account_currency="USD", swap_long=0.0,
                           swap_short=0.0, swap_triple_day=2).items():
        assert bt.DEFAULT_CONFIG[key] == value
    result = go(flat(10, 10, 10), {})
    assert result["engine_version"] == "3"


# --- margin / insolvency -------------------------------------------------------------------------------------

def test_order_beyond_free_margin_is_rejected():
    # 1 lot x 100000 x 1.1 = 110000 notional; /30 = 3666 margin > 1000 capital
    result = go(flat(1.1, 1.1, 1.1), {0: ("buy", {})}, {"capital": 1000, "contract_size": 100_000}, "EURUSD")
    assert result["trades"] == [] and result["skipped_orders"] == 1
    assert result["fills_report"]["skipped"] == {"insufficient_margin": 1}


def test_order_within_margin_is_accepted_and_leverage_zero_is_uncapped():
    cfg = {"capital": 1000, "contract_size": 100_000, "lots": 0.1}
    assert len(go(flat(1.1, 1.1, 1.1), {0: ("buy", {})}, cfg, "EURUSD")["trades"]) == 1  # margin 366 < 1000
    cfg = {"capital": 1000, "contract_size": 100_000, "lots": 1.0, "leverage": 0}
    assert len(go(flat(1.1, 1.1, 1.1), {0: ("buy", {})}, cfg, "EURUSD")["trades"]) == 1


def test_insolvent_balance_rejects_new_orders():
    # 100 lots from 10 to 0.5 loses 950 > capital 100 (stop-out off): balance < 0, next order must be refused
    rows = flat(10, 10, 0.5, 0.5, 0.5, 0.5)
    plan = {0: ("buy", {}), 2: ("close", {}), 3: ("buy", {})}
    result = go(rows, plan, {"capital": 100, "lots": 100, "stop_out_level": 0, "leverage": 0})
    assert len(result["trades"]) == 1 and result["trades"][0]["pnl"] == pytest.approx(-950)
    assert result["skipped_orders"] == 1 and result["fills_report"]["skipped"] == {"insolvent": 1}


# --- stop-out ------------------------------------------------------------------------------------------------

def test_stop_out_triggers_intra_bar_on_the_adverse_mark():
    # capital 1000, 100 lots @10 -> margin 1000/3 = 333; level 0.5 -> stop at equity <= 166.7 -> loss >= 833
    rows = flat(10, 10) + [(10, 10, 1.0, 10)] + flat(10, 10)  # wicks to 1.0 then closes back at 10
    result = go(rows, {0: ("buy", {})}, {"capital": 1000, "lots": 100, "leverage": 3, "stop_out_level": 0.5})
    trade, = result["trades"]
    assert trade["reason"] == "stop_out" and trade["exit_price"] == 1.0
    assert trade["pnl"] == pytest.approx(-900)
    assert result["stop_outs"] == [{"time": trade["exit_time"], "side": "long", "equity": pytest.approx(100.0),
                                    "margin": pytest.approx(1000 / 3), "level": pytest.approx(0.3)}]


def test_stop_out_for_a_short_uses_the_high():
    rows = flat(10, 10) + [(10, 19.5, 10, 10)] + flat(10)
    result = go(rows, {0: ("sell", {})}, {"capital": 1000, "lots": 100, "leverage": 3, "stop_out_level": 0.5})
    trade, = result["trades"]
    assert trade["reason"] == "stop_out" and trade["exit_price"] == 19.5


def test_stop_out_can_be_disabled_and_a_milder_wick_survives():
    rows = flat(10, 10) + [(10, 10, 1.0, 10)] + flat(10)
    off = go(rows, {0: ("buy", {})}, {"capital": 1000, "lots": 100, "leverage": 3, "stop_out_level": 0})
    assert off["stop_outs"] == [] and off["trades"][0]["reason"] == "end"
    mild = flat(10, 10) + [(10, 10, 5.0, 10)] + flat(10)  # loss 500 -> equity 500 / 333 = 1.5 > 0.5
    assert go(mild, {0: ("buy", {})}, {"capital": 1000, "lots": 100, "leverage": 3})["stop_outs"] == []


# --- FX conversion -------------------------------------------------------------------------------------------

def test_gbpjpy_pnl_is_converted_with_the_usdjpy_series():
    rows = flat(190, 190, 191, 191)
    series = {"pair": "USDJPY", "time": make(rows)[0]["time"], "close": np.full(4, 150.0)}
    cfg = {"capital": 100_000, "contract_size": 100_000, "lots": 1.0}
    result = go(rows, {0: ("buy", {}), 2: ("close", {})}, cfg, "GBPJPY", fx_series=series)
    assert result["trades"][0]["pnl"] == pytest.approx(100_000 / 150)  # 666.67, not 100000


def test_gbpjpy_with_explicit_rate_and_fail_closed_without():
    rows = flat(190, 190, 191, 191)
    cfg = {"capital": 100_000, "contract_size": 100_000, "lots": 1.0, "fx_rate": 1 / 150}
    result = go(rows, {0: ("buy", {}), 2: ("close", {})}, cfg, "GBPJPY")
    assert result["trades"][0]["pnl"] == pytest.approx(666.6667, rel=1e-4)
    with pytest.raises(instruments.UnsupportedConversion):
        go(rows, {0: ("buy", {})}, {"contract_size": 100_000}, "GBPJPY")


def test_usdjpy_uses_the_running_price_and_sizing_converts_risk():
    rows = flat(150, 150, 151, 151)
    cfg = {"capital": 100_000, "contract_size": 100_000, "lots": 1.0}
    result = go(rows, {0: ("buy", {}), 2: ("close", {})}, cfg, "USDJPY")
    assert result["trades"][0]["pnl"] == pytest.approx(100_000 / 151)  # 1 JPY x 100k at the exit price
    # risk 1% of 10000 = 100 USD over 1 JPY stop -> lots * 100000 * (1/150) = 100 -> 0.15 lots
    sized = go(rows, {0: ("buy", {"sl": 149})}, {"capital": 10_000, "contract_size": 100_000, "risk_percent": 1}, "USDJPY")
    assert sized["trades"][0]["lots"] == 0.15


# --- swap ----------------------------------------------------------------------------------------------------

def swap_rows():
    # Tue 2024-01-02 and Wed 2024-01-03: bars just before / after the NY 17:00 (22:00 UTC) rollover
    stamps = ["2024-01-02 21:59", "2024-01-02 22:01", "2024-01-03 21:59", "2024-01-03 22:01", "2024-01-03 22:05"]
    return flat(10, 10, 10, 10, 10), [ms(s) for s in stamps]


def test_swap_charges_three_nights_on_wednesday():
    rows, stamps = swap_rows()
    cfg = {"capital": 10_000, "lots": 1.0, "swap_long": -2.0}
    result = go(rows, {0: ("buy", {})}, cfg, times=stamps)
    trade, = result["trades"]
    # Entry at the 2nd bar (Tue 22:01, already the new day); Wed rollover -> 3 nights
    assert trade["swap"] == pytest.approx(-6.0) and trade["pnl"] == pytest.approx(-6.0)
    assert result["fills_report"]["swap"] == pytest.approx(-6.0)
    assert result["metrics"]["net_profit"] == pytest.approx(-6.0)


def test_swap_counts_every_rollover_held_and_is_directional():
    rows, stamps = swap_rows()
    cfg = {"capital": 10_000, "lots": 2.0, "swap_long": -2.0, "swap_short": 1.5}
    # enter at the first bar close -> filled at bar 1... use order on candle -1 impossible: enter via short/long at idx 0
    short = go(rows, {0: ("sell", {})}, cfg, times=stamps)["trades"][0]
    assert short["swap"] == pytest.approx(2.0 * 1.5 * 3)
    # a custom triple day (Friday=4) makes Wednesday a single night
    thursday = go(rows, {0: ("buy", {})}, dict(cfg, swap_triple_day=4), times=stamps)["trades"][0]
    assert thursday["swap"] == pytest.approx(2.0 * -2.0 * 1)


def test_swap_is_zero_without_a_rollover():
    result = go(flat(10, 10, 10, 10), {0: ("buy", {})}, {"swap_long": -5.0})
    assert result["trades"][0]["swap"] == 0 and result["fills_report"]["swap"] == 0


# --- delta resize / reversal / SL validation -----------------------------------------------------------------

WEIGHT_CFG = {"capital": 1000, "commission": 1.0, "leverage": 0}


def test_resize_down_only_closes_the_delta_with_friction_on_it():
    rows = flat(10, 10, 10, 10, 10, 10)
    result = go(rows, {0: ("buy", {"weight": 1.0}), 2: ("buy", {"weight": 0.5})}, WEIGHT_CFG)
    first, second = result["trades"]
    # 1000/10 = 100 lots -> after the first (commission-free) bars equity is still 1000 -> 50 lots: close 50
    assert (first["lots"], first["reason"], first["commission"]) == (50, "resize", 50.0)
    assert (second["lots"], second["entry_price"], second["reason"]) == (50, 10, "end")
    assert second["commission"] == 50.0  # not 100: the kept 50 lots paid nothing extra on the resize


def test_resize_up_adds_the_delta_at_the_new_price_and_averages_the_entry():
    rows = [(10, 10, 10, 10), (10, 10, 10, 10), (10, 20, 10, 20), (20, 20, 20, 20), (20, 20, 20, 20)]
    result = go(rows, {0: ("buy", {"weight": 1.0}), 2: ("buy", {"weight": 3.0})}, {"capital": 1000, "leverage": 0})
    trade, = result["trades"]
    # 100 lots @10; equity 2000 at the resize -> 6000/20 = 300 lots: +200 @20 -> avg (1000+4000)/300
    assert trade["lots"] == 300 and trade["entry_price"] == pytest.approx(5000 / 300) and trade["reason"] == "end"


def test_same_weight_keeps_the_position_and_pays_nothing():
    result = go(flat(10, 10, 10, 10), {0: ("buy", {"weight": 1.0}), 2: ("buy", {"weight": 1.0})}, WEIGHT_CFG)
    trade, = result["trades"]
    assert trade["lots"] == 100 and trade["commission"] == 100.0


def test_reversal_sizes_from_the_equity_after_closing_costs():
    rows = flat(10, 10, 10, 10, 10)
    result = go(rows, {0: ("buy", {"weight": 1.0}), 2: ("sell", {"weight": 1.0})},
                {"capital": 1000, "commission": 1.0, "leverage": 0})
    first, second = result["trades"]
    assert first["reason"] == "signal" and first["pnl"] == pytest.approx(-100.0)  # 100 lots x 1.0 commission
    assert second["lots"] == 90  # 900 / 10, not 100 from the pre-cost equity


@pytest.mark.parametrize("side,sl", [("buy", 100), ("buy", 10), ("sell", 1), ("sell", 10)])
def test_breached_stop_is_rejected_even_with_fixed_lots(side, sl):
    result = go(flat(10, 10, 10), {0: (side, {"sl": sl})}, {"lots": 1.0})
    assert result["trades"] == [] and result["skipped_orders"] == 1
    assert result["fills_report"]["skipped"] == {"breached_sl": 1}


def test_valid_stop_is_still_accepted():
    assert len(go(flat(10, 10, 10), {0: ("buy", {"sl": 9})}, {"lots": 1.0})["trades"]) == 1


# --- API -----------------------------------------------------------------------------------------------------

def test_api_accepts_new_settings_and_rejects_bad_ones(client, dirs):
    from backtest_helpers import SCRIPTED, backtest, flat as quad_flat, load, write
    write(dirs, "scripted", SCRIPTED)
    ds = load(client, quad_flat(10, 10, 10))
    ok = backtest(client, ds, config={"swap_long": -1.5, "leverage": 10, "account_currency": "usd"})
    assert ok.status_code == 200, ok.text
    cross = load(client, quad_flat(190, 190, 190), symbol="GBPJPY")
    refused = backtest(client, cross)
    assert refused.status_code >= 400 and "fx_rate" in refused.text
    assert backtest(client, cross, config={"fx_rate": 1 / 150}).status_code == 200
    for config in ({"swap_triple_day": 9}, {"account_currency": 5}, {"leverage": -1}, {"swap_long": "x"}):
        assert backtest(client, ds, config=config).status_code == 400, config
