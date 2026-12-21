"""Confirmatory paired analysis for the 30-seed Phase 3 main study.

The source artifacts are verified by the descriptive artifact reader. This
module adds predeclared paired inference without running hydraulic models or
optimizers.
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .analysis import analyze_study
from .schema import ArtifactLayout

SCENARIOS = (
    "demand_low", "demand_high",
    "roughness_low", "roughness_high",
    "reservoir_head_low", "reservoir_head_high",
)
STAGES = ("stage_b_fixed", "stage_c_reoptimized")
BOOTSTRAP_RESAMPLES = 10_000
ANALYSIS_SEED = 20_261_217


def exact_mcnemar_pvalue(baseline_feasible_to_infeasible: int,
                         baseline_infeasible_to_feasible: int) -> float:
    """Two-sided exact McNemar/binomial p-value for paired binary outcomes."""
    b = int(baseline_feasible_to_infeasible)
    c = int(baseline_infeasible_to_feasible)
    if b < 0 or c < 0:
        raise ValueError("Discordant-pair counts must be non-negative.")
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(min(b, c) + 1)) / (2 ** n)
    return float(min(1.0, 2.0 * tail))


def holm_adjust(pvalues: Iterable[float]) -> list[float]:
    """Holm step-down adjusted p-values, returned in original input order."""
    values = [float(p) for p in pvalues]
    if any(not math.isfinite(p) or p < 0.0 or p > 1.0 for p in values):
        raise ValueError("p-values must be finite values in [0, 1].")
    m = len(values)
    order = sorted(range(m), key=lambda i: values[i])
    adjusted = [0.0] * m
    running = 0.0
    for rank, index in enumerate(order):
        candidate = (m - rank) * values[index]
        running = max(running, candidate)
        adjusted[index] = min(1.0, running)
    return adjusted


def paired_bootstrap_mean_ci(
    differences: Iterable[float],
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = ANALYSIS_SEED,
    confidence: float = 0.95,
) -> dict[str, Any]:
    """Percentile CI for the mean of paired differences using row resampling."""
    values = np.asarray(list(differences), dtype=float)
    values = values[np.isfinite(values)]
    if isinstance(resamples, bool) or int(resamples) < 1:
        raise ValueError("resamples must be a positive integer.")
    if not 0.0 < confidence < 1.0:
        raise ValueError("confidence must be between zero and one.")
    n = int(values.size)
    if n == 0:
        return {"n_pairs": 0, "mean_difference": None, "ci_low": None,
                "ci_high": None, "confidence": confidence, "resamples": int(resamples),
                "bootstrap_seed": int(seed)}
    observed = float(np.mean(values))
    if n == 1:
        low = high = observed
    else:
        rng = np.random.default_rng(int(seed))
        indices = rng.integers(0, n, size=(int(resamples), n))
        means = np.mean(values[indices], axis=1)
        tail = (1.0 - confidence) / 2.0
        low, high = np.quantile(means, [tail, 1.0 - tail])
    return {
        "n_pairs": n,
        "mean_difference": observed,
        "ci_low": float(low),
        "ci_high": float(high),
        "confidence": float(confidence),
        "resamples": int(resamples),
        "bootstrap_seed": int(seed),
    }


def _row_index(rows: list[dict[str, Any]]) -> dict[tuple[str, int, str, str], dict[str, Any]]:
    result = {}
    for row in rows:
        key = (str(row["network_id"]), int(row["seed"]),
               str(row["stage"]), str(row["scenario_id"]))
        if key in result:
            raise ValueError(f"Duplicate run metric row: {key}")
        result[key] = row
    return result


def analyze_main_study(
    layout: ArtifactLayout,
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    analysis_seed: int = ANALYSIS_SEED,
) -> dict[str, Any]:
    """Verify all 840 expected run artifacts and compute paired inference."""
    descriptive = analyze_study(layout)
    if len(descriptive["pilot_seeds"]) != 30:
        raise ValueError(
            "Main-study analysis requires exactly 30 scheduled seeds; "
            f"found {len(descriptive['pilot_seeds'])}."
        )
    if descriptive["verified_run_count"] != 840:
        raise ValueError(
            "Main-study analysis requires 840 verified logical run artifacts; "
            f"found {descriptive['verified_run_count']}."
        )

    rows = descriptive["run_rows"]
    index = _row_index(rows)
    networks = list(descriptive["networks"])
    seeds = [int(x) for x in descriptive["pilot_seeds"]]
    comparisons: list[dict[str, Any]] = []

    for network in networks:
        for stage in STAGES:
            for scenario in SCENARIOS:
                paired_rows = []
                for seed in seeds:
                    baseline = index[(network, seed, "stage_a_baseline", "baseline")]
                    candidate = index[(network, seed, stage, scenario)]
                    if baseline["feasible"] is None or candidate["feasible"] is None:
                        raise ValueError(
                            f"Missing feasibility outcome for {network}/{stage}/{scenario}/seed-{seed}."
                        )
                    paired_rows.append((seed, baseline, candidate))

                b = sum(
                    base["feasible"] is True and candidate["feasible"] is False
                    for _, base, candidate in paired_rows
                )
                c = sum(
                    base["feasible"] is False and candidate["feasible"] is True
                    for _, base, candidate in paired_rows
                )
                both_feasible = [
                    (seed, base, candidate)
                    for seed, base, candidate in paired_rows
                    if base["feasible"] is True and candidate["feasible"] is True
                ]
                pvalue = exact_mcnemar_pvalue(b, c)
                comparison: dict[str, Any] = {
                    "network_id": network,
                    "stage": stage,
                    "scenario_id": scenario,
                    "n_pairs": len(paired_rows),
                    "baseline_feasible_to_infeasible": int(b),
                    "baseline_infeasible_to_feasible": int(c),
                    "both_feasible": len(both_feasible),
                    "both_infeasible": sum(
                        base["feasible"] is False and candidate["feasible"] is False
                        for _, base, candidate in paired_rows
                    ),
                    "mcnemar_exact_p": pvalue,
                }

                # Cost inference is restricted to matched pairs where both
                # baseline and candidate designs are feasible. This avoids
                # treating infeasible objective scores as comparable costs.
                if stage == "stage_c_reoptimized":
                    cost_deltas = [
                        float(candidate["score"]) - float(base["score"])
                        for _, base, candidate in both_feasible
                        if base["score"] is not None and candidate["score"] is not None
                    ]
                    comparison["feasible_pair_cost_delta"] = paired_bootstrap_mean_ci(
                        cost_deltas, resamples=resamples,
                        seed=analysis_seed + len(comparisons),
                    )
                else:
                    comparison["feasible_pair_cost_delta"] = None

                for metric, field in (
                    ("pmin_margin_delta_m", "pmin_margin_delta_vs_baseline_m"),
                    ("pressure_min_delta_m", "pressure_min_delta_vs_baseline_m"),
                    ("velocity_max_delta_m_s", "velocity_max_delta_vs_baseline_m_s"),
                ):
                    differences = [
                        float(candidate[field])
                        for _, _, candidate in paired_rows
                        if candidate[field] is not None
                    ]
                    comparison[metric] = paired_bootstrap_mean_ci(
                        differences, resamples=resamples,
                        seed=analysis_seed + len(comparisons) + 100,
                    )
                comparisons.append(comparison)

    # One family of 24 paired feasibility tests: 2 networks × 6 scenarios
    # × Stage B/C. Holm controls family-wise error across this declared family.
    adjusted = holm_adjust(item["mcnemar_exact_p"] for item in comparisons)
    for item, p_adjusted in zip(comparisons, adjusted):
        item["mcnemar_holm_adjusted_p"] = p_adjusted
        item["mcnemar_significant_holm_0_05"] = bool(p_adjusted < 0.05)

    return {
        "classification": "30-seed confirmatory main study",
        "study_id": descriptive["study_id"],
        "protocol_version": descriptive["protocol_version"],
        "repository_commit": descriptive["repository_commit"],
        "study_status": descriptive["study_status"],
        "artifact_schema": descriptive["artifact_schema"],
        "master_seed": descriptive["master_seed"],
        "main_study_seeds": seeds,
        "input_sha256": descriptive["input_sha256"],
        "verified_run_count": descriptive["verified_run_count"],
        "status_counts": descriptive["status_counts"],
        "networks": networks,
        "scenario_definitions": descriptive["scenario_definitions"],
        "configuration": descriptive["configuration"],
        "descriptive_aggregates": descriptive["aggregates"],
        "run_rows": rows,
        "per_pipe_design_changes": descriptive["per_pipe_design_changes"],
        "inferential_method": {
            "feasibility": "two-sided exact McNemar test on paired binary feasibility",
            "multiplicity": "Holm step-down adjustment across all 24 Stage B/C × scenario × network feasibility tests",
            "cost": "paired percentile bootstrap CI for mean Stage C minus Stage A objective cost, restricted to pairs feasible in both arms",
            "hydraulic": "paired percentile bootstrap CI for mean Stage B/C minus Stage A hydraulic response",
            "bootstrap_resamples": int(resamples),
            "confidence_level": 0.95,
            "analysis_seed": int(analysis_seed),
            "pilot_data_pooled": False,
        },
        "paired_comparisons": comparisons,
        "interpretation_notes": [
            "The 10-seed pilot is excluded; only the 30 frozen main-study seeds are analyzed.",
            "Stage B estimates physical stress on the fixed Stage A design; Stage C estimates the result after scenario-specific re-optimization.",
            "Stage B and Stage C feasibility are paired to the same network and seed's Stage A baseline.",
            "Cost bootstrap inference uses only matched pairs feasible in both baseline and Stage C; this conditional estimand can be affected by feasibility selection and is reported with its pair count.",
            "Feasibility tests form one predeclared family of 24 tests; Holm-adjusted p-values are used for family-wise error control.",
            "Velocity is diagnostic only; Vmax and Vmin remain disabled in the benchmark formulation.",
            "A feasible result with a small positive Pmin margin is not evidence of substantial hydraulic robustness.",
            "All 840 logical run records must be successful and checksum-verified; failed or missing runs are not silently dropped or imputed.",
        ],
    }


def write_main_analysis_outputs(report: dict[str, Any], output_dir: Path) -> tuple[Path, Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "main_analysis.json"
    runs_path = output_dir / "main_run_metrics.csv"
    comparisons_path = output_dir / "main_paired_comparisons.csv"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2),
        encoding="utf-8",
    )
    for path, rows in ((runs_path, report["run_rows"]),
                       (comparisons_path, report["paired_comparisons"])):
        if rows:
            with path.open("w", newline="", encoding="utf-8-sig") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
        else:
            path.write_text("", encoding="utf-8")
    return json_path, runs_path, comparisons_path
