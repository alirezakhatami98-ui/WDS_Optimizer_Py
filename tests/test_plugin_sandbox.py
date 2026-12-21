"""Tests for the M1 plugin sandbox (process isolation + host-side truth).

A fake evaluator replaces EPANET so the tests exercise only the sandbox
machinery: protocol, worker, limits, cancellation and result integrity.
"""
from __future__ import annotations

import os
import struct
import sys
import textwrap
import time
from pathlib import Path

import numpy as np
import pytest

from wds_optimizer import plugins as plugins_mod
from wds_optimizer.algorithms.config import AlgorithmConfig
from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY
from wds_optimizer.plugin_sandbox import (
    PluginRuntimeError, SandboxCancelled, SandboxCrash, SandboxLimitError,
    SandboxLimits, SandboxProtocolError, SandboxTimeout,
    make_sandboxed_run, run_plugin_sandboxed,
)
from wds_optimizer.plugin_sandbox import host as host_mod
from wds_optimizer.plugin_sandbox import jobobject, protocol

REPO = Path(__file__).resolve().parents[1]
SANDBOX_SRC = REPO / "src" / "wds_optimizer" / "plugin_sandbox"
D = np.array([0.1, 0.2, 0.3, 0.4])
NVAR = 5


def fake_evaluate(Pop, problem, cache):
    """cost = 10*sum(idx+1); feasible iff sum(idx) >= 12."""
    Pop = np.asarray(Pop)
    cost = 10.0 * (Pop + 1).sum(axis=0)
    viol = np.maximum(0.0, 12 - Pop.sum(axis=0)) / 12.0
    return cost.astype(float), viol.astype(float), viol == 0.0


@pytest.fixture(autouse=True)
def fake_host_evaluator(monkeypatch):
    monkeypatch.setattr(host_mod, "evaluate_population", fake_evaluate)


@pytest.fixture
def problem():
    return {
        "wn": object(),  # must never reach the plugin
        "pipe_names": [f"P{i}" for i in range(NVAR + 1)],
        "junction_names": ["J1", "J2"],
        "NP": NVAR + 1,
        "Din": np.array([0.1, 0.2, 0.3, 0.4]),
        "Cost": np.array([1.0, 2.0, 3.0, 4.0]),
        "D": D,
        "L": np.full(NVAR + 1, 100.0),
        "InitialD": np.full(NVAR + 1, 0.2),
        "FixedPipes": np.array([NVAR]),
        "VariablePipes": np.arange(NVAR),
        "Constraints": {"Pmin": {"enabled": True, "value": 30.0}},
        "JunctionIndices": np.asarray(["J1", "J2"]),
        "Units": "SI",
    }


@pytest.fixture
def config():
    return AlgorithmConfig(NS=10, MaxGen=5, Seed=1)


def write_plugin(tmp_path, body: str, name="plug.py") -> Path:
    path = tmp_path / name
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return path


def index_of(problem, pos):
    return np.abs(pos[problem["VariablePipes"]][:, None]
                  - problem["D"][None, :]).argmin(axis=1)


HEADER = """
    import numpy as np
    from wds_optimizer.optimization.evaluate import evaluate_population
    from wds_optimizer.optimization.policies import get_policy
"""

HONEST = HEADER + """
    def run(problem, config, *, progress_callback=None,
            cancel_callback=None, meta=None):
        rng = np.random.default_rng(config.Seed)
        nvar = len(problem["VariablePipes"]); nd = len(problem["D"])
        policy = get_policy(config.constraint_policy)
        best = None; bc = float("inf"); bv = float("inf")
        for g in range(config.MaxGen):
            pop = rng.integers(0, nd, size=(nvar, config.NS))
            cost, viol, feas = evaluate_population(pop, problem, {})
            for i in range(config.NS):
                if policy(cost[i], viol[i], bc, bv):
                    bc, bv, best = float(cost[i]), float(viol[i]), pop[:, i].copy()
            if progress_callback:
                progress_callback({"Generation": g + 1, "BestCost": bc,
                                   "Convergence": np.arange(g + 1) * 1.0})
        pos = problem["InitialD"].copy()
        pos[problem["VariablePipes"]] = problem["D"][best]
        if meta is not None:
            meta["extra"] = {"note": "hello"}
        return bc, pos, np.zeros(config.MaxGen), bv == 0
"""


