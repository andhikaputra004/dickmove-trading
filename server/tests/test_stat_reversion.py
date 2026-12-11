"""strategies/stat_reversion.py: mean reversion that only trades while the price looks stationary
(ADF test and half-life from github.com/andhikaputra004/quant-trading-math, level 5)."""
import random
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from backtest_helpers import run
from helpers import csv, ms, upload

ROOT = Path(__file__).resolve().parents[2]
CONFIG = {"contract_size": 1, "capital": 10000}
FAST = {"window": 60, "z_entry": 1.0, "z_exit": 0.2}


def wave_rows(bars=600, phi=0.85, sigma=0.3, drift=0.0, seed=1):
    """M1 rows: a mean-reverting AR(1) (Ornstein-Uhlenbeck) around 100, half-life ln2 / -ln(phi), plus an optional drift per bar."""
    rng, rows, previous, x = random.Random(seed), [], 100.0, 0.0
    first = datetime(2024, 1, 2, 0, 0)
    for i in range(bars):
        x = phi * x + rng.gauss(0, sigma)
        close = 100 + drift * i + x
        rows.append(((first + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M"), previous,
                     max(previous, close) + 0.05, min(previous, close) - 0.05, close, 1))
        previous = close
    return rows


def backtest(client, dirs, rows, **params):
    shutil.copy(ROOT / "strategies" / "stat_reversion.py", dirs / "strategies")
    response = upload(client, csv(rows), symbol="AUDUSD")
    assert response.status_code == 200, response.text
    return run(client, response.json()["id"], strategy="stat_reversion", timeframe="M1", params={**FAST, **params}, config=CONFIG)


def test_trades_a_stationary_wave_and_makes_money(client, dirs):
    result = backtest(client, dirs, wave_rows())
    trades = result["trades"]
    assert len(trades) >= 6
    assert sum(t["pnl"] for t in trades) > 0
    assert {t["side"] for t in trades} == {"long", "short"}


def test_buys_below_the_window_mean_and_sells_above(client, dirs):
    rows = wave_rows()
    closes, stamps = [r[4] for r in rows], [ms(r[0]) for r in rows]
    trades = backtest(client, dirs, rows)["trades"]
    assert trades
    for t in trades:
        i = stamps.index(t["entry_time"])  # filled at the open after the signal candle i - 1
        window = closes[i - 60:i]
        assert (window[-1] < sum(window) / 60) if t["side"] == "long" else (window[-1] > sum(window) / 60)


def test_the_stationarity_gate_blocks_every_trade_when_it_cannot_pass(client, dirs):
    assert backtest(client, dirs, wave_rows(), adf_crit=-50.0)["trades"] == []


def test_the_half_life_band_blocks_trades_outside_it(client, dirs):
    # the wave has a half-life of about 4 bars; a band that ends at 1 bar excludes it
    assert backtest(client, dirs, wave_rows(), max_half_life=1)["trades"] == []


def test_a_strong_trend_is_not_traded_against(client, dirs):
    # 0.2 per bar drift dwarfs the wave: the price never looks stationary around its window mean
    assert backtest(client, dirs, wave_rows(drift=0.2))["trades"] == []


def test_a_time_stop_closes_a_trade_that_does_not_revert(client, dirs):
    quick = backtest(client, dirs, wave_rows(), time_stop_hl=0.1)["trades"]
    assert quick and all(t["exit_time"] - t["entry_time"] <= 5 * 60_000 for t in quick)


def test_short_selling_can_be_switched_off(client, dirs):
    trades = backtest(client, dirs, wave_rows(), allow_short=False)["trades"]
    assert trades and {t["side"] for t in trades} == {"long"}
