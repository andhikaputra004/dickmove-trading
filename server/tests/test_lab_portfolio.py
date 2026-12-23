"""Q10: one account for several markets. With one market it must be the reference broker, to the last cent."""
import numpy as np
import pytest

from app.lab import account, portfolio, runner, spec

from research_helpers import study
from test_lab_api import draft, frozen, ok, synthetic
from test_lab_runner import CONFIG, RULE, hand_base
from helpers import ms, upload

BACKENDS = ["python"] + (["rust"] if account.native() is not None else [])


def random_base(seed, n=150_000, price=2000.0, step=0.4):
    rng = np.random.default_rng(seed)
    time = ms("2024-01-07 22:00") + 60_000 * np.arange(n, dtype="int64")
    time = time[(time - ms("2024-01-07 22:00")) % (7 * 86_400_000) < 5 * 86_400_000]
    n = len(time)
    close = price + np.cumsum(rng.normal(0, step, n)) + 40 * step * np.sin(np.arange(n) / 900)
    opened = np.r_[close[0], close[:-1]]
    return {"time": time, "open": opened, "high": np.maximum(opened, close) + rng.uniform(0, step, n),
            "low": np.minimum(opened, close) - rng.uniform(0, step, n), "close": close, "volume": np.ones(n)}


def config(**change):
    base = dict(CONFIG, spread=0.3, slippage=0.1, commission=3.0, swap_long=-4.0, swap_short=1.5)
    base.update(change)
    return base


def reference(market, arm, cfg, rule=RULE, tick=0.01):
    fold = {"fold": 1, "test_start": 0, "test_end": len(market)}
    found = market.detect(rule, 0, len(market))
    entries, exits, _ = runner.schedule(market, found, arm, rule, tick, len(market))
    result, equity, open_bars = runner.run_arm(market, fold, entries, exits, cfg, rule, "XAUUSD")
    days = runner.daily_rows(market, fold, arm, "base", equity, open_bars, result["trades"], cfg["capital"])
    return result, days, entries, exits


def sleeve(market, symbol, cfg, entries, exits, rule=RULE, **change):
    return portfolio.sleeve(market, symbol, cfg, rule, entries, exits, 0, len(market), **change)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("arm", ["control", "bos"])
@pytest.mark.parametrize("seed", [1, 7, 17])
def test_one_symbol_is_the_reference_broker(backend, arm, seed):
    market = runner.Market(random_base(seed))
    cfg = config(capital=100_000, lots=2, contract_size=1)
    result, days, entries, exits = reference(market, arm, cfg)
    assert len(result["trades"]) >= 3
    out = portfolio.simulate([sleeve(market, "XAUUSD", cfg, entries, exits)], {"capital": 100_000}, backend=backend)
    for key in ("entry_time", "exit_time", "side"):
        assert [t[key] for t in out["trades"]] == [t[key] for t in result["trades"]]
    for key in ("lots", "entry_price", "exit_price", "pnl", "commission", "swap"):
        np.testing.assert_allclose([t[key] for t in out["trades"]], [t[key] for t in result["trades"]], atol=1e-8)
    assert [d["session_date"] for d in out["days"]] == [d["session_date"] for d in days]
    np.testing.assert_allclose([d["equity_close"] for d in out["days"]], [d["equity_close"] for d in days], atol=1e-8)


def pair(seed=1, capital=100_000, lots=(2.0, 2.0), **account_change):
    """Two markets with the same calendar, so their setups can collide."""
    sleeves = []
    for symbol, price, step, size in (("EURUSD", 1.1, 0.0002, 100_000.0), ("XAUUSD", 2000.0, 0.4, 100.0)):
        market = runner.Market(random_base(seed, price=price, step=step))
        cfg = config(capital=capital, lots=lots[len(sleeves)], contract_size=size,
                     spread=step, slippage=step / 4, leverage=30)
        tick = 0.00001 if symbol == "EURUSD" else 0.01
        _, _, entries, exits = reference(market, "control", cfg, tick=tick)
        sleeves.append(sleeve(market, symbol, cfg, entries, exits))
    return sleeves, dict({"capital": capital}, **account_change)


def test_the_order_of_the_symbols_changes_nothing():
    sleeves, acc = pair(lots=(0.5, 0.5))
    assert portfolio.simulate(sleeves, acc) == portfolio.simulate(sleeves[::-1], acc)


@pytest.mark.parametrize("seed", [1, 4])
def test_shared_account_is_the_same_in_rust_and_python(seed):
    if account.native() is None:
        pytest.skip("tanpa modul Rust")
    sleeves, acc = pair(seed, capital=8_000, lots=(1.0, 1.0), stop_out_level=0.9, sizing="fixed")
    fast, slow = (portfolio.simulate(sleeves, acc, backend=b) for b in ("rust", "python"))
    assert [(t["symbol"], t["entry_time"], t["exit_time"], t["reason"], t["lots"]) for t in fast["trades"]] == \
           [(t["symbol"], t["entry_time"], t["exit_time"], t["reason"], t["lots"]) for t in slow["trades"]]
    assert [(r["symbol"], r["time"], r["reason"]) for r in fast["events"]] == \
           [(r["symbol"], r["time"], r["reason"]) for r in slow["events"]]
    np.testing.assert_allclose([d["equity_close"] for d in fast["days"]], [d["equity_close"] for d in slow["days"]],
                               atol=1e-8)
    assert fast["trades"] and any(e["reason"] in ("scaled", "insufficient_margin") for e in fast["events"])


