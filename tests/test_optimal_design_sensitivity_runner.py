import numpy as np
import pytest

from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY
from wds_optimizer.experiments.optimal_design_sensitivity import runner
from wds_optimizer.experiments.optimal_design_sensitivity.schema import RunStatus
from wds_optimizer.hydraulics.fast_solver import FastSolverUnavailable
from wds_optimizer.hydraulics.results import HydraulicResult


class _Link:
    def __init__(self, length, diameter):
        self.length = length
        self.diameter = diameter


class _Network:
    def __init__(self, demand=1.0):
        self.pipe_name_list = ["p1", "p2"]
        self.junction_name_list = ["j1"]
        self.links = {
            "p1": _Link(100.0, 0.3),
            "p2": _Link(200.0, 0.4),
        }
        self.demand = demand

    def get_link(self, name):
        return self.links[name]


def _baseline_problem():
    return {
        "wn": _Network(),
        "pipe_names": ["p1", "p2"],
        "junction_names": ["j1"],
        "Din": np.array([0.1, 0.2]),
        "Cost": np.array([1.0, 2.0]),
        "D": np.array([0.1, 0.2]),
        "NP": 2,
        "L": np.array([100.0, 200.0]),
        "InitialD": np.array([0.3, 0.4]),
        "FixedPipes": np.array([], dtype=int),
        "VariablePipes": np.array([0, 1]),
        "Constraints": {
            "Pmin": {"enabled": True, "value": 30.0},
            "Pmax": {"enabled": False, "value": 100.0},
            "Vmin": {"enabled": False, "value": 0.0},
            "Vmax": {"enabled": False, "value": 3.0},
        },
        "Units": {"System": "SI"},
    }


class _FakeSolver:
    def __init__(self, pressure=40.0):
        self.pressure = pressure
        self.closed = False
        self.calls = []

    def solve_result(self, diameters):
        self.calls.append(np.asarray(diameters).copy())
        return HydraulicResult(
            pressures=np.array([self.pressure]),
            velocities=np.array([1.0, 1.2]),
            flows=np.array([0.01, -0.02]),
            converged=True,
            warnings=("synthetic warning",),
        )

    def close(self):
        self.closed = True


def test_single_run_uses_fresh_problem_cache_solver_and_exact_seed(monkeypatch):
    baseline = _baseline_problem()
    scenario = _Network(demand=1.1)
    solvers = []
    observed = []

    def fake_solver(problem):
        solver = _FakeSolver()
        solvers.append(solver)
        return solver

    def fake_sade(problem, config, **kwargs):
        observed.append((problem, config, kwargs["meta"]))
        assert problem["_solver"] is solvers[-1]
        assert config.Seed == 12345
        assert config.Cache == {}
        assert config.Restart.Enabled is False
        assert config.Parallel.Enabled is False
        assert config.constraint_policy == "deb_prefers"
        return 500.0, np.array([0.1, 0.2]), np.array([500.0]), True

    monkeypatch.setattr(runner, "_validated_solver", fake_solver)
    monkeypatch.setitem(ALGORITHM_REGISTRY["SADE"], "run", fake_sade)

    first = runner.run_sade_once(
        baseline, scenario, 12345, population_size=8, max_generations=4
    )
    second = runner.run_sade_once(
        baseline, scenario, 12345, population_size=8, max_generations=4
    )

    assert first.status is RunStatus.SUCCESS
    assert second.status is RunStatus.SUCCESS
    assert first.feasible is True
    assert first.optimizer_feasible is True
    assert first.aggregate_violation == pytest.approx(0.0)
    assert first.score == pytest.approx(500.0)
    assert first.backend == "fast_epanet"
    assert first.hydraulic is not None
    assert np.array_equal(first.hydraulic.flows, [0.01, -0.02])
    assert first.margins["Pmin"].minimum_margin == pytest.approx(10.0)
    assert len(observed) == 2
    assert observed[0][0] is not observed[1][0]
    assert observed[0][0]["wn"] is not observed[1][0]["wn"]
    assert observed[0][1].Cache is not observed[1][1].Cache
    assert len(solvers) == 2
    assert all(solver.closed for solver in solvers)
    assert len(solvers[0].calls) == len(solvers[1].calls) == 1
    assert scenario.demand == pytest.approx(1.1)
    assert baseline["wn"].demand == pytest.approx(1.0)


