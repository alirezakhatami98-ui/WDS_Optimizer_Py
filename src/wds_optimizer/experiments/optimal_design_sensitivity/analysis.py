"""Deterministic descriptive analysis of persisted Phase 3 pilot artifacts.

This module reads only the versioned JSON/NPZ evidence. It never loads benchmark
INP files, constructs hydraulic models, or executes an optimizer.
"""
from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median, stdev
from typing import Any

import numpy as np

from .persistence import ArtifactIntegrityError, StudyArtifactStore, _run_key_from_value
from .schema import ArtifactLayout, RunStage, RunStatus, StudyStatus


SCENARIOS = (
    "baseline",
    "demand_low", "demand_high",
    "roughness_low", "roughness_high",
    "reservoir_head_low", "reservoir_head_high",
)
STAGES = (
    RunStage.BASELINE_OPTIMIZATION.value,
    RunStage.FIXED_DESIGN.value,
    RunStage.REOPTIMIZATION.value,
)


def _read_metadata(store: StudyArtifactStore, value: str) -> dict[str, Any]:
    record = store.manifest.runs[value]
    if record.metadata_path is None:
        raise ArtifactIntegrityError(f"Run has no metadata artifact: {value}")
    path = store.layout.root / record.metadata_path
    return json.loads(path.read_text(encoding="utf-8"))


def _resolve_arrays(
    store: StudyArtifactStore,
    value: str,
    *,
    _seen: set[str] | None = None,
) -> dict[str, np.ndarray]:
    seen = set() if _seen is None else _seen
    if value in seen:
        raise ArtifactIntegrityError(f"Artifact reference cycle at {value}")
    seen.add(value)
    metadata = _read_metadata(store, value)
    reference = metadata.get("reference_to")
    if reference:
        return _resolve_arrays(store, reference, _seen=seen)
    relative = metadata.get("arrays_path")
    if not relative:
        return {}
    path = store.layout.root / relative
    with np.load(path, allow_pickle=False) as archive:
        return {name: archive[name].copy() for name in archive.files}


def _array_extreme(
    arrays: dict[str, np.ndarray],
    array_name: str,
    ids_name: str,
    *,
    minimum: bool,
) -> tuple[float | None, str | None]:
    values = arrays.get(array_name)
    ids = arrays.get(ids_name)
    if values is None or ids is None or values.size == 0:
        return None, None
    if values.ndim != 1 or ids.ndim != 1 or values.size != ids.size:
        raise ArtifactIntegrityError(
            f"Hydraulic array {array_name!r} is not aligned with {ids_name!r}."
        )
    index = int(np.argmin(values) if minimum else np.argmax(values))
    return float(values[index]), str(ids[index])


def _finite_stats(values: list[float]) -> dict[str, float | int | None]:
    finite = [float(x) for x in values if np.isfinite(x)]
    if not finite:
        return {"n": 0, "mean": None, "median": None, "sd": None, "min": None, "max": None}
    return {
        "n": len(finite),
        "mean": float(mean(finite)),
        "median": float(median(finite)),
        "sd": float(stdev(finite)) if len(finite) > 1 else 0.0,
        "min": float(min(finite)),
        "max": float(max(finite)),
    }


def _design_metrics(
    baseline: dict[str, np.ndarray],
    candidate: dict[str, np.ndarray],
) -> dict[str, float | int | None]:
    a = baseline.get("diameter_position_m")
    b = candidate.get("diameter_position_m")
    if a is None or b is None or a.shape != b.shape:
        return {
            "changed_pipe_count": None,
            "changed_pipe_fraction": None,
            "hamming_distance": None,
            "sum_absolute_diameter_change_m": None,
        }
    delta = np.abs(np.asarray(b, dtype=float) - np.asarray(a, dtype=float))
    changed = delta > 1e-12
    count = int(np.count_nonzero(changed))
    return {
        "changed_pipe_count": count,
        "changed_pipe_fraction": float(count / delta.size) if delta.size else 0.0,
        "hamming_distance": count,
        "sum_absolute_diameter_change_m": float(np.sum(delta)),
    }