# ---------------------------------------------------------------------
#  Result integrity
# ---------------------------------------------------------------------

def test_honest_plugin_result_is_computed_by_host(tmp_path, problem, config):
    path = write_plugin(tmp_path, HONEST)
    progress, meta = [], {}
    score, pos, conv, feasible = run_plugin_sandboxed(
        path, problem, config, progress_callback=progress.append, meta=meta)

    idx = index_of(problem, pos)
    exp_cost, exp_viol, _ = fake_evaluate(idx.reshape(-1, 1), problem, {})
    assert score == pytest.approx(float(exp_cost[0]))
    assert feasible == bool(exp_viol[0] == 0.0)
    assert pos[NVAR] == pytest.approx(0.2)           # fixed pipe untouched
    assert conv.shape == (config.MaxGen,)
    finite = conv[np.isfinite(conv)]
    assert np.all(np.diff(finite) <= 1e-12)          # best-so-far only
    assert meta["nfe"] == config.NS * config.MaxGen
    assert meta["extra"]["note"] == "hello"
    assert meta["extra"]["sandbox"]["warnings"] == []
    assert len(progress) == config.MaxGen
    assert progress[0]["Generation"] == 1


def test_forged_score_is_ignored(tmp_path, problem, config):
    path = write_plugin(tmp_path, HEADER + """
    def run(problem, config, *, progress_callback=None,
            cancel_callback=None, meta=None):
        pop = np.zeros((len(problem["VariablePipes"]), 1), dtype=int)
        evaluate_population(pop, problem, {})
        pos = problem["InitialD"].copy()
        pos[problem["VariablePipes"]] = problem["D"][0]
        return -1.0, pos, np.array([-1.0]), True       # forged
    """)
    meta = {}
    score, pos, conv, feasible = run_plugin_sandboxed(
        path, problem, config, meta=meta)
    assert score == pytest.approx(50.0)                # host value
    assert feasible is False
    assert not np.any(conv[np.isfinite(conv)] < 0)
    warnings = meta["extra"]["sandbox"]["warnings"]
    assert any("reported score" in w for w in warnings)


def test_returned_diameters_must_be_allowed(tmp_path, problem, config):
    path = write_plugin(tmp_path, HEADER + """
    def run(problem, config, *, progress_callback=None,
            cancel_callback=None, meta=None):
        pos = problem["InitialD"].copy()
        pos[problem["VariablePipes"]] = 0.777
        return 0.0, pos, None, True
    """)
    with pytest.raises(PluginRuntimeError, match="allowed diameter set"):
        run_plugin_sandboxed(path, problem, config)


# ---------------------------------------------------------------------
#  Isolation
# ---------------------------------------------------------------------

def test_internal_modules_are_blocked(tmp_path, problem, config):
    path = write_plugin(tmp_path, """
    from wds_optimizer.api import run_optimization

    def run(*a, **k):
        return 0.0, None, None, True
    """)
    with pytest.raises(PluginRuntimeError,
                       match="not available inside the plugin sandbox"):
        run_plugin_sandboxed(path, problem, config)


def test_network_object_is_not_exposed(tmp_path, problem, config):
    path = write_plugin(tmp_path, """
    def run(problem, config, **kw):
        return 0.0, problem["wn"], None, True
    """)
    with pytest.raises(PluginRuntimeError, match="KeyError"):
        run_plugin_sandboxed(path, problem, config)


def test_stdout_cannot_corrupt_protocol(tmp_path, problem, config):
    body = HONEST.replace(
        "rng = np.random.default_rng(config.Seed)",
        "import os, sys\n"
        "        print('noise on stdout')\n"
        "        os.write(1, b'\\x00\\x00\\xff\\xff garbage')\n"
        "        sys.stdout.write('more noise')\n"
        "        rng = np.random.default_rng(config.Seed)")
    path = write_plugin(tmp_path, body)
    score, *_ = run_plugin_sandboxed(path, problem, config)
    assert np.isfinite(score)


def test_check_constraints_not_available(tmp_path, problem, config):
    path = write_plugin(tmp_path, """
    def run(problem, config, **kw):
        from wds_optimizer.optimization.constraints import check_constraints
        check_constraints(None, None, None, True)
    """)
    with pytest.raises(PluginRuntimeError, match="not available inside"):
        run_plugin_sandboxed(path, problem, config)


