"""Host-side bridge from the API v2 Runner to an isolated plugin worker.

The callable returned here is passed to the standard Runner. The Runner
owns the real Evaluator and Context; this adapter gives neither object
to plugin code and services evaluation RPCs on the Host.
"""
from __future__ import annotations

import os
import queue
import time
from collections import OrderedDict
from pathlib import Path
from typing import Optional

from ..algorithm_api.context import OptimizationCancelled
from ..algorithm_api.models import AlgorithmResult, EvaluationResult
from ..algorithm_api.wire import (
    dumps_model,
    evaluation_to_wire,
    loads_model,
    problem_to_wire,
    config_to_wire,
    result_from_wire,
)
from . import protocol
from .config import SandboxLimits
from .consent import file_sha256
from .host_record import HostRecord
from .host import (
    PluginRuntimeError,
    SandboxCrash,
    SandboxLimitError,
    SandboxProtocolError,
    SandboxTimeout,
    _POLL_S,
    _WorkerSession,
    _default_command,
    _limits_header,
)


def _evaluation_budget(config, limits: SandboxLimits) -> int:
    if limits.max_evaluations is not None:
        return int(limits.max_evaluations)
    return max(
        1,
        limits.evaluation_multiplier
        * int(config.population_size)
        * (int(config.max_generations) + 1),
    )


