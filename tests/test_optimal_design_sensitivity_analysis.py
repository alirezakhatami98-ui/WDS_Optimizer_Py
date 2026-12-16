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


def test_analyze_completed_study_builds_paired_stage_metrics(tmp_path):
    from wds_optimizer.experiments.optimal_design_sensitivity.analysis import analyze_study
    from wds_optimizer.experiments.optimal_design_sensitivity.persistence import StudyArtifactStore
    from wds_optimizer.experiments.optimal_design_sensitivity.runner import SingleRunResult
    from wds_optimizer.hydraulics.results import HydraulicResult
    from wds_optimizer.experiments.optimal_design_sensitivity.schema import (
        ArtifactLayout,
        RunKey,
        RunStage,
        RunStatus,
        StudyManifest,
        StudyStatus,
        utc_now_iso,
    )

    study_id = "analysis_test"
    seed = 7
    scenarios = (
        "baseline",
        "demand_low", "demand_high",
        "roughness_low", "roughness_high",
        "reservoir_head_low", "reservoir_head_high",
    )
    stages = (
        (RunStage.BASELINE_OPTIMIZATION, ("baseline",)),
        (RunStage.FIXED_DESIGN, scenarios),
        (RunStage.REOPTIMIZATION, scenarios[1:]),
    )
    expected = tuple(
        RunKey(study_id, "hanoi", stage, scenario, seed).value
        for stage, scenario_ids in stages
        for scenario in scenario_ids
    )
    manifest = StudyManifest(
        study_id=study_id,
        created_at_utc=utc_now_iso(),
        protocol_version="analysis-test-v1",
        master_seed=42,
        run_seeds=(seed,),
        pilot_seed_count=1,
        network_ids=("hanoi",),
        scenarios=(),
        configuration={},
        input_sha256={},
        status=StudyStatus.PLANNED,
        expected_run_keys=expected,
    )
    layout = ArtifactLayout(tmp_path / study_id, study_id)
    store = StudyArtifactStore.create(layout, manifest)
    baseline_position = np.asarray([0.1, 0.2, 0.3])
    baseline_key = RunKey(
        study_id, "hanoi", RunStage.BASELINE_OPTIMIZATION, "baseline", seed
    )
    baseline_result = SingleRunResult(
        status=RunStatus.SUCCESS,
        seed=seed,
        score=100.0,
        position=baseline_position,
        feasible=True,
        hydraulic=HydraulicResult(
            pressures=np.asarray([40.0]),
            velocities=np.asarray([1.0, 1.2, 1.4]),
            flows=np.asarray([0.01, 0.02, 0.03]),
            converged=True,
        ),
    )
    store.save_run(
        baseline_key, baseline_result,
        junction_ids=("J1",), pipe_ids=("P1", "P2", "P3"),
    )

    fixed_result = SingleRunResult(
        status=RunStatus.SUCCESS,
        seed=seed,
        score=100.0,
        position=baseline_position,
        feasible=True,
        diagnostics={"evaluation_type": "fixed_design"},
    )
    store.save_run(
        RunKey(study_id, "hanoi", RunStage.FIXED_DESIGN, "baseline", seed),
        fixed_result,
        reference_to=baseline_key,
    )
    for scenario in scenarios[1:]:
        store.save_run(
            RunKey(study_id, "hanoi", RunStage.FIXED_DESIGN, scenario, seed),
            SingleRunResult(
                status=RunStatus.SUCCESS,
                seed=seed,
                score=100.0,
                position=baseline_position,
                feasible=True,
                hydraulic=HydraulicResult(
                    pressures=np.asarray([39.0]),
                    velocities=np.asarray([1.1, 1.3, 1.5]),
                    flows=np.asarray([0.01, 0.02, 0.03]),
                    converged=True,
                ),
                diagnostics={"evaluation_type": "fixed_design"},
            ),
            junction_ids=("J1",), pipe_ids=("P1", "P2", "P3"),
        )
        changed_position = np.asarray([0.1, 0.25, 0.3])
        store.save_run(
            RunKey(study_id, "hanoi", RunStage.REOPTIMIZATION, scenario, seed),
            SingleRunResult(
                status=RunStatus.SUCCESS,
                seed=seed,
                score=110.0,
                position=changed_position,
                feasible=True,
                hydraulic=HydraulicResult(
                    pressures=np.asarray([41.0]),
                    velocities=np.asarray([1.0, 1.1, 1.2]),
                    flows=np.asarray([0.01, 0.02, 0.03]),
                    converged=True,
                ),
            ),
            junction_ids=("J1",), pipe_ids=("P1", "P2", "P3"),
        )
    store.set_study_status(StudyStatus.COMPLETED)

    report = analyze_study(layout)

    assert report["verified_run_count"] == 14
    assert len(report["run_rows"]) == 14
    assert len(report["per_pipe_design_changes"]) == 6 * 3
    stage_b = report["aggregates"]["hanoi"][RunStage.FIXED_DESIGN.value]["demand_low"]
    assert stage_b["cost_delta_vs_baseline_all_runs"]["mean"] == pytest.approx(0.0)
    stage_c = report["aggregates"]["hanoi"][RunStage.REOPTIMIZATION.value]["demand_low"]
    assert stage_c["cost_delta_vs_baseline_all_runs"]["mean"] == pytest.approx(10.0)
    assert stage_c["changed_pipe_fraction"]["mean"] == pytest.approx(1 / 3)
