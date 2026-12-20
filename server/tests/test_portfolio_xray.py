import json

import numpy as np
import pytest

from backtest_helpers import SCRIPTED, backtest, write
from helpers import csv, upload
from app import portfolio_xray as px
from app.validation import DAY_MS

D0 = 19_700 * DAY_MS  # an arbitrary UTC day start


def make_run(run_id, symbol, closes, first_day=0, capital=10000.0):
    """A run whose equity is `closes`, one point per UTC day (at 12:00)."""
    return {"id": run_id, "symbol": symbol, "strategy": "s", "config": {"capital": capital},
            "equity": [{"timestamp": D0 + (first_day + i) * DAY_MS + 12 * 3600_000, "equity": float(c), "drawdown": 0.0}
                       for i, c in enumerate(closes)]}


def walk(seed, n, vol=0.01, start=10000.0, drift=0.0):
    r = np.random.default_rng(seed).normal(drift, vol, n)
    return start * np.cumprod(1 + r)


# ---- alignment

def test_inner_join_keeps_only_days_every_run_traded():
    a = make_run("a", "EURUSD", walk(1, 30), first_day=0)    # days 0..29
    b = make_run("b", "GBPUSD", walk(2, 30), first_day=10)   # days 10..39
    out = px.xray([a, b])
    assert out["alignment"]["days"] == 20
    assert out["alignment"]["start"] == D0 + 10 * DAY_MS
    assert out["alignment"]["end"] == D0 + 29 * DAY_MS


def test_no_forward_fill_for_missing_days():
    a = make_run("a", "EURUSD", walk(1, 12))
    b = make_run("b", "GBPUSD", walk(2, 12))
    b["equity"] = [p for i, p in enumerate(b["equity"]) if i != 5]  # a day without any point
    out = px.xray([a, b])
    assert out["alignment"]["days"] == 11  # day 5 dropped, not filled with the day before


def test_returns_are_daily_mtm_from_capital():
    a = make_run("a", "EURUSD", [10100, 10201 + 0.0, 10303.01])
    b = make_run("b", "GBPUSD", [9900, 9801, 9702.99])
    frame, _ = px.aligned_returns([a, b])
    assert frame.shape == (3, 2)
    assert frame.iloc[:, 0].tolist() == pytest.approx([0.01, 10201 / 10100 - 1, 10303.01 / 10201 - 1])
    assert frame.iloc[:, 1].tolist() == pytest.approx([-0.01, 9801 / 9900 - 1, 9702.99 / 9801 - 1])


def test_too_little_overlap_is_rejected():
    a = make_run("a", "EURUSD", walk(1, 10), first_day=0)
    b = make_run("b", "GBPUSD", walk(2, 10), first_day=9)
    with pytest.raises(ValueError, match="tumpang tindih"):
        px.xray([a, b])


# ---- validation

def test_fewer_than_two_runs_is_rejected():
    with pytest.raises(ValueError, match="minimal 2"):
        px.xray([make_run("a", "EURUSD", walk(1, 30))])
    with pytest.raises(ValueError, match="minimal 2"):
        px.xray([])


def test_weights_must_match_and_be_usable():
    runs = [make_run("a", "EURUSD", walk(1, 30)), make_run("b", "GBPUSD", walk(2, 30))]
    for bad in ([1.0], [1, -1], [0, 0], [1, float("nan")]):
        with pytest.raises(ValueError):
            px.xray(runs, bad)
    out = px.xray(runs, [3, 1])
    assert out["weights"] == pytest.approx([0.75, 0.25])


# ---- the X-Ray

def test_xray_contents_and_strict_json():
    runs = [make_run("a", "EURUSD", walk(1, 80, drift=0.001)), make_run("b", "GBPUSD", walk(2, 80)),
            make_run("c", "XAUUSD", walk(3, 80))]
    out = px.xray(runs)
    json.dumps(out, allow_nan=False)
    assert out["labels"] == ["EURUSD", "GBPUSD", "XAUUSD"]
    assert out["weights"] == pytest.approx([1 / 3] * 3)
    c = out["concentration"]
    assert c["effective_n"] == pytest.approx(3.0)
    assert c["hhi"] == pytest.approx(1 / 3)
    assert sum(c["risk_contribution"]) == pytest.approx(1.0)
    m = out["metrics"]
    assert m["cvar_95"] >= m["var_95"] >= 0 and m["cvar_99"] >= m["var_99"]
    assert out["correlation"]["matrix"][0][0] == pytest.approx(1.0)
    assert out["correlation"]["matrix"][0][1] == pytest.approx(out["correlation"]["matrix"][1][0])
    assert len(out["equity"]) == out["alignment"]["days"] + 1
    assert out["equity"][0]["equity"] == pytest.approx(100.0)


def test_perfectly_correlated_runs_have_full_correlation_and_no_diversification():
    base = walk(5, 60)
    out = px.xray([make_run("a", "A", base), make_run("b", "B", base)])
    assert out["correlation"]["matrix"][0][1] == pytest.approx(1.0)
    assert out["concentration"]["diversification_ratio"] == pytest.approx(1.0)


