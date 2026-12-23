"""Contract and behavioral-equivalence tests for SADE API v2."""

from __future__ import annotations

import itertools

import numpy as np
import pytest

from wds_optimizer.algorithm_api.context import (
    AlgorithmContext,
    OptimizationCancelled,
)
from wds_optimizer.algorithm_api.models import (
    AlgorithmConfig,
    EvaluationResult,
    OptimizationProblem,
    PipeInfo,
)
from wds_optimizer.algorithms.config import build_algorithm_config
from wds_optimizer.algorithms.sade import ALGORITHM_META, run_sade


class _CachedEvaluator:
    def __init__(self, problem, *, policy="deb_prefers", cancel_after=None, constant_cost=None):
        self.problem = problem
        self.constraint_policy = policy
        self.nfe = 0
        self.n_sim = 0
        self.closed = False
        self.cancel_after = cancel_after
        self.constant_cost = constant_cost

    def evaluate_population(self, population):
        results = []
        for column in range(population.shape[1]):
            if self.cancel_after is not None and self.nfe >= self.cancel_after:
                raise OptimizationCancelled()
            candidate = np.asarray(population[:, column], dtype=int)
            self.nfe += 1
            cost = (float(self.constant_cost) if self.constant_cost is not None
                    else float(np.sum(candidate)))
            violation = 0.0
            results.append(EvaluationResult(
                cost=cost, violation=violation, feasible=True, converged=True,
            ))
        return tuple(results)

    def prefers(self, left, right):
        if self.constraint_policy == "simple_cost_only_prefers":
            return left.cost < right.cost
        if left.feasible != right.feasible:
            return left.feasible
        if left.feasible:
            return left.cost < right.cost
        return left.violation < right.violation

    def close(self):
        self.closed = True


def _problem(nvar=4, nd=4):
    return OptimizationProblem(
        pipes=tuple(PipeInfo(f"P{i}", True, 0.2) for i in range(nvar)),
        diameters=np.linspace(0.1, 0.4, nd),
        junction_names=tuple(f"J{i}" for i in range(nvar)),
        units="SI",
    )


def _api_config(seed=7, population=20, generations=40, **overrides):
    params = {
        "sade_fmin": 0.1,
        "sade_fmax": 0.9,
        "sade_crmin": 0.1,
        "sade_crmax": 0.9,
        "sade_conv": False,
        "sade_tol": 1e-6,
        "sade_stag": 0,
    }
    params.update(overrides)
    return AlgorithmConfig(
        seed=seed, population_size=population,
        max_generations=generations, params=params,
    )


def test_sade_metadata_has_no_restart_parameters():
    keys = {item["key"] for item in ALGORITHM_META["params"]}
    assert not any(key.startswith("sade_restart_") for key in keys)


def test_sade_api_v2_matches_legacy_without_restart():
    nvar, nd = 4, 4
    public_problem = _problem(nvar, nd)
    evaluator = _CachedEvaluator(public_problem)
    api_config = _api_config(seed=19, population=20, generations=35)
    api_result = run_sade(
        public_problem, api_config, evaluator=evaluator,
        context=AlgorithmContext(rng=np.random.default_rng(19)),
    )

    legacy_problem = {
        "wn": None, "_solver": False, "NP": nvar,
        "VariablePipes": np.arange(nvar),
        "FixedPipes": np.array([], dtype=int),
        "D": public_problem.diameters.copy(),
        "InitialD": np.full(nvar, 0.2),
        "Cost": np.ones(nd), "L": np.ones(nvar),
        "Constraints": {
            "Pmin": {"enabled": True, "value": 30.0},
            "Pmax": {"enabled": False, "value": 100.0},
            "Vmin": {"enabled": False, "value": 0.0},
            "Vmax": {"enabled": True, "value": 2.5},
        },
        "pipe_names": [f"P{i}" for i in range(nvar)],
        "junction_names": [f"J{i}" for i in range(nvar)],
        "Units": {"System": "SI", "PressureUnit": "m",
                  "VelocityUnit": "m/s", "LengthUnit": "m",
                  "DiameterUnit": "mm"},
    }
    legacy_config = build_algorithm_config(NS=20, MaxGen=35)
    legacy_config.Seed = 19
    legacy_config.SADE.UseConvergence = False
    legacy_config.SADE.StagnationMax = 0
    legacy_config.Cache = {
        tuple(candidate): (float(sum(candidate)), 0.0, True)
        for candidate in itertools.product(range(nd), repeat=nvar)
    }
    legacy = run_sade(legacy_problem, legacy_config)

    assert api_result.best_evaluation.cost == legacy[0]
    np.testing.assert_array_equal(
        public_problem.diameters[api_result.best_candidate], legacy[1]
    )
    np.testing.assert_array_equal(
        api_result.convergence.best_cost, legacy[2]
    )
    assert api_result.best_evaluation.feasible is legacy[3]
    assert evaluator.nfe == 20 * 36


def test_sade_api_v2_reports_adaptation_and_stopping_diagnostics():
    problem = _problem()
    evaluator = _CachedEvaluator(problem)
    result = run_sade(
        problem, _api_config(generations=12),
        evaluator=evaluator,
        context=AlgorithmContext(rng=np.random.default_rng(4)),
    )
    details = result.diagnostics["algorithm_specific"]
    assert len(details["cv"]) == 12
    assert len(details["f_mean"]) == 12
    assert len(details["cr_mean"]) == 12
    assert details["generations"] == 12
    assert details["nfe_to_best"] > 0
    assert result.convergence.best_cost.shape == (12,)
    assert "restart_gens" not in details
    assert "epoch_bests" not in details


def test_sade_api_v2_convergence_stop():
    problem = _problem()
    evaluator = _CachedEvaluator(problem, constant_cost=100.0)
    result = run_sade(
        problem,
        _api_config(
            generations=100, sade_conv=True, sade_tol=1e-3,
        ),
        evaluator=evaluator,
        context=AlgorithmContext(rng=np.random.default_rng(5)),
    )
    details = result.diagnostics["algorithm_specific"]
    assert details["converged"] is True
    assert 0 < details["generations"] < 100


def test_sade_api_v2_cancellation_keeps_partial_result():
    problem = _problem()
    evaluator = _CachedEvaluator(problem)
    calls = {"count": 0}

    def cancel():
        calls["count"] += 1
        return calls["count"] >= 3

    with pytest.raises(OptimizationCancelled) as caught:
        run_sade(
            problem, _api_config(generations=50),
            evaluator=evaluator,
            context=AlgorithmContext(
                rng=np.random.default_rng(8),
                cancellation_check=cancel,
            ),
        )
    partial = caught.value.partial_result
    assert partial is not None
    assert partial.best_candidate is not None
    assert partial.best_evaluation is not None
    assert partial.convergence.best_cost.size >= 1


def test_sade_api_v2_validates_population_and_parameters():
    problem = _problem()
    evaluator = _CachedEvaluator(problem)
    with pytest.raises(ValueError, match="at least 4"):
        run_sade(
            problem, _api_config(population=3),
            evaluator=evaluator,
            context=AlgorithmContext(rng=np.random.default_rng(1)),
        )

    evaluator = _CachedEvaluator(problem)
    with pytest.raises(ValueError, match="Fmin"):
        run_sade(
            problem, _api_config(sade_fmin=1.0, sade_fmax=0.5),
            evaluator=evaluator,
            context=AlgorithmContext(rng=np.random.default_rng(1)),
        )
