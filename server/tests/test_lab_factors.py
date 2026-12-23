"""Q6: rank correlation per fold, point-in-time features, executable labels, block resampling."""
import numpy as np
import pytest

from app.lab import factors, kernels, runner, spec

from research_helpers import study
from test_lab_api import frozen, ok, synthetic
from test_lab_runner import BAR, CONFIG, RULE, hand_base, trade_of


def test_reversed_ranks_are_minus_one_and_constants_have_no_score():
    assert kernels.spearman([1, 2, 3], [3, 2, 1]) == -1.0
    assert kernels.spearman([1, 1, 1], [3, 2, 1]) is None
    assert kernels.spearman([1, 2], [2, 1]) is None  # too few to say anything
    assert kernels.midrank(np.array([10.0, 20.0, 10.0])).tolist() == [1.5, 3.0, 1.5]


@pytest.mark.parametrize("seed", [1, 2])
def test_block_ic_is_the_same_in_rust_and_python(seed):
    if kernels.native() is None:
        pytest.skip("tanpa modul Rust")
    rng = np.random.default_rng(seed)
    day = np.sort(rng.integers(0, 60, 90))
    x, y = rng.integers(0, 6, 90).astype(float), rng.normal(size=90)
    args = (x, y, day, [25, 35], 5.0, 200, 1729)
    np.testing.assert_allclose(kernels.block_ic(*args, backend="rust"), kernels.block_ic(*args, backend="python"),
                               atol=1e-8, equal_nan=True)


def test_the_label_at_the_holding_horizon_is_the_broker_trade_of_the_control_arm():
    market = runner.Market(hand_base())
    found, _, _, result, _, _, _ = trade_of(market, "control")
    (trade,) = result["trades"]
    opp = next(o for o in found if o["status"] == "accepted")
    label = factors.label(market, opp, RULE["hold_bars"], len(market), CONFIG, "XAUUSD", None)
    assert trade["reason"] == "signal"  # left by time, not by a level
    assert label["net_bp"] == pytest.approx(10_000 * trade["pnl"] / CONFIG["capital"])
    assert label["exit_at"] == trade["exit_time"]


def test_a_label_that_leaves_the_fold_is_missing_not_zero():
    market = runner.Market(hand_base())
    found = market.detect(RULE, 0, len(market))
    opp = next(o for o in found if o["status"] == "accepted")
    label = factors.label(market, opp, 24, opp["i0"] + 10, CONFIG, "XAUUSD", None)
    assert label["net_bp"] is None and label["missing"] == "fold_end"


def test_features_do_not_move_when_the_future_does():
    base = hand_base()
    market = runner.Market(base)
    cut = int(market.m15["time"][110])
    changed = {k: v.copy() for k, v in base.items()}
    for key in ("open", "high", "low", "close"):
        changed[key][changed["time"] >= cut] *= 3
    other = runner.Market(changed)

    def known(m):
        return [(o["i0"], factors.features(m, o)) for o in m.detect(RULE, 0, len(m)) if int(m.m15["end"][o["i0"]]) <= cut]

    assert known(market) and known(market) == known(other)


def run(client, protocol, key="s1", **params):
    body = dict({"protocol_id": protocol["id"], "replicates": 200}, **params)
    return study(client, "/api/lab/factors", body, key)


def test_factor_study_reports_ic_buckets_and_what_it_dropped(client):
    _, protocol = frozen(client, synthetic(days=80))
    out = run(client, protocol)
    assert out["study"]["status"] == "succeeded", out
    result = out["result"]
    assert result["axis"] == "time_series" and result["horizons"] == [4, 8, 24]
    cell = result["ic"]["sweep_depth"]["8"]
    assert {f["fold"] for f in cell["folds"]} == {1, 2} and cell["n"] == sum(f["n"] for f in cell["folds"])
    assert cell["median"] is None or -1 <= cell["median"] <= 1
    assert "h4_direction" in result["not_estimable"]
    assert result["landmark"]["bar"] == 8 and {"bos", "no_bos", "invalidated"} <= set(result["landmark"]["groups"])
    assert result["rows"] and all(r["available_at"] is None or r["available_at"] <= protocol["frozen"]["plan"]["holdout_start"]
                                  for r in result["rows"])
    assert out["evidence"] and all(e["protocol_digest"] == protocol["frozen"]["digest"] for e in out["evidence"])
    # same request again: the stored study, not a second one; other content under the same key: refused
    assert run(client, protocol)["study"]["id"] == out["study"]["id"]
    refused = client.post("/api/lab/factors", json={"protocol_id": protocol["id"], "replicates": 300, "idempotency_key": "s1"})
    assert refused.status_code == 409


