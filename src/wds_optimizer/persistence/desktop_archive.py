"""Transactional local archive storage for desktop experiment snapshots.

The snapshot remains the canonical scientific record. SQLite stores that
immutable JSON plus a small indexed metadata projection for history queries.
Only the Python standard library is required.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ARCHIVE_SCHEMA_VERSION = 1
DATABASE_SCHEMA_VERSION = 4
MAX_ARCHIVE_JSON_BYTES = 64 * 1024 * 1024
MAX_NAME_CHARS = 256
MAX_QUERY_CHARS = 256
MAX_PAGE_SIZE = 500
_NONFINITE_MARKER_KEY = "__wds_optimizer_nonfinite_float_v1__"
_SNAPSHOT_ENCODING_KEY = "__wds_optimizer_snapshot_encoding__"
_SNAPSHOT_ENCODING = "tagged-nonfinite-v1"
_VALID_STATUSES = {"completed", "partial", "cancelled", "failed"}


class DesktopArchiveError(ValueError):
    """Invalid, unsupported, or unreadable desktop archive."""


def _json_bytes(value: Any, label: str) -> bytes:
    try:
        encoded = json.dumps(
            value, ensure_ascii=False, allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, OverflowError) as exc:
        raise DesktopArchiveError(f"{label} is not valid finite JSON: {exc}") from exc
    if len(encoded) > MAX_ARCHIVE_JSON_BYTES:
        raise DesktopArchiveError(
            f"{label} exceeds the {MAX_ARCHIVE_JSON_BYTES}-byte archive limit."
        )
    return encoded


def _required_text(value: Any, label: str, limit: int = 4096) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise DesktopArchiveError(f"{label} must be a non-empty string of at most {limit} characters.")
    return value


def _nonnegative_int(value: Any, label: str) -> int:
    if type(value) is not int or value < 0:
        raise DesktopArchiveError(f"{label} must be a non-negative integer.")
    return value


def validate_archive(archive: Any) -> dict:
    """Validate and normalize the versioned desktop archive envelope."""
    if not isinstance(archive, dict):
        raise DesktopArchiveError("Archive must be a JSON object.")
    if type(archive.get("archive_schema_version")) is not int:
        raise DesktopArchiveError("Archive schema version is missing or invalid.")
    if archive["archive_schema_version"] != ARCHIVE_SCHEMA_VERSION:
        raise DesktopArchiveError(
            f"Unsupported desktop archive schema version: {archive['archive_schema_version']}."
        )

    archive_id = _required_text(archive.get("id"), "Archive ID", 128)
    name = _required_text(archive.get("name"), "Archive name", MAX_NAME_CHARS)
    created_at = _required_text(archive.get("created_at"), "Creation timestamp", 64)
    status = archive.get("status")
    if not isinstance(status, str) or status not in _VALID_STATUSES:
        raise DesktopArchiveError(f"Unsupported archive status: {status!r}.")
    network_name = _required_text(archive.get("network_name"), "Network name", 512)

    algorithms = archive.get("algorithms")
    if (not isinstance(algorithms, list) or not algorithms
            or len(algorithms) > 50
            or any(not isinstance(item, str) or not item or len(item) > 128 for item in algorithms)
            or len(set(algorithms)) != len(algorithms)):
        raise DesktopArchiveError("Archive algorithms must be a non-empty array of at most 50 valid IDs.")

    requested = _nonnegative_int(archive.get("requested_run_count"), "Requested run count")
    completed = _nonnegative_int(archive.get("completed_run_count"), "Completed run count")
    if completed > requested:
        raise DesktopArchiveError("Completed run count cannot exceed requested run count.")

    best_algorithm = archive.get("best_algorithm")
    if best_algorithm is not None and (
        not isinstance(best_algorithm, str) or not best_algorithm or len(best_algorithm) > 128
    ):
        raise DesktopArchiveError("Best algorithm must be null or a valid algorithm ID.")
    best_run_index = archive.get("best_run_index")
    if best_run_index is not None and (type(best_run_index) is not int or best_run_index < 0):
        raise DesktopArchiveError("Best run index must be null or a non-negative integer.")
    best_cost = archive.get("best_cost")
    if best_cost is not None and (
        isinstance(best_cost, bool) or not isinstance(best_cost, (int, float))
        or not math.isfinite(float(best_cost))
    ):
        raise DesktopArchiveError("Best cost must be null or a finite number.")
    feasible = archive.get("feasible")
    if feasible is not None and not isinstance(feasible, bool):
        raise DesktopArchiveError("Feasibility must be null or a boolean.")

    fingerprints = archive.get("input_fingerprints")
    if not isinstance(fingerprints, dict) or set(fingerprints) - {"inp", "diameter", "cost"}:
        raise DesktopArchiveError("Input fingerprints must be an object with inp, diameter, and cost keys.")
    normalized_fingerprints = {}
    for key in ("inp", "diameter", "cost"):
        digest = fingerprints.get(key)
        if digest is not None and (
            not isinstance(digest, str) or len(digest) != 64
            or any(ch not in "0123456789abcdef" for ch in digest.lower())
        ):
            raise DesktopArchiveError(f"Input fingerprint {key!r} must be null or a SHA-256 hex digest.")
        normalized_fingerprints[key] = digest.lower() if digest else None

    failure = archive.get("failure")
    if failure is not None:
        if status not in {"failed", "cancelled"} or not isinstance(failure, dict):
            raise DesktopArchiveError("Failure details are only valid for failed or cancelled archives.")
        diagnostic = failure.get("diagnostic")
        if not isinstance(diagnostic, str) or not diagnostic.strip() or len(diagnostic) > 4000:
            raise DesktopArchiveError("Failure diagnostic must contain 1–4000 characters.")
        configuration = failure.get("configuration", {})
        if not isinstance(configuration, dict):
            raise DesktopArchiveError("Failure configuration must be an object.")
        _json_bytes(configuration, "Failure configuration")
        failure = {"diagnostic": diagnostic, "configuration": configuration}
    elif status in {"failed", "cancelled"} and archive.get("snapshot") is None:
        failure = None

    snapshot = archive.get("snapshot")
    if snapshot is None:
        if status not in {"failed", "cancelled"}:
            raise DesktopArchiveError(
                "A result-bearing archive must include its Python snapshot."
            )
    elif not isinstance(snapshot, dict) or not isinstance(snapshot.get("version"), str):
        raise DesktopArchiveError("Archive snapshot is missing its supported Python snapshot version.")
    else:
        _json_bytes(snapshot, "Snapshot")

    normalized = dict(archive)
    normalized.update({
        "id": archive_id,
        "name": name,
        "created_at": created_at,
        "status": status,
        "network_name": network_name,
        "algorithms": list(algorithms),
        "requested_run_count": requested,
        "completed_run_count": completed,
        "best_algorithm": best_algorithm,
        "best_run_index": best_run_index,
        "best_cost": float(best_cost) if best_cost is not None else None,
        "feasible": feasible,
        "input_fingerprints": normalized_fingerprints,
        "snapshot": snapshot,
    })
    if failure is not None:
        normalized["failure"] = failure
    return normalized



def _encode_snapshot_nonfinite_floats(value: Any) -> dict:
    """Encode IEEE-754 non-finite values as explicit, reversible JSON tags."""
    if not isinstance(value, dict):
        raise DesktopArchiveError("Python experiment snapshot root must be an object.")
    if _SNAPSHOT_ENCODING_KEY in value:
        raise DesktopArchiveError("Python experiment snapshot uses a reserved archive metadata key.")

    def encode(item: Any) -> Any:
        if isinstance(item, float) and not math.isfinite(item):
            if math.isnan(item):
                token = "nan"
            elif item > 0:
                token = "positive_infinity"
            else:
                token = "negative_infinity"
            return {_NONFINITE_MARKER_KEY: token}
        if isinstance(item, dict):
            if _NONFINITE_MARKER_KEY in item:
                raise DesktopArchiveError(
                    "Python experiment snapshot uses a reserved non-finite encoding key."
                )
            return {key: encode(child) for key, child in item.items()}
        if isinstance(item, list):
            return [encode(child) for child in item]
        if isinstance(item, tuple):
            return [encode(child) for child in item]
        return item

    normalized = encode(value)
    normalized[_SNAPSHOT_ENCODING_KEY] = _SNAPSHOT_ENCODING
    return normalized


def decode_snapshot_nonfinite_floats(snapshot: Any) -> Any:
    """Reverse the archive's tagged IEEE-754 values when restoring a snapshot."""
    if not isinstance(snapshot, dict):
        raise DesktopArchiveError("Archived Python snapshot must be an object.")
    encoding = snapshot.get(_SNAPSHOT_ENCODING_KEY)
    if encoding is None:
        return snapshot
    if encoding != _SNAPSHOT_ENCODING:
        raise DesktopArchiveError(f"Unsupported snapshot numeric encoding: {encoding!r}.")

    tokens = {
        "nan": float("nan"),
        "positive_infinity": float("inf"),
        "negative_infinity": float("-inf"),
    }

    def decode(item: Any) -> Any:
        if isinstance(item, dict):
            if _NONFINITE_MARKER_KEY in item:
                if set(item) != {_NONFINITE_MARKER_KEY}:
                    raise DesktopArchiveError("Malformed non-finite snapshot number tag.")
                token = item[_NONFINITE_MARKER_KEY]
                if not isinstance(token, str) or token not in tokens:
                    raise DesktopArchiveError("Unknown non-finite snapshot number tag.")
                return tokens[token]
            return {key: decode(child) for key, child in item.items()}
        if isinstance(item, list):
            return [decode(child) for child in item]
        return item

    result = {
        key: decode(value)
        for key, value in snapshot.items()
        if key != _SNAPSHOT_ENCODING_KEY
    }
    return result


