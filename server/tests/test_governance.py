import pytest

from backtest_helpers import SCRIPTED, backtest, flat, load, run, write
from helpers import ms

UP = flat(100, 100, 100, 100, 110, 110, 110, 110, 120, 120)
COSTLY = {"spread": 1.0, "commission": 0.5, "slippage": 0.5}


def seed(client, dirs):
    write(dirs, "scripted", SCRIPTED)
    return load(client, UP)


# ---- research modes

def test_locked_mode_rejects_a_second_run_of_the_same_combination(client, dirs):
    ds = seed(client, dirs)
    first = backtest(client, ds, research_mode="locked", study_id="s1")
    assert first.status_code == 200, first.text
    again = backtest(client, ds, research_mode="locked", study_id="s1")
    assert again.status_code == 409
    # another range is another combination
    other = backtest(client, ds, research_mode="locked", study_id="s1", start=ms("2024-01-02 10:02"))
    assert other.status_code == 200, other.text


def test_locked_conflict_ignores_params_but_not_strategy_content(client, dirs):
    ds = seed(client, dirs)
    assert backtest(client, ds, research_mode="locked").status_code == 200
    assert backtest(client, ds, research_mode="locked", params={"enter_at": 2}).status_code == 409
    write(dirs, "scripted", SCRIPTED + "\n# changed\n")
    assert backtest(client, ds, research_mode="locked").status_code == 200


def test_explore_mode_never_locks_and_default_is_explore(client, dirs):
    ds = seed(client, dirs)
    assert run(client, ds)["snapshot"]["research_mode"] == "explore"
    assert backtest(client, ds).status_code == 200
    assert backtest(client, ds, research_mode="explore").status_code == 200


def test_locked_run_that_fails_does_not_burn_the_lock(client, dirs):
    ds = seed(client, dirs)
    assert backtest(client, ds, research_mode="locked", config={"capital": -1}).status_code == 400
    assert backtest(client, ds, research_mode="locked").status_code == 200


def test_strict_mode_needs_a_study_and_unknown_mode_is_rejected(client, dirs):
    ds = seed(client, dirs)
    assert backtest(client, ds, research_mode="strict").status_code == 400
    assert backtest(client, ds, research_mode="strict", study_id="s").status_code == 200
    assert backtest(client, ds, research_mode="yolo").status_code == 422


# ---- trial count -> DSR

def test_trial_count_counts_distinct_trials_per_study(client, dirs):
    ds = seed(client, dirs)
    counts = [run(client, ds, study_id="a", params={"enter_at": i})["snapshot"]["trial_count"] for i in (0, 1, 2)]
    assert counts == [1, 2, 3]
    assert run(client, ds, study_id="a", params={"enter_at": 1})["snapshot"]["trial_count"] == 3  # a repeat
    assert run(client, ds, study_id="b")["snapshot"]["trial_count"] == 1
    assert "trial_count" not in run(client, ds)["snapshot"] or run(client, ds)["snapshot"]["trial_count"] is None


def test_validate_takes_n_trials_from_the_study_unless_given(client, dirs):
    ds = load(client, [(100 + i % 7, 101 + i % 7, 99 + i % 7, 100 + (i * 3) % 7) for i in range(200)])
    write(dirs, "scripted", SCRIPTED)
    for i in range(4):
        r = run(client, ds, study_id="s", params={"enter_at": i, "close_at": 150})
    auto = client.post("/api/runs/%s/validate" % r["id"], json={"n_simulations": 10, "n_bootstrap": 10}).json()
    assert auto["n_trials"] == 4 and auto["n_trials_source"] == "study"
    manual = client.post("/api/runs/%s/validate" % r["id"], json={"n_trials": 9, "n_simulations": 10,
                                                                  "n_bootstrap": 10}).json()
    assert manual["n_trials"] == 9 and manual["n_trials_source"] == "request"
    plain = run(client, ds, params={"enter_at": 1, "close_at": 150})
    assert client.post("/api/runs/%s/validate" % plain["id"], json={"n_simulations": 10, "n_bootstrap": 10}
                       ).json()["n_trials"] == 1


# ---- cost sensitivity

def sensitivity(client, run_id, **body):
    return client.post("/api/research/cost-sensitivity", json=dict(run_id=run_id, **body))


