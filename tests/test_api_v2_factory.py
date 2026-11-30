import numpy as np
import pytest

import wds_optimizer.api as api
from wds_optimizer.algorithm_api.evaluator import Evaluator


@pytest.fixture
def legacy_problem():
    return {
        "wn": object(),
        "pipe_names": ["P1", "P2", "P3"],
        "junction_names": ["J1", "J2"],
        "D": np.array([100.0, 200.0, 300.0]),
        "Cost": np.array([10.0, 20.0, 30.0]),
        "L": np.array([100.0, 200.0, 300.0]),
        "InitialD": np.array([100.0, 150.0, 200.0]),
        "VariablePipes": np.array([0, 2]),
        "FixedPipes": np.array([1]),
        "Constraints": {
            "Pmin": {"enabled": True, "value": 30.0},
            "Pmax": {"enabled": False, "value": 100.0},
            "Vmin": {"enabled": False, "value": 0.0},
            "Vmax": {"enabled": True, "value": 2.5},
        },
        "Units": {
            "System": "SI",
            "pressure": "m",
            "velocity": "m/s",
        },
    }


def test_factory_preserves_pipe_order_and_variable_mapping(
    legacy_problem,
):
    evaluator = api._build_evaluator(legacy_problem)

    try:
        problem = evaluator.problem

        assert problem.pipe_names == ("P1", "P2", "P3")
        assert problem.variable_pipe_names == ("P1", "P3")
        assert problem.fixed_pipe_names == ("P2",)

        assert [
            pipe.initial_diameter for pipe in problem.pipes
        ] == [100.0, 150.0, 200.0]

        assert problem.n_pipes == 3
        assert problem.n_variable_pipes == 2
    finally:
        evaluator.close()


def test_factory_preserves_junction_order_and_units(
    legacy_problem,
):
    evaluator = api._build_evaluator(legacy_problem)

    try:
        assert evaluator.problem.junction_names == ("J1", "J2")
        assert evaluator.problem.units == "SI"
    finally:
        evaluator.close()


@pytest.mark.parametrize("system", ["SI", "US"])
def test_factory_maps_system_units(legacy_problem, system):
    legacy_problem["Units"]["System"] = system

    evaluator = api._build_evaluator(legacy_problem)

    try:
        assert evaluator.problem.units == system
    finally:
        evaluator.close()


def test_factory_creates_independent_readonly_diameters(
    legacy_problem,
):
    original = legacy_problem["D"].copy()

    evaluator = api._build_evaluator(legacy_problem)

    try:
        diameters = evaluator.problem.diameters

        np.testing.assert_array_equal(diameters, original)

        assert not np.shares_memory(
            diameters,
            legacy_problem["D"],
        )
        assert not diameters.flags.writeable

        legacy_problem["D"][0] = 999.0

        assert diameters[0] == 100.0

        with pytest.raises(ValueError):
            diameters[0] = 500.0
    finally:
        evaluator.close()


def test_factory_does_not_expose_runtime_data_on_public_problem(
    legacy_problem,
):
    evaluator = api._build_evaluator(legacy_problem)

    try:
        problem = evaluator.problem

        internal_names = {
            "wn",
            "unit_costs",
            "pipe_lengths",
            "constraints",
            "backend",
            "_runtime",
            "_cache",
        }

        assert not internal_names.intersection(
            vars(problem)
        )

        assert not hasattr(problem, "wn")
        assert not hasattr(problem, "unit_costs")
        assert not hasattr(problem, "constraints")
        assert not hasattr(problem, "backend")
    finally:
        evaluator.close()


def test_factory_transfers_runtime_ownership_to_evaluator(
    legacy_problem,
):
    evaluator = api._build_evaluator(legacy_problem)

    runtime = evaluator._runtime

    assert isinstance(evaluator, Evaluator)
    assert not evaluator.is_closed
    assert not runtime.is_closed

    evaluator.close()

    assert evaluator.is_closed
    assert runtime.is_closed


def test_factory_closes_runtime_if_evaluator_construction_fails(
    legacy_problem,
    monkeypatch,
):
    created_runtimes = []
    original_runtime_class = api._EvaluationRuntime

    def tracking_runtime(problem):
        runtime = original_runtime_class(problem)
        created_runtimes.append(runtime)
        return runtime

    def failing_evaluator(*args, **kwargs):
        raise RuntimeError("simulated evaluator construction failure")

    monkeypatch.setattr(
        api,
        "_EvaluationRuntime",
        tracking_runtime,
    )
    monkeypatch.setattr(
        api,
        "Evaluator",
        failing_evaluator,
    )

    with pytest.raises(
        RuntimeError,
        match="simulated evaluator construction failure",
    ):
        api._build_evaluator(legacy_problem)

    assert len(created_runtimes) == 1
    assert created_runtimes[0].is_closed
