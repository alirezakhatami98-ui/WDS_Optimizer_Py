from __future__ import annotations

import json

import numpy as np
import pytest

from wds_optimizer.experiments.optimal_design_sensitivity.construction import ConstraintMargin
from types import SimpleNamespace

from wds_optimizer.experiments.optimal_design_sensitivity.persistence import (
    ExistingRunError,
    StudyArtifactStore,
)
from wds_optimizer.experiments.optimal_design_sensitivity.runner import SingleRunResult
from wds_optimizer.experiments.optimal_design_sensitivity.schema import (
    ArtifactLayout,
    RunKey,
    RunStage,
    RunStatus,
    StudyManifest,
    StudyStatus,
    utc_now_iso,
)
from wds_optimizer.hydraulics.results import HydraulicResult


def _manifest(study_id: str, keys: tuple[RunKey, ...]) -> StudyManifest:
    return StudyManifest(
        study_id=study_id,
        created_at_utc=utc_now_iso(),
        protocol_version="phase3-v1",
        master_seed=42,
        run_seeds=(11,),
        pilot_seed_count=1,
        network_ids=("hanoi",),
        scenarios=({"id": "baseline"},),
        configuration={"backend": "fast_epanet"},
        input_sha256={},
        status=StudyStatus.PLANNED,
        expected_run_keys=tuple(key.value for key in keys),
    )


def _result(
    status: RunStatus = RunStatus.SUCCESS,
    *,
    error_type: str | None = None,
) -> SingleRunResult:
    hydraulic = HydraulicResult(
        pressures=np.array([35.0, 40.0]),
        velocities=np.array([0.5, 0.7]),
        flows=np.array([0.01, -0.02]),
        converged=True,
        warnings=("synthetic warning",),
    )
    margins = {
        "Pmin": ConstraintMargin(
            enabled=True,
            threshold=30.0,
            raw_margin=np.array([5.0, 10.0]),
            normalized_violation=np.array([0.0, 0.0]),
            minimum_margin=5.0,
            attaining_element_id="J1",
            violating_count=0,
            mean_normalized_violation=0.0,
        )
    }
    return SingleRunResult(
        status=status,
        seed=11,
        score=123.5,
        position=np.array([0.3, 0.4]),
        feasible=status is RunStatus.SUCCESS,
        optimizer_feasible=status is RunStatus.SUCCESS,
        aggregate_violation=0.0,
        execution_time_seconds=1.25,
        convergence=np.array([200.0, 150.0, 123.5]),
        diagnostics={"nfe": 42, "nested": {"mean_f": 0.4}},
        hydraulic=hydraulic,
        margins=margins,
        error_type=error_type,
        error_message="synthetic failure" if error_type else None,
    )


def _store(tmp_path, *, key: RunKey | None = None):
    key = key or RunKey("study1", "hanoi", RunStage.BASELINE_OPTIMIZATION, "baseline", 11)
    layout = ArtifactLayout(tmp_path / "study1", "study1")
    store = StudyArtifactStore.create(layout, _manifest("study1", (key,)))
    return store, layout, key


def test_save_run_writes_atomic_json_npz_and_manifest_with_checksums(tmp_path):
    store, layout, key = _store(tmp_path)

    record = store.save_run(
        key,
        _result(),
        junction_ids=("J1", "J2"),
        pipe_ids=("P1", "P2"),
    )

    assert record.status is RunStatus.SUCCESS
    assert record.metadata_sha256 and len(record.metadata_sha256) == 64
    assert record.arrays_sha256 and len(record.arrays_sha256) == 64
    assert store.verify_run(key)
    assert store.resumable_keys() == (key.value,)
    assert not list(layout.root.rglob("*.tmp"))

    with np.load(layout.root / record.arrays_path, allow_pickle=False) as arrays:
        assert arrays["junction_ids"].tolist() == ["J1", "J2"]
        assert arrays["pipe_ids"].tolist() == ["P1", "P2"]
        assert arrays["flows_m3_s"].tolist() == [0.01, -0.02]
        assert arrays["pmin_margin"].tolist() == [5.0, 10.0]

    metadata = json.loads((layout.root / record.metadata_path).read_text(encoding="utf-8"))
    assert metadata["run_key"] == key.value
    assert metadata["hydraulic"]["converged"] is True
    assert metadata["margins"]["Pmin"]["attaining_element_id"] == "J1"


def test_reopen_manifest_and_resume_only_verified_completed_runs(tmp_path):
    store, layout, key = _store(tmp_path)
    store.save_run(key, _result(), junction_ids=("J1", "J2"), pipe_ids=("P1", "P2"))

    reopened = StudyArtifactStore.open(layout)
    assert reopened.manifest.study_id == "study1"
    assert reopened.verify_run(key)
    assert reopened.resumable_keys() == (key.value,)


def test_checksum_mismatch_excludes_run_from_resume(tmp_path):
    store, layout, key = _store(tmp_path)
    record = store.save_run(key, _result(), junction_ids=("J1", "J2"), pipe_ids=("P1", "P2"))

    arrays_path = layout.root / record.arrays_path
    arrays_path.write_bytes(arrays_path.read_bytes() + b"corruption")

    assert not store.verify_run(key)
    assert store.resumable_keys() == ()


def test_metadata_run_key_mismatch_is_rejected(tmp_path):
    store, layout, key = _store(tmp_path)
    record = store.save_run(key, _result(), junction_ids=("J1", "J2"), pipe_ids=("P1", "P2"))

    metadata_path = layout.root / record.metadata_path
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["run_key"] = "wrong/key"
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

    assert not store.verify_run(key)


