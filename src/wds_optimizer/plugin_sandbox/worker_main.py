"""Plugin worker: runs *inside* the child process.

Run as a standalone script (``python -E worker_main.py``), NOT as part
of the ``wds_optimizer`` package, so that EPANET/WNTR, the hydraulic
solvers and the GUI are never imported here.  The host talks to this
process over stdin/stdout using ``protocol.py``.

What the plugin sees
--------------------
* ``problem``: a reduced copy of the problem dict *without* the WNTR
  network (``problem["wn"]`` does not exist here).
* ``wds_optimizer.optimization.evaluate.evaluate_population``: a shim
  that asks the host to evaluate the candidates.
* ``wds_optimizer.optimization.policies`` and
  ``wds_optimizer.algorithms.config``: the real (pure-Python) modules.
* Any other ``wds_optimizer.*`` import fails with a clear message.

The worker never reports results as truth; it only proposes designs.
"""
from __future__ import annotations

import dataclasses
import importlib.abc
import importlib.util
import inspect
import json
import os
import queue
import sys
import threading
import traceback
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG_ROOT = HERE.parent  # .../wds_optimizer

# Keep the sandbox folder (config.py, host.py, ...) from shadowing
# modules the plugin may want to import.
if sys.path and Path(sys.path[0] or ".").resolve() == HERE:
    sys.path.pop(0)

import numpy as np  # noqa: E402

# Never write .pyc files next to the user's plugin.
sys.dont_write_bytecode = True