def flat_sleeve(symbol, price, contract, leverage, lots=0.1, **change):
    n = 120
    base = {"time": ms("2024-01-08 00:00") + 60_000 * np.arange(n, dtype="int64")}
    for key in ("open", "high", "low", "close"):
        base[key] = np.full(n, price)
    out = {"symbol": symbol, "time": base["time"], "open": base["open"], "high": base["high"], "low": base["low"],
           "close": base["close"], "nights": np.zeros(n, dtype="int64"), "spread": 0.0, "slippage": 0.0,
           "commission": 0.0, "swap_long": 0.0, "swap_short": 0.0, "contract_size": contract,
           "leverage": leverage, "lots": lots, "inverse": False, "rate": 1.0, "weight": 0.5,
           "intents": [{"at": 5, "kind": "entry", "direction": 1, "stop": price * 0.5, "target_r": 0.0},
                       {"at": 60, "kind": "exit"}]}
    out.update(change)
    return out


@pytest.mark.parametrize("backend", BACKENDS)
def test_two_orders_that_fit_alone_do_not_both_fit_in_one_account(backend):
    """0.1 lot EURUSD needs 550 and 0.1 lot XAUUSD 2,000 at these fixture leverages: 2,550 against 2,500."""
    eur, gold = flat_sleeve("EURUSD", 1.10, 100_000, 20), flat_sleeve("XAUUSD", 2000.0, 100, 10)
    for one in (eur, gold):
        assert [t["lots"] for t in portfolio.simulate([one], {"capital": 2500}, backend=backend)["trades"]] == [0.1]
    both = portfolio.simulate([eur, gold], {"capital": 2500}, backend=backend)
    assert [t["lots"] for t in both["trades"]] == [0.09, 0.09]
    assert [e["reason"] for e in both["events"]] == ["scaled", "scaled"]
    too_small = portfolio.simulate([eur, gold], {"capital": 20}, backend=backend)
    assert not too_small["trades"] and {e["reason"] for e in too_small["events"]} == {"insufficient_margin"}


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_yen_profit_is_converted_at_the_exit_price(backend):
    """USDJPY on a USD account: +15,000 JPY at 150 is +100 USD."""
    yen = flat_sleeve("USDJPY", 150.0, 100_000, 30, lots=0.1, inverse=True)
    yen["open"] = yen["open"].copy()
    yen["open"][5], yen["open"][60] = 148.5, 150.0
    yen["low"] = np.minimum(yen["low"], yen["open"])
    (trade,) = portfolio.simulate([yen], {"capital": 10_000}, backend=backend)["trades"]
    assert trade["pnl"] == pytest.approx(100.0)


def test_covariance_shrinks_and_minimum_variance_prefers_the_quiet_sleeve():
    rng = np.random.default_rng(2)
    returns = rng.normal(0, 1, (200, 2)) * [1.0, 3.0]
    cov, shrink = portfolio.ledoit_wolf(returns)
    assert 0 <= shrink <= 1 and np.all(np.linalg.eigvalsh(cov) > 0)
    weights = portfolio.min_variance(cov, np.array([0.5, 0.5]), 0.0, 1.0)
    assert weights[0] > 0.8 and weights.sum() == pytest.approx(1)
    # a large turnover penalty keeps the drifted weights
    assert portfolio.min_variance(cov, np.array([0.5, 0.5]), 100.0, 1.0).tolist() == [0.5, 0.5]
    assert portfolio.allocate(returns[:5], np.array([0.5, 0.5]), 0.0, 1.0)["fallback"]


def two_protocols(client, **change):
    _, gold = frozen(client, synthetic(days=80), "XAUUSD")
    _, silver = frozen(client, synthetic(days=80, seed=9), "XAGUSD", **change)
    return gold, silver


def run(client, protocols, key="p1", **params):
    body = dict({"protocol_ids": [p["id"] for p in protocols], "capital": 20_000, "replicates": 300}, **params)
    return study(client, "/api/lab/portfolios", body, key)


