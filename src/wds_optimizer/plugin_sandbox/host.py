"""Host side of the plugin sandbox.

The host owns everything that matters: the real evaluator (EPANET /
fast solver), constraint handling, best-so-far tracking, the
convergence curve and the final score.  The plugin only proposes
candidate designs; it is never trusted to report a result.
"""
from __future__ import annotations

import dataclasses
import functools
import math
import os
import queue
import shutil
import site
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
from . import jobobject, protocol, workdirs
from .config import SandboxLimits
from .consent import file_sha256

_WORKER_SCRIPT = Path(__file__).with_name("worker_main.py")
_POLL_S = 0.05
_ENV_ALLOWLIST = (
    "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
    "LANG", "LC_ALL", "TZ",
)
# Point at the private run folder, not at the user's profile.
_PROFILE_VARS = ("USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA")


def _needs_user_site() -> bool:
    """True when NumPy was installed with ``pip --user``; the worker then
    needs the real profile location to import it."""
    if getattr(sys, "frozen", False):
        return False
    try:
        user_site = os.path.normcase(site.getusersitepackages())
    except (AttributeError, OSError):
        return False
    return os.path.normcase(np.__file__).startswith(user_site + os.sep)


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


class SandboxContainmentError(SandboxError):
    """Windows process limits could not be applied, so nothing was run."""


def _containment_error(what: str, exc: BaseException):
    return SandboxContainmentError(
        f"Could not {what} ({exc}). The plugin was stopped because it cannot "
        "run without Windows process limits.")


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
    for name in _PROFILE_VARS:
        if not _needs_user_site():
            env[name] = workdir
        elif name in os.environ:
            env[name] = os.environ[name]
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _default_command() -> list[str]:
    if getattr(sys, "frozen", False):
        # PyInstaller build: the frozen exe re-runs itself in worker mode
        # (launcher.py handles ``--plugin-worker``) and executes the
        # bundled worker_main.py source with the bundled numpy.
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        script = (base / "wds_optimizer" / "plugin_sandbox"
                  / "worker_main.py")
        return [sys.executable, "--plugin-worker", str(script)]
    # -I: ignore PYTHON* variables, user site-packages and unsafe sys.path
    # entries. -E only when NumPy itself lives in the user site.
    isolation = "-E" if _needs_user_site() else "-I"
    return [sys.executable, isolation, str(_WORKER_SCRIPT)]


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
        # Convergence follows the same constraint policy as final selection.
        # The reported cost may rise when a candidate improves constraint
        # violation enough to outrank a cheaper, more-violating candidate.
        self.history.append(self.best_cost)

    def convergence(self, max_gen: int) -> np.ndarray:
        h = self.history[-max_gen:] if max_gen > 0 else []
        conv = np.full(max(0, int(max_gen)), np.nan)
        conv[:len(h)] = h
        return conv


def _progress_snapshot(info: dict, tracker: _Tracker) -> dict:
    """Overlay plugin progress with authoritative Host evaluation state."""
    snapshot = dict(info)
    snapshot["BestCost"] = (
        float(tracker.best_cost) if tracker.best_col is not None else None
    )
    snapshot["Feasible"] = bool(
        tracker.best_col is not None and tracker.best_viol == 0.0
    )
    snapshot["Evaluations"] = int(tracker.nfe)
    return snapshot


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


# ---------------------------------------------------------------------
#  One worker process (shared by run and inspect)
# ---------------------------------------------------------------------

def _limits_header(limits: SandboxLimits) -> dict:
    return {
        "max_frame_bytes": limits.max_frame_bytes,
        "max_progress_bytes": limits.max_progress_bytes,
        "guard": limits.guard_enabled,
    }


