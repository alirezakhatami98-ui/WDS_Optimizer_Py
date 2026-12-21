from __future__ import annotations

import textwrap
import threading
import time

import numpy as np
import pytest

from wds_optimizer.algorithm_api.models import (
    AlgorithmConfig,
    EvaluationResult,
    OptimizationProblem,
    PipeInfo,
)
from wds_optimizer.algorithm_api.runner import run_algorithm
from wds_optimizer.plugin_sandbox.api_v2 import make_sandboxed_api_v2_run
from wds_optimizer.plugin_sandbox.config import SandboxLimits
from wds_optimizer.plugin_sandbox.host import (
    PluginRuntimeError, SandboxLimitError, SandboxTimeout,
)
from wds_optimizer.algorithm_api.context import OptimizationCancelled
from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY
from wds_optimizer import plugins as plugins_mod


def make_problem():
    return OptimizationProblem(
        pipes=(
            PipeInfo("P1", True, 100.0),
            PipeInfo("P2", True, 150.0),
        ),
        diameters=np.array([100.0, 150.0, 200.0]),
        junction_names=("J1",),
        units="SI",
    )


def make_config():
    return AlgorithmConfig(
        seed=42, population_size=4, max_generations=3,
    )


class FakeEvaluator:
    def __init__(self, problem, *, cancellation_check=None):
        self.problem = problem
        self.constraint_policy = "deb_prefers"
        self.nfe = 0
        self.n_sim = 0
        self.closed = False
        self.cancellation_check = cancellation_check
        self._cache = set()

    def evaluate_population(self, population):
        values = np.asarray(population)
        if values.ndim != 2 or values.shape[0] != self.problem.n_variable_pipes:
            raise ValueError("invalid population")
        if self.cancellation_check is not None:
            self.cancellation_check()
        results = []
        for column in range(values.shape[1]):
            candidate = values[:, column]
            self.nfe += 1
            key = tuple(int(value) for value in candidate)
            if key not in self._cache:
                self.n_sim += 1
                self._cache.add(key)
            results.append(EvaluationResult(
                cost=float(np.sum(candidate) + 1),
                violation=0.0,
                feasible=True,
                converged=True,
            ))
        return tuple(results)

    def evaluate(self, candidate, *, return_hydraulics=False):
        if return_hydraulics:
            self.nfe += 1
            key = tuple(int(value) for value in candidate)
            if key not in self._cache:
                self.n_sim += 1
                self._cache.add(key)
            return EvaluationResult(
                cost=float(np.sum(candidate) + 1),
                violation=0.0,
                feasible=True,
                converged=True,
                pressures=np.array([45.0]),
                velocities=np.array([1.2]),
            )
        return self.evaluate_population(
            np.asarray(candidate).reshape(-1, 1)
        )[0]

    def close(self):
        self.closed = True


class Factory:
    def __init__(self, problem):
        self.problem = problem
        self.instances = []

    def __call__(self, *, cancellation_check):
        instance = FakeEvaluator(
            self.problem, cancellation_check=cancellation_check
        )
        self.instances.append(instance)
        return instance


