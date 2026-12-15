import numpy as np

from wds_optimizer.algorithms import sade
from wds_optimizer.algorithms.config import (
    ParallelConfig,
    RestartConfig,
    SADEConfig,
    build_algorithm_config,
)


def test_progress_every_generation_reports_initial_feasibility(monkeypatch):
    def fake_evaluate_population(population, problem, cache):
        population = np.asarray(population, dtype=float)
        costs = np.sum(population, axis=0)
        violations = np.zeros(costs.shape, dtype=float)
        return costs, violations, np.ones(costs.shape, dtype=bool)

    monkeypatch.setattr(sade, "evaluate_population", fake_evaluate_population)

    config = build_algorithm_config(4, 4)
    config.Seed = 123
    config.SADE = SADEConfig(UseConvergence=False)
    config.Restart = RestartConfig(Enabled=False)
    config.Parallel = ParallelConfig(Enabled=False)
    config.Cache = {}
    meta = {"progress_every_generation": True}
    events = []
    problem = {
        "VariablePipes": np.array([0], dtype=int),
        "FixedPipes": np.array([], dtype=int),
        "D": np.array([0.1, 0.2], dtype=float),
        "InitialD": np.array([0.3], dtype=float),
    }

    sade.run_sade(
        problem,
        config,
        progress_callback=events.append,
        meta=meta,
    )

    assert [event["Generation"] for event in events] == [1, 2, 3, 4]
    assert all(event["InitialFeasible"] is True for event in events)
    assert all(event["Feasible"] is True for event in events)