# ---------------------------------------------------------------------
#  Limits, failures, cancellation
# ---------------------------------------------------------------------

def test_infinite_loop_is_killed(tmp_path, problem, config):
    path = write_plugin(tmp_path, """
    def run(problem, config, **kw):
        while True:
            pass
    """)
    t0 = time.monotonic()
    with pytest.raises(SandboxTimeout):
        run_plugin_sandboxed(path, problem, config,
                             limits=SandboxLimits(wall_timeout_s=1.0))
    assert time.monotonic() - t0 < 15


def test_plugin_exception_is_reported(tmp_path, problem, config):
    path = write_plugin(tmp_path, """
    def run(problem, config, **kw):
        raise ValueError("boom")
    """)
    with pytest.raises(PluginRuntimeError, match="ValueError: boom") as ei:
        run_plugin_sandboxed(path, problem, config)
    assert "Traceback" in ei.value.traceback_text


def test_worker_crash_is_reported(tmp_path, problem, config):
    path = write_plugin(tmp_path, """
    import os
    def run(problem, config, **kw):
        os._exit(3)
    """)
    with pytest.raises(SandboxCrash, match="exit code 3"):
        run_plugin_sandboxed(path, problem, config)


def test_evaluation_budget_enforced(tmp_path, problem, config):
    path = write_plugin(tmp_path, HONEST)
    with pytest.raises(SandboxLimitError, match="evaluation budget"):
        run_plugin_sandboxed(path, problem, config,
                             limits=SandboxLimits(max_evaluations=15))


def test_default_budget_is_generous(config):
    assert SandboxLimits().resolve_max_evaluations(config) == 5 * 10 * 6


LOOP_FOREVER = HEADER + """
    def run(problem, config, *, progress_callback=None,
            cancel_callback=None, meta=None):
        nvar = len(problem["VariablePipes"])
        while {condition}:
            pop = np.random.randint(0, 4, size=(nvar, 4))
            evaluate_population(pop, problem, {{}})
            if progress_callback:
                progress_callback({{"evaluated": True}})
        return 0.0, None, None, False
"""


@pytest.mark.parametrize("condition", [
    "True",                                   # ignores cancel -> hard stop
    "not (cancel_callback and cancel_callback())",   # honours cancel
])
def test_cancel_keeps_host_side_partial(tmp_path, problem, config, condition):
    path = write_plugin(tmp_path, LOOP_FOREVER.format(condition=condition))
    # Cancel only after the host has really evaluated something; a fixed
    # delay is flaky because worker start-up is slow on Windows.
    progress = []
    limits = SandboxLimits(max_evaluations=10**9, cancel_grace_s=0.7)
    with pytest.raises(SandboxCancelled) as ei:
        run_plugin_sandboxed(
            path, problem, config, limits=limits,
            progress_callback=progress.append,
            cancel_callback=lambda: bool(progress))
    score, pos, conv, feasible = ei.value.partial
    assert np.isfinite(score) and pos.shape == (NVAR + 1,)
    assert conv.shape == (config.MaxGen,)


def test_cancel_before_any_evaluation_has_no_partial(
        tmp_path, problem, config):
    path = write_plugin(tmp_path, """
    import time
    def run(problem, config, **kw):
        time.sleep(30)
    """)
    with pytest.raises(SandboxCancelled) as ei:
        run_plugin_sandboxed(
            path, problem, config, cancel_callback=lambda: True,
            limits=SandboxLimits(cancel_grace_s=0.3))
    assert ei.value.partial is None


# ---------------------------------------------------------------------
#  Hostile worker (host must treat everything as untrusted)
# ---------------------------------------------------------------------

def fake_worker(tmp_path, body: str):
    script = tmp_path / "fake_worker.py"
    script.write_text(textwrap.dedent(f"""
        import importlib.util, struct, sys
        spec = importlib.util.spec_from_file_location(
            "proto", r"{SANDBOX_SRC / 'protocol.py'}")
        proto = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(proto)
        inp, out = sys.stdin.buffer, sys.stdout.buffer
        proto.read_frame(inp, max_bytes=1 << 24)      # consume init
    """) + textwrap.dedent(body), encoding="utf-8")
    return [__import__("sys").executable, str(script)]


def run_fake(tmp_path, problem, config, body):
    return run_plugin_sandboxed(
        tmp_path / "unused.py", problem, config,
        _worker_command=fake_worker(tmp_path, body))


