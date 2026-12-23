"""Audit findings C to I, each with the auditor's "accept when" as the test. Synthetic data only."""
import numpy as np
import pytest

from app.instruments import quote_to_account_rate
from app.lab import account, factors, portfolio, robustness, runner, service, stats

from helpers import upload
from test_lab_api import attempt, draft, frozen, ok, synthetic
from test_lab_plans import approved, states
from test_lab_portfolio import BACKENDS, flat_sleeve, random_base

FIFTEEN = 900_000


# ---- C: the same protocol on a newer engine


def test_a_frozen_protocol_migrates_without_becoming_a_variant(client, monkeypatch):
    dataset, parent = frozen(client)
    old = attempt(client, parent)
    assert client.post("/api/lab/protocols/%s/migrate" % parent["id"]).status_code == 409  # same engine: no need
    monkeypatch.setattr(service, "code_sha256", lambda: "f" * 64)
    assert client.post("/api/lab/protocols/%s/attempts" % parent["id"],
                       json={"idempotency_key": "k2"}).status_code == 409
    child = ok(client.post("/api/lab/protocols/%s/migrate" % parent["id"]))
    assert child["id"] != parent["id"] and child["family_id"] == parent["family_id"]
    assert child["draft"] == parent["draft"]  # not one scientific parameter moved
    assert child["frozen"]["plan"]["holdout_start"] == parent["frozen"]["plan"]["holdout_start"]
    assert child["frozen"]["digest"] != parent["frozen"]["digest"]
    assert child["lineage"]["migrated_from"] == parent["id"] and child["lineage"]["version"] == 2
    assert child["frozen"]["snapshot"]["engine_sha256"] == "f" * 64
    assert attempt(client, child)["attempt"]["status"] == "succeeded"
    assert ok(client.post("/api/lab/protocols/%s/migrate" % parent["id"]))["id"] == child["id"]
    # the parent, its result and its seal are all still there
    assert ok(client.get("/api/lab/attempts/%s" % old["attempt"]["id"]))["evidence"]
    kept = {p["id"]: p for p in ok(client.get("/api/lab/protocols"))}[parent["id"]]
    assert kept["frozen"] == parent["frozen"]
    # an ordinary variant still has to change exactly one thing
    variant = ok(client.post("/api/lab/protocols/%s/duplicate" % child["id"]))
    assert client.post("/api/lab/protocols/%s/freeze" % variant["id"]).status_code == 400


# ---- D, E: what may look certain


def test_uncalibrated_inference_never_promotes():
    x = np.random.default_rng(1).normal(5, 1, 500)
    found = stats.estimate(x, [100] * 5, 0, 5, 300, 1, folds=[100] * 5)
    assert not stats.CALIBRATED and found["p"] < 0.001
    out = stats.verdict(found["ci_low"], found["p"], 0, 1, 1, 10, {"control": [40], "bos": [40]}, [100] * 5, 5, 20,
                        found["degenerate"])
    assert out["outcome"] == "descriptive"


def test_the_size_of_the_batch_test_on_independent_noise():
    rng = np.random.default_rng(7)
    rejected = np.mean([stats.estimate(rng.standard_normal(500), [100] * 5, 0, 5, 1, 1, folds=[100] * 5)["p"] <= 0.05
                        for _ in range(3000)])
    assert 0.038 < rejected < 0.062


@pytest.mark.parametrize("values,domains", [
    (np.tile([-9, 11], 250), [1] * 500),  # the audit's fixture: nothing can be reshuffled
    (np.full(500, 1.0), [100] * 5),  # no variation at all
])
def test_a_degenerate_domain_is_insufficient(values, domains):
    found = stats.estimate(values, domains, 0, 5, 999, 192, folds=[100] * 5)
    assert found["ci_low"] is None and found["p"] == 1.0 and found["degenerate"]
    out = stats.verdict(found["ci_low"], found["p"], 0, 1, 1, 10, {"control": [30] * 5, "bos": [30] * 5}, [100] * 5,
                        5, 20, found["degenerate"])
    assert out["outcome"] == "insufficient"
    paired = {"values": np.column_stack([np.zeros(500), values.astype(float)]), "domains": domains,
              "fold_ids": [1, 2, 3, 4, 5], "fold_days": [100] * 5}
    assert robustness.resample(paired, 10_000, 0, 5, 200, 1)["degenerate"]


