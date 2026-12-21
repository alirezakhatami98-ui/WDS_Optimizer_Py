"""Host side of the plugin sandbox.

The host owns everything that matters: the real evaluator (EPANET /
fast solver), constraint handling, best-so-far tracking, the
convergence curve and the final score.  The plugin only proposes
candidate designs; it is never trusted to report a result.
"""
from __future__ import annotations

import collections
import dataclasses
import functools
import math
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from ..optimization.evaluate import evaluate_population
from ..optimization.policies import get_policy
from . import jobobject, protocol
from .config import SandboxLimits

_WORKER_SCRIPT = Path(__file__).with_name("worker_main.py")
_POLL_S = 0.05
_ENV_ALLOWLIST = (
    "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
    "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA",
    "LANG", "LC_ALL", "TZ",
)


# ---------------------------------------------------------------------
#  Errors
# ---------------------------------------------------------------------

class SandboxError(Exception):
    """Base class for sandbox failures (never crashes the app)."""


class SandboxTimeout(SandboxError):
    """The plugin exceeded the wall-clock limit."""


class SandboxLimitError(SandboxError):
    """The plugin exceeded an evaluation or size limit."""


class SandboxProtocolError(SandboxError):
    """The worker sent something that violates the protocol."""


class SandboxCrash(SandboxError):
    """The worker process died unexpectedly."""


class PluginRuntimeError(SandboxError):
    """The plugin itself raised an exception."""

    def __init__(self, message, traceback_text: str = ""):
        super().__init__(message)
        self.traceback_text = traceback_text


class SandboxCancelled(SandboxError):
    """The run was cancelled.  ``partial`` is the best-so-far
    ``(score, full_position_m, convergence, feasible)`` evaluated by the
    host, or ``None`` if no design was evaluated yet."""

    def __init__(self, message="Plugin execution was cancelled by the user.",
                 partial=None):
        super().__init__(message)
        self.partial = partial


# ---------------------------------------------------------------------
#  Helpers
# ---------------------------------------------------------------------

def sandbox_enabled() -> bool:
    """M1: opt-in via WDS_PLUGIN_SANDBOX=1 (default flips in M3)."""
    return os.environ.get("WDS_PLUGIN_SANDBOX", "") == "1"


def _public_problem(problem: dict) -> dict:
    """Reduced problem for the plugin: no WNTR network, no handles."""
    out = {
        "pipe_names": [str(x) for x in problem["pipe_names"]],
        "junction_names": [str(x) for x in problem["junction_names"]],
        "NP": int(problem["NP"]),
        "Constraints": problem["Constraints"],
        "Units": problem.get("Units"),
    }
    for key in ("Din", "Cost", "D", "L", "InitialD",
                "FixedPipes", "VariablePipes"):
        out[key] = np.asarray(problem[key]).tolist()
    return out


def _clean_env(workdir: str) -> dict:
    env = {k: os.environ[k] for k in _ENV_ALLOWLIST if k in os.environ}
    env["TEMP"] = env["TMP"] = env["TMPDIR"] = workdir
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _default_command() -> list[str]:
    if getattr(sys, "frozen", False):
        raise SandboxError(
            "plugin sandbox is not supported in the frozen (PyInstaller) "
            "build yet; it needs a launcher '--plugin-worker' entry "
            "(planned for M3)."
        )
    return [sys.executable, "-E", str(_WORKER_SCRIPT)]


def _full_position(problem: dict, idx_col) -> np.ndarray:
    pos = np.asarray(problem["InitialD"], dtype=float).copy()
    pos[problem["VariablePipes"]] = problem["D"][np.asarray(idx_col, dtype=int)]
    return pos