def test_oversized_frame_rejected(tmp_path, problem, config):
    with pytest.raises(SandboxProtocolError, match="exceeds the limit"):
        run_fake(tmp_path, problem, config, """
        out.write(struct.pack(">I", 2**31)); out.flush()
        import time; time.sleep(5)
        """)


def test_pickle_like_garbage_rejected(tmp_path, problem, config):
    with pytest.raises(SandboxProtocolError):
        run_fake(tmp_path, problem, config, """
        payload = b"\\x80\\x04\\x95" + b"A" * 40
        out.write(struct.pack(">I", len(payload)) + payload); out.flush()
        import time; time.sleep(5)
        """)


def test_out_of_range_candidate_rejected(tmp_path, problem, config):
    with pytest.raises(SandboxProtocolError, match="outside"):
        run_fake(tmp_path, problem, config, f"""
        import numpy as np
        pop = np.full(({NVAR}, 2), 99)
        proto.write_frame(out, {{"t": "evaluate", "id": 1, "nvar": {NVAR},
                                 "ns": 2}},
                          proto.encode_index_matrix(pop), max_bytes=1 << 24)
        import time; time.sleep(5)
        """)


def test_wrong_candidate_shape_rejected(tmp_path, problem, config):
    with pytest.raises(SandboxProtocolError, match="variables"):
        run_fake(tmp_path, problem, config, """
        import numpy as np
        proto.write_frame(out, {"t": "evaluate", "id": 1, "nvar": 3,
                                "ns": 1},
                          proto.encode_index_matrix(np.zeros((3, 1))),
                          max_bytes=1 << 24)
        import time; time.sleep(5)
        """)


def test_unknown_message_rejected(tmp_path, problem, config):
    with pytest.raises(SandboxProtocolError, match="unexpected message"):
        run_fake(tmp_path, problem, config, """
        proto.write_frame(out, {"t": "exec", "code": "x"}, b"",
                          max_bytes=1 << 24)
        import time; time.sleep(5)
        """)


# ---------------------------------------------------------------------
#  Protocol unit tests and static guard
# ---------------------------------------------------------------------

def test_protocol_roundtrip():
    import io
    buf = io.BytesIO()
    protocol.write_frame(buf, {"t": "x", "a": [1, 2]}, b"\x01\x02",
                         max_bytes=1000)
    buf.seek(0)
    header, blob = protocol.read_frame(buf, max_bytes=1000)
    assert header == {"t": "x", "a": [1, 2]} and blob == b"\x01\x02"
    assert protocol.read_frame(buf, max_bytes=1000) is None


def test_protocol_rejects_bad_frames():
    import io
    for raw in (
        struct.pack(">I", 3),                                   # too short
        struct.pack(">I", 4 + 2) + struct.pack(">I", 2) + b"[]",  # not dict
        struct.pack(">I", 4 + 2) + struct.pack(">I", 2) + b"{}",  # no 't'
        struct.pack(">I", 8) + struct.pack(">I", 99) + b"abcd",  # bad header len
    ):
        with pytest.raises(protocol.ProtocolError):
            protocol.read_frame(io.BytesIO(raw), max_bytes=1000)


def test_array_helpers_check_sizes():
    with pytest.raises(protocol.ProtocolError):
        protocol.decode_index_matrix(b"\x00" * 7, 1, 2)
    with pytest.raises(protocol.ProtocolError):
        protocol.decode_results(b"\x00" * 10, 2)


def test_sandbox_sources_never_use_pickle_or_multiprocessing():
    for src in SANDBOX_SRC.glob("*.py"):
        text = src.read_text(encoding="utf-8")
        for bad in ("import pickle", "from pickle", "marshal",
                    "multiprocessing", "shelve", ".recv(", ".send_bytes("):
            assert bad not in text, f"{src.name} uses {bad!r}"


# ---------------------------------------------------------------------
#  Registry integration and the shipped sample plugin
# ---------------------------------------------------------------------

@pytest.fixture
def clean_plugins(tmp_path, monkeypatch):
    pdir = tmp_path / "plugins"
    pdir.mkdir()
    monkeypatch.setenv("WDS_OPTIMIZER_PLUGINS_DIR", str(pdir))
    plugins_mod._reset_for_tests()
    yield pdir
    plugins_mod._reset_for_tests()