def test_portfolio_study_has_one_balance_and_reconciles(client):
    protocols = two_protocols(client)
    out = run(client, protocols)
    result = out["result"]
    assert result["symbols"] == ["XAGUSD", "XAUUSD"] and result["allocation"] == "equal"
    for arm in ("control", "bos"):
        report = result["arms"][arm]
        assert max(abs(d["residual"]) for d in report["days"]) < 1e-6
        assert report["totals"]["fills"] == sum(c["fills"] for c in report["contribution"].values())
        assert {"max_drawdown_percent", "turnover", "costs", "max_concentration", "rejected"} <= set(report["totals"])
        assert report["independent_sleeves_pnl"] is not None
    paired = result["paired"]
    assert paired["n"] > 0 and (paired["degenerate"] and paired["ci_low"] is None
                                or paired["ci_low"] <= paired["ci_high"])
    assert set(result["stress"]) == {"x1.5", "x2", "without_XAGUSD", "without_XAUUSD"}
    assert out["evidence"][0]["name"] == "portfolio.delta_bp"


def test_minimum_variance_needs_risk_sizing_and_reports_its_weights(client):
    protocols = two_protocols(client)
    ids = [p["id"] for p in protocols]
    refused = client.post("/api/lab/portfolios", json={"protocol_ids": ids, "allocation": "min_variance",
                                                       "idempotency_key": "bad"})
    assert refused.status_code == 422
    result = run(client, protocols, "mv", allocation="min_variance", sizing="risk", risk_percent=1.0)["result"]
    for fold in result["folds"]:
        for arm in ("control", "bos"):
            weights = fold["weights"][arm]
            assert sum(weights["weights"].values()) == pytest.approx(1) and "fallback" in weights


def test_portfolio_refuses_what_it_cannot_convert_or_align(client):
    _, gold = frozen(client, synthetic(days=60), "XAUUSD")
    _, cross = frozen(client, synthetic(days=60, seed=9), "GBPJPY")
    refused = client.post("/api/lab/portfolios", json={"protocol_ids": [gold["id"], cross["id"]],
                                                       "idempotency_key": "x"})
    assert refused.status_code == 400 and "kurs" in refused.text
    _, again = frozen(client, synthetic(days=60, seed=3), "XAGUSD", folds={"n_folds": 3})
    refused = client.post("/api/lab/portfolios", json={"protocol_ids": [gold["id"], again["id"]],
                                                       "idempotency_key": "y"})
    assert refused.status_code == 400 and "fold" in refused.text
    refused = client.post("/api/lab/portfolios", json={"protocol_ids": [gold["id"], gold["id"]],
                                                       "idempotency_key": "z"})
    assert refused.status_code == 422


def hand(intents, capital=10_000, backend="python", opens=None, symbol="XAUUSD", **change):
    one = flat_sleeve(symbol, 2000.0, 100, 10, **change)
    for index, price in (opens or {}).items():
        for key in ("open", "high", "low", "close"):
            one[key] = one[key].copy()
            one[key][index:] = price
    one["intents"] = intents
    return portfolio.simulate([one], {"capital": capital}, backend=backend)


def entry(at, stop, direction=1):
    return {"at": at, "kind": "entry", "direction": direction, "stop": stop, "target_r": 0.0}


@pytest.mark.parametrize("backend", BACKENDS)
def test_negative_free_margin_with_nothing_to_size_does_not_crash(backend):
    # margin 2,000 on 2,200; the price falls so that equity is below the margin but above the stop-out level
    out = hand([entry(5, 1000.0), entry(20, 1000.0)], capital=2200, backend=backend, opens={10: 1985.0})
    assert [e["reason"] for e in out["events"]] == ["position_open"] and len(out["trades"]) == 1


@pytest.mark.parametrize("backend", BACKENDS)
def test_one_market_alone_follows_the_reference_margin_rule(backend):
    """The reference takes the order when margin <= balance, commission not reserved, and never shrinks it."""
    assert [t["lots"] for t in hand([entry(5, 1000.0)], capital=2000, backend=backend, commission=5.0)["trades"]] == [0.1]
    out = hand([entry(5, 1000.0)], capital=1500, backend=backend)
    assert not out["trades"] and [e["reason"] for e in out["events"]] == ["insufficient_margin"]


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_same_side_order_on_a_gap_is_refused_before_the_stop_closes(backend):
    out = hand([entry(5, 1950.0), entry(20, 1800.0)], backend=backend, opens={20: 1900.0})
    assert [(t["reason"], t["exit_price"]) for t in out["trades"]] == [("sl", 1900.0)]
    assert [e["reason"] for e in out["events"]] == ["position_open"]


@pytest.mark.parametrize("backend", BACKENDS)
def test_an_opposite_order_on_a_gap_closes_by_signal_first(backend):
    out = hand([entry(5, 1950.0), entry(20, 2100.0, -1)], backend=backend, opens={20: 1900.0})
    assert [t["reason"] for t in out["trades"]] == ["signal", "end"]


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_market_without_bars_in_the_window_is_simply_quiet(backend):
    gold, empty = flat_sleeve("XAUUSD", 2000.0, 100, 10), flat_sleeve("XAGUSD", 30.0, 5000, 10)
    for key in ("time", "open", "high", "low", "close", "nights"):
        empty[key] = empty[key][:0]
    empty["intents"] = []
    assert len(portfolio.simulate([gold, empty], {"capital": 10_000}, backend=backend)["trades"]) == 1