def write_plugin(tmp_path, source):
    path = tmp_path / "api_v2_plugin.py"
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def test_sandboxed_api_v2_plugin_runs_through_standard_runner(tmp_path):
    plugin = write_plugin(tmp_path, """
        import numpy as np
        from wds_optimizer.algorithm_api import (
            AlgorithmResult, ConvergenceHistory, EvaluationResult
        )

        def run(problem, config, *, evaluator, context):
            population = np.array([[0, 1], [1, 1]], dtype=np.int64)
            evaluations = evaluator.evaluate_population(population)
            assert evaluator.prefers(evaluations[0], evaluations[1])
            context.report_progress(
                generation=1,
                max_generations=config.max_generations,
                metrics={"evaluated": len(evaluations)},
            )
            best = min(range(len(evaluations)),
                       key=lambda index: evaluations[index].cost)
            return AlgorithmResult(
                best_candidate=population[:, best],
                best_evaluation=EvaluationResult(
                    cost=-999.0, violation=0.0, feasible=True, converged=True,
                ),
                convergence=ConvergenceHistory(
                    best_cost=[evaluations[best].cost],
                    best_violation=[evaluations[best].violation],
                    best_feasible=[evaluations[best].feasible],
                ),
                diagnostics={"algorithm_specific": {
                    "worker": True,
                    "nfe_seen": evaluator.nfe,
                    "n_sim_seen": evaluator.n_sim,
                }},
            )
    """)
    problem = make_problem()
    factory = Factory(problem)
    progress = []
    algorithm = make_sandboxed_api_v2_run(
        plugin,
        limits=SandboxLimits(
            wall_timeout_s=10,
            use_job_object=False,
            guard_enabled=True,
        ),
    )
    from wds_optimizer.algorithm_api.runner import run_algorithm

    result = run_algorithm(
        algorithm,
        make_config(),
        evaluator_factory=factory,
        progress_callback=progress.append,
    )

    assert result.best_candidate.tolist() == [0, 1]
    assert result.best_evaluation.cost == 2.0
    assert result.diagnostics["nfe"] == 2
    assert result.diagnostics["n_sim"] == 2
    assert result.diagnostics["algorithm_specific"]["worker"] is True
    assert result.diagnostics["algorithm_specific"]["nfe_seen"] == 2
    assert result.diagnostics["algorithm_specific"]["n_sim_seen"] == 2
    # Sandbox telemetry is Host-owned; algorithm_specific is reserved for
    # diagnostics explicitly returned by the plugin.
    assert "sandbox" not in result.diagnostics["algorithm_specific"]
    assert progress == [{
        "generation": 1,
        "max_generations": 3,
        "metrics": {"evaluated": 2},
    }]
    assert factory.instances[0].closed


def test_api_v2_worker_cannot_import_private_runtime(tmp_path):
    plugin = write_plugin(tmp_path, """
        from wds_optimizer.algorithm_api.runtime import _EvaluationRuntime

        def run(problem, config, *, evaluator, context):
            raise AssertionError("private runtime import should be blocked")
    """)
    problem = make_problem()
    factory = Factory(problem)
    algorithm = make_sandboxed_api_v2_run(
        plugin,
        limits=SandboxLimits(
            wall_timeout_s=10,
            use_job_object=False,
            guard_enabled=True,
        ),
    )
    with pytest.raises(PluginRuntimeError, match="not available"):
        run_algorithm(algorithm, make_config(), evaluator_factory=factory)
    assert factory.instances[0].closed


def test_api_v2_worker_timeout_is_controlled_and_closes_evaluator(tmp_path):
    plugin = write_plugin(tmp_path, """
        def run(problem, config, *, evaluator, context):
            while True:
                pass
    """)
    problem = make_problem()
    factory = Factory(problem)
    algorithm = make_sandboxed_api_v2_run(
        plugin,
        limits=SandboxLimits(
            wall_timeout_s=3.0,
            use_job_object=False,
            guard_enabled=True,
        ),
    )
    with pytest.raises(SandboxTimeout):
        run_algorithm(algorithm, make_config(), evaluator_factory=factory)
    assert factory.instances[0].closed



