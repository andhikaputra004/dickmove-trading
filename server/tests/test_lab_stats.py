"""Q3: paired daily series, stationary bootstrap, Holm and the verdict gates."""
import numpy as np
import pytest

from app.lab import stats

RUST = stats.native() is not None


def rows(equity, fold=1, quality=None, start=1):
    return [{"fold": fold, "session_date": "2024-01-%02d" % (start + i), "equity_close": value,
             "quality": (quality or {}).get(start + i, "ok")} for i, value in enumerate(equity)]


def test_identical_arms_give_zero_and_are_never_promoted():
    arm = rows([10000, 10010, 9990])
    pairs = stats.daily_pairs(arm, arm, 10000)
    assert pairs["values"] == [0, 0, 0]
    out = stats.estimate(pairs["values"], pairs["domains"], delta=0, block=5, replicates=500, seed=1)
    assert (out["estimate"], out["ci_low"], out["ci_high"], out["p"]) == (0, None, None, 1.0)  # no variation at all


def test_three_bp_case_and_flat_days_stay_in_the_series():
    control = rows([10005, 10005])
    treatment = rows([10008, 10008])
    assert stats.daily_pairs(control, treatment, 10000)["values"] == [3.0, 0.0]


def test_folds_start_from_capital_again():
    control = rows([10005]) + rows([10000], fold=2, start=9)
    treatment = rows([10008]) + rows([10001], fold=2, start=9)
    pairs = stats.daily_pairs(control, treatment, 10000)
    assert pairs["values"] == [3.0, 1.0] and pairs["domains"] == [1, 1]


def test_a_data_break_splits_the_bootstrap_domain():
    arm = rows([10000] * 5, quality={3: "gap"})
    assert stats.daily_pairs(arm, arm, 10000)["domains"] == [2, 3]


@pytest.mark.parametrize("broken", [lambda r: r[:-1], lambda r: r + r[-1:],
                                    lambda r: r[:-1] + [dict(r[-1], equity_close=None)]])
def test_missing_duplicated_or_empty_days_block_the_pairing(broken):
    arm = rows([10000, 10001, 10002])
    with pytest.raises(stats.Unpaired):
        stats.daily_pairs(arm, broken(arm), 10000)


def test_holm_keeps_only_the_first_of_three():
    adjusted = stats.holm([0.01, 0.03, 0.04])
    assert adjusted == pytest.approx([0.03, 0.06, 0.06])
    assert [p <= 0.05 for p in adjusted] == [True, False, False]
    assert stats.holm([0.04, 1.0, 0.01]) == pytest.approx([0.08, 1.0, 0.03])
    assert stats.holm([]) == []


@pytest.mark.skipif(not RUST, reason="Rust module not built")
@pytest.mark.parametrize("seed,block", [(0, 1), (1729, 2), (5, 5), (2 ** 40, 10)])
def test_rust_bootstrap_is_bit_identical_to_python(seed, block):
    values = np.random.default_rng(3).normal(0, 7, 317)
    domains = [100, 1, 216]
    python = stats.bootstrap_means(values, domains, block, 400, seed, backend="python")
    rust = stats.bootstrap_means(values, domains, block, 400, seed, backend="rust")
    assert np.array_equal(python, rust)


def test_blocks_never_cross_domains():
    values = np.r_[np.zeros(10), np.full(30, 100.0)]
    means = stats.bootstrap_means(values, [10, 30], 5, 200, 1, backend="python")
    assert np.all(means == 75.0)


def test_interval_and_one_sided_p_for_a_clear_effect():
    values = np.random.default_rng(1).normal(5, 1, 200)
    out = stats.estimate(values, [200], delta=0, block=5, replicates=2000, seed=1729)
    assert 4.5 < out["ci_low"] < out["estimate"] < out["ci_high"] < 5.5
    assert out["p"] < 1e-6 and out["method"] == stats.METHOD
    assert stats.estimate(values, [200], delta=10, block=5, replicates=2000, seed=1729)["p"] > 0.999


def gate(**change):
    base = {"ci_low": 1.0, "p_adj": 0.01, "delta": 0.0, "stress_mean": 0.5, "drawdown_percent": 5.0,
            "max_drawdown_percent": 20.0, "fills": {"control": [30, 40], "bos": [31, 30]}, "days": [100, 120],
            "block": 5, "min_fills": 30}
    return stats.verdict(**dict(base, **change))


def test_gates(monkeypatch):
    assert gate()["outcome"] == "descriptive"  # the inference did not pass the null calibration
    monkeypatch.setattr(stats, "CALIBRATED", True)
    assert gate()["outcome"] == "review"
    assert gate(fills={"control": [30, 29], "bos": [31, 30]})["outcome"] == "insufficient"
    assert gate(days=[99, 120])["outcome"] == "insufficient"
    for change in ({"ci_low": 0.0}, {"p_adj": 0.051}, {"stress_mean": 0.0}, {"drawdown_percent": 20.1}):
        assert gate(**change)["outcome"] == "not_passed", change


def test_lag_one_autocorrelation_stays_inside_a_domain():
    assert stats.autocorrelation([1, -1, 1, -1], [4]) == pytest.approx(-0.75)
    assert stats.autocorrelation([1, -1, 1, -1], [1, 1, 1, 1]) == 0.0
    assert stats.autocorrelation([2, 2, 2], [3]) == 0.0
