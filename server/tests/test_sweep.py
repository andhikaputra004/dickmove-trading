import pytest

from datetime import datetime, timedelta

from backtest_helpers import SCRIPTED, run, write
from helpers import csv, upload


def hourly_walk(days=60):
    """Hourly bars over many days on a deterministic wobble, so the daily mark-to-market has a Sharpe."""
    rows, price, start = [], 100.0, datetime(2024, 1, 1)
    for i in range(days * 24):
        close = price + ((i * 37) % 11 - 5) * 0.1 + 0.02
        rows.append((start + timedelta(hours=i)).strftime("%Y-%m-%d %H:%M"))
        rows[-1] = (rows[-1], price, max(price, close) + 0.1, min(price, close) - 0.1, close, 1)
        price = close
    return rows


def seed(client, dirs):
    write(dirs, "scripted", SCRIPTED)
    response = upload(client, csv(hourly_walk()), symbol="XAUUSD")
    assert response.status_code == 200, response.text
    return response.json()["id"]


def sweep(client, ds, axes=None, **extra):
    body = {"dataset_id": ds, "strategy": "scripted", "timeframe": "H1", "params": {"close_at": 1400},
            "study_id": "sw", "axes": axes if axes is not None else [{"param": "enter_at", "values": [0, 5, 10]},
                                               {"param": "sl", "values": [0, 0.5]}]}
    body.update(extra)
    return client.post("/api/backtests/sweep", json=body)


def test_sweep_runs_every_combination_and_counts_each_as_a_trial(client, dirs):
    ds = seed(client, dirs)
    response = sweep(client, ds)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["grid_size"] == 6 and len(body["cells"]) == 6 and body["failed"] == 0
    assert body["trials_before"] == 0 and body["n_trials"] == 6 and body["study_id"] == "sw"
    assert {(c["params"]["enter_at"], c["params"]["sl"]) for c in body["cells"]} == \
        {(a, b) for a in (0, 5, 10) for b in (0, 0.5)}
    for cell in body["cells"]:
        assert cell["run_id"] and "net_profit" in cell["metrics"] and "sharpe" in cell["metrics"] and "dsr" in cell
    again = sweep(client, ds).json()  # identical trials do not count twice
    assert again["trials_before"] == 6 and again["n_trials"] == 6


def test_sweep_adds_to_trials_already_in_the_study(client, dirs):
    ds = seed(client, dirs)
    assert run(client, ds, study_id="sw", timeframe="H1", params={"close_at": 1400, "enter_at": 9})["snapshot"]["trial_count"] == 1
    body = sweep(client, ds, axes=[{"param": "enter_at", "values": [0, 5]}]).json()
    assert body["trials_before"] == 1 and body["n_trials"] == 3


def test_cell_dsr_uses_the_final_study_trial_count(client, dirs):
    ds = seed(client, dirs)
    body = sweep(client, ds).json()
    cell = body["cells"][3]
    assert cell["metrics"]["sharpe"] is not None
    checked = client.post("/api/runs/%s/validate" % cell["run_id"], json={"n_simulations": 5, "n_bootstrap": 5}).json()
    assert checked["n_trials"] == 6 and cell["dsr"] == pytest.approx(checked["dsr"])
    assert cell["dsr"] is not None and 0 <= cell["dsr"] <= 1


def test_grid_over_the_limit_is_refused_before_any_run(client, dirs):
    ds = seed(client, dirs)
    big = [{"param": "enter_at", "values": list(range(6))}, {"param": "sl", "values": [0, 1, 2, 3, 4, 5]}]
    response = sweep(client, ds, axes=big)
    assert response.status_code == 400 and "terlalu besar" in response.text
    assert client.get("/api/backtests").json() == []
    assert sweep(client, ds, axes=[{"param": "enter_at", "values": [0, 1]}]).json()["n_trials"] == 2  # nothing was recorded


@pytest.mark.parametrize("extra,status", [
    ({"study_id": None}, 400),                       # trials need a study
    ({"research_mode": "strict", "study_id": None}, 400),
    ({"research_mode": "locked"}, 409),              # locked = one run only
    ({"axes": []}, 422),
    ({"axes": [{"param": "enter_at", "values": [0]}, {"param": "sl", "values": [0]}, {"param": "tp", "values": [0]}]}, 422),
    ({"axes": [{"param": "nope", "values": [1, 2]}]}, 400),                      # not a strategy parameter
    ({"axes": [{"param": "side", "values": [1, 2]}]}, 400),                      # not a numeric parameter
    ({"axes": [{"param": "enter_at", "values": [1.5, 2]}]}, 400),                # integer parameter
    ({"axes": [{"param": "sl", "values": [0, 1]}, {"param": "sl", "values": [2]}]}, 400),
    ({"axes": [{"param": "sl", "values": []}]}, 422),
    ({"config": {"capital": -1}}, 400),
])
def test_sweep_fails_closed(client, dirs, extra, status):
    ds = seed(client, dirs)
    response = sweep(client, ds, **extra)
    assert response.status_code == status, response.text
    assert client.get("/api/backtests").json() == []


def test_strict_mode_with_a_study_is_allowed_and_duplicate_values_collapse(client, dirs):
    ds = seed(client, dirs)
    body = sweep(client, ds, research_mode="strict", axes=[{"param": "enter_at", "values": [1, 1, 2]}]).json()
    assert body["grid_size"] == 2 and body["n_trials"] == 2
    assert run(client, ds, study_id="sw", timeframe="H1", research_mode="strict", params={"close_at": 1400, "enter_at": 1}
               )["snapshot"]["trial_count"] == 2


def test_a_failing_cell_is_reported_and_the_rest_still_run(client, dirs):
    ds = seed(client, dirs)
    write(dirs, "scripted", SCRIPTED.replace('ctx.index == p["enter_at"]', 'ctx.index == 1 // (p["enter_at"] - 1)'))
    body = sweep(client, ds, axes=[{"param": "enter_at", "values": [1, 2]}]).json()
    assert body["failed"] == 1 and body["n_trials"] == 1
    bad = [c for c in body["cells"] if c.get("error")][0]
    assert bad["params"]["enter_at"] == 1 and bad["run_id"] is None