def test_api_v2_single_evaluation_can_return_hydraulics(tmp_path):
    plugin = write_plugin(tmp_path, """
        import numpy as np
        from wds_optimizer.algorithm_api import (
            AlgorithmResult, ConvergenceHistory
        )

        def run(problem, config, *, evaluator, context):
            candidate = np.array([1, 0], dtype=np.int64)
            evaluation = evaluator.evaluate(
                candidate, return_hydraulics=True
            )
            return AlgorithmResult(
                best_candidate=candidate,
                best_evaluation=evaluation,
                convergence=ConvergenceHistory(
                    best_cost=[evaluation.cost],
                    best_violation=[evaluation.violation],
                    best_feasible=[evaluation.feasible],
                ),
                diagnostics={"algorithm_specific": {
                    "pressure": float(evaluation.pressures[0]),
                    "velocity": float(evaluation.velocities[0]),
                }},
            )
    """)
    problem = make_problem()
    factory = Factory(problem)
    algorithm = make_sandboxed_api_v2_run(
        plugin,
        limits=SandboxLimits(
            wall_timeout_s=10, use_job_object=False, guard_enabled=True,
        ),
    )
    result = run_algorithm(
        algorithm, make_config(), evaluator_factory=factory,
    )
    assert result.diagnostics["algorithm_specific"] == {
        "pressure": 45.0, "velocity": 1.2,
    }
    # The returned best evaluation is freshly reconstructed by the Host.
    assert result.best_evaluation.pressures is None


def test_api_v2_evaluation_budget_is_enforced_by_host(tmp_path):
    plugin = write_plugin(tmp_path, """
        import numpy as np
        from wds_optimizer.algorithm_api import (
            AlgorithmResult, ConvergenceHistory
        )

        def run(problem, config, *, evaluator, context):
            evaluator.evaluate_population(
                np.array([[0, 1], [1, 0]], dtype=np.int64)
            )
            return AlgorithmResult(
                best_candidate=None,
                best_evaluation=None,
                convergence=ConvergenceHistory(
                    best_cost=[], best_violation=[], best_feasible=[],
                ),
            )
    """)
    problem = make_problem()
    factory = Factory(problem)
    algorithm = make_sandboxed_api_v2_run(
        plugin,
        limits=SandboxLimits(
            max_evaluations=1, wall_timeout_s=10,
            use_job_object=False, guard_enabled=True,
        ),
    )
    with pytest.raises(SandboxLimitError, match="evaluation budget"):
        run_algorithm(algorithm, make_config(), evaluator_factory=factory)
    assert factory.instances[0].closed


def test_api_v2_cancellation_is_forwarded_to_worker(tmp_path):
    plugin = write_plugin(tmp_path, """
        def run(problem, config, *, evaluator, context):
            while True:
                context.check_cancelled()
    """)
    problem = make_problem()
    factory = Factory(problem)
    cancelled = threading.Event()
    algorithm = make_sandboxed_api_v2_run(
        plugin,
        limits=SandboxLimits(
            wall_timeout_s=10, cancel_grace_s=2,
            use_job_object=False, guard_enabled=True,
        ),
    )
    errors = []

    def execute():
        try:
            run_algorithm(
                algorithm, make_config(), evaluator_factory=factory,
                cancellation_check=cancelled.is_set,
            )
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=execute)
    thread.start()
    time.sleep(0.5)
    cancelled.set()
    thread.join(timeout=8)

    assert not thread.is_alive()
    assert errors and isinstance(errors[0], OptimizationCancelled)
    assert factory.instances[0].closed



def test_api_v2_plugin_is_inspected_and_registered_in_worker(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "1")
    monkeypatch.setattr(plugins_mod, "plugins_dir", lambda: tmp_path)
    plugins_mod.reset_plugins()
    plugin = write_plugin(tmp_path, """
        from wds_optimizer.algorithm_api import AlgorithmResult

        ALGORITHM_META = {
            "api_version": 2,
            "short_id": "P3_V2_TEST",
            "display_name": "P3 API v2 test",
            "category": "test",
            "paper_faithful": False,
            "description": "Test plugin for the API v2 sandbox bridge.",
            "references": [],
            "params": [{
                "key": "mode",
                "name": "mode",
                "display_name": "Mode",
                "type": "str",
                "default": "normal",
                "description": "Execution mode.",
                "maps_to": None,
            }],
            "constraint_policy": "deb_prefers",
        }

        def run(problem, config, *, evaluator, context):
            raise RuntimeError("inspection must not execute run()")
    """)
    try:
        result = plugins_mod.load_plugin_from_file(
            plugin, trust=True,
        )
        assert result.status == "loaded", result.error
        entry = ALGORITHM_REGISTRY["P3_V2_TEST"]
        assert entry["meta"]["api_version"] == 2
        assert entry["run"]._wds_api_version == 2
        assert entry["run"]._wds_sandboxed is True

        # Consent is tied to the exact source bytes inspected at load time.
        plugin.write_text(
            "def run(problem, config, *, evaluator, context):\\n"
            "    raise RuntimeError('modified source was executed')\\n",
            encoding="utf-8",
        )
        with pytest.raises(
            PluginRuntimeError, match="source changed after approval"
        ):
            run_algorithm(
                entry["run"], make_config(),
                evaluator_factory=Factory(make_problem()),
            )
    finally:
        plugins_mod.reset_plugins()


