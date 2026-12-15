"""Deterministic Stage A/B/C orchestration for the Phase 3 study.

This module coordinates in-memory execution only. Durable artifacts, atomic
writes and resume validation are implemented in the persistence layer.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from numbers import Integral
from typing import Any, Callable, Mapping

import numpy as np

from ...algorithms.config import SADEConfig
from .runner import (
    SingleRunResult,
    evaluate_fixed_design_once,
    run_sade_once,
)
from .schema import RunKey, RunStage, RunStatus


_BASELINE_SCENARIO_ID = "baseline"


@dataclass(frozen=True)
class NetworkStudySpec:
    """Inputs and frozen optimizer settings for one benchmark network."""

    baseline_problem: Mapping[str, Any]
    perturbed_networks: Mapping[str, Any]
    population_size: int
    max_generations: int
    sade_config: SADEConfig | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.baseline_problem, Mapping):
            raise TypeError("baseline_problem must be a mapping.")
        if not self.perturbed_networks:
            raise ValueError("At least one perturbed physical scenario is required.")
        if _BASELINE_SCENARIO_ID in self.perturbed_networks:
            raise ValueError("'baseline' is reserved for the unperturbed network.")
        for scenario_id in self.perturbed_networks:
            RunKey("validation", "network", RunStage.FIXED_DESIGN, scenario_id, 0)
        if (
            isinstance(self.population_size, bool)
            or not isinstance(self.population_size, Integral)
            or self.population_size < 4
        ):
            raise ValueError("population_size must be an integer of at least four.")
        if (
            isinstance(self.max_generations, bool)
            or not isinstance(self.max_generations, Integral)
            or self.max_generations < 1
        ):
            raise ValueError("max_generations must be a positive integer.")


@dataclass
class StudyExecution:
    """All logical run results plus explicit Stage B baseline references."""

    study_id: str
    seeds: tuple[int, ...]
    runs: dict[RunKey, SingleRunResult]
    stage_b_baseline_references: dict[RunKey, RunKey]

    def get(
        self,
        network_id: str,
        stage: RunStage,
        scenario_id: str,
        seed: int,
    ) -> SingleRunResult:
        return self.runs[RunKey(self.study_id, network_id, stage, scenario_id, seed)]


def _not_started(seed: int, reason: str) -> SingleRunResult:
    return SingleRunResult(
        status=RunStatus.NOT_STARTED,
        seed=int(seed),
        diagnostics={"not_started_reason": reason},
    )


def run_study_matrix(
    study_id: str,
    network_specs: Mapping[str, NetworkStudySpec],
    seeds: tuple[int, ...] | list[int],
    *,
    cancel_callback: Callable[[], bool] | None = None,
    progress_callback_factory: Callable[[RunKey], Callable | None] | None = None,
) -> StudyExecution:
    """Execute Stage A baseline, Stage B fixed-design and Stage C re-optimization.

    Stage B's baseline key aliases the exact Stage A result and is recorded in
    stage_b_baseline_references; it does not trigger a duplicate simulation.
    Stage C runs independently of Stage A/B outcomes. A failed or missing
    Stage A design only blocks its dependent Stage B fixed-design evaluations.
    """
    if not isinstance(study_id, str) or not study_id.strip():
        raise ValueError("study_id must be a non-empty safe path component.")
    if not network_specs:
        raise ValueError("network_specs must not be empty.")
    normalized_seeds = tuple(int(seed) for seed in seeds)
    if not normalized_seeds:
        raise ValueError("seeds must not be empty.")
    if any(
        isinstance(seed, bool) or not isinstance(seed, Integral) or seed < 0
        for seed in seeds
    ):
        raise ValueError("seeds must contain non-negative integers.")
    if len(set(normalized_seeds)) != len(normalized_seeds):
        raise ValueError("seeds must be unique.")

    # Validate study/network identifiers before starting any expensive run.
    for network_id in network_specs:
        RunKey(study_id, network_id, RunStage.BASELINE_OPTIMIZATION, _BASELINE_SCENARIO_ID, normalized_seeds[0])

    runs: dict[RunKey, SingleRunResult] = {}
    baseline_refs: dict[RunKey, RunKey] = {}

    def stopped() -> bool:
        return bool(cancel_callback is not None and cancel_callback())

    def run_key(network_id: str, stage: RunStage, scenario_id: str, seed: int) -> RunKey:
        return RunKey(study_id, network_id, stage, scenario_id, seed)

    for network_id, spec in network_specs.items():
        for seed in normalized_seeds:
            # Stage A: one baseline optimization.
            stage_a_key = run_key(
                network_id, RunStage.BASELINE_OPTIMIZATION,
                _BASELINE_SCENARIO_ID, seed,
            )
            if stopped():
                stage_a = _not_started(seed, "study_cancelled_before_stage_a")
            else:
                stage_a = run_sade_once(
                    spec.baseline_problem,
                    spec.baseline_problem["wn"],
                    seed,
                    population_size=int(spec.population_size),
                    max_generations=int(spec.max_generations),
                    sade_config=spec.sade_config,
                    progress_callback=(
                        progress_callback_factory(stage_a_key)
                        if progress_callback_factory is not None else None
                    ),
                    cancel_callback=cancel_callback,
                )
            runs[stage_a_key] = stage_a

            # Stage B baseline is a reference to Stage A's exact evaluation.
            stage_b_base_key = run_key(
                network_id, RunStage.FIXED_DESIGN, _BASELINE_SCENARIO_ID, seed,
            )
            runs[stage_b_base_key] = stage_a
            baseline_refs[stage_b_base_key] = stage_a_key

            has_baseline_design = (
                stage_a.position is not None
                and stage_a.status in {RunStatus.SUCCESS, RunStatus.PARTIAL}
            )

            # Stage B: fixed Stage A design under each perturbed physical model.
            for scenario_id, scenario_network in spec.perturbed_networks.items():
                key = run_key(network_id, RunStage.FIXED_DESIGN, scenario_id, seed)
                if stopped():
                    result = _not_started(seed, "study_cancelled_before_stage_b_fixed")
                elif not has_baseline_design:
                    result = _not_started(
                        seed, "stage_a_did_not_produce_a_usable_design"
                    )
                else:
                    result = evaluate_fixed_design_once(
                        spec.baseline_problem,
                        scenario_network,
                        stage_a.position,
                        seed,
                        cancel_callback=cancel_callback,
                    )
                    # Physical scenarios must not alter the pipe-sizing
                    # objective for an unchanged fixed diameter vector.
                    if (
                        result.status is RunStatus.SUCCESS
                        and result.score is not None
                        and stage_a.score is not None
                        and not np.isclose(
                            result.score, stage_a.score, rtol=1e-12, atol=1e-10
                        )
                    ):
                        result = replace(
                            result,
                            status=RunStatus.FAILED,
                            error_type="FixedDesignCostInvariantError",
                            error_message=(
                                "Fixed-design objective cost changed across "
                                "physical scenarios for an unchanged diameter vector."
                            ),
                        )
                runs[key] = result

            # Stage C: each perturbed scenario gets a fresh independent SADE run.
            # It is intentionally not gated on Stage A or Stage B success.
            for scenario_id, scenario_network in spec.perturbed_networks.items():
                key = run_key(network_id, RunStage.REOPTIMIZATION, scenario_id, seed)
                if stopped():
                    result = _not_started(seed, "study_cancelled_before_stage_c")
                else:
                    result = run_sade_once(
                        spec.baseline_problem,
                        scenario_network,
                        seed,
                        population_size=int(spec.population_size),
                        max_generations=int(spec.max_generations),
                        sade_config=spec.sade_config,
                        progress_callback=(
                            progress_callback_factory(key)
                            if progress_callback_factory is not None else None
                        ),
                        cancel_callback=cancel_callback,
                    )
                runs[key] = result

    return StudyExecution(
        study_id=study_id,
        seeds=normalized_seeds,
        runs=runs,
        stage_b_baseline_references=baseline_refs,
    )