def test_single_run_fails_closed_when_fast_solver_cannot_start(monkeypatch):
    called = []

    def unavailable(_problem):
        raise FastSolverUnavailable("synthetic startup mismatch")

    def should_not_run(*_args, **_kwargs):
        called.append(True)
        raise AssertionError("SADE must not run without Fast EPANET")

    monkeypatch.setattr(runner, "_validated_solver", unavailable)
    monkeypatch.setitem(ALGORITHM_REGISTRY["SADE"], "run", should_not_run)

    result = runner.run_sade_once(
        _baseline_problem(), _Network(), 7,
        population_size=8, max_generations=4,
    )

    assert result.status is RunStatus.FAILED
    assert result.error_type == "FastSolverUnavailable"
    assert "synthetic startup mismatch" in result.error_message
    assert called == []


def test_single_run_marks_hydraulic_feasibility_disagreement_as_failed(monkeypatch):
    solver = _FakeSolver(pressure=20.0)

    monkeypatch.setattr(runner, "_validated_solver", lambda _problem: solver)

    def fake_sade(_problem, _config, **_kwargs):
        # The optimizer claims feasible, but independent hydraulic
        # re-evaluation is below Pmin and must fail the consistency gate.
        return 500.0, np.array([0.1, 0.2]), np.array([500.0]), True

    monkeypatch.setitem(ALGORITHM_REGISTRY["SADE"], "run", fake_sade)

    result = runner.run_sade_once(
        _baseline_problem(), _Network(), 8,
        population_size=8, max_generations=4,
    )

    assert result.status is RunStatus.FAILED
    assert result.error_type == "ValueError"
    assert "feasibility differs" in result.error_message
    assert result.position.tolist() == [0.1, 0.2]
    assert result.hydraulic is not None
    assert result.hydraulic.pressures.tolist() == [20.0]
    assert result.optimizer_feasible is True
    assert result.feasible is False
    assert solver.closed is True


def test_single_run_retains_partial_best_so_far(monkeypatch):
    solver = _FakeSolver()
    monkeypatch.setattr(runner, "_validated_solver", lambda _problem: solver)

    def cancelled_sade(_problem, _config, **_kwargs):
        from wds_optimizer.algorithms.sade import SADECancelled
        raise SADECancelled(
            partial=(500.0, np.array([0.1, 0.2]), np.array([500.0]), True)
        )

    monkeypatch.setitem(ALGORITHM_REGISTRY["SADE"], "run", cancelled_sade)

    result = runner.run_sade_once(
        _baseline_problem(), _Network(), 9,
        population_size=8, max_generations=4,
    )

    assert result.status is RunStatus.PARTIAL
    assert result.feasible is True
    assert result.position.tolist() == [0.1, 0.2]
    assert solver.closed is True


def test_fixed_design_evaluation_uses_fast_solver_and_preserves_cost(monkeypatch):
    solver = _FakeSolver(pressure=35.0)
    monkeypatch.setattr(runner, "_validated_solver", lambda _problem: solver)

    result = runner.evaluate_fixed_design_once(
        _baseline_problem(), _Network(demand=0.9), [0.1, 0.2], 123
    )

    assert result.status is RunStatus.SUCCESS
    assert result.diagnostics["evaluation_type"] == "fixed_design"
    assert result.score == pytest.approx(500.0)
    assert result.feasible is True
    assert result.optimizer_feasible is None
    assert result.hydraulic is not None
    assert result.hydraulic.flows.tolist() == [0.01, -0.02]
    assert result.margins["Pmin"].minimum_margin == pytest.approx(5.0)
    assert solver.closed is True


def test_fixed_design_nonconvergence_is_recorded_as_infeasible_evidence(monkeypatch):
    class NonConvergedSolver(_FakeSolver):
        def solve_result(self, diameters):
            self.calls.append(np.asarray(diameters).copy())
            return HydraulicResult(
                pressures=None, velocities=None, flows=None,
                converged=False, warnings=("non-converged",),
            )

    solver = NonConvergedSolver()
    monkeypatch.setattr(runner, "_validated_solver", lambda _problem: solver)

    result = runner.evaluate_fixed_design_once(
        _baseline_problem(), _Network(), [0.1, 0.2], 124
    )

    assert result.status is RunStatus.SUCCESS
    assert result.feasible is False
    assert result.aggregate_violation == pytest.approx(runner.INVALID_VIOLATION)
    assert result.hydraulic is not None
    assert result.hydraulic.converged is False
    assert result.margins is None
    assert solver.closed is True
