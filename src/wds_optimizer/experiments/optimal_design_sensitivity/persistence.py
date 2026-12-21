"""Atomic, checksummed persistence for Phase 3 optimal-design studies.

Only JSON metadata and NumPy NPZ arrays are written. No pickle or executable
serialization is used. A run is resumable only after its manifest entry and
all referenced artifacts pass integrity checks.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from .construction import ConstraintMargin
from .runner import SingleRunResult
from .schema import (
    ARTIFACT_SCHEMA_NAME,
    ARTIFACT_SCHEMA_VERSION,
    ArtifactLayout,
    RunArtifactRecord,
    RunKey,
    RunStatus,
    StudyManifest,
    StudyStatus,
    json_safe,
    manifest_to_json,
    utc_now_iso,
)


class ArtifactIntegrityError(RuntimeError):
    """Raised when a persisted study artifact is missing or fails validation."""


class ExistingRunError(RuntimeError):
    """Raised when a valid prior run would be overwritten without explicit retry."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        finally:
            raise


def _atomic_write_npz(path: Path, arrays: Mapping[str, np.ndarray]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.stem}.", suffix=".npz.tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            np.savez_compressed(stream, **arrays)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        finally:
            raise


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _numeric_arrays(
    result: SingleRunResult,
    junction_ids: tuple[str, ...] | None,
    pipe_ids: tuple[str, ...] | None,
) -> dict[str, np.ndarray]:
    arrays: dict[str, np.ndarray] = {}
    if result.position is not None:
        arrays["diameter_position_m"] = np.asarray(result.position, dtype=np.float64)
    if result.convergence is not None:
        arrays["convergence"] = np.asarray(result.convergence, dtype=np.float64)

    hydraulic = result.hydraulic
    if hydraulic is not None:
        if hydraulic.pressures is not None or hydraulic.velocities is not None or hydraulic.flows is not None:
            if junction_ids is None or pipe_ids is None:
                raise ValueError("junction_ids and pipe_ids are required when hydraulic arrays exist.")
            if hydraulic.pressures is not None:
                if len(junction_ids) != len(hydraulic.pressures):
                    raise ValueError("junction_ids length does not match hydraulic pressures.")
                arrays["junction_ids"] = np.asarray(junction_ids, dtype=np.str_)
                arrays["pressures_m"] = np.asarray(hydraulic.pressures, dtype=np.float64)
            if hydraulic.velocities is not None or hydraulic.flows is not None:
                if len(pipe_ids) != len(hydraulic.velocities if hydraulic.velocities is not None else hydraulic.flows):
                    raise ValueError("pipe_ids length does not match hydraulic pipe arrays.")
                arrays["pipe_ids"] = np.asarray(pipe_ids, dtype=np.str_)
            if hydraulic.flows is not None:
                arrays["flows_m3_s"] = np.asarray(hydraulic.flows, dtype=np.float64)
            if hydraulic.velocities is not None:
                arrays["velocities_m_s"] = np.asarray(hydraulic.velocities, dtype=np.float64)

    for family, margin in (result.margins or {}).items():
        if not isinstance(margin, ConstraintMargin):
            raise TypeError(f"margins[{family!r}] must be a ConstraintMargin.")
        if family in {"Pmin", "Pmax"}:
            if junction_ids is None or len(junction_ids) != len(margin.raw_margin):
                raise ValueError(f"{family} margins must align with junction_ids.")
        elif family in {"Vmin", "Vmax"}:
            if pipe_ids is None or len(pipe_ids) != len(margin.raw_margin):
                raise ValueError(f"{family} margins must align with pipe_ids.")
        else:
            raise ValueError(f"Unsupported constraint margin family: {family!r}.")
        if len(margin.raw_margin) != len(margin.normalized_violation):
            raise ValueError(f"{family} raw and normalized margin arrays must align.")
        arrays[f"{family.lower()}_margin"] = np.asarray(margin.raw_margin, dtype=np.float64)
        arrays[f"{family.lower()}_normalized_violation"] = np.asarray(
            margin.normalized_violation, dtype=np.float64
        )
    for name, array in arrays.items():
        if array.dtype.kind == "O":
            raise TypeError(f"Object arrays are not permitted in NPZ artifacts: {name}.")
        if array.dtype.kind in "fiu" and not np.all(np.isfinite(array)):
            raise ValueError(f"Numeric artifact array {name!r} contains non-finite values.")
    return arrays


def _margin_metadata(margins: Mapping[str, ConstraintMargin] | None) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for family, margin in (margins or {}).items():
        output[family] = {
            "enabled": margin.enabled,
            "threshold_si": margin.threshold,
            "minimum_margin_si": margin.minimum_margin,
            "attaining_element_id": margin.attaining_element_id,
            "violating_count": margin.violating_count,
            "mean_normalized_violation": margin.mean_normalized_violation,
        }
    return output


