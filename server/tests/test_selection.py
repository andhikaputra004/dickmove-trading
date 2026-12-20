"""DIAGNOSIS 06 (K6.1-K6.3): grid, chronological folds, criteria, ranking and the overfitting report, by hand."""
import numpy as np
import pytest

from app import selection


def cell(trades, net, dd=1.0):
    return {"trades": trades, "net_profit": net, "max_drawdown_percent": dd}


# 2 folds x 3 candidates (one axis, so A-B and B-C are neighbours); numbers chosen to be easy to check by hand
GRID = selection.candidates([{"param": "x", "values": [1, 2, 3]}])
MATRIX = [
    [  # fold 1
        {"train": cell(20, 100), "test": cell(20, 40, 5), "test_cost": cell(20, 10)},   # A: train 5, test 2
        {"train": cell(20, 160), "test": cell(20, 20, 4), "test_cost": cell(20, 30)},   # B: train 8, test 1
        {"train": cell(20, 60), "test": cell(10, 10, 1), "test_cost": cell(10, -10)},   # C: train 3, test 1
    ],
    [  # fold 2
        {"train": cell(30, 90), "test": cell(30, 30, 8), "test_cost": cell(30, 10)},    # A: train 3, test 1
        {"train": cell(20, 60), "test": cell(20, 40, 12), "test_cost": cell(20, 20)},   # B: train 3, test 2
        {"train": cell(30, 150), "test": cell(10, -30, 1), "test_cost": cell(10, -10)},  # C: train 5, test -3
    ],
]
CRITERIA = selection.normalize_criteria({"weights": {"expectancy": 2, "cost": 2}, "min_test_trades": 30})


def test_grid_order_and_coordinates():
    grid = selection.candidates([{"param": "a", "values": [1, 2]}, {"param": "b", "values": [10, 20, 30]}])
    assert len(grid) == 6
    assert grid[0] == {"index": 0, "params": {"a": 1, "b": 10}, "coords": [0, 0]}
    assert grid[4]["params"] == {"a": 2, "b": 20} and grid[4]["coords"] == [1, 1]


@pytest.mark.parametrize("axes", [
    [], [{"param": "a", "values": [1]}] * 3, [{"param": "a", "values": [1]}, {"param": "a", "values": [2]}],
    [{"param": "a", "values": []}], [{"param": "a", "values": list(range(26))}],
    [{"param": "a", "values": list(range(6))}, {"param": "b", "values": list(range(6))}],
])
def test_bad_grids_are_refused(axes):
    with pytest.raises(selection.Rejected):
        selection.candidates(axes)


@pytest.mark.parametrize("raw", [None, "x", [], {"weights": {"nope": 1}}, {"weights": {c: 0 for c in selection.COMPONENTS}},
                                 {"weights": {"cost": -1}}, {"cost_multiplier": 0.5}, {"min_test_trades": 0},
                                 {"min_test_trades": 1.5}, {"weights": {"cost": True}}])
def test_criteria_must_be_complete_and_sane(raw):
    with pytest.raises(selection.Rejected):
        selection.normalize_criteria(raw)


def test_criteria_defaults_are_filled_in():
    criteria = selection.normalize_criteria({})
    assert criteria["cost_multiplier"] == 1.5 and criteria["min_test_trades"] == 30
    assert set(criteria["weights"]) == set(selection.COMPONENTS)


def test_neighbours_differ_by_one_step_on_one_axis():
    grid = selection.candidates([{"param": "a", "values": [1, 2]}, {"param": "b", "values": [1, 2]}])
    coords = [c["coords"] for c in grid]
    assert sorted(selection.neighbours(coords, 0)) == [1, 2]      # not the diagonal
    assert sorted(selection.neighbours(coords, 3)) == [1, 2]


def test_percentile_ranks_share_ties():
    assert selection.percentile_ranks([5]) == [1.0]
    assert selection.percentile_ranks([1, 2, 3]) == [0.0, 0.5, 1.0]
    assert selection.percentile_ranks([2, 2]) == [0.5, 0.5]
    assert selection.percentile_ranks([1, 2, 2]) == [0.0, 0.75, 0.75]


def test_final_boundary_snaps_to_a_day_start_and_needs_room():
    days = np.arange(0, 100 * 86400, 86400)
    assert selection.final_boundary(0, 99 * 86400, days, 0.2) == 80 * 86400   # 79.2 -> next day start
    with pytest.raises(selection.Rejected):
        selection.final_boundary(0, 99 * 86400, days, 1.0)
    with pytest.raises(selection.Rejected):
        selection.final_boundary(0, 86400 * 0.5, np.array([0]), 0.2)


@pytest.mark.parametrize("start, end, hit", [
    (None, None, True), (0, 79, False), (0, 80, True), (80, None, True), (95, 99, True), (101, 120, False),
    (None, 79, False), (70, 85, True), (90, 150, True),
])
def test_intersects(start, end, hit):
    assert selection.intersects(start, end, 80, 100) is hit


def test_folds_are_chronological_and_inside_the_development_bars():
    folds = selection.fold_windows(300, 3, 0.7, 5)
    assert len(folds) == 3
    for fold in folds:
        assert fold["train_end"] + 5 <= fold["test_start"] and fold["test_end"] <= 300
    assert folds[1]["train_start"] >= folds[0]["test_end"]


