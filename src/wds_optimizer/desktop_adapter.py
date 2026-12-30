"""JSON-lines IPC adapter for the Tauri desktop proof of concept.

The adapter owns no scientific implementation. It translates a small,
versioned desktop protocol into existing WDS Python API calls.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
import sys
import tempfile
import threading
import time
import tokenize
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

PROTOCOL_VERSION = 1
MAX_FRAME_BYTES = 16 * 1024 * 1024
MAX_ERROR_CHARS = 4000
MAX_DESKTOP_RESULT_RUNS = 10000
MAX_DESKTOP_RESULT_ELEMENTS = 100000
SUPPORTED_REQUESTS = {
    "list_algorithms", "list_algorithm_manager", "inspect_plugin_source",
    "register_inspected_plugin", "trust_registered_plugin",
    "refresh_registered_plugin", "revoke_registered_plugin",
    "remove_registered_plugin", "load_network", "unload_network", "run_optimization",
    "cancel", "shutdown", "list_history", "get_history_item",
    "rename_history_item", "delete_history_item", "open_history_result",
    "export_history_snapshot", "import_history_snapshot", "export_result",
    "export_report", "get_report_capability", "list_sensitivity_batch_points",
    "export_sensitivity_batch",
    "list_sensitivity_parameters", "validate_sensitivity_plan",
    "start_sensitivity_batch", "cancel_sensitivity_batch",
}


class ProtocolError(ValueError):
    """Invalid or unsupported desktop IPC message."""


def _sensitivity_batch_failed(batch, point_summaries: list[dict]) -> bool:
    """Return whether every planned point failed during execution.

    BatchSweepResult exposes cancellation and point summaries, but has no
    aggregate status field. Infeasibility and partial completion are not
    execution-wide failures.
    """
    if batch.cancelled:
        return False
    statuses = [point.get("status") for point in point_summaries]
    return bool(statuses) and all(status == "Failed" for status in statuses)


def _restore_desktop_plugins() -> list[str]:
    """Restore desktop plugins only when process isolation is enabled."""
    from wds_optimizer.plugin_sandbox import sandbox_enabled

    if not sandbox_enabled():
        return [
            "Custom plugins were not restored because desktop execution "
            "requires the Worker sandbox. Remove WDS_PLUGIN_SANDBOX=0 "
            "from the environment and restart the desktop app."
        ]

    from wds_optimizer.plugins import restore_registered_plugins

    report = restore_registered_plugins(verbose=False)
    return list(report.warnings)


def registered_ids() -> set[str]:
    """Return manifest-backed plugin IDs without importing source code."""
    from wds_optimizer.plugin_manifest import list_registered_plugins

    return {item["short_id"] for item in list_registered_plugins()}


def _validate_desktop_plugin_selection(algorithms: list[str]) -> None:
    """Fail closed unless each selected custom algorithm is trusted and Worker-backed."""
    from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY
    from wds_optimizer.plugin_manifest import (
        get_registered_plugin, user_data_dir,
    )
    from wds_optimizer.plugin_sandbox import sandbox_enabled
    from wds_optimizer.plugin_sandbox.consent import ConsentStore, file_sha256
    from wds_optimizer.plugins import plugins_enabled

    builtin_ids = {"GA", "PSO", "DE", "SADE"}
    custom_ids = [item for item in algorithms if item not in builtin_ids]
    if not custom_ids:
        return
    if not sandbox_enabled():
        raise ProtocolError(
            "Custom algorithms cannot run in the desktop app because "
            "Worker sandbox execution is disabled. Remove "
            "WDS_PLUGIN_SANDBOX=0 and restart the app."
        )
    if not plugins_enabled():
        raise ProtocolError(
            "Custom plugin loading is disabled. Enable custom plugins "
            "and reconnect the Python Engine."
        )

    consent = ConsentStore(user_data_dir())
    registered = registered_ids()
    for short_id in custom_ids:
        entry = ALGORITHM_REGISTRY.get(short_id)
        run_fn = entry.get("run") if isinstance(entry, dict) else None
        if not callable(run_fn) or short_id not in registered:
            raise ProtocolError(
                f"Custom algorithm {short_id!r} is not an active registered plugin."
            )
        if not getattr(run_fn, "_wds_sandboxed", False):
            raise ProtocolError(
                f"Custom algorithm {short_id!r} is not configured to run in the Worker sandbox."
            )

        source_value = getattr(run_fn, "_wds_plugin_path", None)
        if not isinstance(source_value, str) or not source_value:
            raise ProtocolError(
                f"Custom algorithm {short_id!r} has no registered source path."
            )
        source = Path(source_value).expanduser().resolve()
        manifest_entry = get_registered_plugin(source)
        if manifest_entry is None or manifest_entry.get("short_id") != short_id:
            raise ProtocolError(
                f"Custom algorithm {short_id!r} no longer matches its registration."
            )

        expected_sha = manifest_entry.get("sha256")
        if (
            not isinstance(expected_sha, str)
            or len(expected_sha) != 64
            or getattr(run_fn, "_wds_sha256", None) != expected_sha
        ):
            raise ProtocolError(
                f"Custom algorithm {short_id!r} is not pinned to its registered SHA-256."
            )
        try:
            current_sha = file_sha256(source)
        except OSError as exc:
            raise ProtocolError(
                f"Custom algorithm {short_id!r} source is unavailable: {exc}"
            ) from exc
        if current_sha != expected_sha:
            raise ProtocolError(
                f"Custom algorithm {short_id!r} source changed after trust approval. "
                "Refresh and approve the new revision before running."
            )
        if not consent.is_trusted(expected_sha):
            raise ProtocolError(
                f"Custom algorithm {short_id!r} no longer has trust approval "
                "for its registered revision."
            )


def _resolve_fixed_pipe_ids(pipe_names: list[str], requested: object) -> list[int]:
    """Translate explicit pipe IDs from the desktop UI to API zero-based indices."""
    if requested is None:
        return []
    if not isinstance(requested, list):
        raise ProtocolError("fixed_pipe_ids must be an array of pipe IDs.")
    if len(requested) > len(pipe_names):
        raise ProtocolError("fixed_pipe_ids contains more entries than the network has pipes.")
    if any(not isinstance(item, str) or not item or len(item) > 512 for item in requested):
        raise ProtocolError("Every fixed pipe ID must be a non-empty string.")
    if len(set(requested)) != len(requested):
        raise ProtocolError("fixed_pipe_ids must not contain duplicate pipe IDs.")
    index_by_name = {name: index for index, name in enumerate(pipe_names)}
    unknown = [name for name in requested if name not in index_by_name]
    if unknown:
        raise ProtocolError(
            "Unknown fixed pipe ID(s) for the loaded network: " + ", ".join(unknown[:8])
        )
    return sorted(index_by_name[name] for name in requested)



def _json_safe(value: Any) -> Any:
    """Convert supported Python/numpy values to strict JSON values."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return _json_safe(item())
        except (TypeError, ValueError):
            pass
    if hasattr(value, "tolist"):
        return _json_safe(value.tolist())
    return str(value)


def _validate_map_vector_lengths(junction_names, pipe_names, pressures, velocities, diameters) -> None:
    for label, names, values in (
        ("junction pressure", junction_names, pressures),
        ("pipe velocity", pipe_names, velocities),
        ("pipe diameter", pipe_names, diameters),
    ):
        if len(values) != len(names):
            raise ValueError(
                f"{label} data is misaligned: expected {len(names)} value(s), "
                f"received {len(values)}."
            )


