"""M12 D2/F2/F3: Host-verified convergence and non-blocking transport."""
import math
import sys
import textwrap
import time

import numpy as np
import pytest

from test_plugin_sandbox_api_v2 import (
    Factory, make_config, make_problem, write_plugin,
)
from wds_optimizer.algorithm_api import ConvergenceHistory
from wds_optimizer.algorithm_api.runner import run_algorithm
from wds_optimizer.plugin_sandbox.api_v2 import make_sandboxed_api_v2_run
from wds_optimizer.plugin_sandbox.config import SandboxLimits
from wds_optimizer.plugin_sandbox.host import (
    PluginRuntimeError, SandboxProtocolError, SandboxTimeout,
)
from wds_optimizer.plugin_sandbox.host_record import HostRecord


def run_with_history(tmp_path, cost, violation, feasible):
    path = write_plugin(tmp_path, f'''
    import numpy as np
    from wds_optimizer.algorithm_api import AlgorithmResult, ConvergenceHistory
    def run(problem, config, *, evaluator, context):
        first = evaluator.evaluate(np.array([2, 2]))
        second = evaluator.evaluate(np.array([1, 1]))
        inf = float("inf")
        return AlgorithmResult(
            best_candidate=np.array([1, 1]), best_evaluation=second,
            convergence=ConvergenceHistory(
                best_cost={cost}, best_violation={violation},
                best_feasible={feasible}),
            diagnostics={{"algorithm_specific": {{}}}})
    ''')
    return run_algorithm(make_sandboxed_api_v2_run(path), make_config(),
                         evaluator_factory=Factory(make_problem()))


@pytest.mark.parametrize("cost, violation, feasible", [
    # not monotonic, repeats, any length: the algorithm's choice
    ("[first.cost, second.cost, first.cost]",
     "[first.violation, second.violation, first.violation]",
     "[first.feasible, second.feasible, first.feasible]"),
    # "no incumbent yet" rows, as built-in partial results use
    ("[inf, second.cost]", "[1e8, second.violation]",
     "[False, second.feasible]"),
    # a history kept in single precision
    ("np.array([second.cost], dtype=np.float32)",
     "np.array([second.violation], dtype=np.float32)", "[second.feasible]"),
    ("[]", "[]", "[]"),
])
def test_legitimate_convergence_is_accepted(
        tmp_path, cost, violation, feasible):
    run_with_history(tmp_path, cost, violation, feasible)


@pytest.mark.parametrize("cost, violation, feasible", [
    ("[0.001]", "[0.0]", "[True]"),                       # invented cost
    ("[second.cost]", "[second.violation + 5]", "[False]"),
    ("[second.cost]", "[second.violation]", "[not second.feasible]"),
    ("[(first.cost + second.cost) / 2]", "[0.0]", "[True]"),  # not a design
])
def test_unsupported_convergence_is_rejected(
        tmp_path, cost, violation, feasible):
    with pytest.raises(PluginRuntimeError, match="convergence row 1"):
        run_with_history(tmp_path, cost, violation, feasible)


def test_live_progress_keeps_only_backed_values():
    record = HostRecord()
    record.add(5.0, 0.0, True)
    good = {"best_cost": 5.0, "feasible": True, "nfe": 999,
            "convergence": [math.inf, 5.0], "cv": 0.3}
    assert record.filter_progress(good, 7) == {**good, "nfe": 7}
    forged = {"best_cost": 0.1, "feasible": True, "convergence": [0.1],
              "cv": 0.3}
    assert record.filter_progress(forged, 7) == {"cv": 0.3}
    assert record.filter_progress({"convergence": [5.0, 1.0]}, 1) == {}
    assert record.filter_progress({"best_cost": "x"}, 1) == {}


def test_record_tolerance_is_tight():
    record = HostRecord()
    record.add(1_000_000.0, 0.0, True)
    assert record.supports(1_000_000.5, 0.0, True)
    assert not record.supports(999_990.0, 0.0, True)
    history = ConvergenceHistory(np.array([1e6, 1.0]), np.zeros(2),
                                 np.ones(2, dtype=bool))
    assert record.first_unsupported_row(history) == 1


@pytest.mark.parametrize("requests", [1, 50])
def test_worker_that_stops_reading_cannot_outlast_the_wall_limit(
        tmp_path, requests):
    plugin = write_plugin(tmp_path, "x = 1\n")
    worker = tmp_path / "worker.py"
    worker.write_text(textwrap.dedent(f'''
        import json, struct, sys, time
        def send(header, blob=b""):
            data = json.dumps(header).encode()
            sys.stdout.buffer.write(struct.pack(
                ">II", 4 + len(data) + len(blob), len(data)) + data + blob)
            sys.stdout.buffer.flush()
        ns = 5000
        for i in range({requests}):
            send({{"t": "evaluate_v2", "id": i + 1, "nvar": 2, "ns": ns,
                   "return_hydraulics": False}}, b"\\0" * (8 * ns))
        time.sleep(60)
    '''), encoding="utf-8")
    run = make_sandboxed_api_v2_run(
        plugin, limits=SandboxLimits(wall_timeout_s=3.0,
                                     max_evaluations=10 ** 9),
        worker_command=[sys.executable, str(worker)])
    started = time.monotonic()
    with pytest.raises((SandboxTimeout, SandboxProtocolError)):
        run_algorithm(run, make_config(),
                      evaluator_factory=Factory(make_problem()))
    assert time.monotonic() - started < 30
