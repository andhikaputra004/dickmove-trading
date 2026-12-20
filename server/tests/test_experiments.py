"""DIAGNOSIS 05 (K5.3, K5.4): one change against the baseline, and every attempt kept."""
import collections
import time

import pytest

from app import experiments, overlay
from app.aggregate import aggregate
from app.backtest import run_backtest
from app.diagnosis import day_and_hour
from diag_scenarios import scenarios
from test_diagnosis import api_run


def post(client, run_id, change, **extra):
    return client.post("/api/experiments", json=dict({"run_id": run_id, "change": change}, **extra))


# ---- validation (K5.3: two changes are refused)

PARAMS = {"every": 7, "other": 3}


@pytest.mark.parametrize("change", [
    [{"type": "param", "name": "every", "value": 9}, {"type": "param", "name": "other", "value": 4}],   # a list of two
    {"type": "param", "name": "every", "value": 9, "other": 4},                                       # two parameters in one object
    {"type": "exclude", "dimension": "weekday", "values": ["mon"], "hour": [3]},                      # two dimensions
    {"type": "param", "name": "every"},                                                                # incomplete
    {"type": "param", "name": "missing", "value": 1},                                                  # not a parameter of the strategy
    {"type": "param", "name": "every", "value": 7},                                                    # no change at all
    {"type": "param", "name": "every", "value": "9"},
    {"type": "exclude", "dimension": "volatility", "values": ["low"]},                                 # no lever for it
    {"type": "exclude", "dimension": "hour", "values": []},
    {"type": "other"}, "nonsense", None,
])
def test_validate_change_refuses(change):
    with pytest.raises(experiments.ChangeRejected):
        experiments.validate_change(change, PARAMS)


def test_validate_change_accepts_one_change():
    assert experiments.validate_change({"type": "param", "name": "every", "value": 9}, PARAMS)["value"] == 9
    assert experiments.validate_change({"type": "exclude", "dimension": "hour", "values": [3, 4]}, PARAMS)["values"] == [3, 4]


def test_difference_ci_is_deterministic_and_centered():
    a, b = [1.0, -1.0] * 20, [2.0, 0.0] * 20
    first = experiments.bootstrap_difference_ci(a, b, 5)
    assert first == experiments.bootstrap_difference_ci(a, b, 5) and first != experiments.bootstrap_difference_ci(a, b, 6)
    assert first[0] < 1.0 < first[1]


# ---- the overlay blocks only what it says

@pytest.mark.parametrize("spec, check", [
    ({"dimension": "direction", "values": ["long"]}, lambda t, day: t["side"] == "short"),
    ({"dimension": "session", "values": ["asia", "asia+london"]}, None),
])
def test_overlay_blocks_new_entries_of_the_group_only(spec, check):
    base, timeframe, on_bar, config, symbol = scenarios()["bracket_m5_swap"]
    bars = aggregate(base, timeframe)
    free = run_backtest(base, bars, on_bar, {}, config, symbol, timeframe)
    blocked = run_backtest(base, bars, overlay.wrap(on_bar, spec, ("America/New_York", 17)), {}, config, symbol, timeframe)
    assert 0 < len(blocked["trades"]) < len(free["trades"])
    if check:
        assert all(check(t, None) for t in blocked["trades"])
    else:
        from app.diagnosis import session_labels
        labels, _ = session_labels([t["entry_time"] for t in blocked["trades"]])
        assert not set(labels) & set(spec["values"])
        freed, _ = session_labels([t["entry_time"] for t in free["trades"]])
        assert set(freed) & set(spec["values"])           # the baseline really traded there


def test_overlay_refuses_a_bad_spec():
    for bad in ({"dimension": "hour"}, {"dimension": "nope", "values": [1]}, {"dimension": "hour", "values": []}, "x"):
        with pytest.raises(ValueError):
            overlay.validate(bad)


# ---- experiments through the API

def busiest_weekday(result):
    days, _ = day_and_hour([t["entry_time"] for t in result["trades"]], "America/New_York", 17)
    return collections.Counter(days).most_common(1)[0][0]


def test_exclude_experiment_is_one_change_with_the_same_data_and_costs(client, dirs):
    base = api_run(client, dirs)
    day = busiest_weekday(base)
    body = post(client, base["id"], {"type": "exclude", "dimension": "weekday", "values": [day]}, seed=11, finding_id="group:weekday:%s" % day)
    assert body.status_code == 200, body.text
    record = body.json()
    assert record["status"] == "succeeded" and record["seed"] == 11 and record["finding_id"] == "group:weekday:%s" % day
    variant = client.get("/api/backtests/%s" % record["variant_run_id"]).json()
    assert record["baseline_run_id"] == base["id"]
    days, _ = day_and_hour([t["entry_time"] for t in variant["trades"]], "America/New_York", 17)
    assert 0 < len(variant["trades"]) < len(base["trades"]) and day not in days
    # same data, range, parameters and costs
    for key in ("config", "params", "dataset_id", "timeframe", "start", "end", "day_tz", "day_hour"):
        assert variant[key] == base[key], key
    assert variant["snapshot"]["dataset"] == base["snapshot"]["dataset"] and variant["snapshot"]["strategy"] == base["snapshot"]["strategy"]
    assert variant["snapshot"]["request"]["overlay"] == {"dimension": "weekday", "values": [day]}
    assert "overlay" not in base["snapshot"]["request"]                      # old snapshots stay as they were
    # everything the log must keep
    assert record["strategy"]["sha256"] and record["dataset"]["sha256"] and record["config"] == base["snapshot"]["config"]
    assert record["comparison"]["baseline"]["trades"] == len(base["trades"]) and record["comparison"]["variant"]["trades"] == len(variant["trades"])
    assert client.get("/api/backtests/%s" % base["id"]).json()["trades"] == base["trades"]   # the baseline run is untouched