def encode_frame(message: dict) -> bytes:
    data = json.dumps(
        _json_safe(message), ensure_ascii=False, allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(data) > MAX_FRAME_BYTES:
        raise ProtocolError("IPC frame exceeds the configured size limit.")
    return data + b"\n"


def decode_frame(data: bytes) -> dict:
    if len(data) > MAX_FRAME_BYTES:
        raise ProtocolError("IPC frame exceeds the configured size limit.")
    try:
        message = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError(f"Invalid JSON frame: {exc}") from exc
    if not isinstance(message, dict):
        raise ProtocolError("IPC message must be a JSON object.")
    if type(message.get("protocol_version")) is not int or message.get("protocol_version") != PROTOCOL_VERSION:
        raise ProtocolError(
            f"Unsupported protocol version: {message.get('protocol_version')!r}"
        )
    request_id = message.get("request_id")
    if not isinstance(request_id, str) or not request_id or len(request_id) > 128:
        raise ProtocolError("request_id must be a non-empty string of at most 128 characters.")
    message_type = message.get("type")
    if not isinstance(message_type, str) or message_type not in SUPPORTED_REQUESTS:
        raise ProtocolError(f"Unsupported request type: {message_type!r}")
    payload = message.get("payload", {})
    if not isinstance(payload, dict):
        raise ProtocolError("payload must be a JSON object.")
    return {
        "protocol_version": PROTOCOL_VERSION,
        "request_id": request_id,
        "type": message_type,
        "payload": payload,
    }



def _finite_result_number(value: Any) -> float | None:
    """Return a finite JSON number, or None when the source is unavailable/invalid."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _result_vector(values: Any, names: list[str], label: str, unit: str,
                   converter=None) -> dict:
    """Normalize an identity-aligned scientific vector without inventing values."""
    if values is None:
        return {
            "status": "unavailable",
            "unit": unit,
            "values": [
                {"id": str(name), "value": None, "status": "missing"}
                for name in names
            ],
        }
    shape = getattr(values, "shape", None)
    if shape is not None and len(shape) != 1:
        raise ValueError(f"{label} result must be a one-dimensional vector.")
    try:
        vector = values.tolist() if hasattr(values, "tolist") else list(values)
    except TypeError as exc:
        raise ValueError(f"{label} result must be a one-dimensional vector.") from exc
    if len(vector) != len(names):
        raise ValueError(
            f"{label} result is misaligned: expected {len(names)} value(s), "
            f"received {len(vector)}."
        )
    items = []
    for name, raw in zip(names, vector):
        number = _finite_result_number(raw)
        if number is None:
            status = "missing" if raw is None else "invalid"
            value = None
        else:
            value = float(converter(number)) if converter else number
            if not math.isfinite(value):
                value = None
                status = "invalid"
            else:
                status = "available"
        items.append({"id": str(name), "value": value, "status": status})
    return {
        "status": "available" if any(item["status"] == "available" for item in items)
                  else "unavailable",
        "unit": unit,
        "values": items,
    }


def _build_desktop_result_dto(result, pipe_names: list[str],
                              junction_names: list[str], units: dict,
                              fixed_indices: set[int]) -> dict:
    """Build the versioned desktop DTO from authoritative API result records."""
    from wds_optimizer.hydraulics.units import (
        diameter_to_display, pressure_from_si, velocity_from_si,
    )

    diameter_unit = units["DiameterUnit"]
    pressure_unit = units["PressureUnit"]
    velocity_unit = units["VelocityUnit"]
    fixed_ids = {
        str(name) for index, name in enumerate(pipe_names) if index in fixed_indices
    }
    total_runs = sum(len(records) for records in result.experiment.runs.values())
    if total_runs > MAX_DESKTOP_RESULT_RUNS:
        raise ProtocolError(
            f"Optimization result contains {total_runs} runs; the desktop limit is "
            f"{MAX_DESKTOP_RESULT_RUNS}. Reduce the requested run count and retry."
        )
    if len(pipe_names) > MAX_DESKTOP_RESULT_ELEMENTS or len(junction_names) > MAX_DESKTOP_RESULT_ELEMENTS:
        raise ProtocolError(
            f"Network result exceeds the desktop element limit of "
            f"{MAX_DESKTOP_RESULT_ELEMENTS} per element type."
        )

    run_items = []
    for algorithm, records in result.experiment.runs.items():
        for record in records:
            run_id = f"{algorithm}:{int(record.run_index)}"
            position = record.position
            if position is None:
                design = {"status": "unavailable", "pipes": []}
            else:
                shape = getattr(position, "shape", None)
                if shape is not None and len(shape) != 1:
                    raise ValueError(f"Run {run_id} design must be a one-dimensional vector.")
                vector = position.tolist() if hasattr(position, "tolist") else list(position)
                if len(vector) != len(pipe_names):
                    raise ValueError(
                        f"Run {run_id} design is misaligned: expected "
                        f"{len(pipe_names)} pipe value(s), received {len(vector)}."
                    )
                pipes = []
                for pipe_id, raw in zip(pipe_names, vector):
                    diameter_m = _finite_result_number(raw)
                    diameter = (
                        diameter_to_display(diameter_m, units)
                        if diameter_m is not None else None
                    )
                    valid = diameter is not None and math.isfinite(float(diameter))
                    pipes.append({
                        "id": str(pipe_id),
                        "value": float(diameter) if valid else None,
                        "unit": diameter_unit,
                        "status": "available" if valid else ("missing" if raw is None else "invalid"),
                        "design_status": "fixed" if str(pipe_id) in fixed_ids else "variable",
                    })
                design = {"status": "available", "pipes": pipes}

            convergence_source = record.convergence
            if convergence_source is None:
                convergence = {
                    "status": "unavailable",
                    "x_axis": "sample_index_zero_based",
                    "values": [],
                }
            else:
                shape = getattr(convergence_source, "shape", None)
                if shape is not None and len(shape) != 1:
                    raise ValueError(f"Run {run_id} convergence must be a one-dimensional vector.")
                values = convergence_source.tolist() if hasattr(convergence_source, "tolist") else list(convergence_source)
                normalized = [_finite_result_number(value) for value in values]
                convergence = {
                    "status": "available" if normalized else "empty",
                    "x_axis": "sample_index_zero_based",
                    "values": normalized,
                }

            has_design = position is not None
            run_items.append({
                "id": run_id,
                "algorithm": str(algorithm),
                "run_index": int(record.run_index),
                "seed": int(record.seed),
                "status": str(record.status),
                "feasible": bool(record.feasible) if has_design else None,
                "cost": _finite_result_number(record.score),
                "elapsed_seconds": _finite_result_number(record.execution_time),
                "nfe": int(record.nfe),
                "simulations": int(record.n_sim),
                "nfe_to_best": int(record.nfe_to_best),
                "error": str(record.error_message or "")[:MAX_ERROR_CHARS],
                "design": design,
                "convergence": convergence,
            })

    best_run_id = f"{result.best_algo}:{int(result.best_run_index)}"
    experiment = result.experiment
    constraints = result.request.constraints
    constraint_dto = {}
    for key, converter, unit in (
        ("Pmin", pressure_from_si, pressure_unit),
        ("Pmax", pressure_from_si, pressure_unit),
        ("Vmin", velocity_from_si, velocity_unit),
        ("Vmax", velocity_from_si, velocity_unit),
    ):
        item = constraints[key]
        constraint_dto[key] = {
            "enabled": bool(item["enabled"]),
            "value": float(converter(item["value"], units)) if item["enabled"] else None,
            "unit": unit,
        }

    hydraulics = {
        "run_id": best_run_id,
        "converged": bool(result.hydraulics_converged),
        "pressure": _result_vector(
            result.node_pressures_m, junction_names, "Junction pressure",
            pressure_unit, lambda value: pressure_from_si(value, units),
        ),
        "velocity": _result_vector(
            result.pipe_velocities_ms, pipe_names, "Pipe velocity",
            velocity_unit, lambda value: velocity_from_si(value, units),
        ),
    }
    hydraulics["status"] = (
        "available"
        if hydraulics["pressure"]["status"] == "available"
        or hydraulics["velocity"]["status"] == "available"
        else "unavailable"
    )

    return {
        "result_schema_version": 1,
        "experiment": {
            "id": str(experiment.experiment_id),
            "timestamp": experiment.timestamp.isoformat(),
            "algorithms": [str(item) for item in experiment.algorithms],
            "requested_runs_per_algorithm": int(experiment.number_of_runs),
            "requested_run_count": int(experiment.number_of_runs) * len(experiment.algorithms),
            "experiment_seed": int(experiment.experiment_seed),
            "population": int(experiment.NS),
            "max_generations": int(experiment.MaxGen),
            "constraint_policy": str(experiment.constraint_policy),
            "constraints": constraint_dto,
            "cancelled": bool(experiment.cancelled),
            "elapsed_seconds": _finite_result_number(result.elapsed_seconds),
        },
        "best_run": {
            "id": best_run_id,
            "algorithm": str(result.best_algo),
            "run_index": int(result.best_run_index),
            "cost": _finite_result_number(result.best_score),
            "feasible": bool(result.best_feasible),
            "hydraulics_converged": bool(result.hydraulics_converged),
        },
        "runs": run_items,
        "hydraulics": hydraulics,
    }



def _build_desktop_result_dto_from_archive(archive: dict) -> dict:
    """Restore a validated Python snapshot and project it through the live DTO builder."""
    from wds_optimizer.persistence.desktop_archive import (
        decode_snapshot_nonfinite_floats, validate_archive,
    )
    from wds_optimizer.persistence.snapshot import restore_experiment
    import numpy as np

    item = validate_archive(archive)
    if item["snapshot"] is None:
        raise ProtocolError("This history entry has no result snapshot to open.")
    snapshot = decode_snapshot_nonfinite_floats(item["snapshot"])
    snapshot_version = snapshot.get("version")
    if snapshot_version not in {"0.3.0", "0.4.0"}:
        raise ProtocolError(
            f"Unsupported historical snapshot version: {snapshot_version!r}."
        )
    try:
        problem = snapshot["problem"]
        best = snapshot["best"]
        hydraulics_data = snapshot["hydraulics"]
        units = problem["Units"]
        pipe_names = list(problem["pipe_names"])
        junction_names = list(problem["junction_names"])
        best_algorithm = best["algorithm"]
        best_run_index = int(best["run_index"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ProtocolError(f"Historical snapshot is missing required result data: {exc}") from exc

    required_units = {"DiameterUnit", "PressureUnit", "VelocityUnit"}
    if not isinstance(units, dict) or not required_units.issubset(units):
        raise ProtocolError("Historical snapshot has incomplete engineering unit metadata.")
    if any(not isinstance(units[key], str) or not units[key] for key in required_units):
        raise ProtocolError("Historical snapshot contains invalid engineering unit labels.")
    if (len(pipe_names) > MAX_DESKTOP_RESULT_ELEMENTS
            or len(junction_names) > MAX_DESKTOP_RESULT_ELEMENTS):
        raise ProtocolError("Historical network exceeds the desktop result element limit.")
    for label, names in (("pipe", pipe_names), ("junction", junction_names)):
        if (any(not isinstance(name, str) or not name or len(name) > 512 for name in names)
                or len(set(names)) != len(names)):
            raise ProtocolError(f"Historical snapshot contains invalid or duplicate {label} IDs.")

    try:
        experiment = restore_experiment(snapshot)
        timestamp = snapshot.get("timestamp")
        if not isinstance(timestamp, str) or not timestamp:
            raise ProtocolError("Historical snapshot has no original experiment timestamp.")
        try:
            experiment.timestamp = datetime.fromisoformat(timestamp)
        except ValueError as exc:
            raise ProtocolError("Historical snapshot has an invalid experiment timestamp.") from exc
        if str(experiment.experiment_id) != item["id"]:
            raise ProtocolError("Historical snapshot ID does not match its archive record.")
        if list(experiment.algorithms) != item["algorithms"]:
            raise ProtocolError("Historical snapshot algorithms do not match archive metadata.")
        if (best_algorithm != item["best_algorithm"]
                or best_run_index != item["best_run_index"]):
            raise ProtocolError("Historical best-run identity does not match archive metadata.")
        best_records = [
            record for record in experiment.runs.get(best_algorithm, [])
            if int(record.run_index) == best_run_index
        ]
        if len(best_records) != 1:
            raise ProtocolError("Historical snapshot does not contain its declared best run.")
        best_record = best_records[0]
        if best_record.position is None:
            raise ProtocolError("Historical best run has no recorded design vector.")

        constraints = {}
        legacy_enabled = {"Pmin": True, "Pmax": False, "Vmin": False, "Vmax": True}
        legacy_values = {"Pmin": 0.0, "Pmax": 100.0, "Vmin": 0.0, "Vmax": 0.0}
        for key in ("Pmin", "Pmax", "Vmin", "Vmax"):
            enabled = problem.get(f"use_{key.lower()}", legacy_enabled[key])
            value = problem.get(key, legacy_values[key])
            if not isinstance(enabled, bool):
                raise ProtocolError(f"Historical constraint flag {key!r} is invalid.")
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(float(value))):
                raise ProtocolError(f"Historical constraint value {key!r} is invalid.")
            constraints[key] = {"enabled": enabled, "value": float(value)}
        request = SimpleNamespace(constraints=constraints)
        result = SimpleNamespace(
            experiment=experiment,
            request=request,
            best_algo=best_algorithm,
            best_run_index=best_run_index,
            best_position_m=np.asarray(best_record.position, dtype=float),
            best_score=best_record.score,
            best_feasible=best_record.feasible,
            node_pressures_m=(
                None if hydraulics_data.get("node_pressures") is None
                else np.asarray(hydraulics_data["node_pressures"], dtype=float)
            ),
            pipe_velocities_ms=(
                None if hydraulics_data.get("pipe_velocities") is None
                else np.asarray(hydraulics_data["pipe_velocities"], dtype=float)
            ),
            hydraulics_converged=bool(hydraulics_data.get("converged", False)),
            elapsed_seconds=(
                snapshot.get("__wds_optimizer_desktop_metadata_v1__", {}).get("elapsed_seconds")
                if isinstance(snapshot.get("__wds_optimizer_desktop_metadata_v1__"), dict)
                else None
            ),
        )
        fixed_raw = problem.get("FixedPipes", [])
        if (not isinstance(fixed_raw, list)
                or any(type(value) is not int or value < 0 or value >= len(pipe_names)
                       for value in fixed_raw)
                or len(set(fixed_raw)) != len(fixed_raw)):
            raise ProtocolError("Historical snapshot contains invalid fixed-pipe indices.")
        fixed_indices = set(fixed_raw)
        dto = _build_desktop_result_dto(
            result, pipe_names, junction_names, units, fixed_indices,
        )
        _validate_result_frame_size("historical-result", dto)
        return dto
    except ProtocolError:
        raise
    except Exception as exc:
        raise ProtocolError(f"Historical snapshot could not be restored: {exc}") from exc



def _atomic_save_export(
    data: bytes, destination: str, expected_suffix: str,
    *, overwrite_confirmed: bool = False,
) -> Path:
    """Atomically save an export, replacing an existing file only after UI confirmation."""
    if not isinstance(destination, str) or not destination.strip():
        raise ProtocolError("A native export destination is required.")
    if len(destination) > 4096:
        raise ProtocolError("The selected export path is too long.")
    path = Path(destination).expanduser().resolve()
    if expected_suffix not in {".csv", ".xlsx", ".zip", ".md"}:
        raise ProtocolError("Unsupported export file type.")
    if path.suffix.casefold() != expected_suffix:
        raise ProtocolError(f"Choose a destination ending in {expected_suffix}.")
    if not path.parent.is_dir():
        raise ProtocolError("The selected export folder does not exist.")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=f".{path.name}.", suffix=".tmp",
            dir=path.parent, delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists() and not overwrite_confirmed:
            raise ProtocolError(
                "The destination already exists. Confirm replacement in the native save dialog and try again."
            )
        if overwrite_confirmed:
            # The native save dialog returns a path only after the user confirms
            # its platform-specific overwrite prompt. os.replace is atomic.
            os.replace(temporary, path)
        else:
            # Atomic no-overwrite path for callers without explicit confirmation.
            os.link(temporary, path)
        return path
    except FileExistsError as exc:
        raise ProtocolError(
            "The selected file already exists. Confirm replacement in the save dialog."
        ) from exc
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _build_reproducibility_report_zip(
    snapshot: dict, *, reference_cost: float | None = None,
    success_tol_pct: float = 1.0,
) -> bytes:
    """Build a ZIP report exclusively from the snapshot's embedded inputs."""
    import numpy as np
    from wds_optimizer.persistence.snapshot import restore_experiment

    if not isinstance(snapshot, dict):
        raise ProtocolError("The experiment snapshot is not a valid object.")
    inputs = snapshot.get("inputs")
    if not isinstance(inputs, dict):
        raise ProtocolError(
            "This experiment does not contain embedded input files. "
            "A reproducibility ZIP cannot be generated without the original "
            "network, diameter, and cost inputs."
        )
    input_values = {
        "network.inp": inputs.get("inp"),
        "D.txt": inputs.get("D_txt"),
        "Cost.txt": inputs.get("cost_txt"),
    }
    missing = [name for name, value in input_values.items()
               if not isinstance(value, str) or not value]
    if missing:
        raise ProtocolError(
            "The snapshot is missing embedded input file(s): "
            + ", ".join(missing)
            + ". The application will not substitute files from old paths."
        )

    try:
        problem = snapshot["problem"]
        best = snapshot["best"]
        hydraulics = snapshot["hydraulics"]
        pipe_names = list(problem["pipe_names"])
        junction_names = list(problem["junction_names"])
        best_algorithm = best["algorithm"]
        best_run_index = int(best["run_index"])
        best_position = np.asarray(best["position"], dtype=float)
        if best_position.ndim != 1 or len(best_position) != len(pipe_names):
            raise ValueError("best design vector does not match the pipe inventory")
        experiment = restore_experiment(snapshot)
        timestamp = snapshot.get("timestamp")
        if isinstance(timestamp, str) and timestamp:
            experiment.timestamp = datetime.fromisoformat(timestamp)
        node_pressures = hydraulics.get("node_pressures")
        pipe_velocities = hydraulics.get("pipe_velocities")
        node_pressures = (
            np.full(len(junction_names), np.nan) if node_pressures is None
            else np.asarray(node_pressures, dtype=float)
        )
        pipe_velocities = (
            np.full(len(pipe_names), np.nan) if pipe_velocities is None
            else np.asarray(pipe_velocities, dtype=float)
        )
        if node_pressures.ndim != 1 or len(node_pressures) != len(junction_names):
            raise ValueError("junction pressure vector does not match the junction inventory")
        if pipe_velocities.ndim != 1 or len(pipe_velocities) != len(pipe_names):
            raise ValueError("pipe velocity vector does not match the pipe inventory")
        if not isinstance(problem.get("Units"), dict):
            raise ValueError("engineering unit metadata is missing")
        config = snapshot.get("config", {})
        if not isinstance(config, dict):
            raise ValueError("experiment configuration is invalid")
    except ProtocolError:
        raise
    except Exception as exc:
        raise ProtocolError(f"Experiment snapshot cannot produce a ZIP report: {exc}") from exc

    try:
        from wds_optimizer.reporting.report import build_report_zip
    except ImportError as exc:
        raise ProtocolError(
            "ZIP report generation requires Matplotlib. Install the optional "
            "report dependency with: pip install wds-optimizer[report]."
        ) from exc

    # Use private temporary files populated from the embedded snapshot. Never
    # resolve or read the original absolute paths stored in the experiment.
    with tempfile.TemporaryDirectory(prefix="wds-report-") as directory:
        root = Path(directory)
        paths = {}
        for name, content in input_values.items():
            path = root / name
            with path.open("w", encoding="utf-8", newline="") as stream:
                stream.write(content)
            paths[name] = path
        try:
            return build_report_zip(
                inp_path=paths["network.inp"],
                d_path=paths["D.txt"],
                cost_path=paths["Cost.txt"],
                problem_snapshot=problem,
                experiment=experiment,
                best_algo=best_algorithm,
                best_run_index=best_run_index,
                best_position_m=best_position,
                node_pressures=node_pressures,
                pipe_velocities=pipe_velocities,
                hydraulics_converged=bool(hydraulics.get("converged", False)),
                config=config,
                include_inputs=True,
                reference_cost=reference_cost,
                success_tol_pct=success_tol_pct,
            )
        except ImportError as exc:
            raise ProtocolError(
                "ZIP report generation requires Matplotlib. Install the optional "
                "report dependency with: pip install wds-optimizer[report]."
            ) from exc
        except Exception as exc:
            raise ProtocolError(f"Could not generate the reproducibility ZIP report: {exc}") from exc


def _validate_result_frame_size(request_id: str, payload: dict) -> None:
    """Fail explicitly rather than silently truncating scientific result data."""
    try:
        encode_frame({
            "protocol_version": PROTOCOL_VERSION,
            "request_id": request_id,
            "type": "result",
            "payload": payload,
        })
    except ProtocolError as exc:
        raise ProtocolError(
            "Optimization result exceeds the configured 16 MiB IPC size limit; "
            "reduce the run count or network size and retry. No result data was truncated."
        ) from exc

class Adapter:
    def __init__(self) -> None:
        self._write_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._active_request_id: str | None = None
        self._cancel_event: threading.Event | None = None
        self._worker: threading.Thread | None = None
        self._stopping = False
        self._loaded_network_path: str | None = None
        self._loaded_network_digest: str | None = None
        self._last_result = None
        # Inspection capabilities are process-local, short-lived, and bound
        # to the exact path and digest inspected by the Worker.
        self._manager_inspections: dict[str, dict] = {}
        self._sensitivity_job = None

    def emit(self, message_type: str, request_id: str | None, payload: dict) -> None:
        envelope = {
            "protocol_version": PROTOCOL_VERSION,
            "request_id": request_id,
            "type": message_type,
            "payload": _json_safe(payload),
        }
        frame = encode_frame(envelope)
        with self._write_lock:
            sys.stdout.buffer.write(frame)
            sys.stdout.buffer.flush()

    def _error(self, request_id: str, code: str, message: str) -> None:
        self.emit("error", request_id, {
            "code": code, "message": str(message)[:MAX_ERROR_CHARS],
        })

    def _algorithm_catalog(self, request_id: str) -> None:
        """Publish a bounded, sanitized view of the active API v1/v2 registry."""
        from wds_optimizer.algorithms.registry import (
            ALGORITHM_REGISTRY, _validate_meta,
        )
        from wds_optimizer.algorithm_api.metadata import validate_algorithm_metadata

        max_algorithms = 50
        max_params_per_algorithm = 30
        max_choices_per_parameter = 20
        max_choice_chars = 128
        algorithms = []
        warnings = []
        for short_id, entry in list(ALGORITHM_REGISTRY.items())[:max_algorithms]:
            try:
                raw = entry.get("meta")
                if not isinstance(raw, dict):
                    raise ValueError("metadata must be an object")
                api_version = raw.get("api_version", 1)
                if type(api_version) is not int or api_version not in (1, 2):
                    raise ValueError("only API v1 and v2 metadata are supported")
                if api_version == 2:
                    meta = validate_algorithm_metadata(raw)
                else:
                    _validate_meta(raw)
                    meta = raw
                if len(str(meta["short_id"])) > 128:
                    raise ValueError("algorithm ID exceeds 128 characters")
                if meta["short_id"] != short_id:
                    raise ValueError("registry key does not match metadata short_id")
                if len(meta["params"]) > max_params_per_algorithm:
                    raise ValueError(
                        f"algorithm declares more than {max_params_per_algorithm} parameters"
                    )
                params = []
                for spec in meta["params"]:
                    kind = spec["type"]
                    default = spec["default"]
                    if not isinstance(spec["key"], str) or not spec["key"] or len(spec["key"]) > 128:
                        raise ValueError("parameter key must be 1–128 characters")
                    if kind in ("int", "float"):
                        if kind == "int":
                            valid_default = isinstance(default, int) and not isinstance(default, bool)
                        else:
                            valid_default = isinstance(default, (int, float)) and not isinstance(default, bool)
                        if not valid_default or not math.isfinite(float(default)):
                            raise ValueError(f"parameter {spec['key']} has an invalid numeric default")
                        for bound in ("min", "max", "step"):
                            if bound in spec:
                                value = spec[bound]
                                if kind == "int":
                                    valid_bound = isinstance(value, int) and not isinstance(value, bool)
                                else:
                                    valid_bound = isinstance(value, (int, float)) and not isinstance(value, bool)
                                if not valid_bound or not math.isfinite(float(value)):
                                    raise ValueError(f"parameter {spec['key']} has an invalid {bound}")
                        if "min" in spec and "max" in spec and spec["min"] > spec["max"]:
                            raise ValueError(f"parameter {spec['key']} has inverted bounds")
                        if "step" in spec and spec["step"] <= 0:
                            raise ValueError(f"parameter {spec['key']} step must be positive")
                        if "min" in spec and default < spec["min"]:
                            raise ValueError(f"parameter {spec['key']} default is below its minimum")
                        if "max" in spec and default > spec["max"]:
                            raise ValueError(f"parameter {spec['key']} default exceeds its maximum")
                    elif kind == "bool":
                        if not isinstance(default, bool):
                            raise ValueError(f"parameter {spec['key']} has an invalid boolean default")
                    elif kind == "str":
                        if api_version != 2 or not isinstance(default, str):
                            raise ValueError(f"parameter {spec['key']} has an invalid string default")
                    elif kind == "choice":
                        choices = spec.get("choices")
                        if not isinstance(choices, list) or not choices or not any(type(default) is type(item) and default == item for item in choices):
                            raise ValueError(f"parameter {spec['key']} has invalid choices/default")
                        if len(choices) > max_choices_per_parameter:
                            raise ValueError(
                                f"parameter declares more than {max_choices_per_parameter} choices"
                            )
                        if any(not isinstance(item, (str, bool, int, float)) or (isinstance(item, float) and not math.isfinite(item)) for item in choices):
                            raise ValueError(f"parameter {spec['key']} has unsupported choice values")
                        if any(isinstance(item, str) and len(item) > max_choice_chars for item in choices):
                            raise ValueError(
                                f"parameter choice string exceeds {max_choice_chars} characters"
                            )
                    else:
                        raise ValueError(f"parameter {spec['key']} uses unsupported type {kind!r}")
                    if isinstance(default, str) and len(default) > 256:
                        raise ValueError("parameter default string exceeds 256 characters")
                    item = {
                        "key": str(spec["key"])[:128],
                        "display_name": str(spec["display_name"])[:160],
                        "description": str(spec["description"])[:512],
                        "type": kind,
                        "default": default,
                    }
                    for bound in ("min", "max", "step"):
                        if bound in spec:
                            item[bound] = spec[bound]
                    if "choices" in spec:
                        item["choices"] = spec["choices"]
                    params.append(item)
                algorithms.append({
                    "id": meta["short_id"],
                    "api_version": api_version,
                    "display_name": str(meta["display_name"])[:160],
                    "category": str(meta["category"])[:160],
                    "description": str(meta["description"])[:1024],
                    "constraint_policy": str(meta["constraint_policy"])[:128],
                    "params": params,
                })
            except Exception as exc:
                warnings.append(
                    f"{str(short_id)[:80]}: invalid or unsupported metadata ({str(exc)[:240]})"
                )
        if len(ALGORITHM_REGISTRY) > max_algorithms:
            warnings.append(
                f"Algorithm catalog was truncated to {max_algorithms} entries."
            )
        self.emit("result", request_id, {
            "operation": "algorithm_catalog",
            "algorithms": algorithms,
            "warnings": warnings[:100],
        })

    def _inspect_manager_plugin_source(self, request_id: str, payload: dict) -> None:
        from wds_optimizer.plugins import (
            MAX_PLUGIN_SOURCE_BYTES, inspect_plugin_file,
        )

        raw_path = payload.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip() or len(raw_path) > 4096:
            self._error(request_id, "INVALID_PLUGIN_PATH", "Select one valid Python source file.")
            return
        source = Path(raw_path).expanduser()
        if not source.is_absolute():
            self._error(request_id, "INVALID_PLUGIN_PATH", "The native file picker must provide an absolute source path.")
            return
        source = source.resolve()
        if source.suffix.lower() != ".py":
            self._error(request_id, "INVALID_PLUGIN_PATH", "Plugin source must be a .py file.")
            return
        try:
            if not source.is_file():
                raise FileNotFoundError(source)
            if source.stat().st_size > MAX_PLUGIN_SOURCE_BYTES:
                raise ValueError(
                    f"Plugin source exceeds the {MAX_PLUGIN_SOURCE_BYTES // (1024 * 1024)} MiB inspection limit."
                )
        except (OSError, ValueError) as exc:
            self._error(request_id, "PLUGIN_SOURCE_UNAVAILABLE", str(exc))
            return

        inspected = inspect_plugin_file(source)
        if inspected.status != "inspected" or not inspected.metadata:
            self._error(
                request_id, "PLUGIN_INSPECTION_FAILED",
                inspected.error or "Worker could not validate this plugin source.",
            )
            return

        try:
            raw = source.read_bytes()
            if len(raw) > MAX_PLUGIN_SOURCE_BYTES:
                raise ValueError(
                    f"Plugin source exceeds the {MAX_PLUGIN_SOURCE_BYTES // (1024 * 1024)} MiB inspection limit."
                )
            digest = hashlib.sha256(raw).hexdigest()
            if digest != inspected.sha256:
                raise ValueError("Source changed during inspection. Select and inspect the current revision again.")
            encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
            source_text = raw.decode(encoding)
        except (OSError, UnicodeError, SyntaxError, LookupError, ValueError) as exc:
            self._error(request_id, "PLUGIN_SOURCE_CHANGED", str(exc))
            return

        inspection_id = uuid.uuid4().hex
        self._manager_inspections[inspection_id] = {
            "source_path": str(source),
            "sha256": digest,
            "metadata": inspected.metadata,
        }
        while len(self._manager_inspections) > 8:
            self._manager_inspections.pop(next(iter(self._manager_inspections)))
        self.emit("plugin_source_inspected", request_id, {
            "inspection_id": inspection_id,
            "source_path": str(source)[:4096],
            "sha256": digest,
            "metadata": inspected.metadata,
            "source_text": source_text,
            "source_bytes": len(raw),
        })

    def _register_inspected_manager_plugin(self, request_id: str, payload: dict) -> None:
        inspection_id = payload.get("inspection_id")
        if not isinstance(inspection_id, str) or len(inspection_id) != 32:
            self._error(request_id, "INVALID_INSPECTION", "A current successful Worker inspection is required.")
            return
        inspected = self._manager_inspections.get(inspection_id)
        if not isinstance(inspected, dict):
            self._error(request_id, "INSPECTION_EXPIRED", "The inspection is no longer available. Inspect the source again.")
            return

        from wds_optimizer.plugins import MAX_PLUGIN_SOURCE_BYTES
        from wds_optimizer.plugin_manifest import (
            get_registered_plugin, register_plugin_source,
            update_registered_plugin_source,
        )

        source = Path(inspected["source_path"])
        try:
            if not source.is_file():
                raise FileNotFoundError(source)
            if source.stat().st_size > MAX_PLUGIN_SOURCE_BYTES:
                raise ValueError("Plugin source exceeds the inspection size limit.")
            raw = source.read_bytes()
            if len(raw) > MAX_PLUGIN_SOURCE_BYTES:
                raise ValueError("Plugin source exceeds the inspection size limit.")
            digest = hashlib.sha256(raw).hexdigest()
            if digest != inspected["sha256"]:
                self._manager_inspections.pop(inspection_id, None)
                raise ValueError("Source changed after inspection. Inspect the current revision before registering.")
            existing = get_registered_plugin(source)
            if existing is None:
                entry = register_plugin_source(
                    source,
                    metadata=inspected["metadata"],
                    sha256=inspected["sha256"],
                )
                registration_status = "pending_trust"
                message = (
                    "Source registered. Registration does not approve execution."
                )
            elif existing["sha256"] == inspected["sha256"]:
                # Re-registering the exact same bytes is an idempotent no-op.
                # In particular, do not erase or alter an existing trust decision.
                entry = existing
                registration_status = "unchanged"
                message = (
                    "This exact source revision is already registered. "
                    "Its existing trust state was preserved."
                )
            else:
                # Refresh the manifest revision with compare-and-swap semantics.
                # The new digest has no inherited approval: consent remains bound
                # to the old digest and the catalog will show Pending Trust.
                entry = update_registered_plugin_source(
                    source,
                    metadata=inspected["metadata"],
                    sha256=inspected["sha256"],
                    expected_old_sha256=existing["sha256"],
                )
                registration_status = "pending_trust"
                message = (
                    "Registration updated to the inspected source revision. "
                    "The new revision requires a separate trust approval."
                )
        except Exception as exc:
            self._error(request_id, "PLUGIN_REGISTRATION_FAILED", str(exc))
            return

        self._manager_inspections.pop(inspection_id, None)
        self.emit("plugin_source_registered", request_id, {
            "id": entry["short_id"],
            "source_path": entry["source_path"],
            "sha256": entry["sha256"],
            "status": registration_status,
            "message": message,
        })

    def _manager_plugin_action(
        self, request_id: str, kind: str, payload: dict
    ) -> None:
        """Apply one lifecycle action to the exact manifest-backed revision."""
        from wds_optimizer.plugin_manifest import list_registered_plugins
        from wds_optimizer.plugins import (
            approve_registered_plugin, refresh_registered_plugin,
            remove_registered_plugin, revoke_registered_plugin,
        )
        from wds_optimizer.plugin_sandbox import sandbox_enabled

        short_id = payload.get("id")
        expected_sha = payload.get("sha256")
        if (
            not isinstance(short_id, str) or not short_id or len(short_id) > 128
            or not isinstance(expected_sha, str)
            or len(expected_sha) != 64
            or any(ch not in "0123456789abcdef" for ch in expected_sha)
        ):
            self._error(
                request_id, "INVALID_PLUGIN_REVISION",
                "A custom algorithm ID and its full registered SHA-256 are required.",
            )
            return

        if kind == "trust_registered_plugin" and not sandbox_enabled():
            self._error(
                request_id, "PLUGIN_SANDBOX_REQUIRED",
                "Desktop trust approval requires Worker sandbox execution. "
                "Remove WDS_PLUGIN_SANDBOX=0 and restart the app.",
            )
            return

        try:
            entry = next(
                (item for item in list_registered_plugins()
                 if item["short_id"] == short_id),
                None,
            )
            if entry is None or entry["sha256"] != expected_sha:
                raise ValueError(
                    "The registered plugin revision changed. Refresh the catalog and retry."
                )
            source = Path(entry["source_path"])
            if kind == "trust_registered_plugin":
                result = approve_registered_plugin(
                    source, expected_sha256=expected_sha
                )
                status = result.status
                message = (
                    f"Trust approval recorded for SHA-256 {expected_sha}; "
                    f"runtime status: {status}."
                    if status == "loaded"
                    else result.error or f"Approval did not produce a ready plugin ({status})."
                )
            elif kind == "refresh_registered_plugin":
                result = refresh_registered_plugin(
                    source, expected_sha256=expected_sha
                )
                status = result.status
                message = result.error or (
                    "Source is unchanged; the registered revision remains current."
                    if status == "unchanged"
                    else f"Source refresh completed: {status}."
                )
            elif kind == "revoke_registered_plugin":
                if not revoke_registered_plugin(
                    source, expected_sha256=expected_sha
                ):
                    raise ValueError("The registered plugin could not be revoked.")
                status = "pending_trust"
                message = (
                    f"Trust revoked for registered SHA-256 {expected_sha}. "
                    "The plugin was unloaded from the runtime."
                )
            elif kind == "remove_registered_plugin":
                if not remove_registered_plugin(
                    source, expected_sha256=expected_sha
                ):
                    raise ValueError("The registered plugin could not be removed.")
                status = "removed"
                message = (
                    "Registration and its exact-digest trust approval were removed. "
                    "The original source file was not changed or deleted."
                )
            else:
                raise ValueError("Unsupported Algorithm Manager lifecycle action.")
        except Exception as exc:
            self._error(request_id, "PLUGIN_MANAGER_ACTION_FAILED", str(exc))
            return

        self.emit("plugin_source_registered", request_id, {
            "id": short_id,
            "source_path": str(source)[:4096],
            "sha256": expected_sha,
            "status": status,
            "message": message[:MAX_ERROR_CHARS],
            "action": kind,
        })

    def _algorithm_manager_catalog(self, request_id: str) -> None:
        """Publish built-ins and manifest-backed plugin lifecycle state.

        This path reads only the registry, manifest, file digests and consent
        records. It never imports or inspects custom plugin source.
        """
        from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY
        from wds_optimizer.plugin_manifest import list_registered_plugins
        from wds_optimizer.plugins import (
            get_plugin_short_ids, plugins_enabled,
        )
        from wds_optimizer.plugin_sandbox import sandbox_enabled
        from wds_optimizer.plugin_sandbox.consent import (
            ConsentStore, file_sha256,
        )
        from wds_optimizer.plugin_manifest import user_data_dir

        builtin_ids = {"GA", "PSO", "DE", "SADE"}
        max_entries = 100
        items = []
        warnings = []
        registered_entries = list_registered_plugins()

        for short_id in sorted(builtin_ids):
            entry = ALGORITHM_REGISTRY.get(short_id)
            if not isinstance(entry, dict) or not isinstance(entry.get("meta"), dict):
                warnings.append(f"Built-in algorithm {short_id} is unavailable.")
                continue
            meta = entry["meta"]
            items.append({
                "id": short_id,
                "kind": "builtin",
                "display_name": str(meta.get("display_name", short_id))[:160],
                "description": str(meta.get("description", ""))[:1024],
                "api_version": meta.get("api_version", 1),
                "status": "builtin",
                "source_path": None,
                "sha256": None,
                "trusted": True,
                "selectable": short_id in ALGORITHM_REGISTRY,
                "error": "",
            })

        consent = ConsentStore(user_data_dir())
        active_plugin_ids = get_plugin_short_ids()
        enabled = plugins_enabled()
        worker_enabled = sandbox_enabled()
        for registered in registered_entries[:max_entries]:
            short_id = registered["short_id"]
            source = Path(registered["source_path"])
            snapshot = registered.get("metadata_snapshot", {})
            digest = registered["sha256"]
            status = "pending_trust"
            error = ""
            current_digest = None
            try:
                current_digest = file_sha256(source)
            except FileNotFoundError:
                status = "missing"
                error = "Registered source file is missing."
            except OSError as exc:
                status = "unavailable"
                error = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]
            else:
                if current_digest != digest:
                    status = "changed"
                    error = "Source content differs from the registered SHA-256. Refresh and inspect it."
                elif type(snapshot.get("api_version", 1)) is not int or snapshot.get("api_version", 1) not in (1, 2):
                    status = "invalid"
                    error = "Registered metadata declares an unsupported API version."
                elif not worker_enabled:
                    status = "unavailable"
                    error = (
                        "Desktop custom algorithms require Worker sandbox "
                        "execution; WDS_PLUGIN_SANDBOX=0 is not supported."
                    )
                elif not enabled:
                    status = "unavailable"
                    error = "Custom plugin loading is disabled."
                elif not consent.is_trusted(digest):
                    status = "pending_trust"
                    error = "This exact source revision has not been approved."
                elif short_id in active_plugin_ids and short_id in ALGORITHM_REGISTRY:
                    status = "trusted"
                else:
                    status = "invalid"
                    error = "The trusted plugin revision could not be restored into the runtime."

            items.append({
                "id": short_id,
                "kind": "custom",
                "display_name": str(snapshot.get("display_name", short_id))[:160],
                "description": str(snapshot.get("description", ""))[:1024],
                "api_version": snapshot.get("api_version", 1),
                "status": status,
                "source_path": str(source)[:4096],
                "sha256": digest,
                "current_sha256": current_digest,
                "trusted": status == "trusted",
                "selectable": status == "trusted",
                "error": error[:MAX_ERROR_CHARS],
            })

        if len(registered_entries) > max_entries:
            warnings.append(
                f"Algorithm Manager catalog was truncated to {max_entries} registered plugins."
            )
        self.emit("result", request_id, {
            "operation": "algorithm_manager_catalog",
            "algorithms": items,
            "warnings": warnings[:100],
        })

    def _load_network(self, request_id: str, payload: dict) -> None:
        from wds_optimizer.api import load_network_isolated
        from wds_optimizer.app.inp_coordinates import read_inp_coordinate_names
        from wds_optimizer.app.map_payload import build_network_map_payload
        from wds_optimizer.hydraulics.units import detect_network_units

        inp_path = self._required_path(payload, "inp_path")
        digest_before = self._file_digest(inp_path)
        coordinate_node_names = read_inp_coordinate_names(inp_path)
        wn = load_network_isolated(inp_path)
        units = detect_network_units(wn)
        map_payload = build_network_map_payload(
            wn, units=units, run_label=Path(inp_path).name,
            coordinate_node_names=coordinate_node_names,
        )
        digest_after = self._file_digest(inp_path)
        if digest_before != digest_after:
            raise ProtocolError("The INP file changed while it was being loaded; load it again.")
        self.emit("result", request_id, {
            "operation": "load_network",
            "network_name": Path(inp_path).name,
            "network_path": inp_path,
            "node_count": len(wn.node_name_list),
            "pipe_count": len(wn.pipe_name_list),
            "units": units,
            "map_payload": map_payload,
        })
        # Commit only after parsing, map construction, and result publication
        # succeed. A failed replacement leaves the prior network available.
        with self._state_lock:
            self._loaded_network_path = inp_path
            self._loaded_network_digest = digest_after

    @staticmethod
    def _file_digest(path: str) -> str:
        digest = hashlib.sha256()
        with open(path, "rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _required_path(payload: dict, key: str) -> str:
        value = payload.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ProtocolError(f"{key} must be a non-empty path string.")
        if len(value) > 4096:
            raise ProtocolError(f"{key} is too long.")
        path = Path(value).expanduser().resolve()
        if not path.is_file():
            raise ProtocolError(f"Input file does not exist: {path}")
        return str(path)

    def _persist_sensitivity_batch(
        self, validated: dict, optimization: dict, points: list[dict],
        *, status: str, points_done: int, elapsed_seconds: float,
        input_fingerprints: dict[str, str | None], network_name: str,
    ) -> dict:
        """Atomically archive every planned sensitivity point and its outcome."""
        from wds_optimizer.persistence.desktop_sensitivity_archive import (
            SensitivityBatchArchiveStore,
        )
        from wds_optimizer.persistence.desktop_archive import default_archive_database_path

        plan_rows = validated["plan_rows"]
        points_by_row: dict[str, list[dict]] = {}
        for point in points:
            row_id = point.get("row_id")
            if isinstance(row_id, str):
                points_by_row.setdefault(row_id, []).append(point)

        archived_points = []
        point_index = 0
        for row in plan_rows:
            completed_for_row = points_by_row.get(row["row_id"], [])
            cursor = 0
            for value in row["values"]:
                summary = completed_for_row[cursor] if cursor < len(completed_for_row) else {}
                cursor += 1
                archived_points.append({
                    "id": uuid.uuid4().hex,
                    "point_index": point_index,
                    "row_id": row["row_id"],
                    "parameter": row["parameter"],
                    "algorithm": row["algorithm"],
                    "value": value,
                    "status": summary.get("status", "NotStarted"),
                    "best_score": summary.get("best_score"),
                    "mean_score": summary.get("mean_score"),
                    "std_score": summary.get("std_score"),
                    "feasible_pct": summary.get("feasible_pct"),
                    "elapsed_seconds": summary.get("elapsed_seconds"),
                    "error": str(summary.get("error", ""))[:4000],
                    "diagnostics": summary.get("diagnostics", {}),
                    "optimization_archive_id": None,
                })
                point_index += 1

        safe_optimization = {
            key: _json_safe(optimization.get(key))
            for key in (
                "ns", "max_gen", "diam_unit", "constraints",
                "fixed_pipe_ids", "constraint_policy", "algorithm_params",
            )
            if key in optimization
        }
        manifest = {
            "manifest_schema_version": 1,
            "contract_version": validated["contract_version"],
            "catalogue_revision": validated["catalogue_revision"],
            "selected_algorithms": list(validated["selected_algorithms"]),
            "plan_rows": [
                {
                    "row_id": row["row_id"],
                    "parameter": row["parameter"],
                    "algorithm": row["algorithm"],
                    "values": list(row["values"]),
                }
                for row in plan_rows
            ],
            "n_runs": validated["n_runs"],
            "experiment_seed": validated["experiment_seed"],
            "base_optimization": safe_optimization,
        }
        batch_id = uuid.uuid4().hex
        created_at = datetime.now().astimezone().isoformat()
        display_name = f"Sensitivity - {network_name} - {created_at[:19].replace('T', ' ')}"
        record = {
            "batch_schema_version": 1,
            "id": batch_id,
            "name": display_name[:256],
            "created_at": created_at,
            "status": status,
            "network_name": network_name[:512] or "Unknown network",
            "points_done": points_done,
            "total_points": validated["total_points"],
            "n_runs": validated["n_runs"],
            "elapsed_seconds": max(0.0, float(elapsed_seconds)),
            "input_fingerprints": input_fingerprints,
            "manifest": manifest,
            "points": archived_points,
        }
        saved = SensitivityBatchArchiveStore(
            default_archive_database_path()
        ).insert_batch(record)
        return {
            "status": "saved",
            "id": saved["id"],
            "name": saved["name"],
            "kind": "sensitivity_batch",
        }

    def _sensitivity_result_payload(self, job_id: str, batch, row_ids: dict[str, str]) -> dict:
        """Build a bounded JSON-safe summary without nested ExperimentResult objects."""
        points = []
        for param_result in batch.params:
            row_id = row_ids.get(param_result.param, "")
            for point in param_result.points:
                points.append({
                    "row_id": row_id,
                    "parameter": point.param,
                    "algorithm": point.algorithm,
                    "value": point.value,
                    "status": point.status,
                    "best_score": point.best_score,
                    "mean_score": point.mean_score,
                    "std_score": point.std_score,
                    "feasible_pct": point.feasible_pct,
                    "elapsed_seconds": point.mean_time,
                    "error": point.error[:1000],
                    "diagnostics": getattr(point, "diagnostics", {}),
                })
        return {
            "operation": "sensitivity_completed",
            "job_id": job_id,
            "status": "cancelled" if batch.cancelled else "completed",
            "cancelled": bool(batch.cancelled),
            "points_done": batch.points_done,
            "total_points": batch.total_points,
            "elapsed_seconds": batch.total_time_seconds,
            "n_runs": batch.n_runs,
            "experiment_seed": batch.experiment_seed,
            "params": [
                {
                    "parameter": item.param,
                    "algorithm": item.algorithm,
                    "values": item.values,
                    "recommended_value": item.recommended_value,
                    "recommended_mean": item.recommended_mean,
                    "reason": item.reason,
                }
                for item in batch.params
            ],
            "points": points,
        }

    def _run_sensitivity_batch(
        self, request_id: str, payload: dict, validated: dict,
        cancel_event: threading.Event, lifecycle,
    ) -> None:
        """Execute, atomically archive, then publish one sensitivity batch."""
        batch = None
        archive_attempted = False
        started_at = time.monotonic()
        input_fingerprints: dict[str, str | None] = {
            "inp": None, "diameter": None, "cost": None,
        }
        observed_points: list[dict] = []
        network_name = "Unknown network"
        optimization = payload.get("optimization")
        if not isinstance(optimization, dict):
            optimization = {}

        try:
            with self._state_lock:
                cancelled_before_start = lifecycle.status == "cancelled"
                if not cancelled_before_start:
                    lifecycle.mark_running()
            if cancelled_before_start:
                response = {
                    "operation": "sensitivity_completed",
                    "job_id": request_id,
                    "status": "cancelled",
                    "cancelled": True,
                    "points_done": 0,
                    "total_points": validated["total_points"],
                    "points": [
                        {
                            "row_id": row["row_id"],
                            "parameter": row["parameter"],
                            "algorithm": row["algorithm"],
                            "value": value,
                            "status": "NotStarted",
                            "error": "",
                        }
                        for row in validated["plan_rows"]
                        for value in row["values"]
                    ],
                }
                archive_attempted = True
                response["history_archive"] = self._persist_sensitivity_batch(
                    validated, optimization, response["points"],
                    status="cancelled", points_done=0, elapsed_seconds=0.0,
                    input_fingerprints=input_fingerprints,
                    network_name=network_name,
                )
                response["job"] = lifecycle.snapshot()
                self.emit("sensitivity_completed", request_id, response)
                return

            from wds_optimizer.api import (
                OptimizationRequest, _build_algorithm_config, build_problem,
                _validate_constraints, load_network_isolated,
            )
            from wds_optimizer.hydraulics.units import (
                detect_network_units, pressure_to_si, velocity_to_si,
            )
            from wds_optimizer.sensitivity.batch import PlanRow, run_batch_sweep

            inp_path = self._required_path(optimization, "inp_path")
            with self._state_lock:
                loaded_path = self._loaded_network_path
                loaded_digest = self._loaded_network_digest
            if loaded_path is None or loaded_digest is None:
                raise ProtocolError("Load a valid network before running sensitivity analysis.")
            if os.path.normcase(os.path.normpath(inp_path)) != os.path.normcase(os.path.normpath(loaded_path)):
                raise ProtocolError("The sensitivity INP path differs from the currently loaded network.")
            if self._file_digest(inp_path) != loaded_digest:
                raise ProtocolError("The INP file changed after it was loaded. Reload the network before sensitivity analysis.")

            d_path = self._required_path(optimization, "d_path")
            cost_path = self._required_path(optimization, "cost_path")
            network_name = Path(inp_path).name
            input_fingerprints = {
                "inp": loaded_digest,
                "diameter": self._file_digest(d_path),
                "cost": self._file_digest(cost_path),
            }
            diameter_unit = optimization.get("diam_unit", "mm")
            selected_algorithms = validated["selected_algorithms"]
            constraints = optimization.get("constraints")
            if not isinstance(constraints, dict):
                raise ProtocolError("optimization.constraints must be an object.")
            constraints = {
                key: {"enabled": value.get("enabled"), "value": value.get("value")}
                for key, value in constraints.items()
                if isinstance(value, dict)
            }
            try:
                _validate_constraints(constraints)
            except (TypeError, ValueError) as exc:
                raise ProtocolError(str(exc)) from exc

            network = load_network_isolated(inp_path)
            pipe_names = list(network.pipe_name_list)
            fixed_pipe_ids = optimization.get("fixed_pipe_ids", [])
            fixed_indices = _resolve_fixed_pipe_ids(pipe_names, fixed_pipe_ids)
            if len(fixed_indices) >= len(pipe_names):
                raise ProtocolError("At least one pipe must remain variable.")
            units = detect_network_units(network)
            constraints = {key: dict(value) for key, value in constraints.items()}
            for key in ("Pmin", "Pmax"):
                if constraints[key]["enabled"]:
                    constraints[key]["value"] = pressure_to_si(constraints[key]["value"], units)
            for key in ("Vmin", "Vmax"):
                if constraints[key]["enabled"]:
                    constraints[key]["value"] = velocity_to_si(constraints[key]["value"], units)

            def integer(name: str, minimum: int) -> int:
                value = optimization.get(name)
                if type(value) is not int or value < minimum:
                    raise ProtocolError(f"optimization.{name} must be an integer >= {minimum}.")
                return value

            request = OptimizationRequest(
                inp_path=inp_path,
                d_path=d_path,
                cost_path=cost_path,
                diam_unit=diameter_unit,
                algorithms=tuple(selected_algorithms),
                n_runs=validated["n_runs"],
                seed=validated["experiment_seed"],
                ns=integer("ns", 4),
                max_gen=integer("max_gen", 5),
                constraints=constraints,
                fixed_pipes=fixed_indices,
                constraint_policy=optimization.get("constraint_policy", "deb_prefers"),
                algorithm_params=optimization.get("algorithm_params", {}),
            )
            request.validate()
            _validate_desktop_plugin_selection(selected_algorithms)
            problem, _units, _wn = build_problem(
                inp_path=inp_path,
                d_path=d_path,
                cost_path=cost_path,
                diam_unit=diameter_unit,
                constraints=constraints,
                fixed_pipes=fixed_indices,
            )
            base_config = _build_algorithm_config(request)
            rows = [
                PlanRow(
                    param=row["parameter"], algorithm=row["algorithm"],
                    values=list(row["values"]), enabled=True,
                )
                for row in validated["plan_rows"]
            ]
            row_ids = {row["parameter"]: row["row_id"] for row in validated["plan_rows"]}

            def progress(info: dict) -> None:
                if cancel_event.is_set() and "Phase" not in info:
                    return
                if info.get("Phase") == "PointDone":
                    lifecycle.record_point_completed(int(info["PointIndex"]))
                    point_summary = {
                        "job_id": request_id,
                        "row_id": row_ids.get(info.get("ParameterName"), ""),
                        "point_index": info.get("PointIndex"),
                        "total_points": info.get("TotalPoints"),
                        "parameter": info.get("ParameterName"),
                        "algorithm": info.get("Algorithm"),
                        "value": info.get("ParameterValue"),
                        "status": info.get("Status"),
                        "best_score": info.get("BestScore"),
                        "mean_score": info.get("MeanScore"),
                        "std_score": info.get("StdScore"),
                        "feasible_pct": info.get("FeasiblePct"),
                        "elapsed_seconds": info.get("ElapsedSeconds"),
                        "error": str(info.get("Error", ""))[:1000],
                        "diagnostics": info.get("Diagnostics", {}),
                    }
                    observed_points.append(point_summary)
                    self.emit("sensitivity_point", request_id, point_summary)
                else:
                    self.emit("sensitivity_progress", request_id, {
                        "job_id": request_id, "progress": info,
                        "points_done": lifecycle.snapshot()["points_done"],
                        "total_points": validated["total_points"],
                        "cancel_requested": cancel_event.is_set(),
                    })

            batch = run_batch_sweep(
                problem, base_config, rows=rows,
                n_runs=validated["n_runs"],
                experiment_seed=validated["experiment_seed"],
                progress_callback=progress,
                cancel_callback=cancel_event.is_set,
            )
            for key, path in (("inp", inp_path), ("diameter", d_path), ("cost", cost_path)):
                if self._file_digest(path) != input_fingerprints[key]:
                    raise ProtocolError(
                        f"The {key} input file changed during sensitivity analysis; reload inputs and retry."
                    )
            response = self._sensitivity_result_payload(request_id, batch, row_ids)
            if _sensitivity_batch_failed(batch, response["points"]):
                point_errors = [
                    str(point.get("error", "")).strip()
                    for point in response["points"]
                    if str(point.get("error", "")).strip()
                ]
                diagnostic = point_errors[0] if point_errors else (
                    "Every sensitivity point failed during execution."
                )
                lifecycle.fail(diagnostic, batch.points_done)
                final_status = "failed"
            else:
                final_status = lifecycle.finish(
                    batch.points_done, cancelled=batch.cancelled,
                )
            response["status"] = final_status
            archive_attempted = True
            try:
                response["history_archive"] = self._persist_sensitivity_batch(
                    validated, optimization, response["points"],
                    status=final_status, points_done=batch.points_done,
                    elapsed_seconds=batch.total_time_seconds,
                    input_fingerprints=input_fingerprints,
                    network_name=network_name,
                )
            except Exception as archive_error:
                response["history_archive"] = {
                    "status": "failed",
                    "message": str(archive_error)[:MAX_ERROR_CHARS],
                }
                response["archive_error"] = str(archive_error)[:MAX_ERROR_CHARS]
            response["job"] = lifecycle.snapshot()
            self.emit("sensitivity_completed", request_id, response)
        except Exception as exc:
            snapshot = lifecycle.snapshot()
            if snapshot["status"] not in {"completed", "cancelled", "failed"}:
                lifecycle.fail(str(exc), snapshot["points_done"])
            point_summaries = (
                self._sensitivity_result_payload(
                    request_id, batch,
                    {row["parameter"]: row["row_id"] for row in validated["plan_rows"]},
                )["points"]
                if batch is not None else observed_points
            )
            response = {
                "operation": "sensitivity_completed",
                "job_id": request_id,
                "status": "failed",
                "cancelled": False,
                "points_done": lifecycle.snapshot()["points_done"],
                "total_points": validated["total_points"],
                "error": str(exc)[:MAX_ERROR_CHARS],
                "job": lifecycle.snapshot(),
                "points": point_summaries,
            }
            if not archive_attempted:
                archive_attempted = True
                try:
                    response["history_archive"] = self._persist_sensitivity_batch(
                        validated, optimization, point_summaries,
                        status="failed", points_done=lifecycle.snapshot()["points_done"],
                        elapsed_seconds=max(0.0, time.monotonic() - started_at),
                        input_fingerprints=input_fingerprints,
                        network_name=network_name,
                    )
                except Exception as archive_error:
                    response["history_archive"] = {
                        "status": "failed",
                        "message": str(archive_error)[:MAX_ERROR_CHARS],
                    }
                    response["error"] += (
                        f" Archive persistence failed: {str(archive_error)[:1000]}"
                    )
            self.emit("sensitivity_completed", request_id, response)
        finally:
            with self._state_lock:
                if self._active_request_id == request_id:
                    self._active_request_id = None
                    self._cancel_event = None
                    self._worker = None
                    self._sensitivity_job = None

    def _run_optimization(self, request_id: str, payload: dict,
                          cancel_event: threading.Event) -> None:
        terminal_message: tuple[str, dict] | None = None
        request = None
        request_validated = False
        result = None
        try:
            from wds_optimizer.api import OptimizationRequest, run_optimization, _validate_constraints
            from wds_optimizer.app.inp_coordinates import read_inp_coordinate_names
            from wds_optimizer.app.map_payload import build_network_map_payload
            from wds_optimizer.api import load_network_isolated
            from wds_optimizer.hydraulics.units import (
                detect_network_units, pressure_from_si, velocity_from_si,
                diameter_to_display,
            )

            inp_path = self._required_path(payload, "inp_path")
            coordinate_node_names = read_inp_coordinate_names(inp_path)
            with self._state_lock:
                loaded_path = self._loaded_network_path
                loaded_digest = self._loaded_network_digest
            if loaded_path is None or loaded_digest is None:
                raise ProtocolError("Load a valid network before running optimization.")
            if os.path.normcase(os.path.normpath(inp_path)) != os.path.normcase(os.path.normpath(loaded_path)):
                raise ProtocolError("The optimization INP path differs from the currently loaded network. Load that network first.")
            if self._file_digest(inp_path) != loaded_digest:
                raise ProtocolError("The INP file changed after it was loaded. Reload the network before optimization.")
            d_path = self._required_path(payload, "d_path")
            cost_path = self._required_path(payload, "cost_path")
            constraints = payload.get("constraints")
            if constraints is None:
                constraints = {
                    "Pmin": {"enabled": True, "value": 30.0},
                    "Pmax": {"enabled": False, "value": 100.0},
                    "Vmin": {"enabled": False, "value": 0.0},
                    "Vmax": {"enabled": True, "value": 2.5},
                }
            if not isinstance(constraints, dict):
                raise ProtocolError("constraints must be an object.")
            try:
                _validate_constraints(constraints)
            except (TypeError, ValueError) as exc:
                raise ProtocolError(str(exc)) from exc

            algorithms = payload.get("algorithms", ["GA"])
            if not isinstance(algorithms, list) or not algorithms or not all(
                isinstance(item, str) and item for item in algorithms
            ):
                raise ProtocolError("algorithms must be a non-empty string array.")

            def integer(name: str, default: int, minimum: int) -> int:
                value = payload.get(name, default)
                if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
                    raise ProtocolError(f"{name} must be an integer >= {minimum}.")
                return value

            network_for_run = load_network_isolated(inp_path)
            pipe_names_for_run = list(network_for_run.pipe_name_list)
            if "fixed_pipe_ids" in payload and "fixed_pipes" in payload:
                raise ProtocolError("Use fixed_pipe_ids; fixed_pipes is reserved for the lower-level API.")
            fixed_pipe_indices = _resolve_fixed_pipe_ids(
                pipe_names_for_run, payload.get("fixed_pipe_ids", [])
            )
            if len(fixed_pipe_indices) >= len(pipe_names_for_run):
                raise ProtocolError("At least one pipe must remain variable; do not fix every pipe.")
            from wds_optimizer.hydraulics.units import pressure_to_si, velocity_to_si
            constraint_units = payload.get("constraint_units", "network")
            if constraint_units not in ("network", "si"):
                raise ProtocolError("constraint_units must be 'network' or 'si'.")
            if constraint_units == "network":
                source_units = detect_network_units(network_for_run)
                constraints = {key: dict(value) for key, value in constraints.items()}
                for key in ("Pmin", "Pmax"):
                    if constraints[key]["enabled"]:
                        constraints[key]["value"] = pressure_to_si(constraints[key]["value"], source_units)
                for key in ("Vmin", "Vmax"):
                    if constraints[key]["enabled"]:
                        constraints[key]["value"] = velocity_to_si(constraints[key]["value"], source_units)

            request = OptimizationRequest(
                inp_path=inp_path,
                d_path=d_path,
                cost_path=cost_path,
                diam_unit=payload.get("diam_unit", "mm"),
                algorithms=tuple(algorithms),
                n_runs=integer("n_runs", 1, 1),
                seed=integer("seed", 1, 0),
                ns=integer("ns", 20, 4),
                max_gen=integer("max_gen", 20, 5),
                constraints=constraints,
                fixed_pipes=fixed_pipe_indices,
                constraint_policy=payload.get("constraint_policy", "deb_prefers"),
                algorithm_params=payload.get("algorithm_params", {}),
            )
            try:
                request.validate()
            except (TypeError, ValueError) as exc:
                raise ProtocolError(str(exc)) from exc
            request_validated = True
            _validate_desktop_plugin_selection(algorithms)

            def progress(info: dict) -> None:
                if cancel_event.is_set():
                    return
                self.emit("progress", request_id, info)

            result = run_optimization(
                request,
                progress_callback=progress,
                cancel_callback=cancel_event.is_set,
            )
            with self._state_lock:
                self._last_result = result

            if self._file_digest(inp_path) != loaded_digest:
                raise ProtocolError(
                    "The INP file changed during optimization; reload the network "
                    "before running again."
                )

            wn = network_for_run
            units = detect_network_units(wn)
            junction_names = list(wn.junction_name_list)
            pipe_names = list(wn.pipe_name_list)
            import numpy as np
            pressure_vector = (result.node_pressures_m if result.node_pressures_m is not None
                               else np.full(len(junction_names), np.nan))
            velocity_vector = (result.pipe_velocities_ms if result.pipe_velocities_ms is not None
                               else np.full(len(pipe_names), np.nan))
            _validate_map_vector_lengths(
                junction_names, pipe_names,
                pressure_vector, velocity_vector, result.best_position_m,
            )
            pressures = {
                name: pressure_from_si(value, units)
                for name, value in zip(junction_names, pressure_vector)
            }
            velocities = {
                name: velocity_from_si(value, units)
                for name, value in zip(pipe_names, velocity_vector)
            }
            diameters = {
                name: diameter_to_display(value, units)
                for name, value in zip(pipe_names, result.best_position_m)
            }
            fixed_indices = set(int(item) for item in result.problem_snapshot["FixedPipes"])
            fixed_names = {name for index, name in enumerate(pipe_names) if index in fixed_indices}
            c = request.constraints
            map_payload = build_network_map_payload(
                wn, mode="pressure", units=units, pressures=pressures,
                velocities=velocities, diameters=diameters,
                pmin=pressure_from_si(c["Pmin"]["value"], units) if c["Pmin"]["enabled"] else None,
                pmax=pressure_from_si(c["Pmax"]["value"], units) if c["Pmax"]["enabled"] else None,
                vmin=velocity_from_si(c["Vmin"]["value"], units) if c["Vmin"]["enabled"] else None,
                vmax=velocity_from_si(c["Vmax"]["value"], units) if c["Vmax"]["enabled"] else None,
                fixed_pipe_names=fixed_names,
                run_label=f"{result.best_algo} · run {result.best_run_index}",
                coordinate_node_names=coordinate_node_names,
            )
            if self._file_digest(inp_path) != loaded_digest:
                raise ProtocolError(
                    "The INP file changed while optimization results were being "
                    "prepared; reload the network before running again."
                )
            fixed_indices = set(int(item) for item in result.problem_snapshot["FixedPipes"])
            result_dto = _build_desktop_result_dto(
                result, pipe_names, junction_names, units,
                fixed_indices,
            )
            history_archive = {"status": "not_saved"}
            try:
                from wds_optimizer.persistence.desktop_archive import (
                    build_archive_from_optimization_result,
                )
                archive = build_archive_from_optimization_result(result, result_dto)
                self._archive_store().insert_archive(archive)
                history_archive = {
                    "status": "saved",
                    "id": archive["id"],
                    "name": archive["name"],
                }
            except Exception as archive_error:
                # A history-storage fault must never discard a valid scientific result.
                history_archive = {
                    "status": "failed",
                    "message": str(archive_error)[:MAX_ERROR_CHARS],
                }
                print(
                    f"[history] Could not archive experiment {request_id}: {archive_error}",
                    file=sys.stderr, flush=True,
                )

            terminal_payload = {
                "operation": "run_optimization",
                "status": "cancelled" if result.experiment.cancelled else "completed",
                "best_algorithm": result.best_algo,
                "best_run_index": result.best_run_index,
                "best_cost": result.best_score,
                "feasible": result.best_feasible,
                "hydraulics_converged": result.hydraulics_converged,
                "elapsed_seconds": result.elapsed_seconds,
                "runs": [
                    {
                        "algorithm": item["algorithm"],
                        "run_index": item["run_index"],
                        "status": item["status"],
                        "feasible": item["feasible"],
                        "cost": item["cost"],
                        "nfe": item["nfe"],
                        "simulations": item["simulations"],
                        "elapsed_seconds": item["elapsed_seconds"],
                        "error": item["error"],
                    }
                    for item in result_dto["runs"]
                ],
                "result": result_dto,
                "map_payload": map_payload,
                "history_archive": history_archive,
            }
            _validate_result_frame_size(request_id, terminal_payload)
            terminal_message = ("result", terminal_payload)
        except ProtocolError as exc:
            terminal_message = ("error", {
                "code": "INVALID_REQUEST",
                "message": str(exc)[:MAX_ERROR_CHARS],
            })
        except Exception as exc:
            code = "CANCELLED" if cancel_event.is_set() else "EXECUTION_FAILED"
            history_archive = {"status": "not_saved"}
            if request_validated and request is not None and result is None:
                try:
                    from wds_optimizer.persistence.desktop_archive import (
                        build_failure_archive_from_request,
                    )
                    failure_archive = build_failure_archive_from_request(
                        request,
                        diagnostic=f"{type(exc).__name__}: {exc}",
                        status="cancelled" if cancel_event.is_set() else "failed",
                    )
                    self._archive_store().insert_archive(failure_archive)
                    history_archive = {
                        "status": "saved",
                        "id": failure_archive["id"],
                        "name": failure_archive["name"],
                    }
                except Exception as archive_error:
                    history_archive = {
                        "status": "failed",
                        "message": str(archive_error)[:MAX_ERROR_CHARS],
                    }
                    print(
                        f"[history] Could not archive failed experiment {request_id}: {archive_error}",
                        file=sys.stderr, flush=True,
                    )
            terminal_message = ("error", {
                "operation": "run_optimization",
                "code": code,
                "message": str(exc)[:MAX_ERROR_CHARS],
                "history_archive": history_archive,
            })
        finally:
            # Release the adapter slot before publishing the terminal event.
            # The UI may immediately submit another run after receiving it.
            with self._state_lock:
                if self._active_request_id == request_id:
                    self._active_request_id = None
                    self._cancel_event = None
                    self._worker = None
        if terminal_message is not None:
            message_type, message_payload = terminal_message
            self.emit(message_type, request_id, message_payload)

    def _archive_store(self):
        from wds_optimizer.persistence.desktop_archive import (
            DesktopArchiveStore, default_archive_database_path,
        )
        return DesktopArchiveStore(default_archive_database_path())

    def _dispatch_history(self, request_id: str, kind: str, payload: dict) -> None:
        """Serve bounded local-history operations; scientific snapshots stay in Python."""
        try:
            store = (
                self._archive_store()
                if kind != "export_result" or payload.get("archive_id") is not None
                else None
            )
            if kind == "list_history":
                from datetime import datetime
                from wds_optimizer.persistence.desktop_sensitivity_archive import (
                    SensitivityBatchArchiveStore,
                )
                query = payload.get("query", "")
                status = payload.get("status")
                limit = payload.get("limit", 100)
                offset = payload.get("offset", 0)
                if type(limit) is not int or not 1 <= limit <= 500:
                    raise ProtocolError("History page size must be an integer between 1 and 500.")
                if type(offset) is not int or offset < 0:
                    raise ProtocolError("History offset must be a non-negative integer.")
                # Each archive table enforces a 500-row read bound. Over-fetch
                # both sources before sorting so the merged page is chronological.
                if offset + limit > 500:
                    raise ProtocolError("Merged History currently supports the first 500 entries.")
                scan_limit = limit + offset
                optimization_entries = store.list_archives(
                    query=query, status=status, limit=scan_limit, offset=0,
                )
                sensitivity_entries = (
                    SensitivityBatchArchiveStore(store.database_path).list_batches(
                        query=query, status=status, limit=scan_limit, offset=0,
                    )
                    if status != "partial" else []
                )
                merged = []
                for item in optimization_entries:
                    merged.append({**item, "kind": "optimization"})
                for item in sensitivity_entries:
                    merged.append(item)
                def history_sort_key(item):
                    try:
                        created = datetime.fromisoformat(item["created_at"])
                        return (created.timestamp(), item["id"])
                    except (TypeError, ValueError, OverflowError):
                        return (float("-inf"), item["id"])
                merged.sort(key=history_sort_key, reverse=True)
                entries = merged[offset:offset + limit]
                self.emit("history_list", request_id, {
                    "entries": entries, "limit": limit, "offset": offset,
                })
            elif kind == "get_history_item":
                archive_id = payload.get("id")
                item_kind = payload.get("kind", "optimization")
                if item_kind == "sensitivity_batch":
                    from wds_optimizer.persistence.desktop_sensitivity_archive import (
                        SensitivityBatchArchiveStore,
                    )
                    sensitivity_store = SensitivityBatchArchiveStore(store.database_path)
                    archive = sensitivity_store.get_batch(archive_id)
                    points = sensitivity_store.list_points(archive_id, limit=100)
                    archive["kind"] = "sensitivity_batch"
                    archive["points"] = points
                    archive["has_more_points"] = archive["total_points"] > len(points)
                    self.emit("history_item", request_id, {"archive": archive})
                    return
                archive = store.get_archive(archive_id)
                metadata = {
                    key: archive.get(key) for key in (
                        "id", "name", "created_at", "status", "network_name",
                        "algorithms", "requested_run_count", "completed_run_count",
                        "best_algorithm", "best_run_index", "best_cost", "feasible",
                        "input_fingerprints", "failure",
                    )
                }
                metadata["kind"] = "optimization"
                metadata["has_snapshot"] = archive.get("snapshot") is not None
                self.emit("history_item", request_id, {"archive": metadata})
            elif kind == "list_sensitivity_batch_points":
                from wds_optimizer.persistence.desktop_sensitivity_archive import (
                    SensitivityBatchArchiveStore,
                )
                batch_id = payload.get("id")
                limit = payload.get("limit", 100)
                offset = payload.get("offset", 0)
                sensitivity_store = SensitivityBatchArchiveStore(store.database_path)
                points = sensitivity_store.list_points(
                    batch_id, limit=limit, offset=offset,
                )
                batch = sensitivity_store.get_batch(batch_id)
                self.emit("history_batch_points", request_id, {
                    "batch_id": batch_id, "points": points,
                    "limit": limit, "offset": offset,
                    "has_more_points": offset + len(points) < batch["total_points"],
                })
            elif kind == "open_history_result":
                archive = store.get_archive(payload.get("id"))
                result = _build_desktop_result_dto_from_archive(archive)
                metadata = {
                    key: archive[key] for key in (
                        "id", "name", "created_at", "status", "network_name",
                        "algorithms", "requested_run_count", "completed_run_count",
                        "best_algorithm", "best_run_index", "best_cost", "feasible",
                        "input_fingerprints",
                    )
                }
                expected_digest = archive["input_fingerprints"].get("inp")
                network_matches = (
                    expected_digest == self._loaded_network_digest
                    if expected_digest and self._loaded_network_digest
                    else None
                )
                self.emit("history_result", request_id, {
                    "archive": metadata,
                    "result": result,
                    "network_matches": network_matches,
                })
            elif kind == "export_result":
                from wds_optimizer.api import OptimizationResult
                export_format = payload.get("format")
                if export_format not in {"csv", "xlsx"}:
                    raise ProtocolError("Export format must be 'csv' or 'xlsx'.")
                archive_id = payload.get("archive_id")
                if archive_id is not None:
                    if not isinstance(archive_id, str) or not archive_id or len(archive_id) > 128:
                        raise ProtocolError("archive_id must be a valid history identifier.")
                    from wds_optimizer.persistence.desktop_archive import (
                        decode_snapshot_nonfinite_floats, validate_archive,
                    )
                    from wds_optimizer.persistence.snapshot import restore_experiment
                    archive = validate_archive(store.get_archive(archive_id))
                    # Reuse the same strict DTO restoration/validation used by history opening.
                    _build_desktop_result_dto_from_archive(archive)
                    snapshot = decode_snapshot_nonfinite_floats(archive["snapshot"])
                    exporter = SimpleNamespace(experiment=restore_experiment(snapshot))
                else:
                    with self._state_lock:
                        live_result = self._last_result
                    if live_result is None:
                        raise ProtocolError(
                            "No current live experiment is available to export. Run an optimization first."
                        )
                    exporter = live_result
                data = (
                    OptimizationResult.to_csv(exporter)
                    if export_format == "csv"
                    else OptimizationResult.to_excel(exporter)
                )
                destination = payload.get("path")
                overwrite_confirmed = payload.get("overwrite_confirmed")
                if not isinstance(overwrite_confirmed, bool):
                    raise ProtocolError("overwrite_confirmed must be a boolean from the native save dialog.")
                saved = _atomic_save_export(
                    data, destination, ".csv" if export_format == "csv" else ".xlsx",
                    overwrite_confirmed=overwrite_confirmed,
                )
                self.emit("result_exported", request_id, {
                    "format": export_format, "file_name": saved.name,
                    "archive_id": archive_id,
                })
            elif kind == "export_report":
                archive_id = payload.get("archive_id")
                if archive_id is not None:
                    if not isinstance(archive_id, str) or not archive_id or len(archive_id) > 128:
                        raise ProtocolError("archive_id must be a valid history identifier.")
                    from wds_optimizer.persistence.desktop_archive import (
                        decode_snapshot_nonfinite_floats, validate_archive,
                    )
                    archive = validate_archive(store.get_archive(archive_id))
                    # Enforce the same strict historical restoration checks as Results Analysis.
                    _build_desktop_result_dto_from_archive(archive)
                    snapshot = decode_snapshot_nonfinite_floats(archive["snapshot"])
                else:
                    with self._state_lock:
                        live_result = self._last_result
                    if live_result is None:
                        raise ProtocolError(
                            "No current live experiment is available to export. Run an optimization first."
                        )
                    try:
                        snapshot = json.loads(live_result.to_json(include_inputs=True).decode("utf-8"))
                    except Exception as exc:
                        raise ProtocolError(
                            f"Could not capture the live experiment and its input files: {exc}"
                        ) from exc
                data = _build_reproducibility_report_zip(snapshot)
                destination = payload.get("path")
                overwrite_confirmed = payload.get("overwrite_confirmed")
                if not isinstance(overwrite_confirmed, bool):
                    raise ProtocolError("overwrite_confirmed must be a boolean from the native save dialog.")
                saved = _atomic_save_export(
                    data, destination, ".zip",
                    overwrite_confirmed=overwrite_confirmed,
                )
                self.emit("report_exported", request_id, {
                    "file_name": saved.name, "archive_id": archive_id,
                })
            elif kind == "export_sensitivity_batch":
                from wds_optimizer.persistence.desktop_sensitivity_archive import (
                    SensitivityBatchArchiveStore,
                )
                from wds_optimizer.reporting.desktop_sensitivity import (
                    desktop_batch_report_csv, desktop_batch_report_markdown,
                )
                batch_id = payload.get("batch_id")
                if not isinstance(batch_id, str) or not batch_id or len(batch_id) > 128:
                    raise ProtocolError("batch_id must be a valid sensitivity history identifier.")
                export_format = payload.get("format")
                suffix_by_format = {"csv": ".csv", "markdown": ".md"}
                if export_format not in suffix_by_format:
                    raise ProtocolError("Sensitivity export format must be 'csv' or 'markdown'.")
                overwrite_confirmed = payload.get("overwrite_confirmed")
                if not isinstance(overwrite_confirmed, bool):
                    raise ProtocolError("overwrite_confirmed must be a boolean from the native save dialog.")
                sensitivity_store = SensitivityBatchArchiveStore(store.database_path)
                archive = sensitivity_store.get_batch(batch_id)
                total_points = archive.get("total_points")
                if type(total_points) is not int or not 1 <= total_points <= 10000:
                    raise ProtocolError("Stored sensitivity batch has an invalid point count.")
                points = []
                page_size = 500
                for offset in range(0, total_points, page_size):
                    page = sensitivity_store.list_points(
                        batch_id, limit=min(page_size, total_points - offset), offset=offset,
                    )
                    if not page:
                        raise ProtocolError("Sensitivity batch archive is incomplete; export was cancelled.")
                    points.extend(page)
                if len(points) != total_points:
                    raise ProtocolError("Sensitivity batch archive point count is inconsistent.")
                data = (
                    desktop_batch_report_csv(archive, points)
                    if export_format == "csv"
                    else desktop_batch_report_markdown(archive, points).encode("utf-8")
                )
                saved = _atomic_save_export(
                    data, payload.get("path"), suffix_by_format[export_format],
                    overwrite_confirmed=overwrite_confirmed,
                )
                self.emit("sensitivity_report_exported", request_id, {
                    "batch_id": batch_id, "format": export_format,
                    "file_name": saved.name, "point_count": total_points,
                })
            elif kind == "export_history_snapshot":
                from wds_optimizer.persistence.desktop_archive import (
                    portable_snapshot_from_archive, save_portable_snapshot,
                )
                archive = store.get_archive(payload.get("id"))
                destination = payload.get("path")
                if not isinstance(destination, str) or not destination.strip():
                    raise ProtocolError("A native snapshot export destination is required.")
                snapshot = portable_snapshot_from_archive(archive)
                saved = save_portable_snapshot(snapshot, destination, overwrite=False)
                self.emit("history_snapshot_exported", request_id, {
                    "archive_id": archive["id"], "file_name": saved.name,
                })
            elif kind == "import_history_snapshot":
                from wds_optimizer.persistence.desktop_archive import (
                    archive_from_portable_snapshot, load_portable_snapshot,
                )
                source = payload.get("path")
                if not isinstance(source, str) or not source.strip():
                    raise ProtocolError("A native snapshot import source is required.")
                snapshot = load_portable_snapshot(source)
                archive = archive_from_portable_snapshot(snapshot)
                # Reuse the authoritative Python restoration path before the
                # imported record is committed to local history.
                _build_desktop_result_dto_from_archive(archive)
                store.insert_archive(archive)
                metadata = {
                    key: archive.get(key) for key in (
                        "id", "name", "created_at", "status", "network_name",
                        "algorithms", "requested_run_count", "completed_run_count",
                        "best_algorithm", "best_run_index", "best_cost", "feasible",
                        "input_fingerprints",
                    )
                }
                metadata["has_snapshot"] = True
                self.emit("history_snapshot_imported", request_id, {
                    "archive": metadata, "file_name": Path(source).name,
                })
            elif kind == "rename_history_item":
                if payload.get("kind") == "sensitivity_batch":
                    from wds_optimizer.persistence.desktop_sensitivity_archive import (
                        SensitivityBatchArchiveStore,
                    )
                    SensitivityBatchArchiveStore(store.database_path).rename_batch(
                        payload.get("id"), payload.get("name")
                    )
                else:
                    store.rename_archive(payload.get("id"), payload.get("name"))
                self.emit("ack", request_id, {"history_item_renamed": True})
            elif kind == "delete_history_item":
                if payload.get("kind") == "sensitivity_batch":
                    from wds_optimizer.persistence.desktop_sensitivity_archive import (
                        SensitivityBatchArchiveStore,
                    )
                    SensitivityBatchArchiveStore(store.database_path).delete_batch(
                        payload.get("id")
                    )
                else:
                    store.delete_archive(payload.get("id"))
                self.emit("ack", request_id, {"history_item_deleted": True})
        except Exception as exc:
            self._error(request_id, "HISTORY_FAILED", str(exc))

    def _dispatch(self, message: dict) -> None:
        if "protocol_error" in message:
            self.emit("protocol_error", None, {"message": message["protocol_error"]})
            return
        request_id = message["request_id"]
        kind = message["type"]
        payload = message["payload"]

        if kind == "get_report_capability":
            try:
                import importlib.util
                available = importlib.util.find_spec("matplotlib") is not None
            except (ImportError, ValueError):
                available = False
            self.emit("report_capability", request_id, {
                "available": available,
                "install_command": "pip install wds-optimizer[report]",
            })
            return

        if kind in {
            "list_history", "get_history_item",
            "rename_history_item", "delete_history_item", "open_history_result",
            "export_history_snapshot", "import_history_snapshot", "export_result",
            "export_report", "list_sensitivity_batch_points",
            "export_sensitivity_batch",
        }:
            self._dispatch_history(request_id, kind, payload)
            return

        manager_actions = {
            "trust_registered_plugin", "refresh_registered_plugin",
            "revoke_registered_plugin", "remove_registered_plugin",
        }
        if kind in manager_actions:
            with self._state_lock:
                if self._active_request_id is not None:
                    self._error(request_id, "BUSY", "Algorithm Manager lifecycle actions are unavailable while optimization is running.")
                    return
            self._manager_plugin_action(request_id, kind, payload)
            return

        if kind in {"inspect_plugin_source", "register_inspected_plugin"}:
            with self._state_lock:
                if self._active_request_id is not None:
                    self._error(request_id, "BUSY", "Algorithm Manager source operations are unavailable while optimization is running.")
                    return
            if kind == "inspect_plugin_source":
                self._inspect_manager_plugin_source(request_id, payload)
            else:
                self._register_inspected_manager_plugin(request_id, payload)
            return

        if kind == "list_algorithm_manager":
            with self._state_lock:
                if self._active_request_id is not None:
                    self._error(request_id, "BUSY", "Cannot refresh Algorithm Manager while optimization is running.")
                    return
            try:
                self._algorithm_manager_catalog(request_id)
            except Exception as exc:
                self._error(request_id, "MANAGER_CATALOG_FAILED", str(exc))
            return

        if kind in {"list_sensitivity_parameters", "validate_sensitivity_plan"}:
            with self._state_lock:
                if self._active_request_id is not None:
                    self._error(
                        request_id, "BUSY",
                        "Sensitivity catalogue and plan validation are unavailable while a computational job is running.",
                    )
                    return
            try:
                from wds_optimizer.desktop_sensitivity import (
                    build_sensitivity_catalogue_payload,
                    validate_sensitivity_plan_payload,
                )
                if kind == "list_sensitivity_parameters":
                    response = build_sensitivity_catalogue_payload()
                    response["operation"] = "sensitivity_catalogue"
                else:
                    response = validate_sensitivity_plan_payload(payload)
                    response["operation"] = "sensitivity_plan_validation"
                self.emit("result", request_id, response)
            except ValueError as exc:
                code = (
                    "SENSITIVITY_CATALOG_FAILED"
                    if kind == "list_sensitivity_parameters"
                    else "INVALID_SENSITIVITY_PLAN"
                )
                self._error(request_id, code, str(exc))
            except Exception as exc:
                code = (
                    "SENSITIVITY_CATALOG_FAILED"
                    if kind == "list_sensitivity_parameters"
                    else "SENSITIVITY_VALIDATION_FAILED"
                )
                self._error(request_id, code, str(exc))
            return

        if kind == "start_sensitivity_batch":
            try:
                from wds_optimizer.desktop_sensitivity import validate_sensitivity_plan_payload
                validated = validate_sensitivity_plan_payload(payload)
                total_points = validated["total_points"]
                if total_points > 10_000:
                    raise ProtocolError("Sensitivity batch exceeds the 10,000-point desktop limit.")
                from wds_optimizer.desktop_sensitivity_job import SensitivityJobLifecycle
                lifecycle = SensitivityJobLifecycle(request_id, total_points)
            except (TypeError, ValueError, ProtocolError) as exc:
                self._error(request_id, "INVALID_SENSITIVITY_PLAN", str(exc))
                return
            with self._state_lock:
                if self._active_request_id is not None:
                    self._error(request_id, "BUSY", "Another computational job is active.")
                    return
                self._active_request_id = request_id
                self._cancel_event = threading.Event()
                self._sensitivity_job = lifecycle
                worker = threading.Thread(
                    target=self._run_sensitivity_batch,
                    args=(request_id, payload, validated, self._cancel_event, lifecycle),
                    name=f"wds-sensitivity-{request_id[:8]}",
                    daemon=True,
                )
                self._worker = worker
                self.emit("accepted", request_id, {
                    "operation": "start_sensitivity_batch",
                    "job_id": request_id,
                    "total_points": total_points,
                })
                worker.start()
            return

        if kind == "cancel_sensitivity_batch":
            target_job_id = payload.get("target_job_id")
            with self._state_lock:
                lifecycle = self._sensitivity_job
                cancel_event = self._cancel_event
                if (
                    lifecycle is not None
                    and lifecycle.job_id == target_job_id
                    and self._active_request_id == target_job_id
                    and cancel_event is not None
                ):
                    changed = lifecycle.request_cancel()
                    cancel_event.set()
                    self.emit("ack", request_id, {
                        "operation": "cancel_sensitivity_batch",
                        "job_id": target_job_id,
                        "cancel_requested": changed,
                    })
                else:
                    self._error(request_id, "NOT_RUNNING", "No matching active sensitivity batch.")
            return

        if kind == "list_algorithms":
            with self._state_lock:
                if self._active_request_id is not None:
                    self._error(request_id, "BUSY", "Cannot refresh algorithms while optimization is running.")
                    return
            try:
                self._algorithm_catalog(request_id)
            except Exception as exc:
                self._error(request_id, "CATALOG_FAILED", str(exc))
            return

        if kind == "cancel":
            with self._state_lock:
                if self._active_request_id == payload.get("target_request_id") and self._cancel_event:
                    self._cancel_event.set()
                    self.emit("ack", request_id, {"cancel_requested": True})
                else:
                    self._error(request_id, "NOT_RUNNING", "No matching active request.")
            return

        if kind == "shutdown":
            with self._state_lock:
                if self._sensitivity_job is not None:
                    self._sensitivity_job.request_cancel()
                if self._cancel_event:
                    self._cancel_event.set()
                self._stopping = True
            self.emit("ack", request_id, {"shutting_down": True})
            return

        if kind == "unload_network":
            with self._state_lock:
                optimization_active = self._active_request_id is not None
            if optimization_active:
                self._error(request_id, "BUSY", "Cannot unload the network while optimization is running.")
            else:
                self.emit("ack", request_id, {"network_unloaded": True})
                with self._state_lock:
                    self._loaded_network_path = None
                    self._loaded_network_digest = None
            return

        if kind == "load_network":
            with self._state_lock:
                optimization_active = self._active_request_id is not None
            if optimization_active:
                self._error(request_id, "BUSY", "Cannot replace the active network while optimization is running.")
                return
            try:
                self._load_network(request_id, payload)
            except Exception as exc:
                self._error(request_id, "LOAD_FAILED", str(exc))
            return

        with self._state_lock:
            if self._active_request_id is not None:
                self._error(request_id, "BUSY", "Another optimization request is active.")
                return
            self._last_result = None
            cancel_event = threading.Event()
            self._active_request_id = request_id
            self._cancel_event = cancel_event
            worker = threading.Thread(
                target=self._run_optimization,
                args=(request_id, payload, cancel_event),
                name=f"wds-run-{request_id[:8]}",
                daemon=True,
            )
            self._worker = worker
            self.emit("accepted", request_id, {"operation": "run_optimization"})
            worker.start()

    def _fatal_protocol_error(self, message: str) -> None:
        """Report a framing/decoding fault and stop accepting further IPC."""
        self.emit("protocol_error", None, {"message": str(message)[:MAX_ERROR_CHARS]})
        with self._state_lock:
            if self._sensitivity_job is not None:
                self._sensitivity_job.request_cancel()
            if self._cancel_event is not None:
                self._cancel_event.set()
            self._stopping = True

    def run(self) -> int:
        plugin_warnings = []
        try:
            plugin_warnings = _restore_desktop_plugins()
            for warning in plugin_warnings:
                print(f"[plugins] {warning}", file=sys.stderr, flush=True)
        except Exception as exc:
            plugin_warnings.append(f"Plugin registry restore error: {exc}")
            print(f"[plugins] registry restore error: {exc}", file=sys.stderr, flush=True)
        self.emit("ready", None, {
            "protocol_version": PROTOCOL_VERSION,
            "adapter": "wds_optimizer.desktop_adapter",
            "plugin_warnings": plugin_warnings,
        })
        # Read IPC on the main thread. A daemon thread blocked in Windows'
        # BufferedReader during interpreter finalization can race with stream
        # teardown and crash the child process on shutdown.
        while not self._stopping:
            raw = sys.stdin.buffer.readline(MAX_FRAME_BYTES + 1)
            if not raw:
                with self._state_lock:
                    if self._cancel_event:
                        self._cancel_event.set()
                self._stopping = True
                break
            if len(raw) > MAX_FRAME_BYTES + 1 or not raw.endswith(b"\n"):
                self._fatal_protocol_error(
                    "IPC frame exceeds the configured size limit or is not newline-terminated."
                )
                break
            try:
                message = decode_frame(raw[:-1])
            except ProtocolError as exc:
                self._fatal_protocol_error(str(exc))
                break
            self._dispatch(message)

        worker = self._worker
        if worker is not None:
            worker.join(timeout=8.0)
        return 0


def main() -> int:
    adapter = Adapter()
    try:
        return adapter.run()
    except Exception:
        traceback.print_exc(file=sys.stderr)
        return 10


if __name__ == "__main__":
    raise SystemExit(main())
