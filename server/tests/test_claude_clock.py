"""strategies/claude_clock.py: Claude's clock-and-calendar forex strategy from the AI trading contest."""
import importlib.util
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from backtest_helpers import run
from helpers import csv, upload

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "strategies" / "claude_clock.py"
CONFIG = {"contract_size": 100000, "capital": 10000}


def module():
    spec = importlib.util.spec_from_file_location("claude_clock", SCRIPT)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def minutes(start, count, price, spikes=None):
    """Flat M1 rows from `start` (UTC); `spikes` maps 'YYYY-MM-DD HH:MM' to a high for that minute."""
    rows, first = [], datetime.strptime(start, "%Y-%m-%d %H:%M")
    for i in range(count):
        stamp = (first + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M")
        high = (spikes or {}).get(stamp, price)
        rows.append((stamp, price, high, price, price, 1))
    return rows


def backtest(client, dirs, rows, symbol, config=CONFIG, **params):
    shutil.copy(SCRIPT, dirs / "strategies")
    response = upload(client, csv(rows), symbol=symbol)
    assert response.status_code == 200, response.text
    return run(client, response.json()["id"], strategy="claude_clock", timeframe="M5",
               params=params, config=config)


def utc(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")


def entries_and_exits(result):
    return [(t["side"], utc(t["entry_time"]), utc(t["exit_time"]), t["reason"]) for t in result["trades"]]


def test_euro_short_is_taken_at_nine_london_and_closed_at_one(client, dirs):
    # Monday 1 to Friday 5 January 2024: London is on UTC in winter. 600 M5 bars of warmup end on Wednesday.
    result = backtest(client, dirs, minutes("2024-01-01 00:00", 5 * 1440, 1.25), "EURUSD")
    assert entries_and_exits(result) == [
        ("short", "2024-01-03 09:00", "2024-01-03 13:00", "signal"),
        ("short", "2024-01-04 09:00", "2024-01-04 13:00", "signal"),
        ("short", "2024-01-05 09:00", "2024-01-05 13:00", "signal"),
    ]
    first = result["trades"][0]
    assert first["sl"] == 1.25 * 1.01
    # 1 x 629 x 2.26 x 10 / 21.98 = 646.7% of the account in position value: 0.51 lot at 1.25 on $10,000.
    assert first["lots"] == 0.51
    assert result["warnings"] == []


def test_london_summer_time_moves_the_entry_to_eight_utc(client, dirs):
    # Monday 1 to Thursday 4 July 2024: London is UTC+1.
    result = backtest(client, dirs, minutes("2024-07-01 00:00", 4 * 1440, 1.08), "EURUSD")
    assert entries_and_exits(result)[0] == ("short", "2024-07-03 08:00", "2024-07-03 12:00", "signal")


def test_stop_loss_one_percent_above_the_last_close(client, dirs):
    rows = minutes("2024-01-01 00:00", 3 * 1440, 1.25, spikes={"2024-01-03 10:17": 1.27})
    result = backtest(client, dirs, rows, "EURUSD")
    assert entries_and_exits(result)[0] == ("short", "2024-01-03 09:00", "2024-01-03 10:17", "sl")


def test_other_pairs_run_the_euro_trade_as_a_variant_with_a_warning(client, dirs):
    result = backtest(client, dirs, minutes("2024-01-01 00:00", 3 * 1440, 1.27), "GBPUSD")
    assert entries_and_exits(result) == [("short", "2024-01-03 09:00", "2024-01-03 13:00", "signal")]
    assert result["warnings"] == ["euro_short dirancang untuk EURUSD; di GBPUSD ini hanya varian."]


def test_yen_trades_buy_before_the_tokyo_fixing_and_short_after_it(client, dirs):
    # Friday 5 January 2024 is a settlement day. 9:30 Tokyo = 00:30 UTC; the long is reversed at 9:55.
    # Profit and loss of USDJPY are in yen, so the account is in yen too (about $10,000).
    yen = dict(CONFIG, capital=1_400_000)
    result = backtest(client, dirs, minutes("2024-01-01 00:00", 5 * 1440, 140.0), "USDJPY", config=yen)
    assert entries_and_exits(result) == [
        ("long", "2024-01-05 00:30", "2024-01-05 00:55", "signal"),
        ("short", "2024-01-05 00:55", "2024-01-05 01:30", "signal"),
    ]
    long, short = result["trades"]
    assert long["sl"] == 140.0 * 0.995
    assert short["lots"] < long["lots"]  # the short carries half the risk
    assert "Laba/rugi dihitung dalam mata uang kuotasi JPY, bukan USD." in result["warnings"]


def test_trade_from_keeps_history_but_waits_to_trade(client, dirs):
    result = backtest(client, dirs, minutes("2024-01-01 00:00", 5 * 1440, 1.25), "EURUSD", trade_from="2024-01-05")
    assert [utc(t["entry_time"]) for t in result["trades"]] == ["2024-01-05 09:00"]


def test_other_timeframes_warn_and_do_not_trade(client, dirs):
    shutil.copy(SCRIPT, dirs / "strategies")
    response = upload(client, csv(minutes("2024-01-01 00:00", 3 * 1440, 1.25)), symbol="EURUSD")
    result = run(client, response.json()["id"], strategy="claude_clock", timeframe="M15", config=CONFIG)
    assert result["trades"] == []
    assert "Strategi ini dirancang untuk M5; backtest ini memakai M15, jadi tidak ada trade." in result["warnings"]


def test_settlement_days_include_the_friday_before_a_weekend_date():
    claude = module()
    assert claude.settlement_day(date(2024, 1, 10))
    assert claude.settlement_day(date(2024, 3, 8))       # Sunday 10 March 2024
    assert not claude.settlement_day(date(2024, 3, 11))
    assert not claude.settlement_day(date(2024, 1, 12))


def test_paper_cost_uses_the_lot_size_of_the_market():
    claude = module()

    class Fake:
        params = {"spread": 0.04, "commission": 3.0}
        symbol = "XAUUSD"

    # (0.04 + 3 / 100 ounces) / 2000 = 0.35 bp
    assert abs(claude.cost_bp(Fake, 2000.0) - 0.35) < 1e-9


def test_safety_switch_turns_a_trade_off_while_its_paper_record_is_negative():
    claude = module()

    class Fake:
        params = {"safety_switch": True}
        state = {"paper": {"euro_short": {"results": [], "pending": None}}}

    row = claude.ROWS["euro_short"]
    record = Fake.state["paper"]["euro_short"]["results"]
    record.extend([-1.0] * 499)
    assert claude.switched_on(Fake, "euro_short", row)          # too few signals yet: always on
    record.append(-1.0)
    assert not claude.switched_on(Fake, "euro_short", row)
    record.extend([3.0] * 200)                                  # the last 500 now sum to above zero
    assert claude.switched_on(Fake, "euro_short", row)
    Fake.params = {"safety_switch": False}
    record.extend([-5.0] * 500)
    assert claude.switched_on(Fake, "euro_short", row)
