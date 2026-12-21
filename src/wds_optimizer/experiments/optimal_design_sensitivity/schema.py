"""Versioned metadata models for optimal-design sensitivity experiments.

Dense numeric arrays belong in NPZ artifacts, not in manifest/run JSON.
The models here deliberately do not execute optimizers or hydraulic solvers.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path, PurePosixPath
from numbers import Integral
from typing import Any, Mapping

import numpy as np


ARTIFACT_SCHEMA_NAME = "wds-optimal-design-sensitivity"
ARTIFACT_SCHEMA_VERSION = 1

_COMPONENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class StudyStatus(str, Enum):
    PLANNED = "planned"
    RUNNING = "running"
    INTERRUPTED = "interrupted"
    COMPLETED = "completed"
    FINALIZED = "finalized"


class RunStage(str, Enum):
    BASELINE_OPTIMIZATION = "stage_a_baseline"
    FIXED_DESIGN = "stage_b_fixed"
    REOPTIMIZATION = "stage_c_reoptimized"


class RunStatus(str, Enum):
    PLANNED = "planned"
    RUNNING = "running"
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"
    NOT_STARTED = "not_started"


def utc_now_iso() -> str:
    """Return an offset-aware UTC timestamp suitable for JSON metadata."""
    return datetime.now(timezone.utc).isoformat()


def _validate_component(value: str, *, field_name: str) -> str:
    if not isinstance(value, str) or not _COMPONENT_RE.fullmatch(value):
        raise ValueError(
            f"{field_name} must be a safe non-empty path component "
            "containing only letters, digits, dot, underscore or hyphen."
        )
    if value in {".", ".."}:
        raise ValueError(f"{field_name} must not be a traversal component.")
    return value


def _validate_timestamp(value: str | None, *, field_name: str) -> None:
    if value is None:
        return
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty ISO timestamp.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a valid ISO timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field_name} must include a timezone offset.")


def _validate_relative_artifact_path(value: str | None, *, field_name: str) -> None:
    if value is None:
        return
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty relative path.")
    if chr(92) in value:
        raise ValueError(f"{field_name} must use normalized relative POSIX paths.")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {".", ".."} for part in path.parts):
        raise ValueError(f"{field_name} must be a safe relative artifact path.")


def _validate_sha256(value: str | None, *, field_name: str) -> None:
    if value is None:
        return
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise ValueError(f"{field_name} must be a lowercase SHA-256 hex digest.")


@dataclass(frozen=True)
class RunKey:
    """Stable identity for one network × stage × scenario × seed execution."""

    study_id: str
    network_id: str
    stage: RunStage
    scenario_id: str
    seed: int

    def __post_init__(self) -> None:
        _validate_component(self.study_id, field_name="study_id")
        _validate_component(self.network_id, field_name="network_id")
        _validate_component(self.scenario_id, field_name="scenario_id")
        if not isinstance(self.stage, RunStage):
            raise TypeError("stage must be a RunStage.")
        if isinstance(self.seed, bool) or not isinstance(self.seed, Integral) or self.seed < 0:
            raise ValueError("seed must be a non-negative integer.")

    @property
    def value(self) -> str:
        return (
            f"{self.study_id}/{self.network_id}/{self.stage.value}/"
            f"{self.scenario_id}/seed-{self.seed}"
        )


@dataclass(frozen=True)
class RunArtifactPaths:
    """Absolute output paths for one run's JSON and optional NPZ files."""

    metadata_path: Path
    arrays_path: Path


@dataclass(frozen=True)
class ArtifactLayout:
    """Filesystem layout rooted at one study-specific output directory."""

    root: Path
    study_id: str

    def __post_init__(self) -> None:
        _validate_component(self.study_id, field_name="study_id")
        object.__setattr__(self, "root", Path(self.root))

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    def for_run(self, key: RunKey) -> RunArtifactPaths:
        if key.study_id != self.study_id:
            raise ValueError("RunKey study_id does not match artifact layout.")
        base = (
            self.root
            / "runs"
            / key.network_id
            / key.stage.value
            / key.scenario_id
            / f"seed_{key.seed}"
        )
        return RunArtifactPaths(
            metadata_path=base.with_suffix(".json"),
            arrays_path=base.with_suffix(".npz"),
        )


@dataclass
class RunArtifactRecord:
    """Manifest index entry for one scheduled run or retry attempt."""

    run_key: str
    status: RunStatus = RunStatus.PLANNED
    attempt: int = 1
    started_at_utc: str | None = None
    completed_at_utc: str | None = None
    metadata_path: str | None = None
    arrays_path: str | None = None
    metadata_sha256: str | None = None
    arrays_sha256: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    attempt_history: tuple[Mapping[str, Any], ...] = ()

    def validate(self) -> None:
        if not isinstance(self.run_key, str) or not self.run_key.strip():
            raise ValueError("run_key must be a non-empty string.")
        if not isinstance(self.status, RunStatus):
            raise TypeError("status must be a RunStatus.")
        if isinstance(self.attempt, bool) or not isinstance(self.attempt, int) or self.attempt < 1:
            raise ValueError("attempt must be a positive integer.")
        _validate_timestamp(self.started_at_utc, field_name="started_at_utc")
        _validate_timestamp(self.completed_at_utc, field_name="completed_at_utc")
        _validate_relative_artifact_path(self.metadata_path, field_name="metadata_path")
        _validate_relative_artifact_path(self.arrays_path, field_name="arrays_path")
        _validate_sha256(self.metadata_sha256, field_name="metadata_sha256")
        _validate_sha256(self.arrays_sha256, field_name="arrays_sha256")
        if not isinstance(self.attempt_history, (tuple, list)):
            raise TypeError("attempt_history must be a tuple or list.")
        json_safe(self.attempt_history)
        if self.status in {RunStatus.SUCCESS, RunStatus.PARTIAL}:
            if self.metadata_path is None:
                raise ValueError("Completed usable runs require metadata_path.")
        if self.status == RunStatus.FAILED and not self.error_type:
            raise ValueError("Failed runs must record error_type.")