class _Tracker:
    """Best-so-far bookkeeping done by the host from its own evaluations."""

    def __init__(self, policy):
        self.policy = policy
        self.best_cost = math.inf
        self.best_viol = math.inf
        self.best_col: Optional[np.ndarray] = None
        self.nfe = 0
        self.nfe_to_best = 0
        self.history: list[float] = []

    def update(self, pop, cost, viol):
        for i in range(pop.shape[1]):
            c, v = float(cost[i]), float(viol[i])
            if self.best_col is None or self.policy(
                    c, v, self.best_cost, self.best_viol):
                self.best_cost, self.best_viol = c, v
                self.best_col = pop[:, i].copy()
                self.nfe_to_best = self.nfe + i + 1
        self.nfe += pop.shape[1]
        self.history.append(
            self.best_cost if self.best_viol == 0.0 else math.inf)

    def convergence(self, max_gen: int) -> np.ndarray:
        h = self.history[-max_gen:] if max_gen > 0 else []
        conv = np.full(max(0, int(max_gen)), np.nan)
        conv[:len(h)] = h
        return conv


def _stdout_reader(stream, out_q, stop, max_bytes):
    def put(item):
        while not stop.is_set():
            try:
                out_q.put(item, timeout=0.2)
                return True
            except queue.Full:
                continue
        return False

    try:
        while not stop.is_set():
            frame = protocol.read_frame(stream, max_bytes=max_bytes)
            if frame is None:
                break
            if not put(("frame", frame[0], frame[1])):
                return
    except protocol.ProtocolError as exc:
        put(("protocol_error", str(exc), None))
        return
    except Exception:  # closed stream after kill, etc.
        pass
    put(("eof", None, None))


def _stderr_drain(stream, tail: bytearray, keep: int):
    try:
        while True:
            chunk = stream.read1(4096) if hasattr(stream, "read1") \
                else stream.read(4096)
            if not chunk:
                break
            tail += chunk
            if len(tail) > keep:
                del tail[:len(tail) - keep]
    except Exception:
        pass


def _int_list(value):
    if not isinstance(value, list):
        return []
    return [int(x) for x in value if isinstance(x, (int, float))
            and not isinstance(x, bool) and math.isfinite(x)]


def _float_list(value):
    if not isinstance(value, list):
        return []
    return [float(x) for x in value if isinstance(x, (int, float))
            and not isinstance(x, bool)]


# ---------------------------------------------------------------------
#  Main entry point
# ---------------------------------------------------------------------