class _WorkerSession:
    """Owns the worker process, its Job Object, pipes and work folder.

    Creating it starts the process (suspended -> job -> resumed on
    Windows); ``close()`` always kills the whole tree and cleans up.
    """

    def __init__(self, limits: SandboxLimits, cmd: list[str],
                 warnings: list[str]):
        self.limits = limits
        self.warnings = warnings
        self.workdir = tempfile.mkdtemp(prefix=workdirs.current_prefix())
        self.stop = threading.Event()
        self.stderr_tail = bytearray()
        self.threads: list[threading.Thread] = []
        self.inbox: "queue.Queue" = queue.Queue(maxsize=64)
        # The protocol is request/reply, so only a few messages can be due.
        self.outbox: "queue.Queue" = queue.Queue(maxsize=8)
        self.writer: Optional[threading.Thread] = None
        self.job = None
        self.job_locked = False
        self.proc = None
        try:
            self._start(cmd)
        except BaseException:
            self.close()
            raise

    def _start(self, cmd: list[str]):
        limits = self.limits
        if limits.use_job_object:
            try:
                self.job = jobobject.create_job(
                    memory_limit_bytes=limits.memory_limit_bytes)
            except Exception as exc:
                raise _containment_error("create a Job Object", exc) from exc
        popen_kwargs = dict(
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, cwd=self.workdir,
            env=_clean_env(self.workdir), close_fds=True,
        )
        suspended = self.job is not None and os.name == "nt"
        if os.name == "nt":
            popen_kwargs["creationflags"] = (
                subprocess.CREATE_NO_WINDOW
                | (jobobject.CREATE_SUSPENDED if suspended else 0))
        self.proc = subprocess.Popen(cmd, **popen_kwargs)

        # Fail closed: on any error the caller's close() kills the process,
        # which is still suspended and has not run any code.
        if self.job is not None:
            try:
                self.job.assign(self.proc.pid)
            except Exception as exc:
                raise _containment_error(
                    "add the worker to its Job Object", exc) from exc
        if suspended:
            try:
                jobobject.resume_process(self.proc.pid)
            except Exception as exc:
                raise _containment_error("resume the worker", exc) from exc

        for target, args in (
            (_stdout_reader, (self.proc.stdout, self.inbox, self.stop,
                              limits.max_frame_bytes)),
            (_stderr_drain, (self.proc.stderr, self.stderr_tail,
                             limits.stderr_tail_bytes)),
        ):
            t = threading.Thread(target=target, args=args, daemon=True)
            t.start()
            self.threads.append(t)
        self.writer = threading.Thread(target=self._write_loop, daemon=True)
        self.writer.start()

    def send(self, header, blob=b""):
        """Queue a message. Never blocks, so time limits and cancel keep
        working when a worker stops reading."""
        try:
            self.outbox.put_nowait((header, blob))
        except queue.Full:
            raise SandboxProtocolError(
                "worker is not reading the host's replies") from None

    def _write_loop(self):
        while not self.stop.is_set():
            try:
                header, blob = self.outbox.get(timeout=_POLL_S)
            except queue.Empty:
                continue
            try:
                protocol.write_frame(self.proc.stdin, header, blob,
                                     max_bytes=self.limits.max_frame_bytes)
            except (BrokenPipeError, OSError, ValueError):
                return  # the reader thread will report EOF

    def release_after_hello(self):
        """Lock the process count, then let the worker load plugin code.

        The worker waits for ``start``, so no plugin statement runs before
        the limit is in place.
        """
        if self.job is not None and not self.job_locked:
            try:
                self.job.limit_active_processes(self.job.active_processes())
            except Exception as exc:
                raise _containment_error(
                    "limit the worker's child processes", exc) from exc
            self.job_locked = True
        self.send({"t": "start"})

    def memory_exceeded(self) -> bool:
        limit = self.limits.memory_limit_bytes
        if self.job is None or not limit:
            return False
        try:
            return self.job.peak_process_memory() >= 0.9 * limit
        except Exception:
            return False

    def memory_error(self) -> "SandboxLimitError":
        return SandboxLimitError(
            "plugin exceeded the memory limit of "
            f"{self.limits.memory_limit_bytes // (1024 * 1024)} MB")

    def reader_alive(self) -> bool:
        return self.threads[0].is_alive()

    def crash_message(self) -> str:
        try:
            self.proc.wait(timeout=1.0)   # EOF can arrive before the exit
        except subprocess.TimeoutExpired:
            pass
        time.sleep(0.05)                  # let the stderr drain finish
        tail = bytes(self.stderr_tail).decode("utf-8", "replace").strip()
        msg = ("worker process ended unexpectedly "
               f"(exit code {self.proc.poll()})")
        if tail:
            msg += f"; stderr tail:\n{tail[-self.limits.max_error_chars:]}"
        return msg

    def close(self):
        self.stop.set()
        if self.job is not None:
            try:
                self.job.terminate()   # whole process tree, not just worker
            except Exception:
                pass
        proc = self.proc
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass
            # Killing the process ends a blocked write. If something still
            # holds the pipe, leave stdin alone: close() would block on it.
            if self.writer is not None:
                self.writer.join(timeout=2.0)
            blocked = self.writer is not None and self.writer.is_alive()
            for stream in (None if blocked else proc.stdin,
                           proc.stdout, proc.stderr):
                try:
                    stream.close()
                except Exception:
                    pass
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
        for t in self.threads:
            t.join(timeout=1.0)
        if self.job is not None:
            try:
                self.job.close()
            except Exception:
                pass
        shutil.rmtree(self.workdir, ignore_errors=True)