def test_cost_sensitivity_replays_the_matrix_and_finds_break_even(client, dirs):
    ds = seed(client, dirs)
    stored = run(client, ds, config=dict(COSTLY, lots=1.0), params={"close_at": 9})
    assert stored["snapshot"]["strategy"]["sha256"] and stored["snapshot"]["dataset"]["sha256"]
    response = sensitivity(client, stored["id"])
    assert response.status_code == 200, response.text
    body = response.json()
    rows = [r for r in body["scenarios"] if r["swap"]]
    assert [r["multiplier"] for r in rows] == [0, 1, 1.5, 2]
    profits = [r["metrics"]["net_profit"] for r in rows]
    assert profits == sorted(profits, reverse=True) and profits[0] > profits[-1]
    assert rows[1]["metrics"]["net_profit"] == pytest.approx(stored["metrics"]["net_profit"])
    be = body["break_even_multiplier"]
    assert be is not None and be > 0
    # at the break-even multiplier the replayed profit is ~zero
    check = sensitivity(client, stored["id"], multipliers=[be]).json()["scenarios"][0]["metrics"]["net_profit"]
    assert abs(check) < 0.05 * abs(profits[0])


def test_cost_sensitivity_swap_toggle_and_no_break_even_without_costs(client, dirs):
    ds = seed(client, dirs)
    stored = run(client, ds, config={"swap_long": -5.0}, params={"close_at": 9})
    body = sensitivity(client, stored["id"]).json()
    assert {r["swap"] for r in body["scenarios"]} == {True, False}
    assert body["break_even_multiplier"] is None  # costs are zero, scaling them changes nothing
    only = sensitivity(client, stored["id"], swap_toggle=False).json()
    assert {r["swap"] for r in only["scenarios"]} == {True}


def test_cost_sensitivity_fails_closed_when_the_strategy_file_changes(client, dirs):
    ds = seed(client, dirs)
    stored = run(client, ds, config=COSTLY)
    write(dirs, "scripted", SCRIPTED + "\n# edited\n")
    response = sensitivity(client, stored["id"])
    assert response.status_code == 409 and "strategi" in response.json()["detail"]


def test_cost_sensitivity_fails_closed_when_the_dataset_changes(client, dirs):
    ds = seed(client, dirs)
    stored = run(client, ds, config=COSTLY)
    path = dirs / "data" / "candles" / ("%s.parquet" % ds)
    path.write_bytes(path.read_bytes() + b"\0")
    response = sensitivity(client, stored["id"])
    assert response.status_code == 409 and "dataset" in response.json()["detail"]


def test_cost_sensitivity_rejects_unknown_runs_walk_forward_and_bad_multipliers(client, dirs):
    ds = seed(client, dirs)
    assert sensitivity(client, "nope").status_code == 404
    stored = run(client, ds)
    assert sensitivity(client, stored["id"], multipliers=[-1]).status_code == 422
    assert sensitivity(client, stored["id"], multipliers=[]).status_code == 422


# ---- AST warnings

def check(client, source=None, name=None):
    return client.post("/api/strategies/check", json={"source": source} if source is not None else {"name": name})


def codes(response):
    return sorted(w["code"] for w in response.json()["warnings"])


def test_check_warns_on_private_context_access_and_negative_shift(client, dirs):
    src = ("def on_bar(ctx):\n    x = ctx._order\n    y = ctx.close_series.shift(-1)\n"
           "    z = ctx.close_series.shift(periods=-3)\n    w = ctx.close_series.shift(2)\n")
    response = check(client, src)
    assert response.status_code == 200 and response.json()["ok"] is True
    assert codes(response) == ["negative_shift", "negative_shift", "private_ctx"]
    assert {w["line"] for w in response.json()["warnings"]} == {2, 3, 4}


def test_check_is_quiet_for_clean_code_and_reports_syntax_errors(client, dirs):
    assert check(client, "def on_bar(ctx):\n    ctx.buy()\n    s = ctx.close_series.shift(1)\n").json() == \
        {"ok": True, "error": None, "warnings": [], "uses_mtf": False, "higher_timeframes": [], "mtf_params": []}
    bad = check(client, "x = = 1\n").json()
    assert bad["ok"] is False and "baris 1" in bad["error"].lower()


def test_check_by_name_and_listing_carry_the_warnings(client, dirs):
    write(dirs, "peek", "def on_bar(ctx):\n    return ctx._order\n")
    assert codes(check(client, name="peek")) == ["private_ctx"]
    assert check(client, name="missing").status_code == 404
    assert client.get("/api/scripts/strategies").json()[0]["warnings"][0]["code"] == "private_ctx"
