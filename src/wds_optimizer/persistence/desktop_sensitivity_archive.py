"""Durable SQLite persistence for desktop sensitivity batches.

Sensitivity batches are separate artifacts from optimization snapshots. This
module stores one bounded manifest and a flat, indexed summary per planned
point; it never serializes nested ExperimentResult objects.
"""
from __future__ import annotations

import json
import math
import sqlite3
from typing import Any

from .desktop_archive import (
    DesktopArchiveError,
    DesktopArchiveStore,
    MAX_NAME_CHARS,
    MAX_PAGE_SIZE,
    _required_text,
)

SENSITIVITY_BATCH_SCHEMA_VERSION = 1
MAX_SENSITIVITY_POINTS = 10_000
MAX_MANIFEST_JSON_BYTES = 4 * 1024 * 1024
MAX_BATCH_JSON_BYTES = 64 * 1024 * 1024
_NONFINITE_KEY = "__wds_optimizer_nonfinite_float_v1__"
_BATCH_STATUSES = {"completed", "cancelled", "failed"}
_POINT_STATUSES = {
    "Success", "Partial", "AllInfeasible", "Failed", "Cancelled", "NotStarted",
}


def _encode_nonfinite(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        token = "nan" if math.isnan(value) else (
            "positive_infinity" if value > 0 else "negative_infinity"
        )
        return {_NONFINITE_KEY: token}
    if isinstance(value, dict):
        if _NONFINITE_KEY in value:
            raise DesktopArchiveError("Sensitivity data uses a reserved numeric-encoding key.")
        if any(not isinstance(key, str) for key in value):
            raise DesktopArchiveError("Sensitivity JSON object keys must be strings.")
        return {key: _encode_nonfinite(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_encode_nonfinite(item) for item in value]
    return value


def _decode_nonfinite(value: Any) -> Any:
    tokens = {
        "nan": float("nan"),
        "positive_infinity": float("inf"),
        "negative_infinity": float("-inf"),
    }
    if isinstance(value, dict):
        if _NONFINITE_KEY in value:
            token = value[_NONFINITE_KEY]
            if set(value) != {_NONFINITE_KEY} or not isinstance(token, str) or token not in tokens:
                raise DesktopArchiveError("Stored sensitivity numeric tag is malformed.")
            return tokens[value[_NONFINITE_KEY]]
        return {key: _decode_nonfinite(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_decode_nonfinite(item) for item in value]
    return value


def _json_text(value: Any, label: str, *, limit: int = MAX_BATCH_JSON_BYTES) -> str:
    try:
        encoded = json.dumps(
            _encode_nonfinite(value), ensure_ascii=False, allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, OverflowError) as exc:
        raise DesktopArchiveError(f"{label} is not valid JSON: {exc}") from exc
    if len(encoded) > limit:
        raise DesktopArchiveError(f"{label} exceeds the {limit}-byte limit.")
    return encoded.decode("utf-8")


def _load_json(raw: str, label: str) -> Any:
    try:
        return _decode_nonfinite(json.loads(raw))
    except (TypeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise DesktopArchiveError(f"Stored {label} is corrupt.") from exc


def _integer(value: Any, label: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise DesktopArchiveError(f"{label} must be an integer from {minimum} to {maximum}.")
    return value


def _finite_number(value: Any, label: str, *, optional: bool = True) -> float | None:
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DesktopArchiveError(f"{label} must be a finite number or null.")
    try:
        normalized = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise DesktopArchiveError(f"{label} must be finite.") from exc
    if not math.isfinite(normalized):
        raise DesktopArchiveError(f"{label} must be finite.")
    return normalized


def validate_sensitivity_batch(batch: Any) -> dict:
    """Validate a version-1 terminal batch envelope and all point summaries."""
    if not isinstance(batch, dict):
        raise DesktopArchiveError("Sensitivity batch must be an object.")
    version = batch.get("batch_schema_version")
    if type(version) is not int or version != SENSITIVITY_BATCH_SCHEMA_VERSION:
        raise DesktopArchiveError(f"Unsupported sensitivity batch schema version: {version!r}.")

    batch_id = _required_text(batch.get("id"), "Sensitivity batch ID", 128)
    name = _required_text(batch.get("name"), "Sensitivity batch name", MAX_NAME_CHARS)
    created_at = _required_text(batch.get("created_at"), "Sensitivity batch timestamp", 64)
    status = batch.get("status")
    if not isinstance(status, str) or status not in _BATCH_STATUSES:
        raise DesktopArchiveError(f"Unsupported sensitivity batch status: {status!r}.")
    network_name = _required_text(batch.get("network_name"), "Sensitivity network name", 512)
    total = _integer(batch.get("total_points"), "Total points", 1, MAX_SENSITIVITY_POINTS)
    done = _integer(batch.get("points_done"), "Completed points", 0, total)
    n_runs = _integer(batch.get("n_runs"), "Runs per point", 1, 50)
    elapsed = _finite_number(batch.get("elapsed_seconds"), "Batch elapsed time", optional=False)
    if elapsed < 0:
        raise DesktopArchiveError("Batch elapsed time cannot be negative.")

    fingerprints = batch.get("input_fingerprints")
    if not isinstance(fingerprints, dict) or set(fingerprints) - {"inp", "diameter", "cost"}:
        raise DesktopArchiveError("Sensitivity input fingerprints must contain only inp, diameter, and cost.")
    normalized_fingerprints = {}
    for key in ("inp", "diameter", "cost"):
        digest = fingerprints.get(key)
        if digest is not None and (
            not isinstance(digest, str) or len(digest) != 64
            or any(ch not in "0123456789abcdef" for ch in digest.lower())
        ):
            raise DesktopArchiveError(f"Sensitivity input fingerprint {key!r} must be null or SHA-256.")
        normalized_fingerprints[key] = digest.lower() if digest else None

    manifest = batch.get("manifest")
    if not isinstance(manifest, dict):
        raise DesktopArchiveError("Sensitivity batch manifest must be an object.")
    manifest_version = manifest.get("manifest_schema_version")
    if type(manifest_version) is not int or manifest_version != 1:
        raise DesktopArchiveError("Unsupported sensitivity manifest schema version.")
    _json_text(manifest, "Sensitivity batch manifest", limit=MAX_MANIFEST_JSON_BYTES)

    points = batch.get("points")
    if not isinstance(points, list) or len(points) != total:
        raise DesktopArchiveError("Sensitivity batch must contain exactly one record for every planned point.")
    normalized_points = []
    seen_ids, seen_indices = set(), set()
    for raw in points:
        if not isinstance(raw, dict):
            raise DesktopArchiveError("Sensitivity point must be an object.")
        point_id = _required_text(raw.get("id"), "Sensitivity point ID", 128)
        if point_id in seen_ids:
            raise DesktopArchiveError(f"Duplicate sensitivity point ID: {point_id!r}.")
        seen_ids.add(point_id)
        index = _integer(raw.get("point_index"), "Point index", 0, total - 1)
        if index in seen_indices:
            raise DesktopArchiveError(f"Duplicate sensitivity point index: {index}.")
        seen_indices.add(index)
        row_id = _required_text(raw.get("row_id"), "Sensitivity plan row ID", 128)
        parameter = _required_text(raw.get("parameter"), "Sensitivity parameter", 256)
        algorithm = _required_text(raw.get("algorithm"), "Sensitivity algorithm", 128)
        value = raw.get("value")
        if isinstance(value, (dict, list)) or not isinstance(value, (str, bool, int, float)):
            raise DesktopArchiveError("Sensitivity point value must be a JSON scalar.")
        if isinstance(value, float) and not math.isfinite(value):
            raise DesktopArchiveError("Sensitivity point value must be finite.")
        point_status = raw.get("status")
        if not isinstance(point_status, str) or point_status not in _POINT_STATUSES:
            raise DesktopArchiveError(f"Unsupported sensitivity point status: {point_status!r}.")
        metrics = {}
        for key in ("best_score", "mean_score", "std_score", "feasible_pct"):
            metric = raw.get(key)
            if metric is not None and (
                isinstance(metric, bool) or not isinstance(metric, (int, float))
            ):
                raise DesktopArchiveError(f"Sensitivity point {key} must be numeric or null.")
            metrics[key] = metric
        feasibility = metrics["feasible_pct"]
        if feasibility is not None and (
            not math.isfinite(float(feasibility)) or not 0 <= feasibility <= 100
        ):
            raise DesktopArchiveError("Sensitivity point feasibility percentage must be from 0 to 100.")
        point_elapsed = _finite_number(raw.get("elapsed_seconds"), "Point elapsed time")
        if point_elapsed is not None and point_elapsed < 0:
            raise DesktopArchiveError("Point elapsed time cannot be negative.")
        error = raw.get("error", "")
        if not isinstance(error, str) or len(error) > 4000:
            raise DesktopArchiveError("Sensitivity point error must be a string of at most 4000 characters.")
        diagnostics = raw.get("diagnostics", {})
        if not isinstance(diagnostics, dict):
            raise DesktopArchiveError("Sensitivity point diagnostics must be an object.")
        diagnostics_json = _json_text(
            diagnostics, "Sensitivity point diagnostics", limit=64 * 1024,
        )
        diagnostics = _load_json(diagnostics_json, "sensitivity point diagnostics")
        optimization_archive_id = raw.get("optimization_archive_id")
        if optimization_archive_id is not None:
            optimization_archive_id = _required_text(
                optimization_archive_id, "Optimization archive reference", 128,
            )
        normalized_points.append({
            "id": point_id, "point_index": index, "row_id": row_id,
            "parameter": parameter, "algorithm": algorithm, "value": value,
            "status": point_status, **metrics, "elapsed_seconds": point_elapsed,
            "error": error, "diagnostics": diagnostics,
            "optimization_archive_id": optimization_archive_id,
        })
    if seen_indices != set(range(total)):
        raise DesktopArchiveError("Sensitivity point indices must cover the complete range from zero.")
    if status == "completed" and any(point["status"] == "NotStarted" for point in normalized_points):
        raise DesktopArchiveError("A completed sensitivity batch cannot contain NotStarted points.")

    normalized = {
        "batch_schema_version": version, "id": batch_id, "name": name,
        "created_at": created_at, "status": status, "network_name": network_name,
        "points_done": done, "total_points": total, "n_runs": n_runs,
        "elapsed_seconds": elapsed, "input_fingerprints": normalized_fingerprints,
        "manifest": manifest, "points": sorted(normalized_points, key=lambda p: p["point_index"]),
    }
    # Enforce an aggregate bound before opening a write transaction.
    _json_text(normalized, "Sensitivity batch", limit=MAX_BATCH_JSON_BYTES)
    return normalized


class SensitivityBatchArchiveStore:
    """Store versioned sensitivity batches in the desktop history database."""

    def __init__(self, database_path: str):
        self._store = DesktopArchiveStore(database_path)

    def insert_batch(self, batch: dict) -> dict:
        item = validate_sensitivity_batch(batch)
        manifest_json = _json_text(
            item["manifest"], "Sensitivity batch manifest", limit=MAX_MANIFEST_JSON_BYTES,
        )
        fingerprints_json = _json_text(item["input_fingerprints"], "Input fingerprints")
        with self._store._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                for point in item["points"]:
                    archive_id = point["optimization_archive_id"]
                    if archive_id is not None and connection.execute(
                        "SELECT 1 FROM experiments WHERE id = ?", (archive_id,)
                    ).fetchone() is None:
                        raise DesktopArchiveError(
                            f"Referenced optimization archive {archive_id!r} does not exist."
                        )
                connection.execute(
                    """INSERT INTO sensitivity_batches (
                        id, name, created_at, status, network_name, points_done,
                        total_points, n_runs, elapsed_seconds, input_fingerprints_json,
                        manifest_json, batch_schema_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        item["id"], item["name"], item["created_at"], item["status"],
                        item["network_name"], item["points_done"], item["total_points"],
                        item["n_runs"], item["elapsed_seconds"], fingerprints_json,
                        manifest_json, item["batch_schema_version"],
                    ),
                )
                for point in item["points"]:
                    connection.execute(
                        """INSERT INTO sensitivity_batch_points (
                            id, batch_id, point_index, row_id, parameter, algorithm,
                            value_json, status, best_score_json, mean_score_json,
                            std_score_json, feasible_pct_json, elapsed_seconds, error,
                            optimization_archive_id, diagnostics_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            point["id"], item["id"], point["point_index"], point["row_id"],
                            point["parameter"], point["algorithm"],
                            _json_text(point["value"], "Point value"),
                            point["status"],
                            _json_text(point["best_score"], "Best score"),
                            _json_text(point["mean_score"], "Mean score"),
                            _json_text(point["std_score"], "Standard deviation"),
                            _json_text(point["feasible_pct"], "Feasibility percentage"),
                            point["elapsed_seconds"], point["error"],
                            point["optimization_archive_id"],
                            _json_text(
                                point["diagnostics"], "Sensitivity point diagnostics",
                                limit=64 * 1024,
                            ),
                        ),
                    )
                connection.execute("COMMIT")
            except sqlite3.IntegrityError as exc:
                connection.execute("ROLLBACK")
                if "sensitivity_batches.id" in str(exc):
                    raise DesktopArchiveError(f"Sensitivity batch {item['id']!r} already exists.") from exc
                raise DesktopArchiveError(f"Sensitivity batch could not be stored: {exc}") from exc
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return self.get_batch(item["id"])

    def list_batches(
        self, *, query: str = "", status: str | None = None,
        limit: int = 100, offset: int = 0,
    ) -> list[dict]:
        if not isinstance(query, str) or len(query) > 256:
            raise DesktopArchiveError("Sensitivity history search text is too long.")
        if status is not None and (
            not isinstance(status, str) or status not in _BATCH_STATUSES
        ):
            raise DesktopArchiveError(f"Unsupported sensitivity batch status: {status!r}.")
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
            raise DesktopArchiveError(f"History page size must be between 1 and {MAX_PAGE_SIZE}.")
        if type(offset) is not int or offset < 0:
            raise DesktopArchiveError("History offset must be a non-negative integer.")
        clauses, params = [], []
        if query.strip():
            pattern = f"%{query.strip()}%"
            clauses.append("(name LIKE ? OR network_name LIKE ?)")
            params.extend((pattern, pattern))
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.extend((limit, offset))
        with self._store._connection() as connection:
            rows = connection.execute(
                "SELECT id, name, created_at, status, network_name, points_done, "
                "total_points, n_runs, elapsed_seconds, input_fingerprints_json, "
                "batch_schema_version FROM sensitivity_batches" + where
                + " ORDER BY created_at DESC, id LIMIT ? OFFSET ?",
                params,
            ).fetchall()
        result = []
        for row in rows:
            result.append({
                "id": row["id"], "name": row["name"], "created_at": row["created_at"],
                "status": row["status"], "network_name": row["network_name"],
                "points_done": row["points_done"], "total_points": row["total_points"],
                "n_runs": row["n_runs"], "elapsed_seconds": row["elapsed_seconds"],
                "input_fingerprints": _load_json(row["input_fingerprints_json"], "sensitivity fingerprints"),
                "batch_schema_version": row["batch_schema_version"],
                "kind": "sensitivity_batch",
            })
        return result

    def get_batch(self, batch_id: str) -> dict:
        batch_id = _required_text(batch_id, "Sensitivity batch ID", 128)
        with self._store._connection() as connection:
            row = connection.execute(
                "SELECT * FROM sensitivity_batches WHERE id = ?", (batch_id,)
            ).fetchone()
        if row is None:
            raise DesktopArchiveError(f"Sensitivity batch {batch_id!r} was not found.")
        if row["batch_schema_version"] != SENSITIVITY_BATCH_SCHEMA_VERSION:
            raise DesktopArchiveError(
                f"Unsupported stored sensitivity batch schema version: {row['batch_schema_version']}."
            )
        return {
            "batch_schema_version": row["batch_schema_version"], "id": row["id"],
            "name": row["name"], "created_at": row["created_at"], "status": row["status"],
            "network_name": row["network_name"], "points_done": row["points_done"],
            "total_points": row["total_points"], "n_runs": row["n_runs"],
            "elapsed_seconds": row["elapsed_seconds"],
            "input_fingerprints": _load_json(row["input_fingerprints_json"], "sensitivity fingerprints"),
            "manifest": _load_json(row["manifest_json"], "sensitivity manifest"),
        }

    def list_points(self, batch_id: str, *, limit: int = 100, offset: int = 0) -> list[dict]:
        batch_id = _required_text(batch_id, "Sensitivity batch ID", 128)
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
            raise DesktopArchiveError(f"History page size must be between 1 and {MAX_PAGE_SIZE}.")
        if type(offset) is not int or offset < 0:
            raise DesktopArchiveError("History offset must be a non-negative integer.")
        with self._store._connection() as connection:
            if connection.execute(
                "SELECT 1 FROM sensitivity_batches WHERE id = ?", (batch_id,)
            ).fetchone() is None:
                raise DesktopArchiveError(f"Sensitivity batch {batch_id!r} was not found.")
            rows = connection.execute(
                "SELECT * FROM sensitivity_batch_points WHERE batch_id = ? "
                "ORDER BY point_index LIMIT ? OFFSET ?", (batch_id, limit, offset),
            ).fetchall()
        return [{
            "id": row["id"], "point_index": row["point_index"], "row_id": row["row_id"],
            "parameter": row["parameter"], "algorithm": row["algorithm"],
            "value": _load_json(row["value_json"], "sensitivity point value"),
            "status": row["status"],
            "best_score": _load_json(row["best_score_json"], "sensitivity best score"),
            "mean_score": _load_json(row["mean_score_json"], "sensitivity mean score"),
            "std_score": _load_json(row["std_score_json"], "sensitivity standard deviation"),
            "feasible_pct": _load_json(row["feasible_pct_json"], "sensitivity feasibility"),
            "elapsed_seconds": row["elapsed_seconds"], "error": row["error"],
            "diagnostics": _load_json(
                row["diagnostics_json"], "sensitivity point diagnostics",
            ),
            "optimization_archive_id": row["optimization_archive_id"],
        } for row in rows]

    def rename_batch(self, batch_id: str, name: str) -> None:
        batch_id = _required_text(batch_id, "Sensitivity batch ID", 128)
        name = _required_text(name, "Sensitivity batch name", MAX_NAME_CHARS)
        with self._store._connection() as connection:
            cursor = connection.execute(
                "UPDATE sensitivity_batches SET name = ? WHERE id = ?", (name, batch_id)
            )
        if cursor.rowcount == 0:
            raise DesktopArchiveError(f"Sensitivity batch {batch_id!r} was not found.")

    def delete_batch(self, batch_id: str) -> None:
        batch_id = _required_text(batch_id, "Sensitivity batch ID", 128)
        with self._store._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "DELETE FROM sensitivity_batch_points WHERE batch_id = ?", (batch_id,)
                )
                cursor = connection.execute(
                    "DELETE FROM sensitivity_batches WHERE id = ?", (batch_id,)
                )
                if cursor.rowcount == 0:
                    raise DesktopArchiveError(f"Sensitivity batch {batch_id!r} was not found.")
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