def test_valid_completed_run_cannot_be_overwritten_silently(tmp_path):
    store, _, key = _store(tmp_path)
    store.save_run(key, _result(), junction_ids=("J1", "J2"), pipe_ids=("P1", "P2"))

    with pytest.raises(ExistingRunError):
        store.save_run(key, _result(), junction_ids=("J1", "J2"), pipe_ids=("P1", "P2"))


def test_explicit_retry_preserves_previous_failed_attempt(tmp_path):
    store, layout, key = _store(tmp_path)
    failed = _result(RunStatus.FAILED, error_type="SyntheticError")
    first = store.save_run(key, failed, junction_ids=("J1", "J2"), pipe_ids=("P1", "P2"))
    assert first.attempt == 1

    with pytest.raises(ExistingRunError):
        store.save_run(key, _result(), junction_ids=("J1", "J2"), pipe_ids=("P1", "P2"))

    second = store.save_run(
        key,
        _result(),
        junction_ids=("J1", "J2"),
        pipe_ids=("P1", "P2"),
        retry=True,
    )
    assert second.attempt == 2
    assert len(second.attempt_history) == 1
    assert second.attempt_history[0]["error_type"] == "SyntheticError"
    assert store.verify_run(key)
    assert (layout.root / first.metadata_path).is_file()
    assert "attempt_2" in second.metadata_path


def test_stage_b_baseline_reference_writes_metadata_without_duplicate_arrays(tmp_path):
    stage_a = RunKey("study1", "hanoi", RunStage.BASELINE_OPTIMIZATION, "baseline", 11)
    stage_b = RunKey("study1", "hanoi", RunStage.FIXED_DESIGN, "baseline", 11)
    layout = ArtifactLayout(tmp_path / "study1", "study1")
    store = StudyArtifactStore.create(layout, _manifest("study1", (stage_a, stage_b)))

    store.save_run(stage_a, _result(), junction_ids=("J1", "J2"), pipe_ids=("P1", "P2"))
    record = store.save_run(stage_b, _result(), reference_to=stage_a)

    assert record.arrays_path is None
    assert record.arrays_sha256 is None
    assert store.verify_run(stage_b)
    metadata = json.loads((layout.root / record.metadata_path).read_text(encoding="utf-8"))
    assert metadata["reference_to"] == stage_a.value
    assert metadata["array_names"] == []


def test_run_without_hydraulic_arrays_does_not_fabricate_hydraulic_npz(tmp_path):
    store, _, key = _store(tmp_path)
    result = SingleRunResult(
        status=RunStatus.CANCELLED,
        seed=11,
        diagnostics={"reason": "cancelled before solver startup"},
    )
    record = store.save_run(key, result)

    assert record.arrays_path is None
    assert record.arrays_sha256 is None
    assert store.verify_run(key)


def test_object_arrays_are_rejected_before_npz_write(tmp_path):
    store, _, key = _store(tmp_path)
    result = _result()
    # Corrupt the result boundary deliberately; object arrays must never enter NPZ.
    object_result = SingleRunResult(
        status=RunStatus.SUCCESS,
        seed=11,
        position=np.array([object()], dtype=object),
    )
    with pytest.raises((TypeError, ValueError)):
        store.save_run(key, object_result)



def test_save_execution_persists_stage_dependencies_and_marks_study_completed(tmp_path):
    stage_a = RunKey("study1", "hanoi", RunStage.BASELINE_OPTIMIZATION, "baseline", 11)
    stage_b = RunKey("study1", "hanoi", RunStage.FIXED_DESIGN, "baseline", 11)
    layout = ArtifactLayout(tmp_path / "study1", "study1")
    store = StudyArtifactStore.create(layout, _manifest("study1", (stage_a, stage_b)))
    execution = SimpleNamespace(
        study_id="study1",
        runs={stage_b: _result(), stage_a: _result()},
        stage_b_baseline_references={stage_b: stage_a},
    )

    records = store.save_execution(
        execution,
        element_ids_by_network={
            "hanoi": {"junction_ids": ("J1", "J2"), "pipe_ids": ("P1", "P2")}
        },
    )

    assert set(records) == {stage_a.value, stage_b.value}
    assert store.manifest.status is StudyStatus.COMPLETED
    assert store.manifest.aggregate_counts["hanoi/stage_a_baseline/baseline/success"] == 1
    assert store.manifest.aggregate_counts["hanoi/stage_b_fixed/baseline/success"] == 1
    assert store.verify_run(stage_a)
    assert store.verify_run(stage_b)
    assert records[stage_b.value].arrays_path is None


def test_save_execution_resume_skips_valid_artifacts(tmp_path):
    stage_a = RunKey("study1", "hanoi", RunStage.BASELINE_OPTIMIZATION, "baseline", 11)
    layout = ArtifactLayout(tmp_path / "study1", "study1")
    store = StudyArtifactStore.create(layout, _manifest("study1", (stage_a,)))
    store.save_run(stage_a, _result(), junction_ids=("J1", "J2"), pipe_ids=("P1", "P2"))
    execution = SimpleNamespace(
        study_id="study1",
        runs={stage_a: _result()},
        stage_b_baseline_references={},
    )

    records = store.save_execution(
        execution,
        element_ids_by_network={
            "hanoi": {"junction_ids": ("J1", "J2"), "pipe_ids": ("P1", "P2")}
        },
    )

    assert records[stage_a.value].attempt == 1
