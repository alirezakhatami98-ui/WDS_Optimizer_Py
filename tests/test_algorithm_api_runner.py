
import numpy as np
import pytest

from wds_optimizer.algorithm_api.context import (
    AlgorithmContext,
    OptimizationCancelled,
)
from wds_optimizer.algorithm_api.models import (
    AlgorithmConfig,
    AlgorithmResult,
    ConvergenceHistory,
    EvaluationResult,
    OptimizationProblem,
    PipeInfo,
)
from wds_optimizer.algorithm_api.runner import run_algorithm


def make_problem():
    return OptimizationProblem(
        pipes=(
            PipeInfo("P1", True, 100.0),
            PipeInfo("P2", True, 150.0),
        ),
        diameters=[100.0, 150.0, 200.0],
        junction_names=("J1",),
        units="SI",
    )


def make_result(candidate=(0, 1), diagnostics=None):
    return AlgorithmResult(
        best_candidate=(
            None if candidate is None else np.asarray(candidate, dtype=np.int64)
        ),
        best_evaluation=(
            None
            if candidate is None
            else EvaluationResult(
                cost=1000.0,
                violation=0.0,
                feasible=True,
                converged=True,
            )
        ),
        convergence=ConvergenceHistory(
            best_cost=[1000.0],
            best_violation=[0.0],
            best_feasible=[True],
        ),
        diagnostics=diagnostics or {},
    )


class FakeEvaluator:
    def __init__(self, problem):
        self.problem = problem
        self.nfe = 7
        self.n_sim = 4
        self.is_closed = False

    def close(self):
        self.is_closed = True


class EvaluatorFactory:
    def __init__(self, problem):
        self.problem = problem
        self.instances = []
        self.cancellation_checks = []

    def __call__(self, *, cancellation_check):
        self.cancellation_checks.append(cancellation_check)
        evaluator = FakeEvaluator(self.problem)
        self.instances.append(evaluator)
        return evaluator


def make_config(seed=42):
    return AlgorithmConfig(
        seed=seed,
        population_size=10,
        max_generations=20,
    )


def test_runner_executes_algorithm_and_finalizes_diagnostics():
    from wds_optimizer.algorithm_api.runner import run_algorithm

    problem = make_problem()
    factory = EvaluatorFactory(problem)
    received = {}

    def algorithm(problem_arg, config, *, evaluator, context):
        received["problem"] = problem_arg
        received["config"] = config
        received["evaluator"] = evaluator
        received["context"] = context
        context.report_progress(
            generation=1,
            max_generations=config.max_generations,
            metrics={"best_cost": 1000.0},
        )
        return make_result(
            diagnostics={"algorithm_specific": {"iterations": 20}}
        )

    reports = []

    result = run_algorithm(
        algorithm,
        make_config(),
        evaluator_factory=factory,
        progress_callback=reports.append,
    )

    assert received["problem"] is problem
    assert received["config"].seed == 42
    assert received["evaluator"] is factory.instances[0]
    assert isinstance(received["context"], AlgorithmContext)

    assert reports == [{
        "generation": 1,
        "max_generations": 20,
        "metrics": {"best_cost": 1000.0},
    }]

    assert result.diagnostics["nfe"] == 7
    assert result.diagnostics["n_sim"] == 4
    assert result.diagnostics["runtime_seconds"] >= 0
    assert result.diagnostics["algorithm_specific"] == {
        "iterations": 20
    }

    assert factory.instances[0].is_closed


def test_runner_uses_config_seed_for_rng():
    from wds_optimizer.algorithm_api.runner import run_algorithm

    problem = make_problem()
    factory_a = EvaluatorFactory(problem)
    factory_b = EvaluatorFactory(problem)
    observed = []

    def algorithm(problem, config, *, evaluator, context):
        observed.append(context.rng.random(5))
        return make_result()

    run_algorithm(
        algorithm,
        make_config(seed=123),
        evaluator_factory=factory_a,
    )
    run_algorithm(
        algorithm,
        make_config(seed=123),
        evaluator_factory=factory_b,
    )

    np.testing.assert_array_equal(observed[0], observed[1])


def test_runner_creates_independent_rng_instances():
    from wds_optimizer.algorithm_api.runner import run_algorithm

    problem = make_problem()
    observed = []

    def algorithm(problem, config, *, evaluator, context):
        observed.append(context.rng)
        return make_result()

    run_algorithm(
        algorithm,
        make_config(),
        evaluator_factory=EvaluatorFactory(problem),
    )
    run_algorithm(
        algorithm,
        make_config(),
        evaluator_factory=EvaluatorFactory(problem),
    )

    assert observed[0] is not observed[1]