def test_api_v2_plugin_rejects_legacy_entrypoint_signature(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "1")
    monkeypatch.setattr(plugins_mod, "plugins_dir", lambda: tmp_path)
    plugins_mod.reset_plugins()
    plugin = write_plugin(tmp_path, """
        ALGORITHM_META = {
            "api_version": 2,
            "short_id": "P3_V2_BAD",
            "display_name": "Bad API v2 test",
            "category": "test",
            "paper_faithful": False,
            "description": "Invalid entrypoint signature.",
            "references": [],
            "params": [],
            "constraint_policy": "deb_prefers",
        }

        def run(problem, config):
            return None
    """)
    try:
        result = plugins_mod.load_plugin_from_file(
            plugin, trust=True,
        )
        assert result.status == "failed"
        assert "evaluator" in result.error and "context" in result.error
        assert "P3_V2_BAD" not in ALGORITHM_REGISTRY
    finally:
        plugins_mod.reset_plugins()



def test_remote_evaluator_preserves_cache_hit_counter_semantics(tmp_path):
    plugin = write_plugin(tmp_path, """
        import numpy as np
        from wds_optimizer.algorithm_api import (
            AlgorithmResult, ConvergenceHistory
        )

        def run(problem, config, *, evaluator, context):
            population = np.array([[0, 0], [1, 1]], dtype=np.int64)
            evaluations = evaluator.evaluate_population(population)
            return AlgorithmResult(
                best_candidate=population[:, 0],
                best_evaluation=evaluations[0],
                convergence=ConvergenceHistory(
                    best_cost=[evaluations[0].cost],
                    best_violation=[evaluations[0].violation],
                    best_feasible=[evaluations[0].feasible],
                ),
                diagnostics={"algorithm_specific": {
                    "nfe_seen": evaluator.nfe,
                    "n_sim_seen": evaluator.n_sim,
                }},
            )
    """)
    factory = Factory(make_problem())
    result = run_algorithm(
        make_sandboxed_api_v2_run(
            plugin,
            limits=SandboxLimits(
                wall_timeout_s=10, use_job_object=False, guard_enabled=True,
            ),
        ),
        make_config(),
        evaluator_factory=factory,
    )
    specific = result.diagnostics["algorithm_specific"]
    assert specific["nfe_seen"] == 2
    assert specific["n_sim_seen"] == 1
    assert result.diagnostics["nfe"] == 2
    assert result.diagnostics["n_sim"] == 1


def test_host_evaluates_a_final_candidate_never_requested_by_worker(tmp_path):
    plugin = write_plugin(tmp_path, """
        import numpy as np
        from wds_optimizer.algorithm_api import (
            AlgorithmResult, ConvergenceHistory, EvaluationResult
        )

        def run(problem, config, *, evaluator, context):
            return AlgorithmResult(
                best_candidate=np.array([2, 2], dtype=np.int64),
                best_evaluation=EvaluationResult(
                    cost=0.0, violation=0.0,
                    feasible=True, converged=True,
                ),
                convergence=ConvergenceHistory(
                    best_cost=[], best_violation=[], best_feasible=[],
                ),
                diagnostics={"algorithm_specific": {"returned_unseen": True}},
            )
    """)
    factory = Factory(make_problem())
    result = run_algorithm(
        make_sandboxed_api_v2_run(
            plugin,
            limits=SandboxLimits(
                wall_timeout_s=10, use_job_object=False, guard_enabled=True,
            ),
        ),
        make_config(),
        evaluator_factory=factory,
    )
    assert result.best_candidate.tolist() == [2, 2]
    assert result.best_evaluation.cost == 5.0
    assert result.diagnostics["nfe"] == 1
    assert result.diagnostics["n_sim"] == 1



