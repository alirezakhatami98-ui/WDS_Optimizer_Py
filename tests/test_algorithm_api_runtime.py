
import numpy as np
import pytest

from wds_optimizer.algorithm_api.runtime import _EvaluationRuntime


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
        "Units": {"pressure": "m", "velocity": "m/s"},
    }


def test_runtime_copies_numeric_data_and_metadata(legacy_problem):
    runtime = _EvaluationRuntime(legacy_problem)

    assert runtime.pipe_names == ("P1", "P2", "P3")
    assert runtime.junction_names == ("J1", "J2")
    np.testing.assert_array_equal(runtime.diameters, [100, 200, 300])
    np.testing.assert_array_equal(runtime.unit_costs, [10, 20, 30])
    np.testing.assert_array_equal(runtime.pipe_lengths, [100, 200, 300])
    np.testing.assert_array_equal(
        runtime.initial_diameters, [100, 150, 200]
    )
    np.testing.assert_array_equal(runtime.variable_pipe_indices, [0, 2])
    np.testing.assert_array_equal(runtime.fixed_pipe_indices, [1])


def test_runtime_arrays_are_read_only(legacy_problem):
    runtime = _EvaluationRuntime(legacy_problem)

    with pytest.raises(ValueError):
        runtime.diameters[0] = 999

    with pytest.raises(ValueError):
        runtime.initial_diameters[0] = 999


def test_runtime_is_independent_from_legacy_problem_mutations(
    legacy_problem,
):
    runtime = _EvaluationRuntime(legacy_problem)

    legacy_problem["D"][0] = 999
    legacy_problem["L"][0] = 999
    legacy_problem["InitialD"][0] = 999
    legacy_problem["Constraints"]["Pmin"]["value"] = 999
    legacy_problem["Units"]["pressure"] = "changed"

    assert runtime.diameters[0] == 100
    assert runtime.pipe_lengths[0] == 100
    assert runtime.initial_diameters[0] == 100
    assert runtime.constraints["Pmin"]["value"] == 30
    assert runtime.units["pressure"] == "m"


def test_runtime_owns_the_network_reference(legacy_problem):
    runtime = _EvaluationRuntime(legacy_problem)

    assert runtime.wn is legacy_problem["wn"]


def test_runtime_close_is_idempotent_and_releases_network(
    legacy_problem,
):
    runtime = _EvaluationRuntime(legacy_problem)

    runtime.close()
    runtime.close()

    assert runtime.is_closed

    with pytest.raises(RuntimeError, match="closed"):
        _ = runtime.wn


def test_runtime_context_manager_closes_on_exit(legacy_problem):
    runtime = _EvaluationRuntime(legacy_problem)

    with runtime as active:
        assert active is runtime
        assert active.wn is legacy_problem["wn"]

    assert runtime.is_closed


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("D", np.array([100.0, 100.0])),
        ("Cost", np.array([10.0])),
        ("L", np.array([100.0])),
        ("InitialD", np.array([100.0])),
        ("VariablePipes", np.array([0, 0])),
        ("FixedPipes", np.array([3])),
    ],
)
def test_runtime_rejects_inconsistent_legacy_data(
    legacy_problem, field, value
):
    legacy_problem[field] = value

    with pytest.raises((TypeError, ValueError)):
        _EvaluationRuntime(legacy_problem)


def test_runtime_rejects_incomplete_pipe_partition(legacy_problem):
    legacy_problem["FixedPipes"] = np.array([], dtype=int)

    with pytest.raises(ValueError, match="partition"):
        _EvaluationRuntime(legacy_problem)


def test_runtime_rejects_missing_required_field(legacy_problem):
    del legacy_problem["wn"]

    with pytest.raises(ValueError, match="missing"):
        _EvaluationRuntime(legacy_problem)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("VariablePipes", np.array([0.5, 2.0])),
        ("VariablePipes", np.array([True, False])),
        ("VariablePipes", np.array(["0", "2"])),
        ("FixedPipes", np.array([1.5])),
        ("FixedPipes", np.array([True])),
    ],
)
def test_runtime_rejects_non_integer_pipe_indices(
    legacy_problem, field, value
):
    legacy_problem[field] = value

    with pytest.raises(TypeError, match="integers"):
        _EvaluationRuntime(legacy_problem)


def test_runtime_closes_even_when_backend_cleanup_fails(
    legacy_problem,
):
    runtime = _EvaluationRuntime(legacy_problem)

    class FailingBackend:
        def __init__(self):
            self.close_calls = 0

        def close(self):
            self.close_calls += 1
            raise RuntimeError("backend cleanup failed")

    backend = FailingBackend()
    runtime._backend = backend

    with pytest.raises(
        RuntimeError,
        match="backend cleanup failed",
    ):
        runtime.close()

    assert runtime.is_closed
    assert runtime._wn is None
    assert backend.close_calls == 1

    # A second close must not retry failed backend cleanup.
    runtime.close()

    assert backend.close_calls == 1