def test_runner_passes_context_cancellation_check_to_evaluator():
    from wds_optimizer.algorithm_api.runner import run_algorithm

    problem = make_problem()
    factory = EvaluatorFactory(problem)
    cancellation_state = {"cancelled": False}

    def algorithm(problem, config, *, evaluator, context):
        cancellation_state["cancelled"] = True

        # The callback received by the evaluator must raise
        # when cancellation is requested.
        factory.cancellation_checks[0]()
        return make_result()

    with pytest.raises(OptimizationCancelled):
        run_algorithm(
            algorithm,
            make_config(),
            evaluator_factory=factory,
            cancellation_check=lambda: cancellation_state["cancelled"],
        )

    assert factory.instances[0].is_closed


def test_runner_closes_evaluator_when_algorithm_raises():
    from wds_optimizer.algorithm_api.runner import run_algorithm

    problem = make_problem()
    factory = EvaluatorFactory(problem)

    def algorithm(problem, config, *, evaluator, context):
        raise RuntimeError("algorithm failed")

    with pytest.raises(RuntimeError, match="algorithm failed"):
        run_algorithm(
            algorithm,
            make_config(),
            evaluator_factory=factory,
        )

    assert factory.instances[0].is_closed


def test_runner_closes_evaluator_when_cancelled_before_algorithm():
    from wds_optimizer.algorithm_api.runner import run_algorithm

    problem = make_problem()
    factory = EvaluatorFactory(problem)
    algorithm_called = False

    def algorithm(problem, config, *, evaluator, context):
        nonlocal algorithm_called
        algorithm_called = True
        return make_result()

    with pytest.raises(OptimizationCancelled):
        run_algorithm(
            algorithm,
            make_config(),
            evaluator_factory=factory,
            cancellation_check=lambda: True,
        )

    assert not algorithm_called
    assert factory.instances[0].is_closed


@pytest.mark.parametrize(
    "candidate",
    [
        [0],       # wrong length
        [0, 3],    # index out of range
    ],
)
def test_runner_rejects_invalid_best_candidate(candidate):
    from wds_optimizer.algorithm_api.runner import run_algorithm

    problem = make_problem()
    factory = EvaluatorFactory(problem)

    def algorithm(problem, config, *, evaluator, context):
        return make_result(candidate=candidate)

    with pytest.raises((TypeError, ValueError)):
        run_algorithm(
            algorithm,
            make_config(),
            evaluator_factory=factory,
        )

    assert factory.instances[0].is_closed


def test_runner_rejects_non_algorithm_result():
    from wds_optimizer.algorithm_api.runner import run_algorithm

    problem = make_problem()
    factory = EvaluatorFactory(problem)

    with pytest.raises(TypeError):
        run_algorithm(
            lambda problem, config, *, evaluator, context: None,
            make_config(),
            evaluator_factory=factory,
        )

    assert factory.instances[0].is_closed


def test_runner_preserves_empty_result():
    from wds_optimizer.algorithm_api.runner import run_algorithm

    problem = make_problem()
    factory = EvaluatorFactory(problem)

    result = run_algorithm(
        lambda problem, config, *, evaluator, context: make_result(
            candidate=None
        ),
        make_config(),
        evaluator_factory=factory,
    )

    assert result.best_candidate is None
    assert result.best_evaluation is None
    assert result.diagnostics["nfe"] == 7
    assert factory.instances[0].is_closed


def test_runner_rejects_evaluator_without_close_method():
    from wds_optimizer.algorithm_api.runner import run_algorithm

    problem = make_problem()

    class InvalidEvaluator:
        def __init__(self):
            self.problem = problem
            self.nfe = 0
            self.n_sim = 0

    def evaluator_factory(*, cancellation_check):
        return InvalidEvaluator()

    with pytest.raises(TypeError, match="close"):
        run_algorithm(
            lambda problem, config, *, evaluator, context: make_result(),
            make_config(),
            evaluator_factory=evaluator_factory,
        )


def test_runner_rejects_invalid_best_evaluation():
    from wds_optimizer.algorithm_api.runner import run_algorithm

    problem = make_problem()
    factory = EvaluatorFactory(problem)

    def algorithm(problem, config, *, evaluator, context):
        result = make_result()
        result.best_evaluation = object()
        return result

    with pytest.raises(TypeError, match="best_evaluation"):
        run_algorithm(
            algorithm,
            make_config(),
            evaluator_factory=factory,
        )

    assert factory.instances[0].is_closed


def test_runner_rejects_missing_candidate_with_present_evaluation():
    problem = make_problem()
    evaluator = FakeEvaluator(problem)
    result = make_result()
    result.best_candidate = None

    def algorithm(problem, config, *, evaluator, context):
        return result

    with pytest.raises(
        ValueError,
        match="both be present or both be None",
    ):
        run_algorithm(
            algorithm,
            make_config(),
            evaluator_factory=lambda **kwargs: evaluator,
        )

    assert evaluator.is_closed
