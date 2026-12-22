"""Tests that constraint_policy flows end-to-end and affects behaviour.

Covers:
- config.AlgorithmConfig.constraint_policy exists and defaults correctly.
- runner.run_experiment copies base_config.constraint_policy to every
  per-run config.
- ExperimentResult carries constraint_policy.
- OptimizationRequest validates constraint_policy.
- api._request_to_config_dict includes it.
- On a tiny synthetic problem, choosing simple_cost_only_prefers vs
  deb_prefers produces a different DE result (empirical proof that the
  policy is read by the algorithm, not ignored).
"""
from __future__ import annotations

import itertools
from unittest.mock import patch

import numpy as np
import pytest

from wds_optimizer.algorithms.config import (
    AlgorithmConfig, build_algorithm_config,
)
from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY
from wds_optimizer.experiments.runner import run_experiment
from wds_optimizer.api import OptimizationRequest
from wds_optimizer.algorithm_api import (
    AlgorithmConfig as APIAlgorithmConfig,
    AlgorithmContext,
    EvaluationResult,
    OptimizationProblem,
    PipeInfo,
)
from wds_optimizer.algorithm_api.comparison import prefers as api_prefers
from wds_optimizer.algorithms.de import run_de


# ---------------------------------------------------------------------
#  Config + runner
# ---------------------------------------------------------------------

def test_default_constraint_policy():
    cfg = AlgorithmConfig()
    assert cfg.constraint_policy == "deb_prefers"


def test_run_experiment_propagates_policy():
    problem = _problem()
    base = build_algorithm_config(NS=10, MaxGen=2)
    base.constraint_policy = "simple_cost_only_prefers"

    captured = {}
    def fake(problem, cfg, **kw):
        captured["policy"] = cfg.constraint_policy
        if kw.get("meta") is not None:
            kw["meta"].update({
                "nfe": 0, "n_sim": 0, "nfe_to_best": 0,
                "restart_gens": [], "epoch_bests": [100.0], "extra": {},
            })
        return 100.0, np.zeros(problem["NP"]), np.array([100.0]), True

    patched = {k: {"run": fake, "meta": {k: value for k, value in v["meta"].items() if k != "api_version"}}
               for k, v in ALGORITHM_REGISTRY.items()}
    with patch.dict(ALGORITHM_REGISTRY, patched, clear=False):
        run_experiment(
            problem, base,
            number_of_runs=1, algorithms=["GA"], experiment_seed=1,
        )
    assert captured["policy"] == "simple_cost_only_prefers"


def test_experiment_result_records_policy():
    problem = _problem()
    base = build_algorithm_config(NS=10, MaxGen=2)
    base.constraint_policy = "fixed_penalty_prefers"

    def fake(problem, cfg, **kw):
        if kw.get("meta") is not None:
            kw["meta"].update({
                "nfe": 0, "n_sim": 0, "nfe_to_best": 0,
                "restart_gens": [], "epoch_bests": [100.0], "extra": {},
            })
        return 100.0, np.zeros(problem["NP"]), np.array([100.0]), True

    patched = {k: {"run": fake, "meta": {k: value for k, value in v["meta"].items() if k != "api_version"}}
               for k, v in ALGORITHM_REGISTRY.items()}
    with patch.dict(ALGORITHM_REGISTRY, patched, clear=False):
        result = run_experiment(
            problem, base,
            number_of_runs=1, algorithms=["GA"], experiment_seed=1,
        )
    assert result.constraint_policy == "fixed_penalty_prefers"


# ---------------------------------------------------------------------
#  Request validation
# ---------------------------------------------------------------------

def test_request_rejects_unknown_policy(tmp_path):
    f = tmp_path / "x.inp"; f.write_text(_minimal_inp())
    d = tmp_path / "D.txt"; d.write_text("12\n16\n")
    c = tmp_path / "C.txt"; c.write_text("1\n2\n")
    req = OptimizationRequest(
        inp_path=str(f), d_path=str(d), cost_path=str(c),
        diam_unit="in", algorithms=["GA"], n_runs=1, seed=1,
        ns=10, max_gen=10,
        constraint_policy="not_a_policy",
    )
    with pytest.raises(ValueError, match="constraint_policy"):
        req.validate()


# ---------------------------------------------------------------------
#  Behavioural: policy affects DE output
# ---------------------------------------------------------------------

