"""Q7: paired resampling, drawdown paths, Monte Carlo error and regimes that only look back."""
import numpy as np
import pytest

from app.lab import kernels, robustness

from research_helpers import study
from test_lab_api import attempt, frozen, ok, synthetic


def rows(control, bos, fold=1, quality=None):
    out = []
    for arm, deltas in (("control", control), ("bos", bos)):
        equity = 100.0
        for i, delta in enumerate(deltas):
            equity += delta
            out.append({"fold": fold, "arm": arm, "cost_case": "base", "session_date": "2024-01-%02d" % (i + 1),
                        "equity_close": equity, "net_delta": delta, "quality": (quality or {}).get(i, "ok")})
    return out


def test_identical_arms_differ_by_exactly_zero_in_every_replicate():
    table = robustness.table(rows([5, -3, 2, 7, -1, 4], [5, -3, 2, 7, -1, 4]), "base")
    out = robustness.resample(table, 100.0, 0.0, 3, 500, 1729)
    assert out["delta_bp"]["estimate"] == 0.0 and out["delta_bp"]["ci"] == [None, None] and out["degenerate"]


def test_opposite_assets_cancel_because_both_columns_use_the_same_days():
    values = np.array([[5.0, -5.0], [-2.0, 2.0], [9.0, -9.0], [1.0, -1.0]])
    stats = kernels.path_stats(values, [4], [4], 2.0, 300, 3, 100.0)
    assert np.all(stats["mean"].sum(axis=1) == 0)


def test_equity_100_120_90_is_a_quarter_drawdown():
    table = robustness.table(rows([20, -30], [20, -30]), "base")
    assert robustness.observed(table, 100.0)[1]["bos"]["max_drawdown_percent"] == 25.0


@pytest.mark.parametrize("seed", [1, 7])
def test_path_stats_are_the_same_in_rust_and_python(seed):
    if kernels.native() is None:
        pytest.skip("tanpa modul Rust")
    values = np.random.default_rng(seed).normal(0, 30, (57, 4))
    args = (values, [20, 10, 27], [30, 27], 5.0, 400, 1729, 1000.0)
    fast, slow = kernels.path_stats(*args, backend="rust"), kernels.path_stats(*args, backend="python")
    for key in ("mean", "drawdown", "underwater"):
        np.testing.assert_allclose(fast[key], slow[key], atol=1e-8)


def test_bad_tables_are_refused():
    with pytest.raises(ValueError):
        kernels.path_stats(np.array([[1.0, np.nan]]), [1], [1], 2.0, 10, 1, 100.0)
    broken = [r for r in rows([1, 2, 3], [1, 2, 3]) if not (r["arm"] == "bos" and r["session_date"].endswith("02"))]
    with pytest.raises(ValueError):
        robustness.table(broken, "base")


def test_regimes_look_only_backwards():
    closes = list(100 + np.cumsum(np.random.default_rng(3).normal(0, 1, 120)))
    train = [i < 70 for i in range(120)]
    before = robustness.regimes(closes, train)
    changed = closes[:90] + [c * 4 for c in closes[90:]]
    assert robustness.regimes(changed, train)["states"][:91] == before["states"][:91]
    assert before["states"][:21] == ["unknown"] * 21 and {"high", "normal"} <= set(before["states"])


def run(client, protocol, attempt_id, key="r1", **params):
    body = dict({"attempt_id": attempt_id, "replicates": 300}, **params)  # 300 = the attempt's own
    return study(client, "/api/lab/robustness", body, key)


def test_robustness_study_of_a_finished_attempt(client):
    _, protocol = frozen(client, synthetic(days=80))
    done = attempt(client, protocol)
    out = run(client, protocol, done["attempt"]["id"])
    result = out["result"]
    primary = result["lengths"]["5"]["base"]
    assert primary["delta_bp"]["estimate"] == pytest.approx(done["evidence"]["primary"]["estimate"], abs=1e-9)
    assert primary["delta_bp"]["ci"] == pytest.approx(
        [done["evidence"]["primary"]["ci_low"], done["evidence"]["primary"]["ci_high"]], abs=1e-9)
    assert primary["p"] == done["evidence"]["primary"]["p"] and primary["p_adj"] >= primary["p"]
    assert {"2", "5", "10"} <= set(result["lengths"]) and set(result["lengths"]["5"]) == {"base", "x1.5", "x2"}
    fold = primary["folds"][0]["arms"]["bos"]
    assert fold["drawdown_percent"]["q50"] <= fold["drawdown_percent"]["q95"]
    limit = fold["over_limit"]
    assert limit["ci"][0] <= limit["probability"] <= limit["ci"][1] and limit["mcse"] >= 0
    assert result["state_label"] == "filtered" and result["fan"]["points"]
    assert len(result["draws_digest"]) == 64 and result["diagnostics"]["iid"] and result["diagnostics"]["moving_block"]
    assert result["regimes"]["folds"][0]["states"].keys() == {"high", "normal", "unknown"}
    assert out["evidence"] and out["study"]["sources"]["attempt_id"] == done["attempt"]["id"]
    again = run(client, protocol, done["attempt"]["id"], "r2")["result"]
    assert again["draws_digest"] == result["draws_digest"]
