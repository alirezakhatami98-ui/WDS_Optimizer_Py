"""M12 D2: what the built-ins report must satisfy the Host's verification.

The check applies to sandboxed plugins only, so this pins down that its rule
matches the built-ins' own reading of the convergence contract.
"""
from pathlib import Path

import pytest

from test_plugin_sandbox_api_v2 import Factory, make_problem
from wds_optimizer import algorithms
from wds_optimizer.algorithm_api.models import AlgorithmConfig
from wds_optimizer.algorithm_api.runner import run_algorithm
from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY
from wds_optimizer.optimization.policies import get_policy
from wds_optimizer.plugin_sandbox.host_record import HostRecord
from wds_optimizer.plugin_sandbox.static_inspect import static_inspect


class Recording:
    """Feeds every evaluation the real evaluator returns into a HostRecord."""

    def __init__(self, record):
        self.record = record
        self.factory = Factory(make_problem())

    def __call__(self, *args, **kwargs):
        evaluator = self.factory(*args, **kwargs)
        one, many = evaluator.evaluate, evaluator.evaluate_population

        def note(item):
            self.record.add(item.cost, item.violation, item.feasible)
            return item

        policy = get_policy("deb_prefers")
        evaluator.prefers = lambda a, b: bool(
            policy(a.cost, a.violation, b.cost, b.violation))
        evaluator.evaluate = lambda *a, **k: note(one(*a, **k))
        evaluator.evaluate_population = lambda p: tuple(map(note, many(p)))
        return evaluator


@pytest.mark.parametrize("name", ["PSO", "GA", "DE", "SADE"])
def test_builtin_history_and_progress_are_backed(name):
    entry = ALGORITHM_REGISTRY[name]
    params = {p["key"]: p["default"] for p in entry["meta"]["params"]}
    config = AlgorithmConfig(seed=3, population_size=8, max_generations=12,
                             params=params)
    record = HostRecord()
    updates = []

    result = run_algorithm(entry["run"], config,
                           evaluator_factory=Recording(record),
                           progress_callback=updates.append)

    assert len(result.convergence.best_cost) > 0
    assert record.first_unsupported_row(result.convergence) is None
    assert updates
    for update in updates:
        metrics = dict(getattr(update, "metrics", None) or update["metrics"])
        assert record.filter_progress(metrics, metrics["nfe"]) == metrics


def test_shipped_template_is_read_statically():
    template = Path(algorithms.__file__).parent.parent / "plugin_api_v2_template.py"
    info = static_inspect(template.read_bytes())
    assert info["ok"] and info["meta"]["api_version"] == 2
