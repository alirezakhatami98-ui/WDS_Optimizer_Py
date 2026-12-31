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
import hashlib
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
        self.started = threading.Event()
        self.host_gone = False

    def wait_for_start(self):
        """Block until the host has applied its process limits."""
        self.started.wait()
        if self.host_gone:
            raise _HostGone()

    def read_init(self):
        frame = proto.read_frame(self._in, max_bytes=self.max_bytes)
        if frame is None:
            raise _HostGone()
        header, blob = frame
        if header.get("t") != "init":
            raise RuntimeError("first message must be 'init'")
        self.init_blob = blob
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
                if kind == "start":
                    self.started.set()
                elif kind in ("result", "evaluation_v2"):
                    self.results.put((header, blob))
                elif kind == "cancel":
                    self.cancel.set()
                    self.results.put(None)
        except Exception:
            pass
        if not self.started.is_set():
            self.host_gone = True
            self.started.set()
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
    """Refuse every wds_optimizer module outside the selected allowlist."""

    LEGACY_ALLOWED = (
        "wds_optimizer.optimization.evaluate",
        "wds_optimizer.optimization.policies",
        "wds_optimizer.algorithms.config",
    )
    API_V2_ALLOWED = (
        "wds_optimizer.algorithm_api",
        "wds_optimizer.algorithm_api.models",
        "wds_optimizer.algorithm_api.context",
        "wds_optimizer.algorithm_api.metadata",
        "wds_optimizer.algorithm_api.comparison",
        "wds_optimizer.algorithm_api.wire",
    )
    ALLOWED = LEGACY_ALLOWED + API_V2_ALLOWED

    def __init__(self, allowed=None):
        self.allowed = tuple(self.ALLOWED if allowed is None else allowed)

    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith("wds_optimizer.") and fullname not in self.allowed:
            raise ImportError(
                f"{fullname!r} is not available inside the plugin "
                f"sandbox. Plugins may import: "
                f"{', '.join(self.allowed)}."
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
    # Permit the public, data-only API v2 modules alongside legacy shims.
    pkg.__path__ = [str(PKG_ROOT)]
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
    # Preload the public API modules before the read guard is installed.
    # Plugins may use these already-loaded models, but cannot reopen the
    # package source files or import private implementation modules.
    for module_name in _BlockFinder.API_V2_ALLOWED:
        importlib.import_module(module_name)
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
        "positional_only": [
            name for name, p in params.items()
            if p.kind == kinds.POSITIONAL_ONLY
        ],
    }


def _load_plugin(path: str, expected_sha256: str | None = None):
    # Read once, verify the approved digest, and compile those exact bytes.
    # This avoids a hash-check/import time-of-check-to-time-of-use race.
    source = Path(path).read_bytes()
    actual_sha256 = hashlib.sha256(source).hexdigest()
    if expected_sha256 and actual_sha256 != expected_sha256:
        raise ImportError(
            "plugin source changed after approval; reload and approve "
            "the updated file"
        )
    name = "_wds_plugin_sandboxed"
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


def _install_guard(init: dict) -> None:
    """Restrict plugin reads to its folder and Python runtime roots."""
    plugin_path = Path(init["plugin_path"]).resolve()
    read_roots = [
        Path(os.getcwd()),
        plugin_path.parent,
    ]
    for entry in sys.path:
        if isinstance(entry, str) and entry:
            try:
                read_roots.append(Path(entry))
            except (TypeError, ValueError):
                pass
    # In a frozen PyInstaller worker, the executable itself lives beside
    # the bundled runtime directory and is not necessarily on sys.path.
    # Allow reads from that installation root while PKG_ROOT remains
    # explicitly denied below.
    if getattr(sys, "frozen", False) and sys.executable:
        read_roots.append(Path(sys.executable).resolve().parent)
    guard.install(
        os.getcwd(),
        read_roots=read_roots,
        deny_read_roots=[PKG_ROOT],
    )


def _setup(chan: _Channel, init: dict, evaluate_fn):
    """Shims, guard and bytecode policy; returns the config module."""
    limits = init.get("limits") or {}
    cfg_module = _install_shims(evaluate_fn)
    if limits.get("guard", True):
        _install_guard(init)
    return cfg_module


def _inspect(chan: _Channel, init: dict):
    """Import the plugin and report its metadata; never runs run()."""
    def no_eval(*_a, **_k):
        raise RuntimeError(
            "evaluate_population() cannot be used while the plugin is "
            "being loaded")

    _setup(chan, init, no_eval)
    module = _load_plugin(
        init["plugin_path"], init.get("expected_sha256")
    )
    has_meta = hasattr(module, "ALGORITHM_META")
    run = getattr(module, "run", None)
    metadata = _clean(module.ALGORITHM_META) if has_meta else None
    chan.send({
        "t": "inspect_result",
        "has_meta": has_meta,
        "meta": metadata,
        "has_run": callable(run),
        "run_info": _run_info(run) if callable(run) else None,
        "inspection_api_version": (
            2 if isinstance(metadata, dict)
            and metadata.get("api_version") == 2 else 1
        ),
    })


def _run(chan: _Channel):
    init = chan.read_init()
    limits = init.get("limits") or {}
    chan.max_bytes = int(limits.get("max_frame_bytes", chan.max_bytes))
    chan.max_progress_bytes = int(
        limits.get("max_progress_bytes", chan.max_progress_bytes))
    chan.start_reader()
    # Tell the host the process tree is up, then wait until it has locked
    # the Job Object's active-process limit before loading plugin code.
    chan.send({"t": "hello"})
    chan.wait_for_start()

    if init.get("mode") in ("api_v2", "inspect_v2"):
        # API v2 plugins may import only the public, data-only API modules.
        pkg = _make_module("wds_optimizer", package=True)
        pkg.__path__ = [str(PKG_ROOT)]
        sys.meta_path.insert(
            0, _BlockFinder(_BlockFinder.API_V2_ALLOWED)
        )
        api_worker = _load_by_path(
            "_wds_sandbox_api_v2_worker", HERE / "api_v2_worker.py"
        )
        for module_name in _BlockFinder.API_V2_ALLOWED:
            importlib.import_module(module_name)
        if limits.get("guard", True):
            _install_guard(init)
        if init.get("mode") == "inspect_v2":
            api_worker.inspect_plugin(chan, init)
        else:
            api_worker.run(chan, init, getattr(chan, "init_blob", b""),
                           proto, PKG_ROOT)
        return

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

    module = _load_plugin(
        init["plugin_path"], init.get("expected_sha256")
    )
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
    for key in ("extra",):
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