def test_api_v2_worker_cannot_import_legacy_internal_modules(tmp_path):
    plugin = write_plugin(tmp_path, """
        from wds_optimizer.optimization.evaluate import evaluate_population

        def run(problem, config, *, evaluator, context):
            raise AssertionError("legacy internal import should be blocked")
    """)
    factory = Factory(make_problem())
    algorithm = make_sandboxed_api_v2_run(
        plugin,
        limits=SandboxLimits(
            wall_timeout_s=10, use_job_object=False, guard_enabled=True,
        ),
    )
    with pytest.raises(PluginRuntimeError, match="not available"):
        run_algorithm(algorithm, make_config(), evaluator_factory=factory)
    assert factory.instances[0].closed



def test_api_v2_worker_blocks_direct_reads_of_internal_package_source(tmp_path):
    plugin = write_plugin(tmp_path, """
        from pathlib import Path
        import wds_optimizer
        from wds_optimizer.algorithm_api import (
            AlgorithmResult, ConvergenceHistory
        )

        def run(problem, config, *, evaluator, context):
            package_root = Path(next(iter(wds_optimizer.__path__)))
            internal_source = package_root / "api.py"
            try:
                internal_source.read_text(encoding="utf-8")
            except PermissionError:
                blocked = True
            else:
                blocked = False
            if not blocked:
                raise AssertionError("internal package source was readable")
            return AlgorithmResult(
                best_candidate=None,
                best_evaluation=None,
                convergence=ConvergenceHistory(
                    best_cost=[], best_violation=[], best_feasible=[],
                ),
                diagnostics={"algorithm_specific": {"read_blocked": blocked}},
            )
    """)
    factory = Factory(make_problem())
    result = run_algorithm(
        make_sandboxed_api_v2_run(
            plugin,
            limits=SandboxLimits(
                wall_timeout_s=10, use_job_object=False, guard_enabled=True,
            ),
        ),
        make_config(),
        evaluator_factory=factory,
    )
    assert result.diagnostics["algorithm_specific"]["read_blocked"] is True



def test_host_validates_unrequested_final_candidate_outside_plugin_budget(tmp_path):
    plugin = write_plugin(tmp_path, """
        import numpy as np
        from wds_optimizer.algorithm_api import (
            AlgorithmResult, ConvergenceHistory, EvaluationResult,
        )

        def run(problem, config, *, evaluator, context):
            evaluator.evaluate(np.array([0, 0], dtype=np.int64))
            return AlgorithmResult(
                best_candidate=np.array([2, 2], dtype=np.int64),
                best_evaluation=EvaluationResult(
                    cost=0.0, violation=0.0,
                    feasible=True, converged=True,
                ),
                convergence=ConvergenceHistory(
                    best_cost=[], best_violation=[], best_feasible=[],
                ),
            )
    """)
    factory = Factory(make_problem())
    algorithm = make_sandboxed_api_v2_run(
        plugin,
        limits=SandboxLimits(
            max_evaluations=1, wall_timeout_s=10,
            use_job_object=False, guard_enabled=True,
        ),
    )
    result = run_algorithm(
        algorithm, make_config(), evaluator_factory=factory,
    )
    assert result.best_candidate.tolist() == [2, 2]
    assert result.best_evaluation.cost == 5.0
    # One plugin request plus one Host-owned final integrity evaluation.
    assert result.diagnostics["nfe"] == 2
    assert result.diagnostics["n_sim"] == 2
    assert factory.instances[0].closed