def test_sample_plugin_runs_unchanged_in_sandbox(problem, config, monkeypatch):
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "1")
    result = plugins_mod.load_plugin_from_file(REPO / "plugins" / "sample_plugin.py")
    try:
        assert result.status == "loaded"
        run = ALGORITHM_REGISTRY["MyRandomSearch"]["run"]
        assert getattr(run, "_wds_sandboxed", False)
        meta = {}
        score, pos, conv, feasible = run(problem, config, meta=meta)
        idx = index_of(problem, pos)
        exp_cost, _, _ = fake_evaluate(idx.reshape(-1, 1), problem, {})
        assert score == pytest.approx(float(exp_cost[0]))
        assert meta["nfe"] == config.NS * config.MaxGen
    finally:
        plugins_mod._reset_for_tests()


def test_sandbox_is_opt_in_in_m1(clean_plugins, monkeypatch):
    monkeypatch.delenv("WDS_PLUGIN_SANDBOX", raising=False)
    result = plugins_mod.load_plugin_from_file(REPO / "plugins" / "sample_plugin.py")
    try:
        assert result.status == "loaded"
        run = ALGORITHM_REGISTRY["MyRandomSearch"]["run"]
        assert not getattr(run, "_wds_sandboxed", False)
    finally:
        plugins_mod._reset_for_tests()


def test_wrapper_keeps_source_for_the_gui_viewer(tmp_path):
    import inspect
    path = write_plugin(tmp_path, """
    def run(problem, config, *, progress_callback=None,
            cancel_callback=None, meta=None):
        return 1, None, None, True
    """)
    ns = {}
    exec(compile(path.read_text(), str(path), "exec"), ns)
    wrapped = make_sandboxed_run(path, "X", original_run=ns["run"])
    assert wrapped._wds_sandboxed is True
    assert "return 1, None, None, True" in inspect.getsource(wrapped)


# ---------------------------------------------------------------------
#  M2: Job Object plumbing (cross-platform, with a fake job)
# ---------------------------------------------------------------------

class FakeJob:
    def __init__(self, *, peak=0, fail_assign=False):
        self.peak, self.fail_assign = peak, fail_assign
        self.assigned_pid = None
        self.active_limit = None
        self.terminated = self.closed = False

    def assign(self, pid):
        if self.fail_assign:
            raise OSError("access denied (fake)")
        self.assigned_pid = pid

    def active_processes(self):
        return 1

    def limit_active_processes(self, n):
        self.active_limit = n

    def peak_process_memory(self):
        return self.peak

    def terminate(self, exit_code=1):
        self.terminated = True

    def close(self):
        self.closed = True


@pytest.fixture
def fake_job(monkeypatch):
    holder = {}

    def install(**kwargs):
        holder["job"] = FakeJob(**kwargs)
        monkeypatch.setattr(jobobject, "create_job",
                            lambda **kw: holder["job"])
        return holder["job"]
    return install


def test_job_lifecycle(tmp_path, problem, config, fake_job):
    job = fake_job()
    path = write_plugin(tmp_path, HONEST)
    meta = {}
    run_plugin_sandboxed(path, problem, config, meta=meta)
    assert isinstance(job.assigned_pid, int)
    assert job.active_limit == 1          # locked after the worker's hello
    assert job.terminated and job.closed
    sb = meta["extra"]["sandbox"]
    assert sb["process_limits"] == "job_object"
    assert sb["warnings"] == []


def test_job_is_cleaned_up_after_failures(tmp_path, problem, config, fake_job):
    job = fake_job()
    path = write_plugin(tmp_path, """
    def run(problem, config, **kw):
        raise ValueError("boom")
    """)
    with pytest.raises(PluginRuntimeError):
        run_plugin_sandboxed(path, problem, config)
    assert job.terminated and job.closed


def test_job_assign_failure_degrades_with_warning(
        tmp_path, problem, config, fake_job):
    job = fake_job(fail_assign=True)
    path = write_plugin(tmp_path, HONEST)
    meta = {}
    run_plugin_sandboxed(path, problem, config, meta=meta)
    sb = meta["extra"]["sandbox"]
    assert sb["process_limits"] == "none"
    assert any("process limits unavailable" in w for w in sb["warnings"])
    assert job.closed