def make_sandboxed_api_v2_run(
    plugin_path: str | os.PathLike,
    *,
    limits: Optional[SandboxLimits] = None,
    expected_sha256: Optional[str] = None,
    worker_command: Optional[list[str]] = None,
):
    """Return a Runner-compatible callable for an API v2 plugin.

    The returned callable is a trusted Host adapter that launches the
    plugin in the P2 worker and brokers evaluator calls.
    """
    source = str(Path(plugin_path).resolve())
    pinned_sha256 = expected_sha256 or file_sha256(source)

    def run(problem, config, *, evaluator, context) -> AlgorithmResult:
        active_limits = limits or SandboxLimits.from_env()
        budget = _evaluation_budget(config, active_limits)
        warnings: list[str] = []
        session = _WorkerSession(
            active_limits, worker_command or _default_command(), warnings
        )
        try:
            init_payload = dumps_model({
                "problem": problem_to_wire(problem),
                "config": config_to_wire(config),
            }, max_bytes=active_limits.max_frame_bytes)
            session.send({
                "t": "init",
                "mode": "api_v2",
                "plugin_path": source,
                "expected_sha256": pinned_sha256,
                "constraint_policy": evaluator.constraint_policy,
                "limits": {
                    **_limits_header(active_limits),
                    "max_batch": active_limits.max_batch,
                },
            }, init_payload)

            started = time.monotonic()
            next_request_id = 1
            cancel_sent = False
            cancel_deadline = 0.0
            # Keep a bounded set of Host-produced evaluations so the final
            # result can reuse a trusted score without inflating NFE.
            record = HostRecord()
            host_evaluations = OrderedDict()
            max_saved_evaluations = 4096

            while True:
                now = time.monotonic()
                if now - started > active_limits.wall_timeout_s:
                    raise SandboxTimeout(
                        "API v2 plugin exceeded the wall-clock limit of "
                        f"{active_limits.wall_timeout_s:.0f} s"
                    )

                try:
                    context.check_cancelled()
                except OptimizationCancelled:
                    if not cancel_sent:
                        cancel_sent = True
                        cancel_deadline = now + active_limits.cancel_grace_s
                        session.send({"t": "cancel"})
                    elif now >= cancel_deadline:
                        raise OptimizationCancelled()

                if cancel_sent and now >= cancel_deadline:
                    raise OptimizationCancelled()

                try:
                    kind, header, blob = session.inbox.get(timeout=_POLL_S)
                except queue.Empty:
                    if session.proc.poll() is not None and not session.reader_alive():
                        if cancel_sent:
                            raise OptimizationCancelled()
                        if session.memory_exceeded():
                            raise session.memory_error()
                        raise SandboxCrash(session.crash_message())
                    continue

                if kind == "protocol_error":
                    raise SandboxProtocolError(str(header))
                if kind == "eof":
                    if cancel_sent:
                        raise OptimizationCancelled()
                    if session.memory_exceeded():
                        raise session.memory_error()
                    raise SandboxCrash(session.crash_message())

                message = header.get("t")
                if message == "hello":
                    if set(header) != {"t"}:
                        raise SandboxProtocolError("malformed worker hello")
                    session.release_after_hello()
                    continue

                if message == "evaluate_v2":
                    if set(header) != {
                        "t", "id", "nvar", "ns", "return_hydraulics"
                    }:
                        raise SandboxProtocolError(
                            "API v2 evaluation request has unknown or missing fields"
                        )
                    request_id = header.get("id")
                    nvar = header.get("nvar")
                    batch = header.get("ns")
                    if (
                        isinstance(request_id, bool)
                        or not isinstance(request_id, int)
                        or request_id != next_request_id
                        or isinstance(nvar, bool)
                        or not isinstance(nvar, int)
                        or isinstance(batch, bool)
                        or not isinstance(batch, int)
                    ):
                        raise SandboxProtocolError(
                            "malformed or out-of-order API v2 evaluation request"
                        )
                    if nvar != problem.n_variable_pipes:
                        raise SandboxProtocolError(
                            f"request has {nvar} variables; expected "
                            f"{problem.n_variable_pipes}"
                        )
                    if not 1 <= batch <= active_limits.max_batch:
                        raise SandboxLimitError(
                            f"evaluation batch {batch} exceeds the "
                            f"allowed range [1, {active_limits.max_batch}]"
                        )
                    if evaluator.nfe + batch > budget:
                        raise SandboxLimitError(
                            f"API v2 plugin exceeded the evaluation budget "
                            f"of {budget} candidates"
                        )
                    return_hydraulics = header.get(
                        "return_hydraulics", False
                    )
                    if not isinstance(return_hydraulics, bool):
                        raise SandboxProtocolError(
                            "return_hydraulics must be a boolean"
                        )
                    if return_hydraulics and batch != 1:
                        raise SandboxProtocolError(
                            "hydraulic arrays may be requested for one "
                            "candidate only"
                        )
                    try:
                        population = protocol.decode_index_matrix(
                            blob, nvar, batch
                        )
                    except protocol.ProtocolError as exc:
                        raise SandboxProtocolError(str(exc)) from None
                    if (
                        population.size == 0
                        or population.min() < 0
                        or population.max() >= problem.n_diameters
                    ):
                        raise SandboxProtocolError(
                            "candidate contains an index outside the "
                            "active problem bounds"
                        )
                    if return_hydraulics:
                        evaluations = (
                            evaluator.evaluate(
                                population[:, 0], return_hydraulics=True
                            ),
                        )
                    else:
                        evaluations = evaluator.evaluate_population(population)
                    for index, item in enumerate(evaluations):
                        key = tuple(int(value) for value in population[:, index])
                        host_evaluations[key] = EvaluationResult(
                            cost=item.cost,
                            violation=item.violation,
                            feasible=item.feasible,
                            converged=item.converged,
                        )
                        record.add(item.cost, item.violation, item.feasible)
                        host_evaluations.move_to_end(key)
                        while len(host_evaluations) > max_saved_evaluations:
                            host_evaluations.popitem(last=False)
                    response_blob = dumps_model(
                        [evaluation_to_wire(item) for item in evaluations],
                        max_bytes=active_limits.max_frame_bytes,
                    )
                    session.send({
                        "t": "evaluation_v2",
                        "id": request_id,
                        "ns": batch,
                        "nfe": int(evaluator.nfe),
                        "n_sim": int(evaluator.n_sim),
                    }, response_blob)
                    next_request_id += 1
                    continue

                if message == "progress_v2":
                    if set(header) != {"t"}:
                        raise SandboxProtocolError(
                            "malformed API v2 progress header"
                        )
                    if len(blob) > active_limits.max_progress_bytes:
                        raise SandboxProtocolError(
                            "API v2 progress payload exceeds its size limit"
                        )
                    info = loads_model(
                        blob, max_bytes=active_limits.max_progress_bytes
                    )
                    if (
                        not isinstance(info, dict)
                        or set(info) != {
                            "generation", "max_generations", "metrics"
                        }
                        or not isinstance(info["metrics"], dict)
                    ):
                        raise SandboxProtocolError(
                            "malformed API v2 progress payload"
                        )
                    try:
                        context.report_progress(
                            generation=info["generation"],
                            max_generations=info["max_generations"],
                            metrics=record.filter_progress(
                                info["metrics"], evaluator.nfe),
                        )
                    except (TypeError, ValueError) as exc:
                        raise SandboxProtocolError(
                            f"invalid API v2 progress values: {exc}"
                        ) from None
                    continue

                if message == "done_v2":
                    if set(header) != {"t"}:
                        raise SandboxProtocolError(
                            "malformed API v2 completion header"
                        )
                    if cancel_sent:
                        raise OptimizationCancelled()
                    wire_result = loads_model(
                        blob, max_bytes=active_limits.max_frame_bytes
                    )
                    result = result_from_wire(wire_result)
                    authoritative = None
                    if result.best_candidate is not None:
                        candidate_key = tuple(
                            int(value) for value in result.best_candidate
                        )
                        authoritative = host_evaluations.get(candidate_key)
                        if authoritative is None:
                            # This single Host-owned integrity check is not
                            # a plugin-requested evaluation and is therefore
                            # outside the plugin's evaluation budget.
                            authoritative = evaluator.evaluate(
                                result.best_candidate
                            )
                        record.add(authoritative.cost,
                                   authoritative.violation,
                                   authoritative.feasible)
                    row = record.first_unsupported_row(result.convergence)
                    if row is not None:
                        raise PluginRuntimeError(
                            f"convergence row {row + 1} (best_cost="
                            f"{float(result.convergence.best_cost[row])!r}) "
                            "does not match any design the Host evaluated in "
                            "this run. best_cost, best_violation and "
                            "best_feasible must describe an evaluated "
                            "incumbent.", ""
                        )
                    # Sandbox telemetry is Host-owned and must not be
                    # injected into algorithm_specific diagnostics, which
                    # are reserved for values reported by the algorithm.
                    return AlgorithmResult(
                        best_candidate=result.best_candidate,
                        best_evaluation=authoritative,
                        convergence=result.convergence,
                        diagnostics=result.diagnostics,
                    )

                if message == "error":
                    text = str(header.get("message", "plugin error"))
                    if cancel_sent:
                        raise OptimizationCancelled()
                    if "MemoryError" in text and session.job is not None:
                        raise session.memory_error()
                    raise PluginRuntimeError(
                        text[:active_limits.max_error_chars],
                        str(header.get("traceback", ""))[
                            -active_limits.max_error_chars:
                        ],
                    )

                raise SandboxProtocolError(
                    f"unexpected API v2 worker message {message!r}"
                )
        finally:
            session.close()

    run._wds_sandboxed = True
    run._wds_plugin_path = source
    run._wds_sha256 = pinned_sha256
    run._wds_api_version = 2
    return run