def test_an_unbroken_series_is_still_computed():
    x = np.random.default_rng(3).normal(1, 10, 500)
    found = stats.estimate(x, [100] * 5, 0, 5, 999, 192, folds=[100] * 5)
    assert not found["degenerate"] and found["ci_low"] < found["estimate"] < found["ci_high"]


def test_a_stored_result_of_the_old_method_reads_as_insufficient(client):
    _, protocol = frozen(client)
    done = attempt(client, protocol)["attempt"]["id"]
    ledger_row = "UPDATE lab_attempts SET result=? WHERE id=?"
    import json
    import zlib
    from app.storage import Store
    store = Store(client.app.state.plans.store.root)
    with store._db() as db:
        result = json.loads(zlib.decompress(db.execute("SELECT result FROM lab_attempts WHERE id=?", (done,))
                                            .fetchone()[0]))
        del result["evidence"]["primary"]["method"]
        db.execute(ledger_row, (zlib.compress(json.dumps(result).encode()), done))
    verdict = ok(client.get("/api/lab/attempts/%s" % done))["evidence"]["verdict"]
    assert verdict["outcome"] == "insufficient" and "metode inferensi lama" in " ".join(verdict["reasons"])


# ---- F: nothing is known before it happened


def _rows(base, rule):
    market = runner.Market(base)
    item = {"symbol": "XAUUSD", "tick": 0.01, "spec": {"rule": rule, "costs": {
        "spread": 0.2, "slippage": 0.05, "commission": 0.0, "swap_long": 0.0, "swap_short": 0.0,
        "swap_triple_day": 2}, "account": {"capital": 10_000, "lots": 1, "contract_size": 1,
                                           "account_currency": "USD", "fx_rate": 0}}}
    fold = {"fold": 1}
    rows = factors.rows_of(market, item, fold, 0, len(market), [4, 24], None)
    return market, [factors.shown_row(r, [4, 24], "x") for r in rows if r["status"] == "accepted"]


RULE = {"lookback_h1": 3, "pivot_wing": 1, "pivot_window": 40, "wait_bars": 8, "lockout_bars": 24, "hold_bars": 24,
        "target_r": 1.0}


def test_the_bos_status_is_unknown_until_it_is_settled():
    _, rows = _rows(random_base(5, n=200_000), RULE)
    negative = [r for r in rows if r["bos"] == "no_bos"]
    assert negative
    for row in negative:
        assert row["bos_at"] - row["decision_at"] >= RULE["wait_bars"] * FIFTEEN
        assert row["available_at"] >= row["bos_at"]
        early = factors.as_of([row], row["decision_at"] + 7 * FIFTEEN)[0]
        assert early["bos"] == "unknown" and early["bos_at"] is None
        assert factors.as_of([row], row["bos_at"])[0]["bos"] == "no_bos"


def test_changing_bars_2_to_8_changes_nothing_seen_at_bar_1():
    base = random_base(5, n=200_000)
    market, rows = _rows(base, RULE)
    row = next(r for r in rows if r["bos"] == "no_bos")
    i0 = int(np.searchsorted(market.m15["end"], row["decision_at"]))
    first, last = int(market.m15["first"][i0 + 2]), int(market.m15["first"][i0 + 9])
    changed = {k: v.copy() for k, v in base.items()}
    for key in ("open", "high", "low", "close"):
        changed[key][first:last] += 500.0
    moment = int(market.m15["end"][i0 + 1])
    before = factors.as_of(rows, moment)
    after = factors.as_of(_rows(changed, RULE)[1], moment)
    assert before == after and before[-1]["decision_at"] <= moment


def test_overlap_is_shown_per_horizon(client):
    _, protocol = frozen(client, synthetic(days=250), rule=dict(hold_bars=4, lockout_bars=4, wait_bars=2,
                                                               lookback_h1=3, pivot_wing=1),
                         folds=dict(n_folds=2, train_ratio=.4))
    body = dict(protocol_id=protocol["id"], idempotency_key="ov", horizons=[4, 96], replicates=200)
    study = ok(client.post("/api/lab/factors", json=body))
    overlap = study["result"]["coverage"]["overlapping_labels"]
    assert overlap["4"] < overlap["96"]
    cell = study["result"]["ic"]["sweep_depth"]["96"]
    assert cell["non_overlapping"]["n"] < cell["n"]
    moment = study["result"]["rows"][3]["decision_at"]
    seen = ok(client.get("/api/lab/studies/%s/rows" % study["study"]["id"], params={"as_of_ms": moment}))
    assert len(seen) == 4 and seen[-1]["bos"] == "unknown"