def analyze_study(layout: ArtifactLayout) -> dict[str, Any]:
    """Verify and analyze every expected run in a completed pilot."""
    store = StudyArtifactStore.open(layout)
    if store.manifest.status not in {StudyStatus.COMPLETED, StudyStatus.FINALIZED}:
        raise ValueError(f"Study must be completed before analysis; got {store.manifest.status.value}.")
    expected = set(store.manifest.expected_run_keys)
    recorded = set(store.manifest.runs)
    if expected != recorded:
        raise ArtifactIntegrityError(
            f"Run-key inventory mismatch: expected={len(expected)}, recorded={len(recorded)}."
        )
    invalid = [value for value in sorted(expected) if not store.verify_run(_run_key_from_value(value))]
    if invalid:
        raise ArtifactIntegrityError(
            f"{len(invalid)} run artifacts failed checksum/schema verification; first={invalid[0]}"
        )
    statuses = Counter(record.status.value for record in store.manifest.runs.values())
    if statuses != Counter({RunStatus.SUCCESS.value: len(expected)}):
        raise ValueError(f"Pilot analysis requires all-success runs; got {dict(statuses)}.")

    metadata_by_key = {value: _read_metadata(store, value) for value in sorted(expected)}
    arrays_by_key = {value: _resolve_arrays(store, value) for value in sorted(expected)}
    keys_by_tuple: dict[tuple[str, str, str, int], str] = {}
    for value in expected:
        key = _run_key_from_value(value)
        keys_by_tuple[(key.network_id, key.stage.value, key.scenario_id, int(key.seed))] = value

    seeds = [int(x) for x in store.manifest.run_seeds[:store.manifest.pilot_seed_count]]
    networks = list(store.manifest.network_ids)
    rows: list[dict[str, Any]] = []
    design_changes: list[dict[str, Any]] = []
    transitions: dict[str, dict[str, dict[str, int]]] = defaultdict(lambda: defaultdict(lambda: defaultdict(int)))

    for network in networks:
        for seed in seeds:
            baseline_key = keys_by_tuple[(network, RunStage.BASELINE_OPTIMIZATION.value, "baseline", seed)]
            baseline_meta = metadata_by_key[baseline_key]
            baseline_arrays = arrays_by_key[baseline_key]
            baseline_feasible = baseline_meta.get("feasible")
            baseline_score = baseline_meta.get("score")
            baseline_pressure_min = _array_extreme(
                baseline_arrays, "pressures_m", "junction_ids", minimum=True
            )[0]
            baseline_velocity_max = _array_extreme(
                baseline_arrays, "velocities_m_s", "pipe_ids", minimum=False
            )[0]
            baseline_pmin_margin = baseline_meta.get("margins", {}).get("Pmin", {}).get(
                "minimum_margin_si"
            )
            combinations = [
                (RunStage.BASELINE_OPTIMIZATION.value, "baseline"),
                *[(RunStage.FIXED_DESIGN.value, scenario) for scenario in SCENARIOS],
                *[(RunStage.REOPTIMIZATION.value, scenario) for scenario in SCENARIOS if scenario != "baseline"],
            ]
            for stage, scenario in combinations:
                value = keys_by_tuple[(network, stage, scenario, seed)]
                metadata = metadata_by_key[value]
                arrays = arrays_by_key[value]
                score = metadata.get("score")
                feasible = metadata.get("feasible")
                pressure_min, pressure_min_id = _array_extreme(
                    arrays, "pressures_m", "junction_ids", minimum=True
                )
                velocity_max, velocity_max_id = _array_extreme(
                    arrays, "velocities_m_s", "pipe_ids", minimum=False
                )
                pmin_margin = metadata.get("margins", {}).get("Pmin", {})
                row: dict[str, Any] = {
                    "network_id": network,
                    "stage": stage,
                    "scenario_id": scenario,
                    "seed": seed,
                    "status": metadata.get("status"),
                    "result_kind": metadata.get("result_kind"),
                    "feasible": feasible,
                    "score": score,
                    "baseline_score": baseline_score,
                    "cost_delta_vs_baseline": (
                        None if score is None or baseline_score is None
                        else float(score) - float(baseline_score)
                    ),
                    "cost_pct_vs_baseline": (
                        None if score is None or not baseline_score
                        else 100.0 * (float(score) - float(baseline_score)) / float(baseline_score)
                    ),
                    "baseline_feasible": baseline_feasible,
                    "feasibility_transition": (
                        "unknown" if baseline_feasible is None or feasible is None
                        else ("feasible_to_feasible" if baseline_feasible and feasible
                              else "feasible_to_infeasible" if baseline_feasible and not feasible
                              else "infeasible_to_feasible" if not baseline_feasible and feasible
                              else "infeasible_to_infeasible")
                    ),
                    "pressure_min_m": pressure_min,
                    "pressure_min_junction_id": pressure_min_id,
                    "velocity_max_m_s": velocity_max,
                    "velocity_max_pipe_id": velocity_max_id,
                    "pmin_minimum_margin_m": pmin_margin.get("minimum_margin_si"),
                    "pmin_margin_delta_vs_baseline_m": (
                        None if pmin_margin.get("minimum_margin_si") is None
                        or baseline_pmin_margin is None
                        else float(pmin_margin["minimum_margin_si"]) - float(baseline_pmin_margin)
                    ),
                    "pressure_min_delta_vs_baseline_m": (
                        None if pressure_min is None or baseline_pressure_min is None
                        else float(pressure_min) - float(baseline_pressure_min)
                    ),
                    "velocity_max_delta_vs_baseline_m_s": (
                        None if velocity_max is None or baseline_velocity_max is None
                        else float(velocity_max) - float(baseline_velocity_max)
                    ),
                    "pmin_attaining_junction_id": pmin_margin.get("attaining_element_id"),
                    "pmin_violating_junction_count": pmin_margin.get("violating_count"),
                    "execution_time_seconds": metadata.get("execution_time_seconds"),
                    "nfe": metadata.get("diagnostics", {}).get("nfe"),
                    "n_sim": metadata.get("diagnostics", {}).get("n_sim"),
                    "first_feasible_generation": metadata.get("diagnostics", {}).get(
                        "pilot_progress", {}
                    ).get("first_feasible_generation"),
                }
                design = _design_metrics(baseline_arrays, arrays)
                row.update(design)
                if stage == RunStage.FIXED_DESIGN.value:
                    if score is None or baseline_score is None or not np.isclose(
                        float(score), float(baseline_score), rtol=1e-12, atol=1e-10
                    ):
                        raise ArtifactIntegrityError(
                            f"Stage B fixed-design cost invariant failed: {value}"
                        )
                    if design["changed_pipe_count"] != 0:
                        raise ArtifactIntegrityError(
                            f"Stage B changed the fixed Stage A design: {value}"
                        )
                rows.append(row)
                if stage == RunStage.REOPTIMIZATION.value:
                    base_position = baseline_arrays.get("diameter_position_m")
                    scenario_position = arrays.get("diameter_position_m")
                    pipe_ids = arrays.get("pipe_ids", baseline_arrays.get("pipe_ids"))
                    if (
                        base_position is not None
                        and scenario_position is not None
                        and pipe_ids is not None
                        and base_position.shape == scenario_position.shape == pipe_ids.shape
                    ):
                        for pipe_id, base_diameter, scenario_diameter in zip(
                            pipe_ids, base_position, scenario_position
                        ):
                            design_changes.append({
                                "network_id": network,
                                "scenario_id": scenario,
                                "seed": seed,
                                "pipe_id": str(pipe_id),
                                "baseline_diameter_m": float(base_diameter),
                                "scenario_diameter_m": float(scenario_diameter),
                                "diameter_delta_m": float(scenario_diameter - base_diameter),
                                "changed": bool(abs(float(scenario_diameter - base_diameter)) > 1e-12),
                            })
                if stage != RunStage.BASELINE_OPTIMIZATION.value and scenario != "baseline":
                    transitions[network][f"{stage}/{scenario}"][row["feasibility_transition"]] += 1

    # Compact descriptive aggregates; no confirmatory p-values are computed.
    aggregate: dict[str, Any] = {}
    for network in networks:
        aggregate[network] = {}
        for stage in STAGES:
            aggregate[network][stage] = {}
            for scenario in SCENARIOS:
                subset = [
                    row for row in rows
                    if row["network_id"] == network
                    and row["stage"] == stage
                    and row["scenario_id"] == scenario
                ]
                if not subset:
                    continue
                aggregate[network][stage][scenario] = {
                    "n": len(subset),
                    "feasible_count": sum(row["feasible"] is True for row in subset),
                    "infeasible_count": sum(row["feasible"] is False for row in subset),
                    "objective_cost_all_runs": _finite_stats([
                        row["score"] for row in subset if row["score"] is not None
                    ]),
                    "feasible_only_cost": _finite_stats([
                        row["score"] for row in subset
                        if row["feasible"] is True and row["score"] is not None
                    ]),
                    "cost_delta_vs_baseline_all_runs": _finite_stats([
                        row["cost_delta_vs_baseline"] for row in subset
                        if row["cost_delta_vs_baseline"] is not None
                    ]),
                    "feasible_only_cost_delta_vs_baseline": _finite_stats([
                        row["cost_delta_vs_baseline"] for row in subset
                        if row["feasible"] is True and row["cost_delta_vs_baseline"] is not None
                    ]),
                    "pmin_margin_m": _finite_stats([
                        row["pmin_minimum_margin_m"] for row in subset
                        if row["pmin_minimum_margin_m"] is not None
                    ]),
                    "pmin_margin_delta_vs_baseline_m": _finite_stats([
                        row["pmin_margin_delta_vs_baseline_m"] for row in subset
                        if row["pmin_margin_delta_vs_baseline_m"] is not None
                    ]),
                    "pressure_min_delta_vs_baseline_m": _finite_stats([
                        row["pressure_min_delta_vs_baseline_m"] for row in subset
                        if row["pressure_min_delta_vs_baseline_m"] is not None
                    ]),
                    "velocity_max_delta_vs_baseline_m_s": _finite_stats([
                        row["velocity_max_delta_vs_baseline_m_s"] for row in subset
                        if row["velocity_max_delta_vs_baseline_m_s"] is not None
                    ]),
                    "pressure_min_m": _finite_stats([
                        row["pressure_min_m"] for row in subset
                        if row["pressure_min_m"] is not None
                    ]),
                    "velocity_max_m_s": _finite_stats([
                        row["velocity_max_m_s"] for row in subset
                        if row["velocity_max_m_s"] is not None
                    ]),
                    "changed_pipe_fraction": _finite_stats([
                        row["changed_pipe_fraction"] for row in subset
                        if row["changed_pipe_fraction"] is not None
                    ]),
                    "sum_absolute_diameter_change_m": _finite_stats([
                        row["sum_absolute_diameter_change_m"] for row in subset
                        if row["sum_absolute_diameter_change_m"] is not None
                    ]),
                    "first_feasible_generation": _finite_stats([
                        row["first_feasible_generation"] for row in subset
                        if row["first_feasible_generation"] is not None
                    ]),
                    "feasibility_transitions": dict(transitions[network].get(
                        f"{stage}/{scenario}", {}
                    )),
                }
    return {
        "classification": "10-seed pilot; descriptive/operational only; not main-study data",
        "study_id": store.manifest.study_id,
        "protocol_version": store.manifest.protocol_version,
        "repository_commit": store.manifest.repository_commit,
        "study_status": store.manifest.status.value,
        "artifact_schema": {
            "name": store.manifest.schema_name,
            "version": store.manifest.schema_version,
        },
        "master_seed": store.manifest.master_seed,
        "full_seed_schedule": [int(seed) for seed in store.manifest.run_seeds],
        "input_sha256": dict(store.manifest.input_sha256),
        "verified_run_count": len(expected),
        "status_counts": dict(statuses),
        "networks": networks,
        "pilot_seeds": seeds,
        "scenario_definitions": list(store.manifest.scenarios),
        "configuration": store.manifest.configuration,
        "aggregates": aggregate,
        "feasibility_transitions": {
            network: {name: dict(counts) for name, counts in by_run.items()}
            for network, by_run in transitions.items()
        },
        "run_rows": rows,
        "per_pipe_design_changes": design_changes,
        "analysis_notes": [
            "Stage B measures the fixed Stage A design under a changed physical model; it does not re-optimize.",
            "Stage C measures re-optimization under the changed physical model.",
            "Cost deltas are paired to the same-network, same-seed Stage A baseline.",
            "Feasibility transitions are paired to the same-network, same-seed Stage A baseline.",
            "All summaries are descriptive; no pilot p-values or confirmatory claims are produced.",
            "Objective-cost summaries include all runs; feasible-only summaries are separately reported because feasibility-conditioned selection can bias comparisons.",
            "Diameter change metrics are unweighted because pipe lengths are not stored in the run NPZ artifacts.",
            "Stage B baseline is a metadata reference to Stage A and is not an independent run.",
        ],
    }


