from __future__ import annotations

import numpy as np
import pytest

from wds_optimizer.experiments.optimal_design_sensitivity.analysis import (
    _array_extreme,
    _design_metrics,
    _finite_stats,
)


def test_array_extreme_returns_value_and_aligned_element_id():
    arrays = {
        "pressures_m": np.asarray([31.2, 28.5, 42.0]),
        "junction_ids": np.asarray(["J1", "J2", "J3"]),
    }

    assert _array_extreme(
        arrays, "pressures_m", "junction_ids", minimum=True
    ) == (28.5, "J2")
    assert _array_extreme(
        arrays, "pressures_m", "junction_ids", minimum=False
    ) == (42.0, "J3")


def test_array_extreme_returns_none_when_array_or_ids_are_missing():
    assert _array_extreme(
        {}, "pressures_m", "junction_ids", minimum=True
    ) == (None, None)


def test_design_metrics_counts_changed_diameters_and_absolute_change():
    baseline = {"diameter_position_m": np.asarray([0.1, 0.2, 0.3, 0.4])}
    candidate = {"diameter_position_m": np.asarray([0.1, 0.25, 0.3, 0.5])}

    result = _design_metrics(baseline, candidate)

    assert result["changed_pipe_count"] == 2
    assert result["hamming_distance"] == 2
    assert result["changed_pipe_fraction"] == pytest.approx(0.5)
    assert result["sum_absolute_diameter_change_m"] == pytest.approx(0.15)


def test_design_metrics_rejects_missing_or_misaligned_design_arrays():
    assert _design_metrics({}, {}) == {
        "changed_pipe_count": None,
        "changed_pipe_fraction": None,
        "hamming_distance": None,
        "sum_absolute_diameter_change_m": None,
    }
    assert _design_metrics(
        {"diameter_position_m": np.asarray([0.1, 0.2])},
        {"diameter_position_m": np.asarray([0.1])},
    )["changed_pipe_count"] is None


def test_finite_stats_ignores_nonfinite_and_reports_sample_sd():
    result = _finite_stats([1.0, 2.0, 3.0, float("nan")])

    assert result["n"] == 3
    assert result["mean"] == pytest.approx(2.0)
    assert result["median"] == pytest.approx(2.0)
    assert result["sd"] == pytest.approx(1.0)
    assert result["min"] == 1.0
    assert result["max"] == 3.0


def test_finite_stats_empty_input_has_explicit_null_statistics():
    assert _finite_stats([]) == {
        "n": 0,
        "mean": None,
        "median": None,
        "sd": None,
        "min": None,
        "max": None,
    }