def inspect_sandboxed_api_v2_plugin(
    plugin_path: str | os.PathLike,
    *,
    limits: Optional[SandboxLimits] = None,
    expected_sha256: Optional[str] = None,
    worker_command: Optional[list[str]] = None,
) -> dict:
    """Inspect an API v2 plugin without importing it into the Host."""
    active_limits = limits or SandboxLimits.from_env()
    source = str(Path(plugin_path).resolve())
    pinned_sha256 = expected_sha256 or file_sha256(source)
    warnings: list[str] = []
    session = _WorkerSession(
        active_limits, worker_command or _default_command(), warnings
    )
    try:
        session.send({
            "t": "init",
            "mode": "inspect_v2",
            "plugin_path": source,
            "expected_sha256": pinned_sha256,
            "limits": _limits_header(active_limits),
        })
        deadline = time.monotonic() + active_limits.inspect_timeout_s
        while True:
            if time.monotonic() > deadline:
                raise SandboxTimeout(
                    "API v2 plugin took longer than "
                    f"{active_limits.inspect_timeout_s:.0f} s to inspect"
                )
            try:
                kind, header, blob = session.inbox.get(timeout=_POLL_S)
            except queue.Empty:
                if session.proc.poll() is not None and not session.reader_alive():
                    raise SandboxCrash(session.crash_message())
                continue
            if kind == "protocol_error":
                raise SandboxProtocolError(str(header))
            if kind == "eof":
                if session.memory_exceeded():
                    raise session.memory_error()
                raise SandboxCrash(session.crash_message())
            message = header.get("t")
            if message == "hello":
                session.release_after_hello()
                continue
            if message == "inspect_v2_result":
                info = loads_model(blob, max_bytes=active_limits.max_frame_bytes)
                if not isinstance(info, dict):
                    raise SandboxProtocolError(
                        "API v2 inspection returned a non-object payload"
                    )
                return {
                    "ok": True,
                    "has_meta": bool(info.get("has_meta")),
                    "meta": info.get("meta"),
                    "has_run": bool(info.get("has_run")),
                    "run_info": info.get("run_info"),
                    "inspection_api_version": 2,
                }
            if message == "error":
                return {
                    "ok": False,
                    "error": str(header.get("message", "plugin inspection failed"))[
                        :active_limits.max_error_chars
                    ],
                }
            raise SandboxProtocolError(
                f"unexpected message type {message!r} during API v2 inspection"
            )
    finally:
        session.close()
