"""API v2 plugin execution inside the isolated worker process."""
from __future__ import annotations

import hashlib
import sys
import threading
import types
from pathlib import Path

import numpy as np


def _load_plugin(path: str, expected_sha256: str | None = None):
    # Compile the exact byte sequence whose digest was approved by the Host.
    source = Path(path).read_bytes()
    actual_sha256 = hashlib.sha256(source).hexdigest()
    if expected_sha256 and actual_sha256 != expected_sha256:
        raise ImportError(
            "plugin source changed after approval; reload and approve "
            "the updated file"
        )
    name = "_wds_api_v2_plugin"
    module = types.ModuleType(name)
    module.__file__ = str(path)
    module.__package__ = ""
    module.__loader__ = None
    sys.modules[name] = module
    try:
        exec(compile(source, str(path), "exec"), module.__dict__)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def run(chan, init: dict, init_blob: bytes, protocol, package_root: Path):
    """Run one v2 entrypoint; all evaluations are RPCs to the Host."""
    from wds_optimizer.algorithm_api import (
        AlgorithmContext, OptimizationCancelled,
    )
    from wds_optimizer.algorithm_api.comparison import prefers as _prefers
    from wds_optimizer.algorithm_api.wire import (
        config_from_wire,
        dumps_model,
        evaluation_to_wire,
        loads_model,
        problem_from_wire,
        result_to_wire,
        _json_value,
    )

    payload = loads_model(init_blob, max_bytes=chan.max_bytes)
    if not isinstance(payload, dict) or set(payload) != {"problem", "config"}:
        raise ValueError("invalid API v2 initialization payload")
    problem = problem_from_wire(payload["problem"])
    config = config_from_wire(payload["config"])
    module = _load_plugin(
        init["plugin_path"], init.get("expected_sha256")
    )
    run_fn = getattr(module, "run", None)
    if not callable(run_fn):
        raise TypeError("API v2 plugin must expose callable run()")

    class RemoteEvaluator:
        """Narrow RPC proxy; it never owns a hydraulic runtime."""

        def __init__(self):
            self._problem = problem
            self._constraint_policy = init["constraint_policy"]
            self._next_id = 0
            self._nfe = 0
            self._n_sim = 0
            self._rpc_lock = threading.Lock()

        @property
        def problem(self):
            return self._problem

        @property
        def constraint_policy(self):
            return self._constraint_policy

        @property
        def nfe(self):
            return self._nfe

        @property
        def n_sim(self):
            return self._n_sim

        def _evaluate(self, population, *, return_hydraulics=False):
            # The wire protocol is request/response ordered. Serialize
            # concurrent calls from plugin-created threads.
            with self._rpc_lock:
                return self._evaluate_locked(
                    population, return_hydraulics=return_hydraulics
                )

        def _evaluate_locked(self, population, *, return_hydraulics=False):
            if chan.cancel.is_set():
                raise OptimizationCancelled()
            array = np.asarray(population)
            if array.ndim != 2 or array.shape[0] != problem.n_variable_pipes:
                raise ValueError(
                    "population must have shape "
                    "(problem.n_variable_pipes, batch_size)"
                )
            if array.dtype.kind not in "iu":
                raise TypeError("candidate indices must be integers")
            if not 1 <= array.shape[1] <= int(
                (init.get("limits") or {}).get("max_batch", 50000)
            ):
                raise ValueError("evaluation batch is outside the allowed limit")
            if np.any(array < 0) or np.any(array >= problem.n_diameters):
                raise ValueError("candidate index is outside the problem bounds")
            self._next_id += 1
            request_id = self._next_id
            if return_hydraulics and array.shape[1] != 1:
                raise ValueError(
                    "return_hydraulics is supported for one candidate at a time"
                )
            chan.send({
                "t": "evaluate_v2",
                "id": request_id,
                "nvar": int(array.shape[0]),
                "ns": int(array.shape[1]),
                "return_hydraulics": bool(return_hydraulics),
            }, protocol.encode_index_matrix(array))
            response = chan.results.get()
            if response is None:
                if chan.cancel.is_set():
                    raise OptimizationCancelled()
                raise RuntimeError("Host closed the API v2 evaluation channel")
            header, blob = response
            if (
                header.get("t") != "evaluation_v2"
                or header.get("id") != request_id
                or header.get("ns") != array.shape[1]
            ):
                raise RuntimeError("invalid or out-of-order API v2 evaluation reply")
            nfe = header.get("nfe")
            n_sim = header.get("n_sim")
            if (
                isinstance(nfe, bool) or not isinstance(nfe, int)
                or nfe != self._nfe + array.shape[1]
                or isinstance(n_sim, bool) or not isinstance(n_sim, int)
                or n_sim < self._n_sim
                or n_sim > self._n_sim + array.shape[1]
                or n_sim > nfe
            ):
                raise RuntimeError("Host returned invalid API v2 evaluator counters")
            self._nfe = nfe
            self._n_sim = n_sim
            values = loads_model(blob, max_bytes=chan.max_bytes)
            if not isinstance(values, list) or len(values) != array.shape[1]:
                raise RuntimeError("Host returned an invalid evaluation batch")
            from wds_optimizer.algorithm_api.wire import evaluation_from_wire
            return tuple(evaluation_from_wire(item) for item in values)

        def evaluate(self, candidate, *, return_hydraulics=False):
            if not isinstance(return_hydraulics, bool):
                raise TypeError("return_hydraulics must be a bool")
            vector = np.asarray(candidate)
            if vector.ndim != 1:
                raise ValueError("candidate must be one-dimensional")
            return self._evaluate(
                vector.reshape(-1, 1),
                return_hydraulics=return_hydraulics,
            )[0]

        def evaluate_population(self, population):
            return self._evaluate(population)

        def prefers(self, result_a, result_b):
            return _prefers(result_a, result_b, self.constraint_policy)

    remote_evaluator = RemoteEvaluator()

    def progress_callback(info):
        if not isinstance(info, dict):
            return
        try:
            payload = dumps_model(
                _json_value(info), max_bytes=chan.max_progress_bytes
            )
        except Exception:
            return
        chan.send({"t": "progress_v2"}, payload)

    context = AlgorithmContext(
        rng=np.random.default_rng(config.seed),
        progress_callback=lambda info: progress_callback(info),
        cancellation_check=chan.cancel.is_set,
    )
    result = run_fn(
        problem, config, evaluator=remote_evaluator, context=context
    )
    chan.send({"t": "done_v2"}, dumps_model(result_to_wire(result),
                                              max_bytes=chan.max_bytes))