def test_a_fold_that_touches_the_final_bars_is_refused():
    fold = {"fold": 1, "train_start": 0, "train_end": 70, "test_start": 70, "test_end": 120}
    with pytest.raises(AssertionError):
        selection.assert_chronological([fold], 100)
    overlapping = [{"fold": 1, "train_start": 0, "train_end": 50, "test_start": 50, "test_end": 80},
                   {"fold": 2, "train_start": 70, "train_end": 90, "test_start": 90, "test_end": 100}]
    with pytest.raises(AssertionError):
        selection.assert_chronological(overlapping, 100)
    reversed_ = {"fold": 1, "train_start": 0, "train_end": 60, "test_start": 50, "test_end": 80}
    with pytest.raises(AssertionError):
        selection.assert_chronological([reversed_], 100)


def test_too_short_data_is_rejected():
    with pytest.raises(selection.Rejected):
        selection.fold_windows(3, 5, 0.7, 0)


def test_pick_uses_train_only_and_breaks_ties_to_the_lowest_index():
    assert selection.pick(MATRIX, 0) == 1     # B: train 8
    assert selection.pick(MATRIX, 1) == 2     # C: train 5
    tie = [[{"train": cell(10, 30)}, {"train": cell(10, 30)}]]
    assert selection.pick(tie, 0) == 0
    few = [[{"train": cell(4, 400)}, {"train": cell(5, 5)}]]
    assert selection.pick(few, 0) == 1        # 4 trades is too few to pick on


def test_ranking_by_hand():
    out = selection.evaluate(GRID, MATRIX, CRITERIA)
    ranking = out["ranking"]
    by = {r["index"]: r for r in ranking}
    assert by[0]["expectancy"] == pytest.approx(1.4) and by[0]["test_trades"] == 50
    assert by[1]["expectancy"] == pytest.approx(1.5) and by[1]["cost_expectancy"] == pytest.approx(1.25)
    assert by[0]["cost_expectancy"] == pytest.approx(0.4)
    assert by[2]["eligible"] is False and by[2]["test_trades"] == 20 and "20 < syarat 30" in by[2]["reason"]
    assert by[0]["worst_drawdown_percent"] == 8 and by[1]["worst_drawdown_percent"] == 12
    assert by[0]["sensitivity"] == pytest.approx(-0.1 / 2.9) and by[1]["sensitivity"] == pytest.approx(1.3 / 1.7)
    assert by[0]["stability"] == by[1]["stability"] == 1.0
    # A: stability .5, drawdown 1, expectancy 0, sensitivity 1, cost 0 -> (.5 + 1 + 0 + 1 + 0) / 7 with weights 1,1,2,1,2
    assert by[0]["score"] == pytest.approx((0.5 + 1 + 0 + 1 + 0) / 7)
    assert by[1]["score"] == pytest.approx((0.5 + 0 + 2 + 0 + 2) / 7)
    assert [r["index"] for r in ranking] == [1, 0, 2] and [r["rank"] for r in ranking] == [1, 2, 3]


def test_ineligible_candidates_rank_last_whatever_their_numbers():
    matrix = [[{"train": cell(20, 100), "test": cell(2, 900), "test_cost": cell(2, 900)},
               {"train": cell(20, 100), "test": cell(40, 4), "test_cost": cell(40, 0)}]]
    grid = selection.candidates([{"param": "x", "values": [1, 2]}])
    ranking = selection.evaluate(grid, matrix, selection.normalize_criteria({"min_test_trades": 30}))["ranking"]
    assert [r["index"] for r in ranking] == [1, 0]


def test_nobody_eligible_gives_a_ranking_without_scores():
    ranking = selection.evaluate(GRID, MATRIX, selection.normalize_criteria({"min_test_trades": 500}))["ranking"]
    assert len(ranking) == 3 and all(r["score"] is None and r["eligible"] is False for r in ranking)


def test_overfitting_by_hand():
    report = selection.evaluate(GRID, MATRIX, CRITERIA)["overfitting"]
    assert report["n_candidates"] == 3 and report["n_folds"] == 2 and report["n_backtests"] == 3 * 3 * 2
    first, second = report["folds"]
    assert first["candidate"] == 1 and first["train_expectancy"] == 8 and first["test_expectancy"] == 1
    assert first["degradation_percent"] == pytest.approx(87.5)
    assert second["candidate"] == 2 and second["test_expectancy"] == -3 and second["degradation_percent"] == pytest.approx(160)
    assert report["mean_degradation_percent"] == pytest.approx(123.75)
    assert report["walk_forward_efficiency"] == pytest.approx(-1 / 6.5)
    assert first["oos_percentile"] == pytest.approx(0.25) and second["oos_percentile"] == 0.0
    assert report["mean_oos_percentile"] == pytest.approx(0.125) and report["share_below_median"] == 1.0


def test_a_fold_without_a_pick_is_reported_not_hidden():
    matrix = [[{"train": cell(1, 5), "test": cell(5, 5), "test_cost": cell(5, 5)}]]
    report = selection.evaluate(selection.candidates([{"param": "x", "values": [1]}]), matrix, CRITERIA)["overfitting"]
    assert report["folds"][0]["candidate"] is None and report["mean_degradation_percent"] is None
    assert report["walk_forward_efficiency"] is None


def test_switch_off(monkeypatch):
    assert selection.enabled()
    monkeypatch.setenv("DICKMOVE_DIAG_SELECTION", "0")
    assert not selection.enabled()