def test_param_experiment_changes_exactly_that_parameter(client, dirs):
    base = api_run(client, dirs)
    record = post(client, base["id"], {"type": "param", "name": "every", "value": 11}).json()
    variant = client.get("/api/backtests/%s" % record["variant_run_id"]).json()
    assert variant["params"] == dict(base["params"], every=11) and variant["config"] == base["config"]
    assert record["params"] == variant["params"] and len(variant["trades"]) != len(base["trades"])
    assert record["comparison"]["verdict"] in ("better", "worse", "inconclusive", "insufficient_evidence")


def test_same_seed_gives_the_same_comparison(client, dirs):
    base = api_run(client, dirs)
    change = {"type": "param", "name": "every", "value": 13}
    one, two = (post(client, base["id"], change, seed=3).json() for _ in range(2))
    assert one["id"] != two["id"] and one["variant_run_id"] != two["variant_run_id"]
    assert one["comparison"] == two["comparison"]
    other = post(client, base["id"], change, seed=4).json()
    assert other["comparison"]["ci_expectancy_delta"] != one["comparison"]["ci_expectancy_delta"]
    assert other["comparison"]["delta"] == one["comparison"]["delta"]


def test_every_attempt_is_kept_including_refused_and_failed(client, dirs):
    base = api_run(client, dirs)
    ok = post(client, base["id"], {"type": "param", "name": "every", "value": 9}).json()
    refused = post(client, base["id"], [{"type": "param", "name": "every", "value": 5}, {"type": "param", "name": "every", "value": 6}])
    assert refused.status_code == 400 and "satu perubahan" in refused.json()["detail"].lower()
    failed = post(client, base["id"], {"type": "param", "name": "every", "value": 0})        # the strategy divides by it
    assert failed.status_code == 200 and failed.json()["status"] == "failed" and failed.json()["error"]
    assert failed.json()["variant_run_id"] is None
    log = client.get("/api/experiments").json()
    assert collections.Counter(r["status"] for r in log) == {"succeeded": 1, "rejected": 1, "failed": 1}
    for record in log:
        assert record["strategy"]["sha256"] and record["dataset"]["sha256"] and "seed" in record and record["change"] is not None
    assert client.get("/api/experiments/%s" % ok["id"]).json() == ok
    assert client.get("/api/experiments/none").status_code == 404


def test_a_strategy_without_signals_is_handled(client, dirs):
    from backtest_helpers import run, write
    api_run(client, dirs)
    write(dirs, "silent", 'PARAMS = {"x": 1}\n\n\ndef on_bar(ctx):\n    pass\n')
    dataset = client.get("/api/datasets").json()[0]["id"]
    silent = run(client, dataset, strategy="silent", timeframe="M15")
    assert silent["trades"] == []
    record = post(client, silent["id"], {"type": "param", "name": "x", "value": 2}).json()
    assert record["status"] == "no_signals" and record["comparison"]["verdict"] == "inconclusive"
    assert "tanpa sinyal" in record["comparison"]["reason"]
    findings = client.get("/api/runs/%s/findings" % silent["id"]).json()
    assert findings["findings"] == [] and "Tidak ada trade" in findings["note"]


def test_experiment_as_a_job(client, dirs):
    base = api_run(client, dirs)
    change = {"type": "param", "name": "every", "value": 9}
    direct = post(client, base["id"], change, seed=5).json()
    job = client.post("/api/jobs", json={"kind": "experiment", "request": {"run_id": base["id"], "change": change, "seed": 5}}).json()
    for _ in range(600):
        status = client.get("/api/jobs/%s" % job["id"]).json()
        if status["status"] in ("succeeded", "failed", "cancelled"):
            break
        time.sleep(0.1)
    assert status["status"] == "succeeded", status
    via_job = client.get("/api/jobs/%s/result" % job["id"]).json()
    assert via_job["comparison"] == direct["comparison"] and via_job["change"] == direct["change"]


def test_changed_strategy_file_refuses_the_experiment(client, dirs):
    base = api_run(client, dirs)
    path = dirs / "strategies" / "diag.py"
    path.write_text(path.read_text() + "\n# edited\n")
    response = post(client, base["id"], {"type": "param", "name": "every", "value": 9})
    assert response.status_code == 409 and "SHA-256" in response.json()["detail"]


def test_findings_endpoint_and_switch(client, dirs, monkeypatch):
    base = api_run(client, dirs)
    one = client.get("/api/runs/%s/findings?seed=9" % base["id"])
    assert one.status_code == 200, one.text
    report = one.json()
    for finding in report["findings"]:
        assert all(finding[key] not in (None, {}) for key in ("evidence", "sample_size", "uncertainty", "hypothesis"))
        assert (finding["recommendation"] is None) == (finding["strength"] == "weak") or finding["rule"] == "F-NORISK"
        if finding["recommendation"] is None:
            assert finding["withheld_reason"]
    assert client.get("/api/runs/%s/findings?seed=9" % base["id"]).json() == report
    monkeypatch.setenv("DICKMOVE_DIAG_EXPERIMENTS", "0")
    assert client.get("/api/runs/%s/findings" % base["id"]).status_code == 404
    assert client.get("/api/experiments").status_code == 404
    assert post(client, base["id"], {"type": "param", "name": "every", "value": 9}).status_code == 404