@dataclass
class StudyManifest:
    """Validated top-level manifest for a reproducible Phase 3 study."""

    study_id: str
    created_at_utc: str
    protocol_version: str
    master_seed: int
    run_seeds: tuple[int, ...]
    pilot_seed_count: int
    network_ids: tuple[str, ...]
    scenarios: tuple[Mapping[str, Any], ...]
    configuration: Mapping[str, Any]
    input_sha256: Mapping[str, str]
    repository_commit: str | None = None
    status: StudyStatus = StudyStatus.PLANNED
    expected_run_keys: tuple[str, ...] = ()
    runs: Mapping[str, RunArtifactRecord] = field(default_factory=dict)
    aggregate_counts: Mapping[str, int] = field(default_factory=dict)
    schema_name: str = ARTIFACT_SCHEMA_NAME
    schema_version: int = ARTIFACT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        # Reject invalid manifests at construction time; validate() remains
        # available to re-check mutable fields before serialization/writing.
        self.validate()

    def validate(self) -> None:
        _validate_component(self.study_id, field_name="study_id")
        _validate_timestamp(self.created_at_utc, field_name="created_at_utc")
        if not isinstance(self.protocol_version, str) or not self.protocol_version.strip():
            raise ValueError("protocol_version must be a non-empty string.")
        if isinstance(self.master_seed, bool) or not isinstance(self.master_seed, Integral) or self.master_seed < 0:
            raise ValueError("master_seed must be a non-negative integer.")
        if not isinstance(self.status, StudyStatus):
            raise TypeError("status must be a StudyStatus.")
        if self.schema_name != ARTIFACT_SCHEMA_NAME:
            raise ValueError("Unsupported artifact schema name.")
        if self.schema_version != ARTIFACT_SCHEMA_VERSION:
            raise ValueError("Unsupported artifact schema version.")
        if not self.run_seeds:
            raise ValueError("run_seeds must not be empty.")
        if any(isinstance(seed, bool) or not isinstance(seed, Integral) or seed < 0 for seed in self.run_seeds):
            raise ValueError("run_seeds must contain non-negative integers.")
        if len(set(self.run_seeds)) != len(self.run_seeds):
            raise ValueError("run_seeds must be unique.")
        if (
            isinstance(self.pilot_seed_count, bool)
            or not isinstance(self.pilot_seed_count, Integral)
            or not 0 <= self.pilot_seed_count <= len(self.run_seeds)
        ):
            raise ValueError("pilot_seed_count must be between zero and len(run_seeds).")
        if not self.network_ids:
            raise ValueError("network_ids must not be empty.")
        for network_id in self.network_ids:
            _validate_component(network_id, field_name="network_id")
        if len(set(self.network_ids)) != len(self.network_ids):
            raise ValueError("network_ids must be unique.")
        if len(set(self.expected_run_keys)) != len(self.expected_run_keys):
            raise ValueError("expected_run_keys must be unique.")
        for key in self.expected_run_keys:
            if not isinstance(key, str) or not key.strip():
                raise ValueError("expected_run_keys must contain non-empty strings.")
        for key, record in self.runs.items():
            if key != record.run_key:
                raise ValueError("runs mapping key must equal RunArtifactRecord.run_key.")
            if self.expected_run_keys and key not in self.expected_run_keys:
                raise ValueError(f"Unexpected run key in manifest: {key}")
            record.validate()
        for name, digest in self.input_sha256.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("input_sha256 keys must be non-empty strings.")
            _validate_sha256(digest, field_name=f"input_sha256[{name!r}]")
        for name, count in self.aggregate_counts.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("aggregate_counts keys must be non-empty strings.")
            if isinstance(count, bool) or not isinstance(count, Integral) or count < 0:
                raise ValueError("aggregate_counts values must be non-negative integers.")
        # Validate JSON-compatible metadata now, before any artifact is written.
        json_safe(self.scenarios)
        json_safe(self.configuration)

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return json_safe(asdict(self))


def json_safe(value: Any) -> Any:
    """Convert metadata to strict JSON values; dense NumPy arrays are rejected."""
    if is_dataclass(value):
        return json_safe(asdict(value))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Naive datetime values are not valid artifact timestamps.")
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, np.ndarray):
        raise TypeError("NumPy arrays belong in NPZ artifacts, not JSON metadata.")
    if isinstance(value, np.generic):
        return json_safe(value.item())
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise TypeError("JSON metadata mapping keys must be strings.")
        return {key: json_safe(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_safe(item) for item in value]
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if value is None or isinstance(value, (str, int, bool)):
        return value
    raise TypeError(f"Unsupported JSON metadata type: {type(value).__name__}.")


def manifest_to_json(manifest: StudyManifest) -> str:
    """Serialize a validated manifest as deterministic, standards-compliant JSON."""
    return json.dumps(
        manifest.to_dict(),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        indent=2,
    )