def test_flat_run_gives_null_correlation_not_nan():
    out = px.xray([make_run("a", "A", [10000.0] * 40), make_run("b", "B", walk(2, 40))])
    assert out["correlation"]["matrix"][0][1] is None
    json.dumps(out, allow_nan=False)


# ---- correlation regime

def test_hysteresis_enters_at_065_and_leaves_at_045():
    score = [0.1, 0.5, 0.66, 0.6, 0.5, 0.46, 0.44, 0.5, 0.64, 0.65, 0.5]
    assert px.hysteresis(score, enter=0.65, exit=0.45) == [False, False, True, True, True, True, False, False, False, True, True]
    score = [0.7, 0.6, 0.46, 0.45, 0.44, 0.6, 0.7]
    # exit needs score < 0.45: stays through 0.45, leaves at 0.44, a rise to 0.6 does not re-enter
    assert px.hysteresis(score, 0.65, 0.45) == [True, True, True, True, False, False, True]


def test_hysteresis_is_causal_prefix_stable():
    rng = np.random.default_rng(3)
    score = rng.uniform(0, 1, 200)
    full = px.hysteresis(score, 0.65, 0.45)
    for cut in (1, 17, 80, 199):
        assert px.hysteresis(score[:cut], 0.65, 0.45) == full[:cut]


def test_hysteresis_nan_score_keeps_state():
    nan = float("nan")
    assert px.hysteresis([0.7, nan, 0.5, nan, 0.3], 0.65, 0.45) == [True, True, True, True, False]


def test_regime_flags_a_crowded_stretch_and_is_causal_end_to_end():
    n, split = 120, 60
    rng = np.random.default_rng(11)
    common = rng.normal(0, 0.01, n)
    ra = rng.normal(0, 0.01, n)
    rb = rng.normal(0, 0.01, n)
    rc = rng.normal(0, 0.01, n)
    for r in (ra, rb, rc):  # from `split` on all three follow the same driver
        r[split:] = common[split:] + rng.normal(0, 0.001, n - split)
    runs = [make_run(i, s, 10000 * np.cumprod(1 + r)) for i, s, r in (("a", "A", ra), ("b", "B", rb), ("c", "C", rc))]
    out = px.xray(runs, regime_window=20)
    timeline = out["regime"]["timeline"]
    states = [p["crowded"] for p in timeline]
    assert not any(states[:split])
    assert all(states[-20:])
    assert out["regime"]["segments"] and out["regime"]["segments"][-1]["end"] == timeline[-1]["time"]
    assert 0 < out["regime"]["crowded_share"] < 1
    # causal: dropping the last 30 days changes nothing before them
    cut = [make_run(r["id"], r["symbol"], [p["equity"] for p in r["equity"]][:n - 30]) for r in runs]
    shorter = px.xray(cut, regime_window=20)["regime"]["timeline"]
    assert [p["crowded"] for p in shorter] == states[:len(shorter)]
    assert [p["score"] for p in shorter] == [p["score"] for p in timeline[:len(shorter)]]


def test_regime_warmup_has_no_score():
    runs = [make_run("a", "A", walk(1, 40)), make_run("b", "B", walk(2, 40))]
    timeline = px.xray(runs, regime_window=20)["regime"]["timeline"]
    assert all(p["score"] is None and p["crowded"] is False for p in timeline[:19])
    assert timeline[19]["score"] is not None


# ---- endpoint

def seed_runs(client, dirs, symbols=("EURUSD", "GBPUSD"), days=14):
    write(dirs, "scripted", SCRIPTED)
    ids = []
    for k, symbol in enumerate(symbols):
        rows = []
        for d in range(days):
            price = 100 + (d * (k + 1)) % 7 + d * 0.3
            rows.append(("2024-01-%02d 10:00" % (d + 1), price, price, price, price, 1))
        ds = upload(client, csv(rows), symbol=symbol).json()["id"]
        response = backtest(client, ds, timeframe="D1", params={"close_at": -1}, config={"capital": 10000})
        assert response.status_code == 200, response.text
        ids.append(response.json()["id"])
    return ids


def test_endpoint_happy_path(client, dirs):
    a, b = seed_runs(client, dirs)
    response = client.post("/api/portfolio/xray", json={"run_ids": [a, b]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["labels"] == ["EURUSD", "GBPUSD"] and body["alignment"]["days"] >= 3
    assert "regime" in body and "correlation" in body


def test_endpoint_rejects_bad_input(client, dirs):
    a, b = seed_runs(client, dirs)
    assert client.post("/api/portfolio/xray", json={"run_ids": [a]}).status_code in (400, 422)
    assert client.post("/api/portfolio/xray", json={"run_ids": [a, a]}).status_code == 400
    assert client.post("/api/portfolio/xray", json={"run_ids": [a, "nope"]}).status_code == 404
    assert client.post("/api/portfolio/xray", json={"run_ids": [a, b], "weights": [1]}).status_code == 400
    assert client.post("/api/portfolio/xray", json={"run_ids": [a, b, a, b, a, b, a, b, a]}).status_code in (400, 422)