# ---- G: the same data under another name is one computation


def test_an_alias_of_the_same_data_reserves_once(client):
    raw = synthetic()
    _, first = frozen(client, raw)
    _, alias = frozen(client, raw, "GOLD")
    assert first["frozen"]["snapshot"]["dataset_id"] != alias["frozen"]["snapshot"]["dataset_id"]
    _, other_prices = frozen(client, synthetic(seed=6), "XAUUSD")
    _, other_rule = frozen(client, raw, "XAUUSD", rule={"wait_bars": 6})
    plan = approved(client, [first, alias, other_prices, other_rule], jobs=500)
    assert states(plan) == ["reserved", "duplicate", "reserved", "reserved"]
    ran = attempt(client, first)
    assert attempt(client, alias, "other")["evidence"]["comparisons"] == ran["evidence"]["comparisons"] == 1


# ---- H: the opens of one minute are judged together


def _shock(order):
    sleeves = [flat_sleeve(s, 100.0, 100, 10, 1.0) for s in order]
    for one in sleeves:
        for field in ("open", "high", "low", "close"):
            one[field][20] = 92.0
    return sleeves


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_common_gap_triggers_the_stop_out(backend):
    out = portfolio.simulate(_shock(["AAAUSD", "BBBUSD"]), {"capital": 2200, "stop_out_level": 0.5}, backend=backend)
    assert min(d["min_level"] for d in out["days"] if d["min_level"] is not None) == pytest.approx(0.30)
    stopped = [t for t in out["trades"] if t["reason"] == "stop_out"]
    assert [(t["symbol"], t["exit_price"]) for t in stopped] == [("AAAUSD", 92.0)]  # equal loss: symbol order
    swapped = portfolio.simulate(_shock(["BBBUSD", "AAAUSD"]), {"capital": 2200, "stop_out_level": 0.5},
                                 backend=backend)
    assert swapped == out


@pytest.mark.parametrize("backend", BACKENDS)
def test_the_largest_loss_goes_first(backend):
    sleeves = _shock(["AAAUSD", "BBBUSD"])
    for field in ("open", "high", "low", "close"):
        sleeves[1][field][20] = 90.0
    out = portfolio.simulate(sleeves, {"capital": 2200, "stop_out_level": 0.5}, backend=backend)
    assert [t["symbol"] for t in out["trades"] if t["reason"] == "stop_out"][0] == "BBBUSD"


def test_shock_parity():
    if account.native() is None:
        pytest.skip("tanpa modul Rust")
    args = {"capital": 2200, "stop_out_level": 0.5}
    assert portfolio.simulate(_shock(["AAAUSD", "BBBUSD"]), args, backend="rust") == \
        portfolio.simulate(_shock(["AAAUSD", "BBBUSD"]), args, backend="python")


# ---- I: an unknown quote currency is said, not assumed


def test_an_unknown_instrument_needs_and_obeys_an_explicit_rate(client):
    raw = synthetic(days=120)
    flat = dict(lots=1, contract_size=1, leverage=0, capital=1_000_000)
    _, gold = frozen(client, raw, account=flat)

    def run(rate):
        _, index = frozen(client, raw, "DE40", account=dict(flat, fx_rate=rate))
        return client.post("/api/lab/portfolios", json=dict(protocol_ids=[gold["id"], index["id"]], capital=1_000_000,
                                                            idempotency_key=str(rate), replicates=200))

    refused = run(0)
    assert refused.status_code == 400 and "DE40" in refused.text and "fx_rate" in refused.text
    one, ten = (ok(run(rate))["result"]["arms"]["control"]["contribution"] for rate in (1, 10))
    assert one["DE40"]["fills"] and ten["DE40"]["pnl"] == pytest.approx(10 * one["DE40"]["pnl"])
    assert ten["XAUUSD"] == one["XAUUSD"]
    assert quote_to_account_rate("DE40", "USD", fx_rate=10) == 10 and quote_to_account_rate("DE40", "USD") == 1
    assert quote_to_account_rate("USDJPY", "USD", price=150) == pytest.approx(1 / 150)
