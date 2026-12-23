import textwrap

import numpy as np
import pytest

from wds_optimizer.algorithm_api.models import (
    EvaluationResult, OptimizationProblem, PipeInfo,
)
from wds_optimizer.algorithms.config import build_algorithm_config
from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY
from wds_optimizer.experiments.runner import run_experiment
from wds_optimizer.plugin_sandbox.api_v2 import make_sandboxed_api_v2_run
from wds_optimizer.plugin_sandbox.config import SandboxLimits
from wds_optimizer.experiments.runner import _build_api_v2_config


def metadata():
    return {
        "short_id": "P3_TEST",
        "params": [
            {
                "key": "population_factor", "type": "float",
                "default": 0.5, "min": 0.1, "max": 1.0,
            },
            {
                "key": "elite_count", "type": "int",
                "default": 2, "min": 1, "max": 10,
            },
            {
                "key": "adaptive", "type": "bool", "default": True,
            },
            {
                "key": "strategy", "type": "choice",
                "default": "best", "choices": ["best", "random"],
            },
            {
                "key": "label", "type": "str", "default": "baseline",
            },
        ],
    }


def test_api_v2_config_resolves_defaults_and_user_values():
    legacy = build_algorithm_config(12, 30)
    legacy.extra = {
        "P3_TEST": {
            "population_factor": 0.75,
            "elite_count": 4,
            "adaptive": False,
            "strategy": "random",
            "label": "trial",
        }
    }
    config = _build_api_v2_config(metadata(), legacy, 123)
    assert config.seed == 123
    assert config.population_size == 12
    assert config.max_generations == 30
    assert dict(config.params) == {
        "population_factor": 0.75,
        "elite_count": 4,
        "adaptive": False,
        "strategy": "random",
        "label": "trial",
    }


def test_api_v2_config_uses_metadata_defaults():
    legacy = build_algorithm_config(5, 8)
    config = _build_api_v2_config(metadata(), legacy, 9)
    assert dict(config.params) == {
        "population_factor": 0.5,
        "elite_count": 2,
        "adaptive": True,
        "strategy": "best",
        "label": "baseline",
    }


@pytest.mark.parametrize(
    "values, error",
    [
        ({"elite_count": True}, TypeError),
        ({"population_factor": 2.0}, ValueError),
        ({"strategy": "unknown"}, ValueError),
        ({"adaptive": 1}, TypeError),
        ({"label": 12}, TypeError),
        ({"undeclared": 1}, ValueError),
    ],
)
def test_api_v2_config_rejects_invalid_plugin_parameters(values, error):
    legacy = build_algorithm_config(5, 8)
    legacy.extra = {"P3_TEST": values}
    with pytest.raises(error):
        _build_api_v2_config(metadata(), legacy, 9)



class _FakeV2Evaluator:
    def __init__(self, problem, cancellation_check=None):
        self.problem = problem
        self.constraint_policy = "deb_prefers"
        self.cancellation_check = cancellation_check
        self.nfe = 0
        self.n_sim = 0
        self.closed = False

    def evaluate_population(self, population):
        values = np.asarray(population)
        if self.cancellation_check is not None:
            self.cancellation_check()
        results = []
        for i in range(values.shape[1]):
            self.nfe += 1
            self.n_sim += 1
            results.append(EvaluationResult(
                cost=float(np.sum(values[:, i]) + 1),
                violation=0.0, feasible=True, converged=True,
            ))
        return tuple(results)

    def evaluate(self, candidate, *, return_hydraulics=False):
        return self.evaluate_population(
            np.asarray(candidate).reshape(-1, 1)
        )[0]

    def close(self):
        self.closed = True


