import json
import math

import numpy as np
import pytest

from app import validation as v
from backtest_helpers import SCRIPTED, flat, load, run, write
from helpers import ms

DAY = 86400_000
SQRT252 = math.sqrt(252)


def days(n):
    return np.arange(n) * DAY + 1_700_000_000_000 // DAY * DAY


# ---- daily_mtm_metrics

def test_sharpe_is_daily_mtm_ddof1_sqrt252_and_uses_last_equity_of_each_day():
    t = days(4)
    equity = np.array([10100.0, 10100.0 * 0.99, 10000.0, 10200.0])
    r = np.diff(np.r_[10000.0, equity]) / np.r_[10000.0, equity][:-1]
    out = v.daily_mtm_metrics(t, equity, 10000.0)
    assert out["sharpe"] == pytest.approx(r.mean() / r.std(ddof=1) * SQRT252)
    # several bars in one day count once, with the last equity of the day
    t2 = np.r_[t[0], t[0] + 3600_000, t[1:]]
    e2 = np.r_[9000.0, equity]
    assert v.daily_mtm_metrics(t2, e2, 10000.0)["sharpe"] == pytest.approx(out["sharpe"])


def test_sharpe_guards_flat_curves_and_tiny_dispersion():
    t = days(30)
    assert v.daily_mtm_metrics(t, np.full(30, 10000.0), 10000.0)["sharpe"] is None
    drift = 10000.0 * (1 + 1e-14) ** np.arange(1, 31)
    assert v.daily_mtm_metrics(t, drift, 10000.0)["sharpe"] is None
    assert v.daily_mtm_metrics(days(1), np.array([10100.0]), 10000.0)["sharpe"] is None
    assert v.daily_mtm_metrics([], [], 10000.0)["sharpe"] is None


def test_non_positive_equity_is_safe_and_output_is_strict_json():
    t = days(6)
    equity = np.array([9000.0, 5000.0, 0.0, -500.0, 100.0, 200.0])
    out = v.daily_mtm_metrics(t, equity, 10000.0)
    json.dumps(out, allow_nan=False)
    assert out["max_drawdown_daily_percent"] == pytest.approx(100.0)


def test_var_cvar_convention_and_cvar_never_below_var():
    rng = np.random.default_rng(1)
    r = rng.normal(0.0005, 0.01, 400)
    equity = 10000.0 * np.cumprod(1 + r)
    out = v.daily_mtm_metrics(days(400), equity, 10000.0)
    for level in ("95", "99"):
        assert out["cvar_" + level] >= out["var_" + level] > 0
    assert out["var_99"] >= out["var_95"]
    k = math.ceil(400 * 0.05)
    expected = -np.sort(r)[k - 1]  # non-interpolating order statistic
    assert out["var_95"] == pytest.approx(expected)
    assert out["cvar_95"] == pytest.approx(-np.sort(r)[:k].mean())


def test_sortino_calmar_and_top_five_drawdown_episodes():
    equity = np.array([100, 110, 90, 95, 120, 100, 130, 60, 70, 140, 130, 150, 120, 150, 160.0]) * 100
    out = v.daily_mtm_metrics(days(len(equity)), equity, 10000.0)
    episodes = out["drawdown_episodes"]
    assert 1 <= len(episodes) <= 5
    depths = [e["depth_pct"] for e in episodes]
    assert depths == sorted(depths, reverse=True)
    worst = episodes[0]
    assert worst["depth_pct"] == pytest.approx((130 - 60) / 130 * 100)
    assert worst["start"] == days(len(equity))[6] and worst["trough"] == days(len(equity))[7]
    assert worst["recovery"] == days(len(equity))[9] and worst["duration_bars"] == 3
    assert out["sortino"] > 0 and out["calmar"] > 0
    # an episode that never recovers has no recovery time
    open_ = v.daily_mtm_metrics(days(3), np.array([11000.0, 9000.0, 9500.0]), 10000.0)
    assert open_["drawdown_episodes"][0]["recovery"] is None


def test_backtest_metrics_carry_the_daily_mtm_block(client, dirs):
    write(dirs, "scripted", SCRIPTED)
    ds = load(client, flat(10, 10, 16, 20, 20, 18))
    m = run(client, ds)["metrics"]
    for key in ("sharpe", "sortino", "calmar", "var_95", "cvar_95", "drawdown_episodes"):
        assert key in m
    assert m["sharpe"] is None  # a few minutes on one day have no daily dispersion


# ---- monte carlo

PNL = [120.0, -80.0, 45.0, 300.0, -150.0, 60.0, -20.0, 95.0, 210.0, -110.0, 30.0, -60.0]


