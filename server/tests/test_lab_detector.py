"""Q2: the H1 sweep / M15 pivot / BOS detector (Python reference and, when built, the Rust kernel)."""
import numpy as np
import pytest

from app.lab import detector
from app.lab.detector import Params

from lab_helpers import M15, market, segments

P = Params()
BACKENDS = ["python"] + (["rust"] if detector.native() is not None else [])


def run(m15, h1, h4, seg=None, backend="python", params=P, first=0, last=None):
    seg = segments(len(m15["time"])) if seg is None else seg
    return detector.detect(m15, h1, h4, seg, params, first, last, backend=backend)


@pytest.fixture(params=BACKENDS)
def backend(request):
    return request.param


def only(found, k=24):
    """The record of H1 candle `k` (the pivot bar is itself a counter-trend sweep, reported separately)."""
    hits = [o for o in found if o["h1_index"] == k]
    assert len(hits) == 1, found
    assert all(o["status"] == "against_h4" for o in found if o["h1_index"] != k), found
    return hits[0]


def test_long_sweep_is_accepted_at_the_h1_close_with_a_confirmed_pivot(backend):
    m15, h1, h4 = market()
    opp = only(run(m15, h1, h4, backend=backend))
    assert (opp["status"], opp["direction"]) == ("accepted", 1)
    assert opp["i0"] == 24 * 4 + 3 and m15["end"][opp["i0"]] == h1["end"][24]
    assert opp["pivot_price"] == 103.0 and opp["pivot_index"] == 24 * 4 - 6
    assert opp["level"] == 99.0 and opp["wick"] == 97.0
    assert opp["htf_end"] == h4["end"][5]  # the last H4 closed when the H1 sweep closed
    assert opp["bos"] == "no_bos" and opp["bos_index"] == -1


@pytest.mark.parametrize("bar,expected", [(1, "bos"), (8, "bos"), (9, "no_bos")])
def test_bos_window_is_m15_bars_1_to_8_after_the_sweep(backend, bar, expected):
    m15, h1, h4 = market()
    i0 = 24 * 4 + 3
    m15["close"][i0 + bar] = 103.5
    opp = only(run(m15, h1, h4, backend=backend))
    assert opp["bos"] == expected
    assert opp["bos_index"] == (i0 + bar if expected == "bos" else -1)


def test_close_at_the_sweep_end_is_never_the_bos(backend):
    m15, h1, h4 = market()
    m15["close"][24 * 4 + 3] = 103.5
    h1["close"][24] = 103.5  # the same candle still closes back above the level
    assert only(run(m15, h1, h4, backend=backend))["bos"] == "no_bos"


def test_a_close_beyond_the_wick_cancels_before_a_later_bos(backend):
    m15, h1, h4 = market()
    i0 = 24 * 4 + 3
    m15["close"][i0 + 2] = 96.9
    m15["close"][i0 + 3] = 103.5
    assert only(run(m15, h1, h4, backend=backend))["bos"] == "invalidated"


def test_bos_needs_a_close_strictly_past_the_pivot(backend):
    m15, h1, h4 = market()
    m15["close"][24 * 4 + 4] = 103.0
    assert only(run(m15, h1, h4, backend=backend))["bos"] == "no_bos"


def test_end_of_data_inside_the_window_is_unknown_not_a_miss(backend):
    m15, h1, h4 = market(n_m15=100)
    assert only(run(m15, h1, h4, backend=backend))["bos"] == "censored"


def test_pivot_needs_both_right_bars_closed_before_the_sweep_candle(backend):
    m15, h1, h4 = market(pivot_back=2)  # only one right bar before the sweep hour
    assert only(run(m15, h1, h4, backend=backend))["status"] == "no_pivot"
    m15, h1, h4 = market(pivot_back=3)
    assert only(run(m15, h1, h4, backend=backend))["status"] == "accepted"


def test_pivot_is_only_searched_40_bars_back(backend):
    assert only(run(*market(sweep_h1=30, pivot_back=40, n_m15=192), backend=backend), 30)["status"] == "accepted"
    assert only(run(*market(sweep_h1=30, pivot_back=41, n_m15=192), backend=backend), 30)["status"] == "no_pivot"


def test_two_sided_sweep_and_wrong_or_neutral_context_are_left_out(backend):
    m15, h1, h4 = market()
    h1["high"][24] = 105.0
    assert only(run(m15, h1, h4, backend=backend))["status"] == "two_sided"
    m15, h1, h4 = market(side=-1)
    h4["high"], h4["low"] = 110 + np.arange(10.0), 90 + np.arange(10.0)
    at_sweep = lambda: [o["status"] for o in run(m15, h1, h4, backend=backend) if o["h1_index"] == 24]
    assert at_sweep() == ["against_h4"]
    h4["low"] = np.full(10, 90.0)
    assert at_sweep() == ["h4_neutral"]


