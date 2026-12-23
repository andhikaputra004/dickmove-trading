"""prewhite-hac-v3 (kalibrasi-praregistrasi-v3.md). Seeds here are not the calibration seeds."""
import numpy as np

import calibrate_inference_v3 as v3
from app.lab import stats


def test_on_white_noise_the_standard_error_is_close_to_the_textbook_one():
    x = np.random.default_rng(1).standard_normal(5000)
    out = v3.estimate(x, [5000], [5000])
    half = (out["ci_high"] - out["ci_low"]) / 2
    assert abs(half / (1.96 * x.std() / np.sqrt(5000)) - 1) < .1


def test_short_domains_still_get_an_interval_and_every_day_is_in_the_estimate():
    x = np.random.default_rng(2).standard_normal(500)
    out = v3.estimate(x, [10] * 50, [100] * 5)
    assert out["ci_low"] is not None and out["estimate"] == x.mean()


def test_what_cannot_carry_an_inference_is_held_back():
    x = np.random.default_rng(3).standard_normal(500)
    for values, domains, folds in ((x[:60], [60], [60]), (x, [1] * 500, [500]), (np.ones(500), [500], [500])):
        out = v3.estimate(values, domains, folds)
        assert out["ci_low"] is None and out["p"] == 1.0


def test_the_app_still_uses_v2_and_is_not_calibrated():
    assert stats.METHOD == "batch-t-v2" and not stats.CALIBRATED