def _run_metadata(
    key: RunKey,
    result: SingleRunResult,
    *,
    arrays_path: str | None,
    array_names: list[str],
    reference_to: RunKey | None,
    extra_metadata: Mapping[str, Any] | None,
) -> dict[str, Any]:
    hydraulic = result.hydraulic
    metadata = {
        "schema_name": ARTIFACT_SCHEMA_NAME,
        "schema_version": ARTIFACT_SCHEMA_VERSION,
        "run_key": key.value,
        "study_id": key.study_id,
        "network_id": key.network_id,
        "stage": key.stage.value,
        "scenario_id": key.scenario_id,
        "seed": int(key.seed),
        "status": result.status.value,
        "result_kind": (
            "fixed_design_reference" if reference_to is not None
            else (
                "fixed_design" if result.diagnostics.get("evaluation_type") == "fixed_design"
                else "optimized"
            )
        ),
        "backend": result.backend,
        "score": result.score,
        "feasible": result.feasible,
        "optimizer_feasible": result.optimizer_feasible,
        "aggregate_violation": result.aggregate_violation,
        "execution_time_seconds": result.execution_time_seconds,
        "position_available": result.position is not None,
        "hydraulic": None if hydraulic is None else {
            "converged": hydraulic.converged,
            "warnings": list(hydraulic.warnings),
        },
        "margins": _margin_metadata(result.margins),
        "diagnostics": dict(result.diagnostics),
        "error": None if result.error_type is None else {
            "type": result.error_type,
            "message": result.error_message,
        },
        "arrays_path": arrays_path,
        "array_names": array_names,
        "reference_to": None if reference_to is None else reference_to.value,
        "persisted_at_utc": utc_now_iso(),
        "extra": dict(extra_metadata or {}),
    }
    return json_safe(metadata)