def test_monte_carlo_is_deterministic_per_seed_and_bounded():
    a = v.monte_carlo_permutation(PNL, 10000.0, seed=7)
    assert a == v.monte_carlo_permutation(PNL, 10000.0, seed=7)
    assert a != v.monte_carlo_permutation(PNL, 10000.0, seed=8)
    assert a["n_simulations"] == 1000
    assert 0 < a["p_value_sharpe"] <= 1 and 0 < a["p_value_max_dd"] <= 1
    assert a["sharpe_p5"] <= a["sharpe_p95"]
    paths = a["equity_paths"]
    assert set(paths) == {"p5", "p25", "p50", "p75", "p95"}
    assert all(len(p) == len(PNL) + 1 for p in paths.values())
    assert all(p[0] == 10000.0 for p in paths.values())
    assert all(abs(p[-1] - (10000.0 + sum(PNL))) < 1e-6 for p in paths.values())  # same trades, same end
    json.dumps(a, allow_nan=False)


def test_monte_carlo_caps_equity_paths_at_400_points():
    pnl = [10.0, -5.0, 8.0, -3.0] * 300
    out = v.monte_carlo_permutation(pnl, 10000.0, n_simulations=50, seed=1)
    assert len(out["equity_paths"]["p50"]) == 400


def test_monte_carlo_rejects_ruin_and_too_few_trades():
    with pytest.raises(ValueError, match="<= 0"):
        v.monte_carlo_permutation([-6000.0, -5000.0, 100.0], 10000.0)
    with pytest.raises(ValueError):
        v.monte_carlo_permutation([50.0], 10000.0)
    with pytest.raises(ValueError):
        v.monte_carlo_permutation([50.0, float("nan")], 10000.0)


# ---- bootstrap

def test_bootstrap_ci_orders_and_is_deterministic():
    rng = np.random.default_rng(3)
    equity = 10000.0 * np.cumprod(1 + rng.normal(0.002, 0.01, 250))
    a = v.bootstrap_sharpe_ci(equity, n_bootstrap=500, seed=5)
    assert a == v.bootstrap_sharpe_ci(equity, n_bootstrap=500, seed=5)
    assert a["ci_lower"] <= a["median_sharpe"] <= a["ci_upper"]
    assert a["ci_lower"] > 0 and a["prob_positive"] > 0.9 and a["confidence"] == 0.95
    json.dumps(a, allow_nan=False)


def test_bootstrap_flat_curve_has_no_ci_and_bad_equity_is_rejected():
    out = v.bootstrap_sharpe_ci(np.full(50, 10000.0), n_bootstrap=100)
    assert out["ci_lower"] is None and out["prob_positive"] is None
    with pytest.raises(ValueError):
        v.bootstrap_sharpe_ci(np.array([10000.0, -5.0, 10.0]))


# ---- PSR / DSR

def test_moments_use_per_observation_sharpe_and_non_excess_kurtosis():
    r = np.random.default_rng(11).normal(0.001, 0.01, 200_000)
    m = v.sharpe_moments(r)
    assert m["sharpe"] == pytest.approx(r.mean() / r.std(ddof=1))
    assert abs(m["sharpe"]) < 0.5  # not annualised
    assert m["kurtosis"] == pytest.approx(3.0, abs=0.05)  # Gaussian = 3.0, never 0.0


def test_psr_matches_the_closed_form_with_kurtosis_three():
    r = np.random.default_rng(2).normal(0.001, 0.01, 500)
    m = v.sharpe_moments(r)
    sr, n = m["sharpe"], m["n"]
    z = (sr - 0.0) * math.sqrt(n - 1) / math.sqrt(1 - m["skew"] * sr + (m["kurtosis"] - 1) / 4 * sr ** 2)
    from statistics import NormalDist
    assert v.probabilistic_sharpe_ratio(r) == pytest.approx(NormalDist().cdf(z))
    # excess kurtosis (0 for Gaussian) in the denominator would give a visibly different value
    wrong = (sr) * math.sqrt(n - 1) / math.sqrt(1 - m["skew"] * sr + (m["kurtosis"] - 3 - 1) / 4 * sr ** 2)
    assert v.probabilistic_sharpe_ratio(r) != pytest.approx(NormalDist().cdf(wrong), abs=1e-9)
    assert v.probabilistic_sharpe_ratio(r, sr_benchmark=sr) == pytest.approx(0.5)


def test_dsr_penalises_more_trials_and_equals_psr_for_one_trial():
    r = np.random.default_rng(4).normal(0.0008, 0.01, 500)
    one = v.deflated_sharpe_ratio(r, 1)
    assert one == pytest.approx(v.probabilistic_sharpe_ratio(r))
    ten, hundred = v.deflated_sharpe_ratio(r, 10), v.deflated_sharpe_ratio(r, 100)
    assert 0 <= hundred < ten < one <= 1
    with pytest.raises(ValueError):
        v.deflated_sharpe_ratio(r, 0)


def test_psr_dsr_degenerate_input_is_none():
    assert v.probabilistic_sharpe_ratio(np.zeros(50)) is None
    assert v.deflated_sharpe_ratio([0.01], 5) is None


# ---- purged walk-forward