def test_cross_section_is_switched_off_for_a_single_symbol(client):
    _, protocol = frozen(client)
    out = run(client, protocol, axis="cross_section")
    assert out["result"]["disabled"] and "10" in out["result"]["disabled"]


def test_studies_need_a_frozen_protocol_and_obey_a_newer_seal(client):
    dataset, wide = frozen(client, synthetic(days=80))
    out = run(client, wide)
    loose = ok(client.post("/api/lab/protocols", json={"name": "d", "hypothesis": "h", "dataset_id": dataset["id"]}))
    assert client.post("/api/lab/factors", json={"protocol_id": loose["id"], "idempotency_key": "z"}).status_code == 409
    from test_lab_api import draft
    narrow = ok(client.post("/api/lab/protocols", json=draft(dataset["id"], holdout_fraction=0.5)))
    ok(client.post("/api/lab/protocols/%s/freeze" % narrow["id"]))
    assert client.get("/api/lab/studies/%s" % out["study"]["id"]).status_code == 403
    assert client.post("/api/lab/factors", json={"protocol_id": wide["id"], "idempotency_key": "z2"}).status_code == 403


def test_atr_is_missing_when_its_warmup_crosses_a_gap():
    market = runner.Market(hand_base())
    opp = next(o for o in market.detect(RULE, 0, len(market)) if o["status"] == "accepted")
    assert factors.atr(market, opp["h1_index"]) is not None
    market.segment[int(np.searchsorted(market.m15["time"], market.h1["time"][opp["h1_index"] - 21])) + 4:] += 1
    assert factors.atr(market, opp["h1_index"]) is None


def test_bootstrap_domains_break_at_gap_days_and_fold_edges():
    day = np.repeat(np.arange(6), 4)
    segment = np.zeros(24, dtype=int)
    segment[13:] += 1  # a gap inside day 3
    assert factors.day_domains(day, segment, 0, 24) == [3, 3]
    assert factors.day_domains(day, np.zeros(24, dtype=int), 8, 24) == [4]


def test_controls_work_on_train_ranks_so_outliers_cannot_steer_them():
    values = [1.0, 2.0, 3.0, 4.0]
    assert factors.train_rank(values, [0.0, 1.0, 2.5, 4.0, 1e9]).tolist() == [0.0, 0.125, 0.5, 0.875, 1.0]


def test_the_evidence_interval_belongs_to_the_median_it_is_printed_with(client):
    _, protocol = frozen(client, synthetic(days=80))
    out = run(client, protocol)
    cell = out["result"]["ic"]["sweep_depth"]["8"]
    row = next(e for e in out["evidence"] if e["name"] == "ic.sweep_depth.8")
    assert row["value"] == cell["median"] and row["ci"] == cell["median_ci"]


def test_a_study_also_runs_as_a_job_that_only_names_the_study(client):
    import time
    _, protocol = frozen(client)
    body = {"study": "factors", "body": {"protocol_id": protocol["id"], "replicates": 200, "idempotency_key": "job"}}
    job = client.post("/api/jobs", json={"kind": "lab-study", "request": body})
    assert job.status_code == 202, job.text
    for _ in range(600):
        if ok(client.get("/api/jobs/%s" % job.json()["id"]))["status"] == "succeeded":
            break
        time.sleep(0.05)
    result = ok(client.get("/api/jobs/%s/result" % job.json()["id"]))
    assert list(result) == ["study_id"]
    bad = {"study": "factors", "body": {"protocol_id": protocol["id"], "idempotency_key": "x", "horizons": [0]}}
    assert client.post("/api/jobs", json={"kind": "lab-study", "request": bad}).status_code == 422