def run_plugin_sandboxed(
    plugin_path,
    problem: dict,
    config,
    *,
    short_id: str = "",
    progress_callback: Optional[Callable[[dict], None]] = None,
    cancel_callback: Optional[Callable[[], bool]] = None,
    meta: Optional[dict] = None,
    limits: Optional[SandboxLimits] = None,
    _worker_command: Optional[list[str]] = None,
):
    """Run one plugin in a child process.

    Returns ``(score, full_position_m, convergence, feasible)`` where
    every value comes from the host's own evaluation.  Raises a
    ``SandboxError`` subclass on any failure; never raises for the
    plugin's mistakes in any other way.
    """
    limits = limits or SandboxLimits.from_env()
    max_evals = limits.resolve_max_evaluations(config)
    plugin_path = str(Path(plugin_path).resolve())
    nvar = len(problem["VariablePipes"])
    nd = len(problem["D"])
    max_gen = int(config.MaxGen)
    policy = get_policy(config.constraint_policy)
    cache = config.Cache if config.Cache is not None else {}
    cache0 = len(cache)
    tracker = _Tracker(policy)
    warnings: list[str] = []
    plugin_meta: dict = {}
    claimed: dict = {}
    job = None  # Windows Job Object, created after the process starts

    def fill_meta():
        if meta is None:
            return
        meta["nfe"] = tracker.nfe
        meta["n_sim"] = len(cache) - cache0
        meta["nfe_to_best"] = tracker.nfe_to_best
        meta["restart_gens"] = _int_list(plugin_meta.get("restart_gens"))
        meta["epoch_bests"] = _float_list(plugin_meta.get("epoch_bests"))
        extra = plugin_meta.get("extra")
        extra = dict(extra) if isinstance(extra, dict) else {}
        peak = None
        if job is not None:
            try:
                peak = job.peak_process_memory()
            except Exception:
                peak = None
        extra["sandbox"] = {
            "warnings": list(warnings),
            "plugin_claimed_score": claimed.get("score"),
            "max_evaluations": max_evals,
            "process_limits": "job_object" if job is not None else "none",
            "peak_memory_bytes": peak,
        }
        meta["extra"] = extra

    def partial():
        if tracker.best_col is None:
            return None
        return (float(tracker.best_cost),
                _full_position(problem, tracker.best_col),
                tracker.convergence(max_gen),
                bool(tracker.best_viol == 0.0))

    workdir = tempfile.mkdtemp(prefix="wds_plugin_")
    proc = None
    stop = threading.Event()
    stderr_tail = bytearray()
    threads: list[threading.Thread] = []
    try:
        cmd = _worker_command or _default_command()
        if limits.use_job_object:
            try:
                job = jobobject.create_job(
                    memory_limit_bytes=limits.memory_limit_bytes)
            except Exception as exc:
                job = None
                warnings.append(
                    f"process limits unavailable ({exc}); the plugin runs "
                    "without memory and child-process limits")
        popen_kwargs = dict(
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, cwd=workdir,
            env=_clean_env(workdir), close_fds=True,
        )
        suspended = job is not None and os.name == "nt"
        if os.name == "nt":
            popen_kwargs["creationflags"] = (
                subprocess.CREATE_NO_WINDOW
                | (jobobject.CREATE_SUSPENDED if suspended else 0))
        proc = subprocess.Popen(cmd, **popen_kwargs)

        if job is not None:
            try:
                job.assign(proc.pid)
            except Exception as exc:
                job.close()
                job = None
                warnings.append(
                    f"process limits unavailable ({exc}); the plugin runs "
                    "without memory and child-process limits")
        if suspended:
            jobobject.resume_process(proc.pid)  # always, even without a job
        job_locked = False

        def memory_exceeded() -> bool:
            if job is None or not limits.memory_limit_bytes:
                return False
            try:
                return (job.peak_process_memory()
                        >= 0.9 * limits.memory_limit_bytes)
            except Exception:
                return False

        def memory_error():
            return SandboxLimitError(
                "plugin exceeded the memory limit of "
                f"{limits.memory_limit_bytes // (1024 * 1024)} MB")

        inbox: "queue.Queue" = queue.Queue(maxsize=64)
        for target, args in (
            (_stdout_reader,
             (proc.stdout, inbox, stop, limits.max_frame_bytes)),
            (_stderr_drain,
             (proc.stderr, stderr_tail, limits.stderr_tail_bytes)),
        ):
            t = threading.Thread(target=target, args=args, daemon=True)
            t.start()
            threads.append(t)

        worker_gone = False

        def send(header, blob=b""):
            nonlocal worker_gone
            try:
                protocol.write_frame(proc.stdin, header, blob,
                                     max_bytes=limits.max_frame_bytes)
            except (BrokenPipeError, OSError, ValueError):
                worker_gone = True  # the reader will report EOF

        cfg_dict = dataclasses.asdict(dataclasses.replace(config, Cache=None))
        send({
            "t": "init",
            "plugin_path": plugin_path,
            "short_id": short_id,
            "problem": _public_problem(problem),
            "config": cfg_dict,
            "limits": {
                "max_frame_bytes": limits.max_frame_bytes,
                "max_progress_bytes": limits.max_progress_bytes,
            },
        })

        t0 = time.monotonic()
        cancel_sent = False
        cancel_deadline = 0.0

        def crash_message():
            try:
                proc.wait(timeout=1.0)   # EOF can arrive before the exit
            except subprocess.TimeoutExpired:
                pass
            time.sleep(0.05)             # let stderr drain finish
            tail = bytes(stderr_tail).decode("utf-8", "replace").strip()
            code = proc.poll()
            msg = f"worker process ended unexpectedly (exit code {code})"
            if tail:
                msg += f"; stderr tail:\n{tail[-limits.max_error_chars:]}"
            return msg

        while True:
            now = time.monotonic()
            if now - t0 > limits.wall_timeout_s:
                raise SandboxTimeout(
                    "plugin exceeded the wall-clock limit of "
                    f"{limits.wall_timeout_s:.0f} s and was stopped")
            if (not cancel_sent and cancel_callback is not None
                    and cancel_callback()):
                cancel_sent = True
                cancel_deadline = now + limits.cancel_grace_s
                send({"t": "cancel"})
            if cancel_sent and now > cancel_deadline:
                fill_meta()
                raise SandboxCancelled(partial=partial())

            try:
                kind, header, blob = inbox.get(timeout=_POLL_S)
            except queue.Empty:
                if proc.poll() is not None and not threads[0].is_alive():
                    if cancel_sent:
                        fill_meta()
                        raise SandboxCancelled(partial=partial())
                    raise SandboxCrash(crash_message())
                continue

            if kind == "protocol_error":
                raise SandboxProtocolError(header)
            if kind == "eof":
                if cancel_sent:
                    fill_meta()
                    raise SandboxCancelled(partial=partial())
                if memory_exceeded():
                    raise memory_error()
                raise SandboxCrash(crash_message())

            msg = header.get("t")

            if msg == "hello":
                if job is not None and not job_locked:
                    job_locked = True
                    try:  # no further processes beyond the tree now alive
                        job.limit_active_processes(job.active_processes())
                    except Exception as exc:
                        warnings.append(
                            f"could not limit child processes ({exc})")
                continue

            if msg == "evaluate":
                req_id, w_nvar, ns = (header.get("id"), header.get("nvar"),
                                      header.get("ns"))
                if not all(isinstance(x, int) and not isinstance(x, bool)
                           for x in (req_id, w_nvar, ns)):
                    raise SandboxProtocolError("malformed 'evaluate' header")
                if w_nvar != nvar:
                    raise SandboxProtocolError(
                        f"candidate has {w_nvar} variables, expected {nvar}")
                if not 1 <= ns <= limits.max_batch:
                    raise SandboxLimitError(
                        f"batch of {ns} candidates is outside "
                        f"[1, {limits.max_batch}]")
                if tracker.nfe + ns > max_evals:
                    raise SandboxLimitError(
                        f"plugin exceeded the evaluation budget of "
                        f"{max_evals} designs")
                try:
                    pop = protocol.decode_index_matrix(blob, nvar, ns)
                except protocol.ProtocolError as exc:
                    raise SandboxProtocolError(str(exc)) from None
                if pop.min() < 0 or pop.max() >= nd:
                    raise SandboxProtocolError(
                        f"candidate contains a diameter index outside "
                        f"[0, {nd})")
                cost, viol, feas = evaluate_population(pop, problem, cache)
                tracker.update(pop, cost, viol)
                send({"t": "result", "id": req_id, "ns": ns},
                     protocol.encode_results(cost, viol, feas))

            elif msg == "progress":
                info = header.get("info")
                if isinstance(info, dict) and progress_callback is not None:
                    if len(protocol.dumps_header(info)) \
                            <= limits.max_progress_bytes:
                        progress_callback(info)

            elif msg == "done":
                plugin_meta = header.get("meta") or {}
                if not isinstance(plugin_meta, dict):
                    plugin_meta = {}
                claimed["score"] = header.get("score")
                if cancel_sent:
                    fill_meta()
                    raise SandboxCancelled(partial=partial())
                return _finish(header, blob, problem, cache, tracker,
                               policy, max_gen, warnings, claimed,
                               fill_meta)

            elif msg == "error":
                text = str(header.get("message", "plugin error"))
                if cancel_sent:
                    fill_meta()
                    raise SandboxCancelled(partial=partial())
                if ("MemoryError" in text and job is not None
                        and limits.memory_limit_bytes):
                    raise memory_error()
                raise PluginRuntimeError(
                    text[:limits.max_error_chars],
                    str(header.get("traceback", ""))[-limits.max_error_chars:])

            else:
                raise SandboxProtocolError(
                    f"unexpected message type {msg!r}")
    finally:
        stop.set()
        if job is not None:
            try:
                job.terminate()   # whole process tree, not just the worker
            except Exception:
                pass
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    stream.close()
                except Exception:
                    pass
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
        for t in threads:
            t.join(timeout=1.0)
        if job is not None:
            try:
                job.close()
            except Exception:
                pass
        shutil.rmtree(workdir, ignore_errors=True)


