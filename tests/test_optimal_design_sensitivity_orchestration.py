import numpy as np

from wds_optimizer.experiments.optimal_design_sensitivity import orchestration
from wds_optimizer.experiments.optimal_design_sensitivity.runner import SingleRunResult
from wds_optimizer.experiments.optimal_design_sensitivity.schema import RunStage, RunStatus
from wds_optimizer.algorithms.config import SADEConfig


class _Network:
    def __init__(self):
        self.pipe_name_list = ["p1", "p2"]
        self.junction_name_list = ["j1"]
        self.links = {
            "p1": type("Link", (), {"length": 100.0, "diameter": 0.3})(),
            "p2": type("Link", (), {"length": 200.0, "diameter": 0.4})(),
        }

    def get_link(self, name):
        return self.links[name]


def _problem():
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


def _result(seed, *, status=RunStatus.SUCCESS, position=None):
    return SingleRunResult(
        status=status,
        seed=seed,
        score=500.0 if position is not None else None,
        position=None if position is None else np.asarray(position, dtype=float),
        feasible=True if position is not None else None,
    )


def _spec(*, scenarios=None):
    return orchestration.NetworkStudySpec(
        baseline_problem=_problem(),
        perturbed_networks=scenarios or {"demand_low": _Network(), "roughness_high": _Network()},
        population_size=8,
        max_generations=4,
        sade_config=SADEConfig(),
    )


def test_orchestrator_runs_a_b_c_and_reuses_stage_a_baseline(monkeypatch):
    optimized = []
    fixed = []

    def fake_optimize(problem, network, seed, **kwargs):
        optimized.append((network, seed, kwargs))
        return _result(seed, position=[0.1, 0.2])

    def fake_fixed(problem, network, position, seed, **kwargs):
        fixed.append((network, np.asarray(position).copy(), seed))
        return _result(seed, position=position)

    monkeypatch.setattr(orchestration, "run_sade_once", fake_optimize)
    monkeypatch.setattr(orchestration, "evaluate_fixed_design_once", fake_fixed)

    execution = orchestration.run_study_matrix(
        "pilot", {"hanoi": _spec()}, [11, 22]
    )

    assert len(optimized) == 2 * (1 + 2)  # Stage A + two Stage C scenarios.
    assert len(fixed) == 2 * 2             # Two Stage B perturbed scenarios.
    for seed in (11, 22):
        stage_a = execution.get("hanoi", RunStage.BASELINE_OPTIMIZATION, "baseline", seed)
        stage_b_base = execution.get("hanoi", RunStage.FIXED_DESIGN, "baseline", seed)
        assert stage_b_base is stage_a
        assert execution.stage_b_baseline_references[
            next(key for key in execution.runs if key.stage is RunStage.FIXED_DESIGN
                 and key.scenario_id == "baseline" and key.seed == seed)
        ].stage is RunStage.BASELINE_OPTIMIZATION
        assert stage_a.position.tolist() == [0.1, 0.2]
        for scenario in ("demand_low", "roughness_high"):
            assert execution.get("hanoi", RunStage.FIXED_DESIGN, scenario, seed).status is RunStatus.SUCCESS
            assert execution.get("hanoi", RunStage.REOPTIMIZATION, scenario, seed).status is RunStatus.SUCCESS

    # All Stage C optimizations receive the exact paired seed sequence.
    assert [item[1] for item in optimized] == [11, 11, 11, 22, 22, 22]


def test_stage_c_is_independent_when_stage_a_fails(monkeypatch):
    calls = []

    def fake_optimize(problem, network, seed, **kwargs):
        calls.append(seed)
        if len(calls) == 1:
            return _result(seed, status=RunStatus.FAILED)
        return _result(seed, position=[0.1, 0.2])

    def should_not_evaluate(*args, **kwargs):
        raise AssertionError("Stage B fixed design must not run without Stage A design")

    monkeypatch.setattr(orchestration, "run_sade_once", fake_optimize)
    monkeypatch.setattr(orchestration, "evaluate_fixed_design_once", should_not_evaluate)

    execution = orchestration.run_study_matrix("failure-case", {"twoloop": _spec()}, [17])

    assert execution.get("twoloop", RunStage.BASELINE_OPTIMIZATION, "baseline", 17).status is RunStatus.FAILED
    assert execution.get("twoloop", RunStage.FIXED_DESIGN, "demand_low", 17).status is RunStatus.NOT_STARTED
    assert execution.get("twoloop", RunStage.REOPTIMIZATION, "demand_low", 17).status is RunStatus.SUCCESS
    assert len(calls) == 3


def test_cancelled_study_marks_unattempted_runs_not_started(monkeypatch):
    def should_not_run(*args, **kwargs):
        raise AssertionError("No work should start after cancellation")

    monkeypatch.setattr(orchestration, "run_sade_once", should_not_run)
    monkeypatch.setattr(orchestration, "evaluate_fixed_design_once", should_not_run)

    execution = orchestration.run_study_matrix(
        "cancelled", {"hanoi": _spec()}, [3], cancel_callback=lambda: True
    )

    assert all(result.status is RunStatus.NOT_STARTED for result in execution.runs.values())
    assert len(execution.runs) == 1 + 1 + 2 + 2


def test_stage_b_rejects_changed_fixed_design_cost(monkeypatch):
    def fake_optimize(problem, network, seed, **kwargs):
        return _result(seed, position=[0.1, 0.2])

    def fake_fixed(problem, network, position, seed, **kwargs):
        result = _result(seed, position=position)
        return SingleRunResult(
            status=RunStatus.SUCCESS,
            seed=seed,
            score=501.0,
            position=np.asarray(position, dtype=float),
            feasible=True,
        )

    monkeypatch.setattr(orchestration, "run_sade_once", fake_optimize)
    monkeypatch.setattr(orchestration, "evaluate_fixed_design_once", fake_fixed)

    execution = orchestration.run_study_matrix(
        "cost-invariant", {"hanoi": _spec(scenarios={"demand_high": _Network()})}, [19]
    )

    result = execution.get("hanoi", RunStage.FIXED_DESIGN, "demand_high", 19)
    assert result.status is RunStatus.FAILED
    assert result.error_type == "FixedDesignCostInvariantError"



def test_progress_callback_factory_is_keyed_for_stage_a_and_stage_c(monkeypatch):
    received = []

    def fake_optimize(problem, network, seed, **kwargs):
        callback = kwargs.get("progress_callback")
        assert callback is not None
        callback({
            "Generation": 1,
            "MaxGenerations": 4,
            "BestCost": 500.0,
            "Feasible": True,
            "InitialFeasible": False,
        })
        received.append(kwargs)
        return _result(seed, position=[0.1, 0.2])

    monkeypatch.setattr(orchestration, "run_sade_once", fake_optimize)
    keys = []

    def callback_factory(key):
        keys.append(key)
        return lambda event: None

    orchestration.run_study_matrix(
        "progress-study",
        {"hanoi": _spec(scenarios={"demand_low": _Network()})},
        [29],
        progress_callback_factory=callback_factory,
    )

    assert len(received) == 2
    assert len(keys) == 2
    assert keys[0].stage is RunStage.BASELINE_OPTIMIZATION
    assert keys[0].scenario_id == "baseline"
    assert keys[1].stage is RunStage.REOPTIMIZATION
    assert keys[1].scenario_id == "demand_low"
    assert all(call["progress_callback"] is not None for call in received)
