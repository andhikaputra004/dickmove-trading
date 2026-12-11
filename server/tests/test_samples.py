"""The scripts shipped with the app must work as delivered."""
import shutil
from pathlib import Path

from backtest_helpers import flat, load, run
from helpers import ms

ROOT = Path(__file__).resolve().parents[2]


def test_sample_moving_average_cross(client, dirs):
    shutil.copy(ROOT / "strategies" / "ma_cross.py", dirs / "strategies")
    # fast(2) rises above slow(3) on the 6th candle and falls below it on the 9th.
    ds = load(client, flat(10, 9, 8, 7, 6, 10, 12, 13, 5, 4, 3, 3))
    result = run(client, ds, strategy="ma_cross", params={"fast": 2, "slow": 3, "stop_distance": 0, "allow_short": False})
    assert [(t["entry_price"], t["exit_price"]) for t in result["trades"]] == [(12, 4)]


def test_sample_indicator(client, dirs):
    shutil.copy(ROOT / "indicators" / "bollinger.py", dirs / "indicators")
    ds = load(client, flat(1, 2, 3, 4))
    body = client.post("/api/indicators/bollinger", json={"dataset_id": ds, "timeframe": "M1", "params": {"length": 3, "width": 2}}).json()
    assert body["series"]["basis"] == [None, None, 2, 3]


DONCHIAN = {"entry": 3, "exit": 2, "atr": 2, "atr_stop": 2.0}


def donchian(client, dirs, opens, **params):
    shutil.copy(ROOT / "strategies" / "donchian.py", dirs / "strategies")
    ds = load(client, flat(*opens))
    return run(client, ds, strategy="donchian", params=dict(DONCHIAN, **params))["trades"]


def test_sample_donchian_long_breakout_with_atr_stop_and_channel_exit(client, dirs):
    # breaks above 10 on the 4th candle, falls below the 2-candle low on the 9th.
    trades = donchian(client, dirs, [10, 10, 10, 12, 13, 14, 15, 14, 13, 12], allow_short=False)
    assert [(t["side"], t["entry_price"], t["sl"], t["exit_price"], t["reason"]) for t in trades] == [
        ("long", 13, 10, 12, "signal")]


def test_sample_donchian_short_is_the_mirror(client, dirs):
    trades = donchian(client, dirs, [20, 20, 20, 18, 17, 16, 15, 16, 17, 18])
    assert [(t["side"], t["entry_price"], t["sl"], t["exit_price"]) for t in trades][0] == ("short", 17, 20, 18)


def test_sample_donchian_opposite_breakout_reverses(client, dirs):
    trades = donchian(client, dirs, [10, 10, 10, 12, 13, 14, 15, 14, 13, 12])
    assert [(t["side"], t["entry_price"], t["exit_price"]) for t in trades] == [("long", 13, 12), ("short", 12, 12)]


# Sweep of the 102 high (wick 103, close back below) at 10:04, break of the 99 pivot low at 10:06,
# short fills at 98 (1R = 5), price reaches -1R and -2R, then comes back to +1R.
SWEEP_SHORT = [(100, 100, 100, 100), (100, 102, 100, 101), (101, 101, 99, 100), (100, 101, 100, 100.5),
               (100.5, 103, 100.5, 101), (101, 101, 100, 100), (100, 100, 98, 98.5), (98, 98, 97, 97),
               (97, 97, 93, 93.5), (93.5, 93.5, 88, 89), (89, 94, 89, 94), (94, 94, 94, 94)]
SWEEP_LONG = [(200 - o, 200 - l, 200 - h, 200 - c) for o, h, l, c in SWEEP_SHORT]
SMC = {"lookback": 3, "pivot": 1, "bos_within": 3, "atr": 2, "buffer_atr": 0.0}


def smc(client, dirs, quads, symbol="XAUUSD", **params):
    shutil.copy(ROOT / "strategies" / "smc_sweep_bos.py", dirs / "strategies")
    ds = load(client, quads, symbol=symbol)
    return run(client, ds, strategy="smc_sweep_bos", params=dict(SMC, **params))


def summary(trade):
    return (trade["side"], trade["entry_price"], trade["initial_sl"], [s for _, s in trade["stops"]],
            trade["exit_price"], trade["reason"], trade["r_multiple"])


def test_smc_sweep_then_break_goes_short_and_trails_by_one_r(client, dirs):
    result = smc(client, dirs, SWEEP_SHORT)
    assert [summary(t) for t in result["trades"]] == [("short", 98, 103, [98, 93], 93, "trail", 1)]
    assert result["trades"][0]["stops"][0][0] == ms("2024-01-02 10:08")
    assert any("M5" in w for w in result["warnings"])  # the gold profile is meant for M5


def test_smc_long_is_the_mirror(client, dirs):
    trades = smc(client, dirs, SWEEP_LONG)["trades"]
    assert [summary(t) for t in trades] == [("long", 102, 97, [102, 107], 107, "trail", 1)]


def test_smc_mode_b_takes_profit_at_one_r(client, dirs):
    trades = smc(client, dirs, SWEEP_SHORT, exit_mode="B")["trades"]
    assert [(t["tp"], t["exit_price"], t["reason"], t["r_multiple"]) for t in trades] == [(93, 93, "tp", 1)]


def test_smc_stop_buffer_in_ticks_or_atr(client, dirs):
    ticks = smc(client, dirs, SWEEP_SHORT, exit_mode="B", tick=0.5, buffer_ticks=2)["trades"][0]
    assert (ticks["initial_sl"], ticks["tp"]) == (104, 92)
    atr = smc(client, dirs, SWEEP_SHORT, exit_mode="B", buffer_atr=2.0)["trades"][0]
    assert atr["initial_sl"] == 106  # ATR(2) of the break candle is 1.5


def test_smc_break_too_late_is_ignored(client, dirs):
    assert smc(client, dirs, SWEEP_SHORT, bos_within=1)["trades"] == []


def test_smc_direction_and_session_filters(client, dirs):
    assert smc(client, dirs, SWEEP_SHORT, direction="long")["trades"] == []
    # US500: long only, New York hours; 10:00 UTC is 05:00 in New York
    assert smc(client, dirs, SWEEP_LONG, symbol="US500")["trades"] == []
    assert len(smc(client, dirs, SWEEP_LONG, symbol="US500", session="none")["trades"]) == 1
    assert smc(client, dirs, SWEEP_SHORT, symbol="US500", session="none")["trades"] == []
    # GBPUSD: London/New York hours (10:00 UTC is inside), fixed 1:1 target
    trade, = smc(client, dirs, SWEEP_SHORT, symbol="GBPUSD")["trades"]
    assert trade["reason"] == "tp"


def test_smc_risk_comes_from_the_profile(client, dirs):
    config = {"capital": 10000, "contract_size": 1}
    shutil.copy(ROOT / "strategies" / "smc_sweep_bos.py", dirs / "strategies")
    ds = load(client, SWEEP_SHORT)
    trade = run(client, ds, strategy="smc_sweep_bos", params=SMC, config=config)["trades"][0]
    assert trade["lots"] == 10  # 0.5% of 10000 over 1R of 5
    trade = run(client, ds, strategy="smc_sweep_bos", params=dict(SMC, risk=1.0), config=config)["trades"][0]
    assert trade["lots"] == 20