def test_splits_are_chronological_with_embargo_gaps():
    splits = v.purged_walk_forward_splits(1000, 4, 0.7, 10)
    assert len(splits) == 4
    for s in splits:
        assert s["train_start"] < s["train_end"] and s["test_start"] < s["test_end"]
        assert s["test_start"] - s["train_end"] >= 10  # end exclusive: the gap is the embargo
    for a, b in zip(splits, splits[1:]):
        assert b["train_start"] - a["test_end"] >= 10
    assert splits[-1]["test_end"] <= 1000
    assert v.detect_boundary_leakage(splits, 10) == []


def test_boundary_leakage_catches_an_off_by_one():
    good = v.purged_walk_forward_splits(200, 2, 0.5, 5)
    bad = [dict(s, test_start=s["train_end"] + 4) for s in good]
    assert v.detect_boundary_leakage(bad, 5)
    overlap = [dict(good[0]), dict(good[1], train_start=good[0]["test_end"] - 1)]
    assert v.detect_boundary_leakage(overlap, 5)
    assert v.detect_boundary_leakage([dict(good[0], test_start=good[0]["train_end"])], 0) == []


@pytest.mark.parametrize("args", [(100, 0, 0.7, 0), (100, 3, 1.0, 0), (100, 3, 0.7, -1), (10, 5, 0.5, 5)])
def test_split_arguments_are_validated(args):
    with pytest.raises(ValueError):
        v.purged_walk_forward_splits(*args)


# ---- endpoints

def walk_forward(client, dataset, **extra):
    body = {"dataset_id": dataset, "strategy": "scripted", "timeframe": "M1", "n_folds": 2,
            "train_ratio": 0.5, "embargo_bars": 2, "params": {"enter_at": 0, "close_at": 3}}
    body.update(extra)
    return client.post("/api/backtests/walk-forward", json=body)


def trade_strategy(dirs):
    write(dirs, "pulse", '''
def on_bar(ctx):
    if ctx.index % 4 == 0:
        ctx.buy()
    elif ctx.index % 4 == 2:
        ctx.close()
''')


def test_validate_endpoint_runs_and_stores_the_result(client, dirs):
    trade_strategy(dirs)
    ds = load(client, flat(*[10 + (i % 7) * 0.5 + i * 0.01 for i in range(80)]))
    stored = run(client, ds, strategy="pulse")
    assert len(stored["trades"]) >= 10
    response = client.post("/api/runs/%s/validate" % stored["id"], json={"n_trials": 5, "seed": 3, "n_simulations": 200})
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) >= {"monte_carlo", "bootstrap", "psr", "dsr", "n_trials", "seed"}
    assert body["n_trials"] == 5 and body["monte_carlo"]["n_simulations"] == 200
    again = client.post("/api/runs/%s/validate" % stored["id"], json={"n_trials": 5, "seed": 3, "n_simulations": 200}).json()
    assert again == body
    assert client.get("/api/backtests/%s" % stored["id"]).json()["validation"] == body
    assert client.post("/api/runs/nope/validate", json={}).status_code == 404
    assert client.post("/api/runs/%s/validate" % stored["id"], json={"n_trials": 0}).status_code == 422


def test_validate_reports_a_rejected_monte_carlo_section(client, dirs):
    write(dirs, "scripted", SCRIPTED)
    ds = load(client, flat(10, 11, 12, 13, 14))
    stored = run(client, ds, params={"enter_at": 0, "close_at": 2})  # one trade only
    body = client.post("/api/runs/%s/validate" % stored["id"], json={}).json()
    assert "error" in body["monte_carlo"]


def test_walk_forward_endpoint_and_csv(client, dirs):
    write(dirs, "scripted", SCRIPTED)
    ds = load(client, flat(*range(10, 70)))
    response = walk_forward(client, ds)
    assert response.status_code == 200, response.text
    body = response.json()
    folds = body["folds"]
    assert len(folds) == 2 and body["kind"] == "walk-forward" and body["embargo_bars"] == 2
    t0 = ms("2024-01-02 10:00")
    for f in folds:
        assert f["test_start"] - f["train_end"] >= 2
        assert f["test_start_time"] >= t0 and f["train_start_time"] < f["test_start_time"]
        assert f["test"]["trades"] is not None
    csv = client.get("/api/runs/%s/walk-forward.csv" % body["id"])
    assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
    lines = csv.text.strip().splitlines()
    assert lines[0].startswith("fold,train_start") and len(lines) == 3
    plain = run(client, ds)
    assert client.get("/api/runs/%s/walk-forward.csv" % plain["id"]).status_code == 404


def test_walk_forward_rejects_bad_arguments(client, dirs):
    write(dirs, "scripted", SCRIPTED)
    ds = load(client, flat(*range(10, 30)))
    assert walk_forward(client, ds, n_folds=0).status_code == 422
    assert walk_forward(client, ds, train_ratio=1.0).status_code == 422
    assert walk_forward(client, ds, n_folds=15, embargo_bars=5).status_code == 400
