"""Tests for the bundled sample plugin's live progress cadence."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import numpy as np

_SAMPLE_PATH = Path(__file__).resolve().parents[1] / "plugins" / "sample_plugin.py"
_SPEC = importlib.util.spec_from_file_location("wds_test_sample_plugin", _SAMPLE_PATH)
sample_plugin = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sample_plugin)


def test_random_search_reports_periodic_finite_infeasible_progress(monkeypatch):
    calls = 0

    def evaluate_population(pop, problem, cache):
        nonlocal calls
        calls += 1
        return (
            np.array([1000.0 - calls]),
            np.array([1.0]),
            np.array([False]),
        )

    monkeypatch.setattr(
        "wds_optimizer.optimization.evaluate.evaluate_population",
        evaluate_population,
    )
    monkeypatch.setattr(
        "wds_optimizer.optimization.policies.get_policy",
        lambda _name: lambda cost, violation, best_cost, best_violation: (
            violation < best_violation
            or (violation == best_violation and cost < best_cost)
        ),
    )

    config = SimpleNamespace(
        Seed=7,
        NS=1,
        MaxGen=500,
        constraint_policy="deb_prefers",
        extra={"MyRandomSearch": {"my_iters": 1}},
        Cache={},
    )
    problem = {
        "VariablePipes": np.array([0]),
        "D": np.array([100.0, 200.0]),
        "InitialD": np.array([100.0]),
    }
    progress = []

    sample_plugin.run(problem, config, progress_callback=progress.append)

    generations = [item["Generation"] for item in progress]
    assert len(progress) == 100
    assert generations[0] == 1
    assert generations[-1] == 500
    assert all(a < b for a, b in zip(generations, generations[1:]))
    assert max(b - a for a, b in zip(generations, generations[1:])) <= 6
    assert all(np.isfinite(item["BestCost"]) for item in progress)
    assert all(item["Feasible"] is False for item in progress)
