"""DIAGNOSIS 05 (K5.1, K5.2): findings carry evidence, sample size, uncertainty and a hypothesis; weak evidence gets no advice."""
import copy

import pytest

from app import diagnosis, entry_exit, findings, replay_sl
from test_diagnosis import synthetic_run


def group(key, ids, avg_r, n_r=None, pf=0.5):
    return {"key": key, "n": len(ids), "wins": 0, "win_rate": 0.0, "avg_r": avg_r, "n_r": n_r if n_r is not None else len(ids),
            "n_without_r": 0, "profit_factor": pf, "net_pnl": avg_r * len(ids) * 50, "small_sample": len(ids) < 10, "trade_ids": ids}


def fake(n_trades, r_value, noise=0.0):
    """A run where every trade lost `r_value` R (plus a deterministic wobble), all in session 'asia'."""
    trades = [{"id": i + 1, "pnl": (r_value + noise * ((i % 5) - 2)) * 50.0, "risk_money": 50.0, "flags": [], "direction": 1, "side": "long"}
              for i in range(n_trades)]
    ids = [t["id"] for t in trades]
    report = {"dimensions": {"session": {"groups": [group("asia", ids, sum(t["pnl"] for t in trades) / 50.0 / n_trades)]}}}
    return {"id": "r", "trades": trades}, report


FOUR = ("evidence", "sample_size", "uncertainty", "hypothesis")


def test_every_finding_has_evidence_sample_uncertainty_and_hypothesis():
    base, run = synthetic_run(seed=12)
    report = diagnosis.diagnose(run, base)
    result = findings.build(run, report, replay_sl.replay(run, base), entry_exit.efficiency(run["trades"]), entry_exit.cost_bridge(run))
    assert result["findings"], "the synthetic run should produce something"
    for finding in result["findings"]:
        for key in FOUR:
            assert finding[key] not in (None, {}), (finding["id"], key)
        assert finding["evidence"]["trade_ids"] and finding["evidence"]["trade_count"] >= 1
        assert finding["sample_size"] >= findings.MIN_FINDING
        assert {"method", "level", "low", "high", "note"} <= set(finding["uncertainty"])
        assert finding["hypothesis"]["text"] and "experiment" in finding["hypothesis"]
        assert finding["strength"] in ("strong", "weak")


def test_small_sample_gets_no_recommendation_but_a_reason():
    run, report = fake(8, -1.0)
    result = findings.build(run, report)
    finding, = result["findings"]
    assert finding["strength"] == "weak" and finding["recommendation"] is None
    assert "sampel kecil" in finding["withheld_reason"] and "n=8" in finding["withheld_reason"]
    assert finding["hypothesis"]["experiment"] == {"type": "exclude", "dimension": "session", "values": ["asia"]}


def test_strong_evidence_gets_a_recommendation():
    run, report = fake(40, -1.0, noise=0.1)
    finding, = findings.build(run, report)["findings"]
    assert finding["strength"] == "strong" and finding["withheld_reason"] is None
    assert "kecualikan" in finding["recommendation"].lower() and finding["uncertainty"]["high"] < 0


def test_big_sample_with_an_interval_over_zero_is_still_withheld():
    run, report = fake(40, -0.05, noise=2.0)   # mean slightly negative, huge spread
    finding, = findings.build(run, report)["findings"]
    assert finding["uncertainty"]["high"] > 0
    assert finding["recommendation"] is None and "mencakup nol" in finding["withheld_reason"]


def test_too_few_trades_make_no_finding_at_all():
    run, report = fake(4, -2.0)
    assert findings.build(run, report)["findings"] == []


def test_same_seed_same_findings_and_other_seed_changes_the_interval_only():
    run, report = fake(40, -0.3, noise=1.5)
    a, b = findings.build(run, report, seed=7), findings.build(run, report, seed=7)
    assert a == b
    c = findings.build(run, report, seed=8)
    assert c["findings"][0]["uncertainty"] != a["findings"][0]["uncertainty"]
    assert c["findings"][0]["evidence"] == a["findings"][0]["evidence"]


def test_groups_without_experiment_lever_say_so():
    run, report = fake(10, -1.0)
    report["dimensions"] = {"regime": report["dimensions"]["session"]}
    finding, = findings.build(run, report)["findings"]
    assert finding["hypothesis"]["experiment"] is None and "belum punya tuas" in finding["hypothesis"]["note"]


def test_cost_and_stop_findings():
    run, report = fake(40, 0.2)
    bridge = {"gross": 100.0, "cost_share_pct": 45.0, "net": 55.0, "trades": 40}
    replay = {"n": 20, "cases": [{"trade_id": i, "status": "hit" if i % 3 else "miss"} for i in range(1, 41)],
              "summary": {"evaluable": 40, "hit_rate": 66.7, "by_status": {"hit": 27, "miss": 13}, "median_minutes_to_target": 12}}
    result = findings.build(run, {"dimensions": {}}, replay, None, bridge)
    by_rule = {f["rule"]: f for f in result["findings"]}
    assert set(by_rule) == {"F-COST", "F-STOP"}
    assert by_rule["F-STOP"]["strength"] == "strong" and by_rule["F-COST"]["uncertainty"]["note"]
    weak = findings.build(run, {"dimensions": {}}, dict(replay, summary=dict(replay["summary"], evaluable=8, by_status={"hit": 5, "miss": 3}, hit_rate=62.5)))
    assert weak["findings"][0]["recommendation"] is None and "sampel kecil" in weak["findings"][0]["withheld_reason"]


def test_run_without_trades():
    result = findings.build({"id": "r", "trades": []}, {"dimensions": {}})
    assert result["findings"] == [] and "Tidak ada trade" in result["note"]


def test_the_inputs_are_not_modified():
    run, report = fake(40, -1.0, noise=0.1)
    frozen = copy.deepcopy((run, report))
    findings.build(run, report)
    assert (run, report) == frozen