def test_short_is_symmetric(backend):
    m15, h1, h4 = market(side=-1)
    m15["close"][24 * 4 + 5] = 96.5
    opp = only(run(m15, h1, h4, backend=backend))
    assert (opp["direction"], opp["status"], opp["wick"], opp["pivot_price"], opp["bos"]) == (-1, "accepted", 103.0, 97.0, "bos")


def test_lockout_of_24_bars_applies_to_both_arms(backend):
    m15, h1, h4 = market(n_m15=256)
    for k in (30, 31):  # 24 bars and 28 bars after the first
        h1["low"][k], h1["close"][k] = 96.0 - k / 100, 100.0
    found = [o for o in run(m15, h1, h4, backend=backend) if o["direction"] == 1]
    assert [(o["h1_index"], o["status"]) for o in found] == [(24, "accepted"), (30, "locked_out"), (31, "accepted")]
    assert found[1]["i0"] - found[0]["i0"] == 24 and found[2]["i0"] - found[0]["i0"] == 28


def test_a_segment_break_needs_a_new_warm_up(backend):
    m15, h1, h4 = market()
    seg = segments(160)
    seg[40:] = 1  # only 14 H1 candles since the break
    assert run(m15, h1, h4, seg, backend=backend) == []


def test_missing_m15_at_the_h1_close_is_unavailable(backend):
    m15, h1, h4 = market()
    keep = np.arange(160) != 24 * 4 + 3
    m15 = {k: v[keep] for k, v in m15.items()}
    assert only(run(m15, h1, h4, segments(159), backend=backend))["status"] == "unavailable"


def test_window_bounds_reset_the_lockout(backend):
    m15, h1, h4 = market()
    assert run(m15, h1, h4, backend=backend, first=100) == []
    assert all(o["i0"] < 99 for o in run(m15, h1, h4, backend=backend, last=99))
    assert only(run(m15, h1, h4, backend=backend, first=99, last=100))["status"] == "accepted"


def known_until(found, cut, m15):
    """What a reader could know at time `cut`."""
    out = []
    for o in found:
        if m15["end"][o["i0"]] > cut:
            continue
        o = dict(o)
        bos_at = o["bos_index"] if o["bos"] == "bos" else o["i0"] + P.wait_bars
        if o["status"] == "accepted" and (bos_at >= len(m15["end"]) or m15["end"][bos_at] > cut):
            o["bos"], o["bos_index"] = "unknown", -1
        out.append(o)
    return out


def random_market(seed, n=1600):
    rng = np.random.default_rng(seed)
    close = 2000 + np.cumsum(rng.normal(0, 1.0, n))
    high = close + rng.uniform(0.1, 2.0, n)
    low = close - rng.uniform(0.1, 2.0, n)
    m15 = {"time": np.arange(n, dtype="int64") * M15, "high": high, "low": low, "close": close}
    m15["end"] = m15["time"] + M15

    def up(size):
        starts = np.arange(0, n, size)
        out = {"time": m15["time"][starts], "end": m15["time"][starts] + size * M15,
               "high": np.maximum.reduceat(high, starts), "low": np.minimum.reduceat(low, starts),
               "close": close[np.minimum(starts + size, n) - 1]}
        return out

    return m15, up(4), up(16)


@pytest.mark.parametrize("seed", range(6))
def test_changing_every_price_after_t_keeps_what_was_known_at_t(backend, seed):
    m15, h1, h4 = random_market(seed)
    cut_bar = 901
    cut = int(m15["end"][cut_bar])
    before = run(m15, h1, h4, backend=backend)
    other = random_market(seed + 100)
    changed = []
    for original, noise in zip((m15, h1, h4), other):
        keep = original["end"] <= cut
        changed.append({k: (original[k] if k in ("time", "end") else np.where(keep, original[k], noise[k] * 1.01))
                        for k in original})
    after = run(*changed, backend=backend)
    assert known_until(before, cut, m15) == known_until(after, cut, m15)
    assert known_until(before, cut, m15), "the fixture must have opportunities before the cut"


@pytest.mark.skipif(detector.native() is None, reason="Rust module not built")
@pytest.mark.parametrize("seed", range(20))
def test_rust_kernel_matches_the_python_reference(seed):
    m15, h1, h4 = random_market(seed, 4000)
    seg = np.cumsum(np.random.default_rng(seed).random(4000) < 0.002).astype("int64")
    python, rust = run(m15, h1, h4, seg), run(m15, h1, h4, seg, backend="rust")
    assert python == rust
    assert len(python) > 20