def inspect_plugin(chan, init: dict):
    """Import an API v2 plugin in the worker and report metadata/signature."""
    import inspect

    module = _load_plugin(
        init["plugin_path"], init.get("expected_sha256")
    )
    has_meta = hasattr(module, "ALGORITHM_META")
    run_fn = getattr(module, "run", None)
    if not callable(run_fn):
        run_info = None
    else:
        try:
            signature = inspect.signature(run_fn)
            parameters = signature.parameters
            kinds = inspect.Parameter
            run_info = {
                "introspectable": True,
                "positional": sum(
                    1 for p in parameters.values()
                    if p.kind in (
                        kinds.POSITIONAL_ONLY,
                        kinds.POSITIONAL_OR_KEYWORD,
                    )
                ),
                "positional_only": [
                    name for name, p in parameters.items()
                    if p.kind == kinds.POSITIONAL_ONLY
                ],
                "has_var_kw": any(
                    p.kind == kinds.VAR_KEYWORD
                    for p in parameters.values()
                ),
                "names": list(parameters),
            }
        except (TypeError, ValueError):
            run_info = {"introspectable": False}
    from wds_optimizer.algorithm_api.wire import dumps_model
    chan.send({
        "t": "inspect_v2_result",
    }, dumps_model({
        "has_meta": has_meta,
        "meta": getattr(module, "ALGORITHM_META", None),
        "has_run": callable(run_fn),
        "run_info": run_info,
    }, max_bytes=chan.max_bytes))