class StudyArtifactStore:
    """Owns one study directory and its atomically updated manifest."""

    def __init__(self, layout: ArtifactLayout, manifest: StudyManifest):
        if layout.study_id != manifest.study_id:
            raise ValueError("Artifact layout and manifest study IDs differ.")
        self.layout = layout
        self.manifest = manifest

    @classmethod
    def create(
        cls,
        layout: ArtifactLayout,
        manifest: StudyManifest,
        *,
        exist_ok: bool = False,
    ) -> "StudyArtifactStore":
        layout.root.mkdir(parents=True, exist_ok=True)
        if layout.manifest_path.exists() and not exist_ok:
            raise FileExistsError(f"Study manifest already exists: {layout.manifest_path}")
        store = cls(layout, manifest)
        store._write_manifest()
        return store

    @classmethod
    def open(cls, layout: ArtifactLayout) -> "StudyArtifactStore":
        if not layout.manifest_path.is_file():
            raise FileNotFoundError(f"Study manifest not found: {layout.manifest_path}")
        try:
            raw = json.loads(layout.manifest_path.read_text(encoding="utf-8"))
            records = {
                key: RunArtifactRecord(
                    run_key=value["run_key"],
                    status=RunStatus(value["status"]),
                    attempt=value.get("attempt", 1),
                    started_at_utc=value.get("started_at_utc"),
                    completed_at_utc=value.get("completed_at_utc"),
                    metadata_path=value.get("metadata_path"),
                    arrays_path=value.get("arrays_path"),
                    metadata_sha256=value.get("metadata_sha256"),
                    arrays_sha256=value.get("arrays_sha256"),
                    error_type=value.get("error_type"),
                    error_message=value.get("error_message"),
                    attempt_history=tuple(value.get("attempt_history", ())),
                )
                for key, value in raw.get("runs", {}).items()
            }
            manifest = StudyManifest(
                study_id=raw["study_id"],
                created_at_utc=raw["created_at_utc"],
                protocol_version=raw["protocol_version"],
                master_seed=raw["master_seed"],
                run_seeds=tuple(raw["run_seeds"]),
                pilot_seed_count=raw["pilot_seed_count"],
                network_ids=tuple(raw["network_ids"]),
                scenarios=tuple(raw["scenarios"]),
                configuration=raw["configuration"],
                input_sha256=raw["input_sha256"],
                repository_commit=raw.get("repository_commit"),
                status=StudyStatus(raw["status"]),
                expected_run_keys=tuple(raw.get("expected_run_keys", ())),
                runs=records,
                aggregate_counts=raw.get("aggregate_counts", {}),
                schema_name=raw["schema_name"],
                schema_version=raw["schema_version"],
            )
        except Exception as exc:
            raise ArtifactIntegrityError(f"Study manifest is invalid: {exc}") from exc
        return cls(layout, manifest)

    def _write_manifest(self) -> None:
        counts: dict[str, int] = {}
        for record in self.manifest.runs.values():
            parts = record.run_key.split("/")
            if len(parts) != 5:
                raise ValueError(f"Invalid run key in manifest: {record.run_key!r}")
            bucket = "/".join((parts[1], parts[2], parts[3], record.status.value))
            counts[bucket] = counts.get(bucket, 0) + 1
        self.manifest.aggregate_counts = counts
        self.manifest.validate()
        _atomic_write_bytes(
            self.layout.manifest_path,
            manifest_to_json(self.manifest).encode("utf-8"),
        )

    def set_study_status(self, status: StudyStatus) -> None:
        if not isinstance(status, StudyStatus):
            raise TypeError("status must be a StudyStatus.")
        self.manifest.status = status
        self._write_manifest()

    def save_run(
        self,
        key: RunKey,
        result: SingleRunResult,
        *,
        junction_ids: tuple[str, ...] | list[str] | None = None,
        pipe_ids: tuple[str, ...] | list[str] | None = None,
        reference_to: RunKey | None = None,
        extra_metadata: Mapping[str, Any] | None = None,
        retry: bool = False,
    ) -> RunArtifactRecord:
        if key.study_id != self.manifest.study_id:
            raise ValueError("RunKey study ID does not match this store.")
        if self.manifest.expected_run_keys and key.value not in self.manifest.expected_run_keys:
            raise ValueError(f"Run key was not declared in manifest: {key.value}")
        if result.seed != key.seed:
            raise ValueError("Run result seed does not match RunKey seed.")
        if reference_to is not None:
            if reference_to.study_id != key.study_id:
                raise ValueError("Reference RunKey belongs to another study.")
            if not self.verify_run(reference_to):
                raise ArtifactIntegrityError(
                    f"Referenced run is missing or invalid: {reference_to.value}"
                )

        previous = self.manifest.runs.get(key.value)
        attempt = 1
        history: list[dict[str, Any]] = []
        if previous is not None:
            if previous.status in {RunStatus.SUCCESS, RunStatus.PARTIAL} and self.verify_run(key):
                raise ExistingRunError(f"Valid completed run already exists: {key.value}")
            if not retry:
                raise ExistingRunError(
                    f"Run already has status {previous.status.value}; pass retry=True to create a new attempt."
                )
            attempt = previous.attempt + 1
            history = list(getattr(previous, "attempt_history", ()))
            history.append(json_safe(asdict(previous)))

        base_paths = self.layout.for_run(key)
        if attempt > 1:
            metadata_path = base_paths.metadata_path.with_name(
                f"{base_paths.metadata_path.stem}.attempt_{attempt}.json"
            )
            arrays_path = base_paths.arrays_path.with_name(
                f"{base_paths.arrays_path.stem}.attempt_{attempt}.npz"
            )
        else:
            metadata_path, arrays_path = base_paths.metadata_path, base_paths.arrays_path

        started_at = utc_now_iso()
        running = RunArtifactRecord(
            run_key=key.value,
            status=RunStatus.RUNNING,
            attempt=attempt,
            started_at_utc=started_at,
            attempt_history=tuple(history),
        )
        self.manifest.runs = {**self.manifest.runs, key.value: running}
        self.manifest.status = StudyStatus.RUNNING
        self._write_manifest()

        try:
            ids_j = None if junction_ids is None else tuple(str(item) for item in junction_ids)
            ids_p = None if pipe_ids is None else tuple(str(item) for item in pipe_ids)
            arrays = {} if reference_to is not None else _numeric_arrays(result, ids_j, ids_p)
            arrays_relative = None
            arrays_digest = None
            if arrays:
                _atomic_write_npz(arrays_path, arrays)
                arrays_relative = _relative(self.layout.root, arrays_path)
                arrays_digest = _sha256(arrays_path)

            metadata = _run_metadata(
                key, result,
                arrays_path=arrays_relative,
                array_names=sorted(arrays),
                reference_to=reference_to,
                extra_metadata=extra_metadata,
            )
            metadata_bytes = json.dumps(
                metadata, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2
            ).encode("utf-8")
            _atomic_write_bytes(metadata_path, metadata_bytes)
            metadata_digest = _sha256(metadata_path)

            final = RunArtifactRecord(
                run_key=key.value,
                status=result.status,
                attempt=attempt,
                started_at_utc=started_at,
                completed_at_utc=utc_now_iso(),
                metadata_path=_relative(self.layout.root, metadata_path),
                arrays_path=arrays_relative,
                metadata_sha256=metadata_digest,
                arrays_sha256=arrays_digest,
                error_type=result.error_type,
                error_message=result.error_message,
                attempt_history=tuple(history),
            )
            final.validate()
            self.manifest.runs = {**self.manifest.runs, key.value: final}
            self._write_manifest()
            return final
        except Exception as exc:
            failed = RunArtifactRecord(
                run_key=key.value,
                status=RunStatus.FAILED,
                attempt=attempt,
                started_at_utc=started_at,
                completed_at_utc=utc_now_iso(),
                error_type=type(exc).__name__,
                error_message=str(exc),
                attempt_history=tuple(history),
            )
            self.manifest.runs = {**self.manifest.runs, key.value: failed}
            self._write_manifest()
            raise

    def verify_run(self, key: RunKey) -> bool:
        record = self.manifest.runs.get(key.value)
        if (
            record is None
            or record.status in {RunStatus.PLANNED, RunStatus.RUNNING}
            or record.metadata_path is None
        ):
            return False
        try:
            record.validate()
            metadata_path = self.layout.root / record.metadata_path
            if not metadata_path.is_file() or _sha256(metadata_path) != record.metadata_sha256:
                return False
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            if metadata.get("schema_name") != ARTIFACT_SCHEMA_NAME:
                return False
            if metadata.get("schema_version") != ARTIFACT_SCHEMA_VERSION:
                return False
            if metadata.get("run_key") != key.value:
                return False
            if metadata.get("status") != record.status.value:
                return False
            if metadata.get("arrays_path") != record.arrays_path:
                return False
            if record.arrays_path is None:
                return record.arrays_sha256 is None and not metadata.get("array_names")
            arrays_path = self.layout.root / record.arrays_path
            if not arrays_path.is_file() or _sha256(arrays_path) != record.arrays_sha256:
                return False
            with np.load(arrays_path, allow_pickle=False) as archive:
                if sorted(archive.files) != sorted(metadata.get("array_names", [])):
                    return False
                for name in archive.files:
                    values = archive[name]
                    if values.dtype.kind == "O":
                        return False
                    if values.dtype.kind in "fiu" and not np.all(np.isfinite(values)):
                        return False
            return True
        except Exception:
            return False

    def resumable_keys(self) -> tuple[str, ...]:
        """Return only successful/partial logical runs with valid artifacts."""
        valid: list[str] = []
        for value, record in self.manifest.runs.items():
            if record.status not in {RunStatus.SUCCESS, RunStatus.PARTIAL}:
                continue
            key = _run_key_from_value(value)
            if self.verify_run(key):
                valid.append(value)
        return tuple(sorted(valid))

    def save_execution(
        self,
        execution: Any,
        *,
        element_ids_by_network: Mapping[str, Mapping[str, tuple[str, ...] | list[str]]],
        retry_invalid: bool = False,
    ) -> dict[str, RunArtifactRecord]:
        """Persist a complete in-memory matrix in dependency-safe stage order.

        Stage B baseline aliases are written as metadata references to Stage A,
        so their numeric arrays are not duplicated.
        """
        if execution.study_id != self.manifest.study_id:
            raise ValueError("StudyExecution belongs to another study.")
        stage_order = {
            "stage_a_baseline": 0,
            "stage_b_fixed": 1,
            "stage_c_reoptimized": 2,
        }
        items = sorted(
            execution.runs.items(),
            key=lambda item: (
                item[0].network_id,
                stage_order[item[0].stage.value],
                item[0].scenario_id,
                item[0].seed,
            ),
        )
        saved: dict[str, RunArtifactRecord] = {}
        for key, result in items:
            existing = self.manifest.runs.get(key.value)
            if existing is not None and self.verify_run(key):
                if (
                    existing.status in {RunStatus.SUCCESS, RunStatus.PARTIAL}
                    or not retry_invalid
                ):
                    saved[key.value] = existing
                    continue
            ids = element_ids_by_network.get(key.network_id, {})
            reference = execution.stage_b_baseline_references.get(key)
            saved[key.value] = self.save_run(
                key,
                result,
                junction_ids=ids.get("junction_ids"),
                pipe_ids=ids.get("pipe_ids"),
                reference_to=reference,
                retry=retry_invalid,
            )
        if self.manifest.expected_run_keys and set(self.manifest.expected_run_keys).issubset(
            self.manifest.runs
        ):
            self.set_study_status(StudyStatus.COMPLETED)
        return saved

    def mark_interrupted(self) -> None:
        self.set_study_status(StudyStatus.INTERRUPTED)


def _run_key_from_value(value: str) -> RunKey:
    parts = value.split("/")
    if len(parts) != 5:
        raise ValueError(f"Invalid serialized RunKey: {value!r}")
    from .schema import RunStage
    stage = RunStage(parts[2])
    if not parts[4].startswith("seed-"):
        raise ValueError(f"Invalid serialized RunKey seed: {value!r}")
    return RunKey(parts[0], parts[1], stage, parts[3], int(parts[4][5:]))