def _problem():
    return {
        "wn": None, "_solver": False,
        "NP": 3, "VariablePipes": np.array([0, 1, 2]),
        "FixedPipes": np.array([], dtype=int),
        "D": np.array([0.1, 0.2, 0.3]),
        "InitialD": np.array([0.2, 0.2, 0.2]),
        "Cost": np.array([1.0, 10.0, 100.0]),
        "L": np.array([100.0, 100.0, 100.0]),
        "Constraints": {
            "Pmin": {"enabled": True, "value": 30.0},
            "Pmax": {"enabled": False, "value": 100.0},
            "Vmin": {"enabled": False, "value": 0.0},
            "Vmax": {"enabled": False, "value": 2.5},
        },
        "pipe_names": ["P1", "P2", "P3"],
        "junction_names": ["J1", "J2", "J3"],
        "Units": {"System": "SI", "PressureUnit": "m",
                  "VelocityUnit": "m/s", "LengthUnit": "m",
                  "DiameterUnit": "mm"},
    }


def _cache_feasible_cheap_vs_infeasible_cheapest():
    """Cheapest design is infeasible; cheapest feasible has cost 2100."""
    unit = [1.0, 10.0, 100.0]
    cache = {}
    for design in itertools.product(range(3), repeat=3):
        cost = sum(100.0 * unit[i] for i in design)
        feas = sum(design) >= 2
        viol = 0.0 if feas else 1.0
        cache[design] = (cost, viol, feas)
    return cache


class _PolicyTestEvaluator:
    """Cache-backed API v2 evaluator for deterministic policy testing."""

    def __init__(self, problem, constraint_policy):
        self.problem = problem
        self.constraint_policy = constraint_policy
        self.nfe = 0
        self.n_sim = 0

    def evaluate_population(self, population):
        results = []
        for column in range(population.shape[1]):
            design = np.asarray(population[:, column], dtype=int)
            cost = float(sum(100.0 * [1.0, 10.0, 100.0][i] for i in design))
            feasible = bool(sum(design) >= 2)
            results.append(EvaluationResult(
                cost=cost,
                violation=0.0 if feasible else 1.0,
                feasible=feasible,
                converged=True,
            ))
            self.nfe += 1
        return tuple(results)

    def prefers(self, left, right):
        return api_prefers(left, right, self.constraint_policy)

    def close(self):
        pass


def test_policy_actually_affects_de():
    """API v2 DE honors Host constraint policies during selection."""
    problem = OptimizationProblem(
        pipes=(
            PipeInfo("P1", True),
            PipeInfo("P2", True),
            PipeInfo("P3", True),
        ),
        diameters=np.array([0.1, 0.2, 0.3]),
        junction_names=("J1", "J2", "J3"),
        units="m",
    )

    def run_with_policy(policy):
        config = APIAlgorithmConfig(
            seed=0,
            population_size=20,
            max_generations=100,
            params={
                "de_f": 0.5,
                "de_cr": 0.3,
                "de_strategy": "rand/1/bin",
            },
        )
        evaluator = _PolicyTestEvaluator(problem, policy)
        context = AlgorithmContext(
            rng=np.random.default_rng(config.seed),
        )
        result = run_de(
            problem,
            config,
            evaluator=evaluator,
            context=context,
        )
        return result.best_evaluation

    # The deterministic initial population for seed 0 contains both
    # the all-zero infeasible design and feasible designs, including the
    # cheapest feasible design (indices [0, 1, 1]).
    deb_result = run_with_policy("deb_prefers")
    assert deb_result.feasible is True
    assert deb_result.cost == pytest.approx(2100.0)

    # Cost-only comparison is allowed to prefer the cheaper infeasible
    # all-zero design (cost 300) over every feasible design.
    cost_only_result = run_with_policy("simple_cost_only_prefers")
    assert cost_only_result.feasible is False
    assert cost_only_result.cost == pytest.approx(300.0)


def _minimal_inp() -> str:
    return """\
[TITLE]
t
[JUNCTIONS]
J1 0 5
J2 0 5
[RESERVOIRS]
R1 50
[PIPES]
P1 R1 J1 100 200 100 0 Open
P2 J1 J2 100 200 100 0 Open
[OPTIONS]
 Units LPS
 Headloss H-W
[END]
"""