def inspect_plugin(plugin_path, *, limits: Optional[SandboxLimits] = None,
                   expected_sha256: Optional[str] = None,
                   _worker_command: Optional[list[str]] = None) -> dict:
    """Import a plugin file *inside the sandbox* and report its metadata.

    The host never executes plugin code.  Returns a dict:

    * ``{"ok": True, "has_meta", "meta", "has_run", "run_info"}`` or
    * ``{"ok": False, "error": "<text>"}`` when importing the file fails
      (syntax error, exception at import time, blocked import, ...).

    Raises ``SandboxError`` subclasses for timeouts, crashes and
    protocol violations.
    """
    limits = limits or SandboxLimits.from_env()
    plugin_path = str(Path(plugin_path).resolve())
    expected_sha256 = expected_sha256 or file_sha256(plugin_path)
    warnings: list[str] = []
    session = _WorkerSession(
        limits, _worker_command or _default_command(), warnings)
    try:
        session.send({
            "t": "init", "mode": "inspect",
            "plugin_path": plugin_path,
            "expected_sha256": expected_sha256,
            "limits": _limits_header(limits),
        })
        deadline = time.monotonic() + limits.inspect_timeout_s
        while True:
            if time.monotonic() > deadline:
                raise SandboxTimeout(
                    "plugin took longer than "
                    f"{limits.inspect_timeout_s:.0f} s to load")
            try:
                kind, header, _blob = session.inbox.get(timeout=_POLL_S)
            except queue.Empty:
                if (session.proc.poll() is not None
                        and not session.reader_alive()):
                    raise SandboxCrash(session.crash_message())
                continue
            if kind == "protocol_error":
                raise SandboxProtocolError(header)
            if kind == "eof":
                if session.memory_exceeded():
                    raise session.memory_error()
                raise SandboxCrash(session.crash_message())
            msg = header.get("t")
            if msg == "hello":
                session.release_after_hello()
            elif msg == "inspect_result":
                run_info = header.get("run_info")
                return {
                    "ok": True,
                    "has_meta": bool(header.get("has_meta")),
                    "meta": header.get("meta"),
                    "has_run": bool(header.get("has_run")),
                    "run_info": run_info if isinstance(run_info, dict)
                    else None,
                    "inspection_api_version": header.get(
                        "inspection_api_version", 1
                    ),
                }
            elif msg == "error":
                text = str(header.get("message", "plugin error"))
                syntax = header.get("syntax")
                if isinstance(syntax, dict):
                    text = (f"Syntax error at line {syntax.get('lineno')}: "
                            f"{syntax.get('msg')}")
                if ("MemoryError" in text and session.job is not None
                        and limits.memory_limit_bytes):
                    raise session.memory_error()
                return {"ok": False,
                        "error": text[:limits.max_error_chars]}
            else:
                raise SandboxProtocolError(
                    f"unexpected message type {msg!r} while loading")
    finally:
        session.close()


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
    expected_sha256: Optional[str] = None,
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
    expected_sha256 = expected_sha256 or file_sha256(plugin_path)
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

    session = None
    try:
        cmd = _worker_command or _default_command()
        session = _WorkerSession(limits, cmd, warnings)
        job = session.job
        proc = session.proc
        inbox = session.inbox
        send = session.send
        memory_exceeded = session.memory_exceeded
        memory_error = session.memory_error
        crash_message = session.crash_message

        cfg_dict = dataclasses.asdict(dataclasses.replace(config, Cache=None))
        send({
            "t": "init",
            "plugin_path": plugin_path,
            "expected_sha256": expected_sha256,
            "short_id": short_id,
            "problem": _public_problem(problem),
            "config": cfg_dict,
            "limits": _limits_header(limits),
        })

        t0 = time.monotonic()
        cancel_sent = False
        cancel_deadline = 0.0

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
                if proc.poll() is not None and not session.reader_alive():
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
                session.release_after_hello()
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
                        progress_callback(_progress_snapshot(info, tracker))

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
        if session is not None:
            session.close()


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

def make_sandboxed_run(
    plugin_path, short_id: str, *, original_run=None,
    limits: Optional[SandboxLimits] = None,
    expected_sha256: Optional[str] = None,
):
    """Return a ``run()`` with the legacy signature that executes the
    plugin in the sandbox (what the registry stores for plugins)."""

    pinned_sha256 = expected_sha256 or file_sha256(plugin_path)

    def run(problem, config, *, progress_callback=None,
            cancel_callback=None, meta=None):
        return run_plugin_sandboxed(
            plugin_path, problem, config, short_id=short_id,
            progress_callback=progress_callback,
            cancel_callback=cancel_callback, meta=meta, limits=limits,
            expected_sha256=pinned_sha256)

    if original_run is not None:
        functools.update_wrapper(run, original_run)  # keeps source viewer
    run._wds_sandboxed = True  # type: ignore[attr-defined]
    run._wds_plugin_path = str(Path(plugin_path).resolve())  # type: ignore[attr-defined]
    run._wds_sha256 = pinned_sha256  # type: ignore[attr-defined]
    return run