def build_archive_from_optimization_result(result: Any, result_dto: dict) -> dict:
    """Capture a completed/cancelled OptimizationResult without rebuilding science in the UI."""
    request = result.request
    experiment = result.experiment
    snapshot_bytes = result.to_json(include_inputs=True)
    try:
        snapshot = json.loads(snapshot_bytes.decode("utf-8"))
    except (AttributeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DesktopArchiveError(f"Python produced an invalid experiment snapshot: {exc}") from exc

    snapshot = _encode_snapshot_nonfinite_floats(snapshot)
    if "__wds_optimizer_desktop_metadata_v1__" in snapshot:
        raise DesktopArchiveError("Python experiment snapshot uses a reserved desktop metadata key.")
    elapsed = getattr(result, "elapsed_seconds", None)
    snapshot["__wds_optimizer_desktop_metadata_v1__"] = {
        "elapsed_seconds": (
            float(elapsed) if isinstance(elapsed, (int, float))
            and not isinstance(elapsed, bool) and math.isfinite(float(elapsed))
            else None
        ),
    }

    input_paths = {
        "inp": str(request.inp_path),
        "diameter": str(request.d_path),
        "cost": str(request.cost_path),
    }
    fingerprints = {}
    for key, raw_path in input_paths.items():
        try:
            fingerprints[key] = hashlib.sha256(Path(raw_path).read_bytes()).hexdigest()
        except OSError:
            fingerprints[key] = None

    run_records = [
        record
        for records in experiment.runs.values()
        for record in records
    ]
    statuses = [str(record.status) for record in run_records]
    if bool(getattr(experiment, "cancelled", False)):
        status = "cancelled"
    elif not statuses or all(item == "Failed" for item in statuses):
        status = "failed"
    elif any(item in {"Partial", "NotStarted"} for item in statuses):
        status = "partial"
    else:
        status = "completed"

    best_cost = result.best_score
    if isinstance(best_cost, bool) or not isinstance(best_cost, (int, float)) or not math.isfinite(float(best_cost)):
        best_cost = None

    algorithms = [str(item) for item in experiment.algorithms]
    network_name = Path(input_paths["inp"]).stem or "network"
    try:
        from wds_optimizer.history import auto_name
        name = auto_name(
            algorithms=algorithms, inp_path=input_paths["inp"],
            ns=int(experiment.NS), seed=int(experiment.experiment_seed),
        )
    except Exception:
        name = f"{'+'.join(algorithms)} / {network_name} / seed={experiment.experiment_seed}"

    timestamp = result_dto.get("experiment", {}).get("timestamp")
    if not isinstance(timestamp, str) or not timestamp:
        timestamp = experiment.timestamp.isoformat()
    # The archive's experiment timestamp is authoritative for the restored DTO.
    snapshot["timestamp"] = timestamp

    return validate_archive({
        "archive_schema_version": ARCHIVE_SCHEMA_VERSION,
        "id": str(experiment.experiment_id),
        "name": name,
        "created_at": timestamp,
        "status": status,
        "network_name": network_name,
        "algorithms": algorithms,
        "requested_run_count": int(experiment.number_of_runs) * len(algorithms),
        "completed_run_count": sum(item != "NotStarted" for item in statuses),
        "best_algorithm": str(result.best_algo) if result.best_algo else None,
        "best_run_index": int(result.best_run_index) if result.best_run_index is not None else None,
        "best_cost": best_cost,
        "feasible": bool(result.best_feasible) if result.best_algo else None,
        "input_fingerprints": fingerprints,
        "source_inputs": input_paths,
        "snapshot": snapshot,
    })



def build_failure_archive_from_request(
    request: Any, *, diagnostic: str, status: str = "failed",
) -> dict:
    """Create metadata-only history for an execution that produced no result."""
    import uuid
    from datetime import datetime, timezone

    if status not in {"failed", "cancelled"}:
        raise DesktopArchiveError("Failure archive status must be failed or cancelled.")
    message = str(diagnostic).strip()[:4000]
    if not message:
        message = "Optimization failed without a diagnostic message."

    input_paths = {
        "inp": str(request.inp_path),
        "diameter": str(request.d_path),
        "cost": str(request.cost_path),
    }
    fingerprints = {}
    for key, raw_path in input_paths.items():
        try:
            fingerprints[key] = hashlib.sha256(Path(raw_path).read_bytes()).hexdigest()
        except OSError:
            fingerprints[key] = None

    algorithms = [str(item) for item in request.algorithms]
    network_name = Path(input_paths["inp"]).stem or "network"
    timestamp = datetime.now(timezone.utc).isoformat()
    seed = int(request.seed)
    name = f"{status.title()} — {'+'.join(algorithms)} / {network_name} / seed={seed}"[:MAX_NAME_CHARS]
    configuration = {
        "input_paths": input_paths,
        "diam_unit": str(request.diam_unit),
        "algorithms": algorithms,
        "runs_per_algorithm": int(request.n_runs),
        "requested_run_count": int(request.n_runs) * len(algorithms),
        "seed": seed,
        "population_size": int(request.ns),
        "max_generations": int(request.max_gen),
        "constraints": request.constraints,
        "fixed_pipe_indices": list(request.fixed_pipes)
            if not isinstance(request.fixed_pipes, str) else request.fixed_pipes,
        "constraint_policy": str(request.constraint_policy),
        "algorithm_params": request.algorithm_params or {},
    }
    return validate_archive({
        "archive_schema_version": ARCHIVE_SCHEMA_VERSION,
        "id": str(uuid.uuid4()),
        "name": name,
        "created_at": timestamp,
        "status": status,
        "network_name": network_name,
        "algorithms": algorithms,
        "requested_run_count": int(request.n_runs) * len(algorithms),
        "completed_run_count": 0,
        "best_algorithm": None,
        "best_run_index": None,
        "best_cost": None,
        "feasible": None,
        "input_fingerprints": fingerprints,
        "snapshot": None,
        "failure": {"diagnostic": message, "configuration": configuration},
    })


def save_portable_snapshot(
    snapshot: dict, destination: str | Path, *, overwrite: bool = False,
) -> Path:
    """Atomically save a validated snapshot; existing files require explicit overwrite."""
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("version"), str):
        raise DesktopArchiveError("Portable snapshot has no supported version field.")
    encoded = _json_bytes(snapshot, "Portable snapshot")
    target = Path(destination).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=f".{target.name}.", suffix=".tmp",
            dir=target.parent, delete=False,
        ) as stream:
            temporary_path = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temporary_path, target)
            temporary_path = None
        else:
            # Hard-link creation is atomic and fails if the destination exists.
            # The temporary file is in the same directory/filesystem.
            os.link(temporary_path, target)
            temporary_path.unlink()
            temporary_path = None
        return target
    except FileExistsError as exc:
        raise DesktopArchiveError(
            "Could not atomically save snapshot: destination already exists; "
            "choose a different filename. The existing file was not changed."
        ) from exc
    except OSError as exc:
        raise DesktopArchiveError(f"Could not atomically save snapshot: {exc}") from exc
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass


def load_portable_snapshot(source: str | Path) -> dict:
    """Read and validate a bounded portable Python snapshot."""
    path = Path(source).expanduser()
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise DesktopArchiveError(f"Could not read snapshot: {exc}") from exc
    if len(raw) > MAX_ARCHIVE_JSON_BYTES:
        raise DesktopArchiveError("Portable snapshot exceeds the archive size limit.")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DesktopArchiveError(f"Portable snapshot is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(value, dict) or not isinstance(value.get("version"), str):
        raise DesktopArchiveError("Portable snapshot has no supported version field.")
    _json_bytes(value, "Portable snapshot")
    return value



def portable_snapshot_from_archive(archive: dict) -> dict:
    """Return a Python snapshot carrying the desktop archive provenance envelope."""
    item = validate_archive(archive)
    if item["snapshot"] is None:
        raise DesktopArchiveError("This history entry has no result snapshot to export.")
    snapshot = dict(item["snapshot"])
    metadata_key = "__wds_optimizer_desktop_metadata_v1__"
    metadata = snapshot.get(metadata_key, {})
    if not isinstance(metadata, dict):
        raise DesktopArchiveError("Snapshot desktop metadata is malformed.")
    archive_fields = (
        "archive_schema_version", "id", "name", "created_at", "status",
        "network_name", "algorithms", "requested_run_count",
        "completed_run_count", "best_algorithm", "best_run_index",
        "best_cost", "feasible", "input_fingerprints",
    )
    metadata = dict(metadata)
    metadata["archive"] = {key: item[key] for key in archive_fields}
    snapshot[metadata_key] = metadata
    _json_bytes(snapshot, "Portable snapshot")
    return snapshot


def archive_from_portable_snapshot(snapshot: Any) -> dict:
    """Validate a portable snapshot and reconstruct its local archive metadata."""
    if not isinstance(snapshot, dict) or snapshot.get("version") not in {"0.3.0", "0.4.0"}:
        version = snapshot.get("version") if isinstance(snapshot, dict) else None
        raise DesktopArchiveError(f"Unsupported portable snapshot version: {version!r}.")
    _json_bytes(snapshot, "Portable snapshot")

    metadata_key = "__wds_optimizer_desktop_metadata_v1__"
    desktop_metadata = snapshot.get(metadata_key, {})
    if not isinstance(desktop_metadata, dict):
        raise DesktopArchiveError("Snapshot desktop metadata is malformed.")
    archived_metadata = desktop_metadata.get("archive")
    if archived_metadata is not None:
        if not isinstance(archived_metadata, dict):
            raise DesktopArchiveError("Portable archive provenance metadata is malformed.")
        fields = (
            "archive_schema_version", "id", "name", "created_at", "status",
            "network_name", "algorithms", "requested_run_count",
            "completed_run_count", "best_algorithm", "best_run_index",
            "best_cost", "feasible", "input_fingerprints",
        )
        archive = {key: archived_metadata.get(key) for key in fields}
        archive["snapshot"] = snapshot
        item = validate_archive(archive)
        experiment_metadata = snapshot.get("experiment")
        if not isinstance(experiment_metadata, dict):
            raise DesktopArchiveError("Portable snapshot has no valid experiment metadata.")
        if item["id"] != str(experiment_metadata.get("experiment_id", "")):
            raise DesktopArchiveError("Portable snapshot ID does not match its provenance metadata.")
        if item["algorithms"] != experiment_metadata.get("algorithms"):
            raise DesktopArchiveError("Portable snapshot algorithms do not match its provenance metadata.")
        best = snapshot.get("best")
        if not isinstance(best, dict) or (
            best.get("algorithm") != item["best_algorithm"]
            or best.get("run_index") != item["best_run_index"]
        ):
            raise DesktopArchiveError("Portable snapshot best-run identity does not match its provenance metadata.")
        if snapshot.get("timestamp") != item["created_at"]:
            raise DesktopArchiveError("Portable snapshot timestamp does not match its provenance metadata.")
        return item

    experiment = snapshot.get("experiment")
    best = snapshot.get("best")
    if not isinstance(experiment, dict) or not isinstance(best, dict):
        raise DesktopArchiveError("Portable snapshot is missing experiment or best-run metadata.")
    experiment_id = experiment.get("experiment_id")
    algorithms = experiment.get("algorithms")
    timestamp = snapshot.get("timestamp")
    runs = experiment.get("runs")
    if (not isinstance(experiment_id, str) or not experiment_id
            or not isinstance(algorithms, list) or not algorithms
            or not isinstance(timestamp, str) or not timestamp
            or not isinstance(runs, dict)):
        raise DesktopArchiveError("Portable snapshot contains invalid experiment metadata.")

    records = [record for group in runs.values() if isinstance(group, list)
               for record in group if isinstance(record, dict)]
    statuses = [record.get("status") for record in records]
    if bool(experiment.get("cancelled", False)):
        status = "cancelled"
    elif not statuses or all(value == "Failed" for value in statuses):
        status = "failed"
    elif any(value in {"Partial", "NotStarted"} for value in statuses):
        status = "partial"
    else:
        status = "completed"

    best_algorithm = best.get("algorithm")
    best_run_index = best.get("run_index")
    best_record = next((
        record for record in records
        if record.get("algorithm") == best_algorithm
        and record.get("run_index") == best_run_index
    ), {})
    best_cost = best_record.get("score")
    if (isinstance(best_cost, bool) or not isinstance(best_cost, (int, float))
            or not math.isfinite(float(best_cost))):
        best_cost = None

    inputs = snapshot.get("inputs", {})
    if not isinstance(inputs, dict):
        inputs = {}
    fingerprints = {}
    for key, input_key in (("inp", "inp"), ("diameter", "D_txt"), ("cost", "cost_txt")):
        content = inputs.get(input_key)
        fingerprints[key] = (
            hashlib.sha256(content.encode("utf-8")).hexdigest()
            if isinstance(content, str) else None
        )

    problem = snapshot.get("problem", {})
    network_name = (
        problem.get("network_name") if isinstance(problem, dict) else None
    ) or "Imported network"
    requested = experiment.get("number_of_runs", 0)
    if type(requested) is not int or requested < 0:
        raise DesktopArchiveError("Portable snapshot has an invalid requested run count.")
    requested *= len(algorithms)
    completed = sum(value != "NotStarted" for value in statuses)
    archive = {
        "archive_schema_version": ARCHIVE_SCHEMA_VERSION,
        "id": experiment_id,
        "name": f"Imported experiment — {network_name}"[:MAX_NAME_CHARS],
        "created_at": timestamp,
        "status": status,
        "network_name": network_name,
        "algorithms": algorithms,
        "requested_run_count": requested,
        "completed_run_count": min(completed, requested),
        "best_algorithm": best_algorithm,
        "best_run_index": best_run_index,
        "best_cost": best_cost,
        "feasible": best_record.get("feasible") if isinstance(best_record.get("feasible"), bool) else None,
        "input_fingerprints": fingerprints,
        "snapshot": snapshot,
    }
    return validate_archive(archive)


def default_archive_database_path(data_dir: str | Path | None = None) -> Path:
    """Resolve the desktop database beneath the Tauri-provided app-data root."""
    root = data_dir if data_dir is not None else os.environ.get("WDS_DESKTOP_DATA_DIR")
    if root is None or not str(root).strip():
        raise DesktopArchiveError(
            "WDS_DESKTOP_DATA_DIR is not configured by the desktop host."
        )
    return Path(root).expanduser().resolve() / "history" / "desktop-history.sqlite3"


class DesktopArchiveStore:
    """Small SQLite-backed archive catalog with transactional mutations."""

    def __init__(self, database_path: str | Path):
        self.database_path = Path(database_path).expanduser().resolve()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            str(self.database_path), timeout=10.0, isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS app_metadata ("
                    "key TEXT PRIMARY KEY, value TEXT NOT NULL)"
                )
                row = connection.execute(
                    "SELECT value FROM app_metadata WHERE key = 'schema_version'"
                ).fetchone()
                try:
                    current = int(row["value"]) if row else 0
                except (TypeError, ValueError) as exc:
                    raise DesktopArchiveError("Archive database schema version is corrupt.") from exc
                if current > DATABASE_SCHEMA_VERSION:
                    raise DesktopArchiveError(
                        f"Archive database schema {current} is newer than supported "
                        f"schema {DATABASE_SCHEMA_VERSION}."
                    )
                if current < 1:
                    connection.execute(
                        """CREATE TABLE IF NOT EXISTS experiments (
                            id TEXT PRIMARY KEY,
                            name TEXT NOT NULL,
                            created_at TEXT NOT NULL,
                            status TEXT NOT NULL,
                            network_name TEXT NOT NULL,
                            algorithms_json TEXT NOT NULL,
                            requested_run_count INTEGER NOT NULL,
                            completed_run_count INTEGER NOT NULL,
                            best_algorithm TEXT,
                            best_run_index INTEGER,
                            best_cost REAL,
                            feasible INTEGER,
                            archive_schema_version INTEGER NOT NULL,
                            snapshot_json TEXT NOT NULL,
                            input_fingerprints_json TEXT NOT NULL
                        )"""
                    )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_experiments_created "
                        "ON experiments(created_at DESC, id)"
                    )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_experiments_status "
                        "ON experiments(status, created_at DESC)"
                    )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_experiments_network "
                        "ON experiments(network_name, created_at DESC)"
                    )
                    connection.execute(
                        "INSERT INTO app_metadata(key, value) VALUES('schema_version', '1') "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
                    )
                    current = 1
                if current < 2:
                    columns = {
                        row["name"] for row in connection.execute(
                            "PRAGMA table_info(experiments)"
                        ).fetchall()
                    }
                    if "failure_json" not in columns:
                        connection.execute(
                            "ALTER TABLE experiments ADD COLUMN failure_json TEXT NOT NULL DEFAULT 'null'"
                        )
                    connection.execute(
                        "INSERT INTO app_metadata(key, value) VALUES('schema_version', '2') "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
                    )
                    current = 2
                if current < 3:
                    connection.execute(
                        """CREATE TABLE IF NOT EXISTS sensitivity_batches (
                            id TEXT PRIMARY KEY,
                            name TEXT NOT NULL,
                            created_at TEXT NOT NULL,
                            status TEXT NOT NULL,
                            network_name TEXT NOT NULL,
                            points_done INTEGER NOT NULL,
                            total_points INTEGER NOT NULL,
                            n_runs INTEGER NOT NULL,
                            elapsed_seconds REAL NOT NULL,
                            input_fingerprints_json TEXT NOT NULL,
                            manifest_json TEXT NOT NULL,
                            batch_schema_version INTEGER NOT NULL
                        )"""
                    )
                    connection.execute(
                        """CREATE TABLE IF NOT EXISTS sensitivity_batch_points (
                            id TEXT PRIMARY KEY,
                            batch_id TEXT NOT NULL,
                            point_index INTEGER NOT NULL,
                            row_id TEXT NOT NULL,
                            parameter TEXT NOT NULL,
                            algorithm TEXT NOT NULL,
                            value_json TEXT NOT NULL,
                            status TEXT NOT NULL,
                            best_score_json TEXT NOT NULL,
                            mean_score_json TEXT NOT NULL,
                            std_score_json TEXT NOT NULL,
                            feasible_pct_json TEXT NOT NULL,
                            elapsed_seconds REAL,
                            error TEXT NOT NULL,
                            optimization_archive_id TEXT,
                            UNIQUE(batch_id, point_index),
                            FOREIGN KEY(batch_id) REFERENCES sensitivity_batches(id)
                        )"""
                    )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_sensitivity_batches_created "
                        "ON sensitivity_batches(created_at DESC, id)"
                    )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_sensitivity_batches_status "
                        "ON sensitivity_batches(status, created_at DESC)"
                    )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_sensitivity_points_batch "
                        "ON sensitivity_batch_points(batch_id, point_index)"
                    )
                    connection.execute(
                        "INSERT INTO app_metadata(key, value) VALUES('schema_version', '3') "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
                    )
                if current < 4:
                    connection.execute(
                        "ALTER TABLE sensitivity_batch_points "
                        "ADD COLUMN diagnostics_json TEXT NOT NULL DEFAULT '{}'"
                    )
                    connection.execute(
                        "INSERT INTO app_metadata(key, value) VALUES('schema_version', '4') "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
                    )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise

    def insert_archive(self, archive: dict) -> None:
        """Insert a new immutable experiment; duplicate IDs are rejected."""
        item = validate_archive(archive)
        snapshot_json = _json_bytes(item["snapshot"], "Snapshot").decode("utf-8")
        algorithms_json = _json_bytes(item["algorithms"], "Algorithms").decode("utf-8")
        fingerprints_json = _json_bytes(
            item["input_fingerprints"], "Input fingerprints"
        ).decode("utf-8")
        failure_json = _json_bytes(item.get("failure"), "Failure details").decode("utf-8")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    """INSERT INTO experiments (
                        id, name, created_at, status, network_name, algorithms_json,
                        requested_run_count, completed_run_count, best_algorithm,
                        best_run_index, best_cost, feasible, archive_schema_version,
                        snapshot_json, input_fingerprints_json, failure_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        item["id"], item["name"], item["created_at"], item["status"],
                        item["network_name"], algorithms_json,
                        item["requested_run_count"], item["completed_run_count"],
                        item["best_algorithm"], item["best_run_index"], item["best_cost"],
                        None if item["feasible"] is None else int(item["feasible"]),
                        item["archive_schema_version"], snapshot_json, fingerprints_json,
                        failure_json,
                    ),
                )
                connection.execute("COMMIT")
            except sqlite3.IntegrityError as exc:
                connection.execute("ROLLBACK")
                if "UNIQUE constraint failed: experiments.id" in str(exc):
                    raise DesktopArchiveError(f"Archive {item['id']!r} already exists.") from exc
                raise DesktopArchiveError(f"Archive could not be stored: {exc}") from exc
            except Exception:
                connection.execute("ROLLBACK")
                raise

    def list_archives(
        self, *, query: str = "", status: str | None = None,
        limit: int = 100, offset: int = 0,
    ) -> list[dict]:
        """Return metadata only; large snapshot JSON is fetched separately."""
        if not isinstance(query, str) or len(query) > MAX_QUERY_CHARS:
            raise DesktopArchiveError("History search text is too long.")
        if status is not None and (
            not isinstance(status, str) or status not in _VALID_STATUSES
        ):
            raise DesktopArchiveError(f"Unsupported history status: {status!r}.")
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
            raise DesktopArchiveError(f"History page size must be between 1 and {MAX_PAGE_SIZE}.")
        if type(offset) is not int or offset < 0:
            raise DesktopArchiveError("History offset must be a non-negative integer.")

        clauses, params = [], []
        if query.strip():
            pattern = f"%{query.strip()}%"
            clauses.append("(name LIKE ? OR network_name LIKE ? OR algorithms_json LIKE ?)")
            params.extend((pattern, pattern, pattern))
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        sql = (
            "SELECT id, name, created_at, status, network_name, algorithms_json, "
            "requested_run_count, completed_run_count, best_algorithm, best_run_index, "
            "best_cost, feasible, archive_schema_version, input_fingerprints_json "
            "FROM experiments" + where +
            " ORDER BY created_at DESC, id LIMIT ? OFFSET ?"
        )
        params.extend((limit, offset))
        with self._connection() as connection:
            rows = connection.execute(sql, params).fetchall()
        result = []
        for row in rows:
            try:
                result.append({
                    "id": row["id"], "name": row["name"],
                    "created_at": row["created_at"], "status": row["status"],
                    "network_name": row["network_name"],
                    "algorithms": json.loads(row["algorithms_json"]),
                    "requested_run_count": row["requested_run_count"],
                    "completed_run_count": row["completed_run_count"],
                    "best_algorithm": row["best_algorithm"],
                    "best_run_index": row["best_run_index"],
                    "best_cost": row["best_cost"],
                    "feasible": None if row["feasible"] is None else bool(row["feasible"]),
                    "archive_schema_version": row["archive_schema_version"],
                    "input_fingerprints": json.loads(row["input_fingerprints_json"]),
                })
            except (TypeError, json.JSONDecodeError) as exc:
                raise DesktopArchiveError(
                    f"History metadata for archive {row['id']!r} is corrupt."
                ) from exc
        return result

    def get_archive(self, archive_id: str) -> dict:
        archive_id = _required_text(archive_id, "Archive ID", 128)
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM experiments WHERE id = ?", (archive_id,)
            ).fetchone()
        if row is None:
            raise DesktopArchiveError(f"Archive {archive_id!r} was not found.")
        try:
            archive = {
                "archive_schema_version": row["archive_schema_version"],
                "id": row["id"], "name": row["name"],
                "created_at": row["created_at"], "status": row["status"],
                "network_name": row["network_name"],
                "algorithms": json.loads(row["algorithms_json"]),
                "requested_run_count": row["requested_run_count"],
                "completed_run_count": row["completed_run_count"],
                "best_algorithm": row["best_algorithm"],
                "best_run_index": row["best_run_index"],
                "best_cost": row["best_cost"],
                "feasible": None if row["feasible"] is None else bool(row["feasible"]),
                "input_fingerprints": json.loads(row["input_fingerprints_json"]),
                "snapshot": json.loads(row["snapshot_json"]),
            }
            failure = json.loads(row["failure_json"])
            if failure is not None:
                archive["failure"] = failure
        except (TypeError, json.JSONDecodeError) as exc:
            raise DesktopArchiveError(
                f"Stored archive {archive_id!r} is corrupt and cannot be opened."
            ) from exc
        return validate_archive(archive)

    def rename_archive(self, archive_id: str, name: str) -> None:
        archive_id = _required_text(archive_id, "Archive ID", 128)
        name = _required_text(name, "Archive name", MAX_NAME_CHARS)
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE experiments SET name = ? WHERE id = ?", (name, archive_id)
            )
        if cursor.rowcount == 0:
            raise DesktopArchiveError(f"Archive {archive_id!r} was not found.")

    def delete_archive(self, archive_id: str) -> None:
        archive_id = _required_text(archive_id, "Archive ID", 128)
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM experiments WHERE id = ?", (archive_id,)
            )
        if cursor.rowcount == 0:
            raise DesktopArchiveError(f"Archive {archive_id!r} was not found.")
