import pytest

from wds_optimizer.experiments.optimal_design_sensitivity.main_analysis import (
    exact_mcnemar_pvalue,
    holm_adjust,
    paired_bootstrap_mean_ci,
)


def test_exact_mcnemar_no_discordant_pairs_is_one():
    assert exact_mcnemar_pvalue(0, 0) == 1.0


def test_exact_mcnemar_two_sided_known_values():
    assert exact_mcnemar_pvalue(5, 0) == pytest.approx(0.0625)
    assert exact_mcnemar_pvalue(6, 0) == pytest.approx(0.03125)
    assert exact_mcnemar_pvalue(3, 3) == 1.0


def test_exact_mcnemar_rejects_negative_counts():
    with pytest.raises(ValueError):
        exact_mcnemar_pvalue(-1, 2)


def test_holm_adjustment_preserves_original_order_and_monotonicity():
    assert holm_adjust([0.01, 0.04, 0.03, 0.002]) == pytest.approx(
        [0.03, 0.06, 0.06, 0.008]
    )


def test_holm_adjustment_empty_and_singleton():
    assert holm_adjust([]) == []
    assert holm_adjust([0.2]) == pytest.approx([0.2])


def test_bootstrap_ci_is_reproducible_and_contains_mean():
    values = [-2.0, -1.0, 0.0, 1.0, 2.0]
    first = paired_bootstrap_mean_ci(values, resamples=2000, seed=7)
    second = paired_bootstrap_mean_ci(values, resamples=2000, seed=7)
    assert first == second
    assert first["n_pairs"] == 5
    assert first["mean_difference"] == pytest.approx(0.0)
    assert first["ci_low"] <= 0.0 <= first["ci_high"]


def test_bootstrap_handles_empty_and_single_pair():
    assert paired_bootstrap_mean_ci([])["ci_low"] is None
    one = paired_bootstrap_mean_ci([3.5])
    assert one["ci_low"] == one["ci_high"] == 3.5


def test_bootstrap_rejects_invalid_options():
    with pytest.raises(ValueError):
        paired_bootstrap_mean_ci([1.0], resamples=0)
    with pytest.raises(ValueError):
        paired_bootstrap_mean_ci([1.0], confidence=1.0)