def test_run_experiment_dispatches_registered_api_v2_plugin(
    tmp_path, monkeypatch,
):
    from wds_optimizer import api as api_module

    public_problem = OptimizationProblem(
        pipes=(
            PipeInfo("P1", True, 100.0),
            PipeInfo("P2", True, 150.0),
        ),
        diameters=np.array([100.0, 150.0, 200.0]),
        junction_names=("J1",),
        units="SI",
    )
    fake_evaluators = []

    def evaluator_factory(_legacy_problem, *, constraint_policy,
                          cancellation_check=None):
        evaluator = _FakeV2Evaluator(
            public_problem, cancellation_check=cancellation_check,
        )
        evaluator.constraint_policy = constraint_policy
        fake_evaluators.append(evaluator)
        return evaluator

    monkeypatch.setattr(api_module, "_build_evaluator", evaluator_factory)

    plugin_path = tmp_path / "experiment_v2_plugin.py"
    plugin_path.write_text(textwrap.dedent("""
        import numpy as np
        from wds_optimizer.algorithm_api import (
            AlgorithmResult, ConvergenceHistory,
        )

        def run(problem, config, *, evaluator, context):
            population = np.array([[0, 1], [1, 1]], dtype=np.int64)
            evaluations = evaluator.evaluate_population(population)
            assert evaluator.prefers(evaluations[0], evaluations[1])
            context.report_progress(
                generation=1,
                max_generations=config.max_generations,
                metrics={
                    "best_cost": evaluations[0].cost,
                    "feasible": evaluations[0].feasible,
                    "nfe": evaluator.nfe,
                    "convergence": [evaluations[0].cost],
                },
            )
            return AlgorithmResult(
                best_candidate=population[:, 0],
                best_evaluation=evaluations[0],
                convergence=ConvergenceHistory(
                    best_cost=[evaluations[0].cost],
                    best_violation=[evaluations[0].violation],
                    best_feasible=[evaluations[0].feasible],
                ),
                diagnostics={"algorithm_specific": {"proof": "api-v2"}},
            )
    """), encoding="utf-8")

    meta = {
        "api_version": 2,
        "short_id": "P3_EXPERIMENT_V2",
        "display_name": "P3 experiment API v2",
        "category": "test",
        "paper_faithful": False,
        "description": "Integration test plugin.",
        "references": [],
        "params": [],
        "constraint_policy": "deb_prefers",
    }
    run_fn = make_sandboxed_api_v2_run(
        plugin_path,
        limits=SandboxLimits(
            wall_timeout_s=10, use_job_object=False, guard_enabled=True,
        ),
    )
    monkeypatch.setitem(
        ALGORITHM_REGISTRY,
        "P3_EXPERIMENT_V2",
        {"run": run_fn, "meta": meta},
    )

    legacy_problem = {
        "NP": 2,
        "pipe_names": ["P1", "P2"],
        "junction_names": ["J1"],
        "InitialD": np.array([100.0, 150.0]),
        "D": np.array([100.0, 150.0, 200.0]),
        "VariablePipes": np.array([0, 1], dtype=int),
        "FixedPipes": np.array([], dtype=int),
        "Constraints": {
            "Pmin": {"enabled": True, "value": 20.0},
            "Pmax": {"enabled": False, "value": 100.0},
            "Vmin": {"enabled": False, "value": 0.0},
            "Vmax": {"enabled": True, "value": 2.5},
        },
    }
    base = build_algorithm_config(4, 3)

    progress = []
    result = run_experiment(
        legacy_problem,
        base,
        number_of_runs=1,
        algorithms=["P3_EXPERIMENT_V2"],
        experiment_seed=123,
        progress_callback=progress.append,
    )

    record = result.runs["P3_EXPERIMENT_V2"][0]
    assert record.status == "Success", record.error_message
    assert record.score == 2.0
    assert record.position.tolist() == [100.0, 150.0]
    assert record.nfe == 2
    assert record.n_sim == 2
    assert record.extra["proof"] == "api-v2"
    assert fake_evaluators[0].closed
    assert len(progress) == 1
    assert progress[0]["Algorithm"] == "P3_EXPERIMENT_V2"
    assert progress[0]["Generation"] == 1
    assert progress[0]["MaxGenerations"] == 3
    assert progress[0]["BestCost"] == 2.0
    assert progress[0]["Feasible"] is True
    assert progress[0]["NFE"] == 2
    assert progress[0]["Convergence"] == [2.0]
    assert progress[0]["RunIndex"] == 1