def _finish(header, blob, problem, cache, tracker, policy, max_gen,
            warnings, claimed, fill_meta):
    """Re-evaluate the returned design on the host and build the result."""
    nvar = len(problem["VariablePipes"])
    D = np.asarray(problem["D"], dtype=float)
    npos = header.get("npos")
    if not isinstance(npos, int) or isinstance(npos, bool) or npos < 0:
        raise SandboxProtocolError("malformed 'done' header")

    if npos == 0:
        if tracker.best_col is None:
            raise PluginRuntimeError(
                "plugin returned no design and evaluated none")
        warnings.append(
            "plugin returned no position; the best design evaluated by "
            "the host was used")
        idx = tracker.best_col.copy()
    else:
        if npos != int(problem["NP"]):
            raise PluginRuntimeError(
                f"run() returned a position of length {npos}, expected "
                f"{int(problem['NP'])}")
        try:
            pos = protocol.decode_float_vector(blob, npos)
        except protocol.ProtocolError as exc:
            raise SandboxProtocolError(str(exc)) from None
        if not np.all(np.isfinite(pos)):
            raise PluginRuntimeError("returned position contains NaN/inf")
        vals = pos[problem["VariablePipes"]]
        idx = np.abs(vals[:, None] - D[None, :]).argmin(axis=1)
        if not np.all(np.abs(D[idx] - vals)
                      <= 1e-6 * np.maximum(1.0, np.abs(D[idx]))):
            raise PluginRuntimeError(
                "returned diameters are not in the allowed diameter set")
        fixed = problem["FixedPipes"]
        if len(fixed) and not np.allclose(
                pos[fixed], np.asarray(problem["InitialD"])[fixed]):
            warnings.append(
                "plugin changed fixed pipes; the host restored them")

    cost, viol, feas = evaluate_population(
        np.asarray(idx, dtype=int).reshape(nvar, 1), problem, cache)
    score, v, feasible = float(cost[0]), float(viol[0]), bool(feas[0])

    cs = claimed.get("score")
    if isinstance(cs, (int, float)) and not math.isclose(
            cs, score, rel_tol=1e-6, abs_tol=1e-9):
        warnings.append(
            f"plugin reported score {cs} but the host evaluation gives "
            f"{score}; the host value was used")
    if tracker.best_col is not None and policy(
            tracker.best_cost, tracker.best_viol, score, v):
        warnings.append(
            "returned design is worse than the best design evaluated "
            "during the run")

    fill_meta()
    return (score, _full_position(problem, idx),
            tracker.convergence(max_gen), feasible)


# ---------------------------------------------------------------------
#  Registry integration
# ---------------------------------------------------------------------

def make_sandboxed_run(plugin_path, short_id: str, *, original_run=None,
                       limits: Optional[SandboxLimits] = None):
    """Return a ``run()`` with the legacy signature that executes the
    plugin in the sandbox (what the registry stores for plugins)."""

    def run(problem, config, *, progress_callback=None,
            cancel_callback=None, meta=None):
        return run_plugin_sandboxed(
            plugin_path, problem, config, short_id=short_id,
            progress_callback=progress_callback,
            cancel_callback=cancel_callback, meta=meta, limits=limits)

    if original_run is not None:
        functools.update_wrapper(run, original_run)  # keeps source viewer
    run._wds_sandboxed = True  # type: ignore[attr-defined]
    run._wds_plugin_path = str(plugin_path)  # type: ignore[attr-defined]
    return run