def _load_by_path(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


proto = _load_by_path("_wds_sandbox_protocol", HERE / "protocol.py")
guard = _load_by_path("_wds_sandbox_guard", HERE / "guard.py")


class _HostGone(BaseException):
    """The host closed the pipe; exit quietly."""


class _Channel:
    """Framed channel on the original stdin/stdout.

    fd 1 is re-pointed at stderr and fd 0 at the null device, so a
    plugin's ``print`` can never corrupt the protocol stream.
    """

    def __init__(self):
        self._in = os.fdopen(os.dup(0), "rb")
        self._out = os.fdopen(os.dup(1), "wb")
        devnull = os.open(os.devnull, os.O_RDWR)
        os.dup2(devnull, 0)
        os.dup2(2, 1)
        os.close(devnull)
        self._send_lock = threading.Lock()
        self.max_bytes = 16 * 1024 * 1024
        self.max_progress_bytes = 256 * 1024
        self.results: "queue.Queue" = queue.Queue()
        self.cancel = threading.Event()

    def read_init(self):
        frame = proto.read_frame(self._in, max_bytes=self.max_bytes)
        if frame is None:
            raise _HostGone()
        header, _blob = frame
        if header.get("t") != "init":
            raise RuntimeError("first message must be 'init'")
        return header

    def start_reader(self):
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        try:
            while True:
                frame = proto.read_frame(self._in, max_bytes=self.max_bytes)
                if frame is None:
                    break
                header, blob = frame
                kind = header.get("t")
                if kind == "result":
                    self.results.put((header, blob))
                elif kind == "cancel":
                    self.cancel.set()
        except Exception:
            pass
        self.cancel.set()
        self.results.put(None)  # wakes a waiting evaluate()

    def send(self, header: dict, blob: bytes = b""):
        with self._send_lock:
            proto.write_frame(self._out, header, blob,
                              max_bytes=self.max_bytes)


# ---------------------------------------------------------------------
#  Import shims
# ---------------------------------------------------------------------

class _BlockFinder(importlib.abc.MetaPathFinder):
    """Refuse every ``wds_optimizer.*`` module that is not shimmed."""

    ALLOWED = (
        "wds_optimizer.optimization.evaluate",
        "wds_optimizer.optimization.policies",
        "wds_optimizer.algorithms.config",
    )

    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith("wds_optimizer."):
            raise ImportError(
                f"{fullname!r} is not available inside the plugin "
                f"sandbox. Plugins may import: "
                f"{', '.join(self.ALLOWED)}."
            )
        return None


def _make_module(name: str, *, package: bool = False):
    module = types.ModuleType(name)
    if package:
        module.__path__ = []  # type: ignore[attr-defined]
    sys.modules[name] = module
    return module


def _unsupported_check_constraints(*_args, **_kwargs):
    raise RuntimeError(
        "check_constraints() needs hydraulic results and is not "
        "available inside the plugin sandbox; evaluate_population() "
        "already returns the violation value."
    )


def _install_shims(evaluate_fn):
    pkg = _make_module("wds_optimizer", package=True)
    opt = _make_module("wds_optimizer.optimization", package=True)
    algs = _make_module("wds_optimizer.algorithms", package=True)
    ev = _make_module("wds_optimizer.optimization.evaluate")
    ev.evaluate_population = evaluate_fn
    cons = _make_module("wds_optimizer.optimization.constraints")
    cons.check_constraints = _unsupported_check_constraints
    pol = _load_by_path("wds_optimizer.optimization.policies",
                        PKG_ROOT / "optimization" / "policies.py")
    cfg = _load_by_path("wds_optimizer.algorithms.config",
                        PKG_ROOT / "algorithms" / "config.py")
    pkg.optimization = opt
    pkg.algorithms = algs
    opt.evaluate = ev
    opt.constraints = cons
    opt.policies = pol
    opt.evaluate_population = evaluate_fn
    algs.config = cfg
    sys.meta_path.insert(0, _BlockFinder())
    return cfg


# ---------------------------------------------------------------------
#  Rebuilding problem / config
# ---------------------------------------------------------------------

_FLOAT_KEYS = ("Din", "Cost", "D", "L", "InitialD")
_INT_KEYS = ("FixedPipes", "VariablePipes")


def _build_problem(public: dict) -> dict:
    problem = dict(public)
    for key in _FLOAT_KEYS:
        problem[key] = np.asarray(public[key], dtype=float)
    for key in _INT_KEYS:
        problem[key] = np.asarray(public[key], dtype=int)
    problem["JunctionIndices"] = np.asarray(public["junction_names"])
    return problem


def _from_dict(cls, data):
    kwargs = {}
    for f in dataclasses.fields(cls):
        if f.name not in data:
            continue
        value = data[f.name]
        if dataclasses.is_dataclass(f.type) and isinstance(value, dict):
            value = _from_dict(f.type, value)
        kwargs[f.name] = value
    return cls(**kwargs)


# ---------------------------------------------------------------------
#  Main
# ---------------------------------------------------------------------

def _clean(value, default=None):
    try:
        return json.loads(json.dumps(value, default=proto._json_default))
    except Exception:
        return default


def _run_info(run) -> dict:
    """What the host needs to validate run()'s signature."""
    try:
        sig = inspect.signature(run)
    except (ValueError, TypeError):
        return {"introspectable": False}
    params = sig.parameters
    kinds = inspect.Parameter
    return {
        "introspectable": True,
        "positional": sum(
            1 for p in params.values()
            if p.kind in (kinds.POSITIONAL_ONLY, kinds.POSITIONAL_OR_KEYWORD)),
        "has_var_kw": any(p.kind == kinds.VAR_KEYWORD
                          for p in params.values()),
        "names": list(params),
    }


def _load_plugin(path: str):
    spec = importlib.util.spec_from_file_location(
        "_wds_plugin_sandboxed", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load plugin {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["_wds_plugin_sandboxed"] = module
    spec.loader.exec_module(module)
    return module


def _setup(chan: _Channel, init: dict, evaluate_fn):
    """Shims, guard and bytecode policy; returns the config module."""
    limits = init.get("limits") or {}
    cfg_module = _install_shims(evaluate_fn)
    if limits.get("guard", True):
        guard.install(os.getcwd())
    return cfg_module


def _inspect(chan: _Channel, init: dict):
    """Import the plugin and report its metadata; never runs run()."""
    def no_eval(*_a, **_k):
        raise RuntimeError(
            "evaluate_population() cannot be used while the plugin is "
            "being loaded")

    _setup(chan, init, no_eval)
    module = _load_plugin(init["plugin_path"])
    has_meta = hasattr(module, "ALGORITHM_META")
    run = getattr(module, "run", None)
    chan.send({
        "t": "inspect_result",
        "has_meta": has_meta,
        "meta": _clean(module.ALGORITHM_META) if has_meta else None,
        "has_run": callable(run),
        "run_info": _run_info(run) if callable(run) else None,
    })


def _run(chan: _Channel):
    init = chan.read_init()
    limits = init.get("limits") or {}
    chan.max_bytes = int(limits.get("max_frame_bytes", chan.max_bytes))
    chan.max_progress_bytes = int(
        limits.get("max_progress_bytes", chan.max_progress_bytes))
    chan.start_reader()
    # Tell the host the process tree is up (before any plugin code runs)
    # so it can lock the Job Object's active-process limit.
    chan.send({"t": "hello"})

    if init.get("mode") == "inspect":
        _inspect(chan, init)
        return

    eval_lock = threading.Lock()
    counter = [0]

    def evaluate_population(Pop, problem=None, cache=None):
        arr = np.asarray(Pop)
        if arr.ndim != 2:
            raise ValueError("Pop must be a 2-D array of shape (NVar, NS)")
        if arr.dtype.kind == "f":
            if not (np.all(np.isfinite(arr)) and np.all(arr == np.floor(arr))):
                raise ValueError(
                    "Pop must contain integer diameter indices")
        elif arr.dtype.kind not in "iub":
            raise TypeError("Pop must be an integer array")
        nvar, ns = arr.shape
        if ns == 0:
            return np.zeros(0), np.zeros(0), np.zeros(0, dtype=bool)
        arr = arr.astype(np.int64)
        if arr.min() < 0 or arr.max() > np.iinfo(np.int32).max:
            raise ValueError("Pop contains out-of-range indices")
        with eval_lock:
            counter[0] += 1
            req_id = counter[0]
            chan.send({"t": "evaluate", "id": req_id,
                       "nvar": int(nvar), "ns": int(ns)},
                      proto.encode_index_matrix(arr))
            item = chan.results.get()
            if item is None:
                raise _HostGone()
            header, blob = item
            if header.get("id") != req_id or header.get("ns") != ns:
                raise RuntimeError("out-of-order reply from host")
            return proto.decode_results(blob, ns)

    cfg_module = _setup(chan, init, evaluate_population)

    problem = _build_problem(init["problem"])
    config = _from_dict(cfg_module.AlgorithmConfig, init["config"])
    config.Cache = {}

    module = _load_plugin(init["plugin_path"])
    run = getattr(module, "run", None)
    if not callable(run):
        raise AttributeError("plugin has no callable run()")

    def progress_callback(info):
        try:
            head = proto.dumps_header({"t": "progress", "info": info})
        except Exception:
            return
        if len(head) <= chan.max_progress_bytes:
            chan.send({"t": "progress", "info": _clean(info, {})})

    def cancel_callback():
        return chan.cancel.is_set()

    meta = {}
    result = run(problem, config,
                 progress_callback=progress_callback,
                 cancel_callback=cancel_callback,
                 meta=meta)

    if not isinstance(result, (tuple, list)) or len(result) != 4:
        raise TypeError(
            "run() must return (score, full_position_m, convergence, "
            "feasible)")
    score, position, _conv, feasible = result
    pos_blob = b""
    npos = 0
    if position is not None:
        pos = np.asarray(position, dtype=float).ravel()
        npos = int(pos.size)
        pos_blob = proto.encode_float_vector(pos)
    try:
        score_val = float(score)
    except (TypeError, ValueError):
        score_val = None
    safe_meta = {}
    for key in ("restart_gens", "epoch_bests", "extra"):
        if key in meta:
            safe_meta[key] = _clean(meta[key])
    chan.send({"t": "done", "npos": npos, "score": score_val,
               "feasible": bool(feasible), "meta": safe_meta}, pos_blob)


def main() -> int:
    chan = _Channel()
    try:
        _run(chan)
        code = 0
    except _HostGone:
        code = 1
    except BaseException as exc:  # noqa: BLE001 - report everything
        limit = 4000
        try:
            header = {
                "t": "error",
                "message": f"{type(exc).__name__}: {exc}"[:limit],
                "traceback": traceback.format_exc()[-limit:],
            }
            if isinstance(exc, SyntaxError):
                header["syntax"] = {"lineno": exc.lineno,
                                    "msg": str(exc.msg)[:limit]}
            chan.send(header)
        except BaseException:
            pass
        code = 0
    try:
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(code)  # do not wait for stray plugin threads


if __name__ == "__main__":
    main()
