"""Rebuild and export durable Desktop sensitivity-batch reports.

This module adapts the versioned SQLite archive DTO to the existing sensitivity
report model. It contains no optimizer or statistical implementation.
"""
from __future__ import annotations

import csv
import io
import math
from typing import Any

from wds_optimizer.sensitivity.batch import (
    BatchParamResult,
    BatchPoint,
    BatchSweepResult,
    _compute_recommendation,
)
from wds_optimizer.reporting.sensitivity import (
    batch_report_csv,
    batch_report_markdown,
)


def _number(value: Any, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    number = float(value)
    return number if math.isfinite(number) else default


def batch_from_desktop_archive(archive: dict, points: list[dict]) -> BatchSweepResult:
    """Reconstruct the report model from a complete, validated archive."""
    if not isinstance(archive, dict) or not isinstance(points, list):
        raise ValueError("A sensitivity batch archive and point list are required.")
    manifest = archive.get("manifest")
    if not isinstance(manifest, dict):
        raise ValueError("Sensitivity batch manifest is missing or invalid.")
    rows = manifest.get("plan_rows")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Sensitivity batch plan rows are missing or invalid.")
    total_points = archive.get("total_points")
    if type(total_points) is not int or total_points != len(points):
        raise ValueError("Sensitivity archive point count does not match its stored plan.")

    points_by_row: dict[str, list[dict]] = {}
    seen_indices: set[int] = set()
    for point in points:
        if not isinstance(point, dict):
            raise ValueError("Sensitivity archive contains an invalid point record.")
        row_id = point.get("row_id")
        index = point.get("point_index")
        if not isinstance(row_id, str) or type(index) is not int or index < 0:
            raise ValueError("Sensitivity archive contains an invalid point identity.")
        if index in seen_indices:
            raise ValueError("Sensitivity archive contains duplicate point indices.")
        seen_indices.add(index)
        points_by_row.setdefault(row_id, []).append(point)

    params: list[BatchParamResult] = []
    consumed: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Sensitivity archive contains an invalid plan row.")
        row_id = row.get("row_id")
        parameter = row.get("parameter")
        algorithm = row.get("algorithm")
        values = row.get("values")
        if (
            not isinstance(row_id, str) or not row_id
            or not isinstance(parameter, str) or not parameter
            or not isinstance(algorithm, str) or not algorithm
            or not isinstance(values, list) or not values
            or row_id in consumed
        ):
            raise ValueError("Sensitivity archive contains a malformed or duplicate plan row.")
        consumed.add(row_id)
        stored = points_by_row.get(row_id, [])
        stored.sort(key=lambda item: item["point_index"])
        if len(stored) != len(values):
            raise ValueError(f"Sensitivity archive point count is inconsistent for {parameter!r}.")

        result = BatchParamResult(
            param=parameter, algorithm=algorithm, values=list(values),
        )
        for expected_value, record in zip(values, stored):
            if (
                record.get("parameter") != parameter
                or record.get("algorithm") != algorithm
                or type(record.get("value")) is not type(expected_value)
                or record.get("value") != expected_value
            ):
                raise ValueError(f"Sensitivity archive point does not match plan row {row_id!r}.")
            status = record.get("status")
            if status not in {"Success", "Partial", "AllInfeasible", "Failed", "Cancelled", "NotStarted"}:
                raise ValueError("Sensitivity archive contains an unsupported point status.")
            result.points.append(BatchPoint(
                param=parameter,
                algorithm=algorithm,
                value=record["value"],
                status=status,
                best_score=_number(record.get("best_score"), float("inf")),
                mean_score=_number(record.get("mean_score"), float("nan")),
                std_score=_number(record.get("std_score"), float("nan")),
                feasible_pct=_number(record.get("feasible_pct"), 0.0),
                mean_time=_number(record.get("elapsed_seconds"), 0.0),
                error=str(record.get("error") or ""),
                diagnostics=record.get("diagnostics") if isinstance(record.get("diagnostics"), dict) else {},
            ))
        _compute_recommendation(result)
        params.append(result)

    if set(points_by_row) != consumed:
        raise ValueError("Sensitivity archive contains point records outside its plan.")
    if seen_indices != set(range(total_points)):
        raise ValueError("Sensitivity archive point indices are incomplete or non-contiguous.")

    status = archive.get("status")
    if status not in {"completed", "cancelled", "failed"}:
        raise ValueError("Sensitivity archive has an unsupported terminal status.")
    n_runs = manifest.get("n_runs")
    seed = manifest.get("experiment_seed")
    if type(n_runs) is not int or n_runs < 1 or type(seed) is not int or seed < 0:
        raise ValueError("Sensitivity archive run count or seed is invalid.")
    points_done = archive.get("points_done")
    if type(points_done) is not int or not 0 <= points_done <= total_points:
        raise ValueError("Sensitivity archive completed-point count is invalid.")

    return BatchSweepResult(
        n_runs=n_runs,
        experiment_seed=seed,
        params=params,
        cancelled=status == "cancelled",
        total_points=total_points,
        points_done=points_done,
        total_time_seconds=_number(archive.get("elapsed_seconds"), 0.0),
    )


def desktop_batch_report_markdown(archive: dict, points: list[dict]) -> str:
    """Build a self-describing Markdown report, including incomplete outcomes."""
    batch = batch_from_desktop_archive(archive, points)
    status = archive["status"]
    lines = [
        f"**Batch:** {archive.get('name', 'Sensitivity batch')}",
        f"**Status:** {status}",
        f"**Network:** {archive.get('network_name') or 'Unavailable'}",
        f"**Created:** {archive.get('created_at') or 'Unavailable'}",
        f"**Points completed:** {batch.points_done} / {batch.total_points}",
        f"**Runs per point:** {batch.n_runs}",
        f"**Seed:** {batch.experiment_seed}",
        f"**Elapsed:** {batch.total_time_seconds:.2f} s",
        "",
    ]
    if status != "completed" or batch.points_done < batch.total_points:
        lines.extend([
            "> **Incomplete batch:** this report preserves all planned points. "
            "Points without completed results remain explicitly marked by status.",
            "",
        ])
    lines.extend([
        "Recommendations are heuristic summaries of the observed sweep results; "
        "they are not formal significance tests or global sensitivity indices.",
        "",
        batch_report_markdown(batch, title="Sensitivity Batch Report"),
    ])
    errors = [
        point for point in points
        if point.get("error") or point.get("status") in {"NotStarted", "Cancelled", "Failed"}
    ]
    if errors:
        lines.extend(["", "## Point execution notes", ""])
        for point in sorted(errors, key=lambda item: item["point_index"]):
            detail = str(point.get("error") or point.get("status"))
            lines.append(
                f"- Point {point['point_index'] + 1} — "
                f"`{point.get('parameter')}` / `{point.get('algorithm')}` = "
                f"`{point.get('value')}`: {detail}"
            )
    return "\n".join(lines).rstrip() + "\n"


def desktop_batch_report_csv(archive: dict, points: list[dict]) -> bytes:
    """Add durable batch provenance columns to the shared CSV report rows."""
    batch = batch_from_desktop_archive(archive, points)
    source = csv.reader(io.StringIO(batch_report_csv(batch).decode("utf-8-sig")))
    rows = list(source)
    if not rows:
        raise ValueError("The sensitivity CSV report generator returned no rows.")
    metadata = [
        "batch_id", "batch_name", "batch_status", "network_name", "created_at",
        "points_done", "total_points", "runs_per_point", "experiment_seed",
    ]
    header = metadata + rows[0]
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(header)
    for row in rows[1:]:
        writer.writerow([
            archive.get("id", ""), archive.get("name", ""),
            archive.get("status", ""), archive.get("network_name", ""),
            archive.get("created_at", ""), batch.points_done,
            batch.total_points, batch.n_runs, batch.experiment_seed,
            *row,
        ])
    return output.getvalue().encode("utf-8-sig")