def test_memory_error_under_cap_is_reported_as_limit(
        tmp_path, problem, config, fake_job):
    fake_job()
    path = write_plugin(tmp_path, """
    def run(problem, config, **kw):
        raise MemoryError()
    """)
    with pytest.raises(SandboxLimitError, match="memory limit of 2048 MB"):
        run_plugin_sandboxed(path, problem, config)


def test_worker_death_near_cap_is_reported_as_memory(
        tmp_path, problem, config, fake_job):
    fake_job(peak=2 * 1024 ** 3)
    path = write_plugin(tmp_path, """
    import os
    def run(problem, config, **kw):
        os._exit(1)
    """)
    with pytest.raises(SandboxLimitError, match="memory limit"):
        run_plugin_sandboxed(path, problem, config)


def test_job_can_be_disabled(tmp_path, problem, config, fake_job):
    job = fake_job()
    path = write_plugin(tmp_path, HONEST)
    run_plugin_sandboxed(path, problem, config,
                         limits=SandboxLimits(use_job_object=False))
    assert job.assigned_pid is None


def test_limits_from_env(monkeypatch):
    monkeypatch.setenv("WDS_SANDBOX_MEMORY_MB", "512")
    monkeypatch.setenv("WDS_SANDBOX_TIMEOUT_S", "12.5")
    lim = SandboxLimits.from_env()
    assert lim.memory_limit_bytes == 512 * 1024 * 1024
    assert lim.wall_timeout_s == 12.5
    monkeypatch.setenv("WDS_SANDBOX_MEMORY_MB", "abc")
    assert SandboxLimits.from_env().memory_limit_bytes == 2 * 1024 ** 3


@pytest.mark.skipif(os.name == "nt", reason="job objects exist on Windows")
def test_no_job_object_off_windows():
    assert jobobject.create_job() is None


# ---------------------------------------------------------------------
#  M2: real Windows Job Object (skipped on other platforms)
# ---------------------------------------------------------------------

windows_only = pytest.mark.skipif(
    os.name != "nt", reason="needs a real Windows Job Object")


def _pid_alive(pid: int) -> bool:
    import ctypes
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(handle)


@windows_only
def test_win_struct_sizes():
    import ctypes
    expected = 144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112
    assert ctypes.sizeof(
        jobobject.JOBOBJECT_EXTENDED_LIMIT_INFORMATION) == expected


@windows_only
def test_win_real_job_is_applied(tmp_path, problem, config):
    path = write_plugin(tmp_path, HONEST)
    meta = {}
    run_plugin_sandboxed(path, problem, config, meta=meta)
    sb = meta["extra"]["sandbox"]
    assert sb["process_limits"] == "job_object", sb["warnings"]
    assert sb["warnings"] == []
    assert sb["peak_memory_bytes"] and sb["peak_memory_bytes"] > 0


@windows_only
def test_win_child_processes_are_blocked(tmp_path, problem, config):
    path = write_plugin(tmp_path, """
    import subprocess, sys
    def run(problem, config, **kw):
        subprocess.Popen([sys.executable, "-c", "pass"]).wait()
        return 0.0, None, None, True
    """)
    with pytest.raises(PluginRuntimeError):
        run_plugin_sandboxed(path, problem, config)


@windows_only
def test_win_memory_cap_is_enforced(tmp_path, problem, config):
    path = write_plugin(tmp_path, """
    def run(problem, config, **kw):
        blocks = [bytearray(100 * 1024 * 1024) for _ in range(12)]
        for b in blocks:
            b[::4096] = b"x" * len(b[::4096])
        return 0.0, None, None, True
    """)
    with pytest.raises(SandboxLimitError, match="memory limit"):
        run_plugin_sandboxed(
            path, problem, config,
            limits=SandboxLimits(memory_limit_bytes=400 * 1024 * 1024))


@windows_only
def test_win_timeout_kills_the_whole_process_tree(tmp_path, problem, config):
    pidfile = tmp_path / "pid.txt"
    path = write_plugin(tmp_path, f"""
    import os
    def run(problem, config, **kw):
        open(r"{pidfile}", "w").write(str(os.getpid()))
        while True:
            pass
    """)
    with pytest.raises(SandboxTimeout):
        run_plugin_sandboxed(path, problem, config,
                             limits=SandboxLimits(wall_timeout_s=3.0))
    pid = int(pidfile.read_text())
    deadline = time.monotonic() + 5
    while _pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _pid_alive(pid)
