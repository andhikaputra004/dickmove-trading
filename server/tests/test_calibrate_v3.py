"""prewhite-hac-v3 (kalibrasi-praregistrasi-v3.md). Seeds here are not the calibration seeds."""
import math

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


def test_the_tolerance_for_no_variation_is_scale_dependent():
    """kalibrasi-praregistrasi-v3-erratum.md: below the threshold a series with real variation is held back too."""
    x = np.random.default_rng(3).standard_normal(500)
    assert v3.estimate(x, [100] * 5, [100] * 5)["ci_low"] is not None
    tiny = v3.estimate(x * 1e-14, [100] * 5, [100] * 5)
    assert tiny["ci_low"] is None and tiny["p"] == 1.0


def test_the_matmul_warnings_of_accelerate_do_not_change_a_number():
    """On Apple silicon the BLAS of numpy raises divide / overflow / invalid flags on finite vectors. The dot products
    of the inference are compared with exact summation, at a size where the flags appear."""
    x = np.random.default_rng(1).standard_normal(5000)
    x -= x.mean()
    exact = math.fsum(a * b for a, b in zip(x[1:].tolist(), x[:-1].tolist()))
    total = math.fsum(a * a for a in x.tolist())
    with np.errstate(all="ignore"):
        assert abs(float(x[1:] @ x[:-1]) - exact) < 1e-10 * total
        assert abs(stats.autocorrelation(x + 0.0, [5000]) - exact / total) < 1e-12