def write_analysis_outputs(report: dict[str, Any], output_dir: Path) -> tuple[Path, Path, Path, Path]:
    """Write strict JSON report and flat per-run CSV table."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "pilot_analysis.json"
    csv_path = output_dir / "pilot_run_metrics.csv"
    design_csv_path = output_dir / "pilot_per_pipe_design_changes.csv"
    scenario_csv_path = output_dir / "pilot_scenario_summary.csv"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2),
        encoding="utf-8",
    )
    rows = report["run_rows"]
    if rows:
        with csv_path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    else:
        csv_path.write_text("", encoding="utf-8")
    design_rows = report.get("per_pipe_design_changes", [])
    if design_rows:
        with design_csv_path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(design_rows[0]))
            writer.writeheader()
            writer.writerows(design_rows)
    else:
        design_csv_path.write_text("", encoding="utf-8")

    scenario_rows: list[dict[str, Any]] = []
    for network, stages in report["aggregates"].items():
        for stage, scenarios in stages.items():
            for scenario, metrics in scenarios.items():
                cost = metrics["objective_cost_all_runs"]
                feasible_cost = metrics["feasible_only_cost"]
                cost_delta = metrics["cost_delta_vs_baseline_all_runs"]
                margin = metrics["pmin_margin_m"]
                scenario_rows.append({
                    "network_id": network,
                    "stage": stage,
                    "scenario_id": scenario,
                    "n": metrics["n"],
                    "feasible_count": metrics["feasible_count"],
                    "infeasible_count": metrics["infeasible_count"],
                    "objective_cost_mean_all_runs": cost["mean"],
                    "objective_cost_median_all_runs": cost["median"],
                    "feasible_cost_mean": feasible_cost["mean"],
                    "cost_delta_mean_vs_baseline": cost_delta["mean"],
                    "pmin_margin_mean_m": margin["mean"],
                    "pmin_margin_delta_mean_m": metrics["pmin_margin_delta_vs_baseline_m"]["mean"],
                    "pressure_min_delta_mean_m": metrics["pressure_min_delta_vs_baseline_m"]["mean"],
                    "velocity_max_delta_mean_m_s": metrics["velocity_max_delta_vs_baseline_m_s"]["mean"],
                    "changed_pipe_fraction_mean": metrics["changed_pipe_fraction"]["mean"],
                    "sum_abs_diameter_change_mean_m": metrics["sum_absolute_diameter_change_m"]["mean"],
                    "first_feasible_generation_mean": metrics["first_feasible_generation"]["mean"],
                })
    if scenario_rows:
        with scenario_csv_path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(scenario_rows[0]))
            writer.writeheader()
            writer.writerows(scenario_rows)
    else:
        scenario_csv_path.write_text("", encoding="utf-8")
    return json_path, csv_path, design_csv_path, scenario_csv_path
