from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

from wds_optimizer.experiments.optimal_design_sensitivity.schema import (
    ARTIFACT_SCHEMA_NAME,
    ARTIFACT_SCHEMA_VERSION,
    ArtifactLayout,
    RunArtifactRecord,
    RunKey,
    RunStage,
    RunStatus,
    StudyManifest,
    StudyStatus,
    json_safe,
    manifest_to_json,
)


def _manifest(**overrides):
    values = dict(
        study_id="phase3-hanoi-two-loop",
        created_at_utc=datetime(2026, 12, 16, tzinfo=timezone.utc).isoformat(),
        protocol_version="phase3-v1",
        master_seed=42,
        run_seeds=(11, 22, 33),
        pilot_seed_count=2,
        network_ids=("hanoi", "two_loop"),
        scenarios=({"scenario_id": "baseline", "parameter": None},),
        configuration={"algorithm": "SADE", "ns": 100, "tolerance": np.float64(1e-6)},
        input_sha256={"hanoi.inp": "a" * 64},
    )
    values.update(overrides)
    return StudyManifest(**values)


def test_manifest_serializes_with_version_and_json_safe_numpy_scalars():
    manifest = _manifest()
    payload = manifest.to_dict()
    assert payload["schema_name"] == ARTIFACT_SCHEMA_NAME
    assert payload["schema_version"] == ARTIFACT_SCHEMA_VERSION
    assert payload["configuration"]["tolerance"] == pytest.approx(1e-6)
    encoded = manifest_to_json(manifest)
    assert '"master_seed": 42' in encoded
    assert '"status": "planned"' in encoded


def test_nonfinite_metadata_numbers_become_json_null():
    assert json_safe({"a": np.float64(float("nan")), "b": float("inf")}) == {
        "a": None,
        "b": None,
    }


def test_dense_arrays_are_rejected_from_json_metadata():
    with pytest.raises(TypeError, match="belong in NPZ"):
        json_safe({"pressures": np.array([1.0, 2.0])})


def test_manifest_rejects_duplicate_or_invalid_seed_lists():
    with pytest.raises(ValueError, match="unique"):
        _manifest(run_seeds=(11, 11))
    with pytest.raises(ValueError, match="non-negative"):
        _manifest(run_seeds=(11, -1))


def test_manifest_requires_timezone_aware_timestamp():
    with pytest.raises(ValueError, match="timezone"):
        _manifest(created_at_utc="2026-12-16T00:00:00")


def test_manifest_rejects_unknown_schema_version():
    with pytest.raises(ValueError, match="schema version"):
        _manifest(schema_version=ARTIFACT_SCHEMA_VERSION + 1)


def test_run_key_is_stable_and_rejects_path_traversal():
    key = RunKey(
        study_id="phase3",
        network_id="hanoi",
        stage=RunStage.BASELINE_OPTIMIZATION,
        scenario_id="baseline",
        seed=42,
    )
    assert key.value == "phase3/hanoi/stage_a_baseline/baseline/seed-42"
    with pytest.raises(ValueError, match="safe"):
        RunKey("phase3", "../hanoi", RunStage.BASELINE_OPTIMIZATION, "baseline", 42)


def test_artifact_layout_builds_separate_json_and_npz_paths():
    key = RunKey("phase3", "two_loop", RunStage.FIXED_DESIGN, "demand_low", 7)
    layout = ArtifactLayout(Path("artifacts/phase3"), "phase3")
    paths = layout.for_run(key)
    assert paths.metadata_path == Path("artifacts/phase3/runs/two_loop/stage_b_fixed/demand_low/seed_7.json")
    assert paths.arrays_path == Path("artifacts/phase3/runs/two_loop/stage_b_fixed/demand_low/seed_7.npz")
    with pytest.raises(ValueError, match="does not match"):
        ArtifactLayout(Path("artifacts/other"), "other").for_run(key)


def test_run_record_requires_error_class_for_failed_status():
    record = RunArtifactRecord(run_key="phase3/hanoi/stage_a_baseline/baseline/seed-1", status=RunStatus.FAILED)
    with pytest.raises(ValueError, match="error_type"):
        record.validate()


def test_manifest_indexes_only_expected_run_keys():
    key = "phase3/hanoi/stage_a_baseline/baseline/seed-11"
    record = RunArtifactRecord(
        run_key=key,
        status=RunStatus.SUCCESS,
        metadata_path="runs/hanoi/stage_a_baseline/baseline/seed_11.json",
    )
    manifest = _manifest(expected_run_keys=(key,), runs={key: record})
    manifest.validate()
    with pytest.raises(ValueError, match="Unexpected"):
        _manifest(expected_run_keys=("some-other-key",), runs={key: record}).validate()



def test_manifest_accepts_numpy_integer_seed_values():
    manifest = _manifest(
        master_seed=np.int64(42),
        run_seeds=(np.int64(11), np.int64(22), np.int64(33)),
    )
    assert manifest.to_dict()["run_seeds"] == [11, 22, 33]


def test_run_record_rejects_windows_separator_in_manifest_paths():
    record = RunArtifactRecord(
        run_key="phase3/hanoi/stage_a_baseline/baseline/seed-1",
        status=RunStatus.SUCCESS,
        metadata_path=r"runs\hanoi\seed_1.json",
    )
    with pytest.raises(ValueError, match="POSIX"):
        record.validate()
