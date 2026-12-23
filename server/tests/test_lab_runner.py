"""Q2: one opportunity traced by hand through both arms of the normal engine."""
import numpy as np
import pytest

from app.lab import runner, spec

from helpers import ms

BAR = 900_000
CONFIG = dict(spec.Costs().model_dump(), **spec.Account().model_dump())
RULE = spec.Rule().model_dump()


def hand_base():
    """176 M15 bars, one H4 step up per 16. H1 candle 24 sweeps the 20 H1 low (wick 99); bar 90 is the pivot (108);
    bar 101 closes above it, so BOS enters at the open of bar 102 (109) instead of bar 100 (106)."""
    m15 = [[100.0 + i // 16, 101.0 + i // 16, 99.0 + i // 16, 100.0 + i // 16] for i in range(176)]
    m15[90] = [105, 108, 104, 105]
    m15[97] = [106, 107, 99, 106]
    m15[101] = [106, 109, 106, 109]
    m15[102] = [109, 109.5, 106, 106]
    rows = []
    for o, h, l, c in m15:
        path = [o, h, l] + [c] * 12
        for k, price in enumerate(path):
            start = o if k == 0 else path[k - 1]
            rows.append((start, max(start, price), min(start, price), price))
    start = ms("2024-01-07 22:00")  # Sunday 17:00 New York
    base = {"time": start + 60_000 * np.arange(len(rows), dtype="int64"), "volume": np.ones(len(rows))}
    for i, key in enumerate(("open", "high", "low", "close")):
        base[key] = np.array([r[i] for r in rows], dtype="float64")
    return base


@pytest.fixture(scope="module")
def market():
    return runner.Market(hand_base())


def trade_of(market, arm, config=CONFIG):
    fold = {"fold": 1, "test_start": 0, "test_end": len(market)}
    found = market.detect(RULE, 0, len(market))
    entries, exits, status = runner.schedule(market, found, arm, RULE, 0.01, len(market))
    result, equity, open_bars = runner.run_arm(market, fold, entries, exits, config, RULE, "XAUUSD")
    return found, entries, status, result, equity, open_bars, fold


@pytest.mark.parametrize("arm,entry_bar,entry,pnl", [("control", 100, 106.0, 1.0), ("bos", 102, 109.0, -2.0)])
def test_the_arms_enter_stop_and_time_out_where_the_protocol_says(market, arm, entry_bar, entry, pnl):
    _, entries, _, result, equity, open_bars, fold = trade_of(market, arm)
    (trade,) = result["trades"]
    assert trade["entry_time"] == market.m15["time"][entry_bar] and trade["entry_price"] == entry
    assert trade["initial_sl"] == pytest.approx(98.99)
    assert trade["tp"] == pytest.approx(entry + (entry - 98.99))  # 1R from the fill
    assert trade["exit_time"] == market.m15["time"][99 + 24 + 1] and trade["pnl"] == pytest.approx(pnl)
    days = runner.daily_rows(market, fold, arm, "base", equity, open_bars, result["trades"], 10_000)
    assert sum(d["net_delta"] for d in days) == pytest.approx(pnl)
    assert len(days) == 2  # the flat day is kept


def test_the_difference_is_minus_three_bp(market):
    from app.lab import stats
    rows = {}
    for arm in runner.ARMS:
        _, _, _, result, equity, open_bars, fold = trade_of(market, arm)
        rows[arm] = runner.daily_rows(market, fold, arm, "base", equity, open_bars, result["trades"], 10_000)
    assert stats.daily_pairs(rows["control"], rows["bos"], 10_000)["values"] == [0.0, pytest.approx(-3.0)]


def test_events_tell_the_life_of_the_opportunity(market):
    found, entries, status, result, _, _, _ = trade_of(market, "bos")
    rows = []
    runner.trade_events(runner.Events(rows, market, 1, "bos", "XAUUSD"), market, status, entries, result["trades"],
                        CONFIG, RULE)
    swept = [r for r in rows if r["type"] == "sweep" and r["direction"] == 1]
    mine = [r for r in rows if r["setup_id"] == swept[0]["setup_id"]]
    assert [r["type"] for r in mine] == ["sweep", "bos", "order", "fill", "exit"]
    assert [r["seq"] for r in mine] == [0, 1, 2, 3, 4]
    assert mine[1]["available_at"] == market.m15["end"][101] == mine[2]["decision_at"]
    assert mine[3]["trade_id"] == 1


def test_a_setup_whose_holding_time_leaves_the_fold_is_not_opened(market):
    found = market.detect(RULE, 0, len(market))
    entries, _, status = runner.schedule(market, found, "control", RULE, 0.01, 124)
    assert not entries and any(state == "horizon" for _, state, _ in status)


def test_folds_are_cut_on_whole_days_with_the_embargo():
    base = hand_base()
    n = 10 * 1440
    market = runner.Market({key: np.resize(values, n) if key != "time" else base["time"][0] + 60_000 * np.arange(n)
                            for key, values in base.items()})
    folds = market.folds({"n_folds": 2, "train_ratio": 0.5, "embargo_bars": 24})
    previous = 0
    for fold in folds:
        for key in ("train_start", "train_end", "test_start"):
            assert fold[key] == 0 or market.day[fold[key]] != market.day[fold[key] - 1]
        assert previous <= fold["train_start"] < fold["train_end"] <= fold["test_start"] - 24
        previous = fold["test_end"]
