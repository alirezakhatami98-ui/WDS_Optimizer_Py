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

from wds_optimizer.plugin_sandbox.host import SandboxContainmentError

from wds_optimizer import plugins as plugins_mod
from wds_optimizer.algorithms.config import AlgorithmConfig
from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY
from wds_optimizer.plugin_sandbox import (
    PluginRuntimeError, SandboxCancelled, SandboxCrash, SandboxLimitError,
    SandboxLimits, SandboxProtocolError, SandboxTimeout,
    make_sandboxed_run, run_plugin_sandboxed,
)
from wds_optimizer.plugin_sandbox import host as host_mod
from wds_optimizer.optimization.policies import get_policy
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
    # Reconstruct the expected best-so-far history with the configured
    # constraint policy. A lower-violation candidate may have higher cost.
    rng = np.random.default_rng(config.Seed)
    policy = get_policy(config.constraint_policy)
    best_cost = best_viol = float("inf")
    expected = []
    for _ in range(config.MaxGen):
        pop = rng.integers(0, len(problem["D"]), size=(NVAR, config.NS))
        costs, violations, _ = fake_evaluate(pop, problem, {})
        for i in range(config.NS):
            if policy(float(costs[i]), float(violations[i]),
                      best_cost, best_viol):
                best_cost, best_viol = float(costs[i]), float(violations[i])
        expected.append(best_cost)
    assert np.allclose(finite, expected)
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
    # The Host pins every plugin by content hash before launching a worker.
    # Hostile-worker tests exercise protocol handling, so provide a real
    # placeholder source file rather than bypassing that production check.
    plugin_path = tmp_path / "unused.py"
    plugin_path.write_text("# fake worker protocol test\\n", encoding="utf-8")
    return run_plugin_sandboxed(
        plugin_path, problem, config,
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
    monkeypatch.setenv("WDS_OPTIMIZER_PLUGINS_DIR", str(pdir))  # legacy path: ignored
    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(tmp_path / "wds-data"))
    plugins_mod._reset_for_tests()
    yield pdir
    plugins_mod._reset_for_tests()


def test_sample_plugin_runs_unchanged_in_sandbox(
        clean_plugins, problem, config, monkeypatch):
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "1")
    result = plugins_mod.load_plugin_from_file(
        REPO / "plugins" / "sample_plugin.py", trust=True)
    try:
        assert result.status == "loaded", result.error
        run = ALGORITHM_REGISTRY["MyRandomSearch"]["run"]
        assert getattr(run, "_wds_sandboxed", False)
        config.extra["MyRandomSearch"] = {"my_iters": 7}
        meta = {}
        score, pos, conv, feasible = run(problem, config, meta=meta)
        idx = index_of(problem, pos)
        exp_cost, _, _ = fake_evaluate(idx.reshape(-1, 1), problem, {})
        assert score == pytest.approx(float(exp_cost[0]))
        assert meta["nfe"] == 7 * config.MaxGen
    finally:
        plugins_mod._reset_for_tests()


@pytest.mark.parametrize("value", ["0", "false", "OFF", "no"])
def test_sandbox_cannot_be_disabled_by_environment(
        clean_plugins, monkeypatch, tmp_path, value):
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", value)
    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(tmp_path / "data"))
    marker = tmp_path / "host_pid.txt"
    path = write_plugin(tmp_path, f"""
    import os
    try:
        open(r"{marker}", "w").write(str(os.getpid()))
    except PermissionError:
        pass
    ALGORITHM_META = {{"short_id": "Probe"}}
    def run(problem, config, **kw):
        pass
    """)
    result = plugins_mod.load_plugin_from_file(path)
    assert result.status == "pending"
    assert "Probe" not in ALGORITHM_REGISTRY
    assert not marker.exists()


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


@pytest.mark.parametrize("failing", [
    "create", "assign", "active_processes", "limit_active_processes"])
def test_job_failure_stops_before_plugin_code_runs(
        tmp_path, problem, config, fake_job, monkeypatch, failing):
    """M12 D3: no Job Object limits means no plugin execution."""
    def boom(*_a, **_k):
        raise OSError("access denied (fake)")

    job = fake_job()
    if failing == "create":
        monkeypatch.setattr(jobobject, "create_job", boom)
    else:
        monkeypatch.setattr(job, failing, boom)
    marker = tmp_path / "imported.txt"
    path = write_plugin(tmp_path, f"""
    open(r"{marker}", "w").write("x")
    def run(problem, config, **kw):
        pass
    """)
    with pytest.raises(SandboxContainmentError, match="access denied"):
        run_plugin_sandboxed(path, problem, config,
                             limits=SandboxLimits(guard_enabled=False))
    assert not marker.exists()
    if failing != "create":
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
    # The guard would (rightly) refuse writing the pid file outside the
    # work folder; this test is about the Job Object, not the guard.
    with pytest.raises(SandboxTimeout):
        run_plugin_sandboxed(
            path, problem, config,
            limits=SandboxLimits(wall_timeout_s=3.0, guard_enabled=False))
    pid = int(pidfile.read_text())
    deadline = time.monotonic() + 5
    while _pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _pid_alive(pid)


# ---------------------------------------------------------------------
#  M3: soft guard inside the worker
# ---------------------------------------------------------------------

MINIMAL_OK = HEADER + """
    def run(problem, config, *, progress_callback=None,
            cancel_callback=None, meta=None):
        {extra}
        nvar = len(problem["VariablePipes"])
        pop = np.full((nvar, 1), 3, dtype=int)
        evaluate_population(pop, problem, {{}})
        pos = problem["InitialD"].copy()
        pos[problem["VariablePipes"]] = problem["D"][3]
        return 0.0, pos, None, True
"""


def minimal_plugin(tmp_path, extra: str):
    return write_plugin(tmp_path, MINIMAL_OK.format(extra=extra))


@pytest.mark.parametrize("extra", [
    "import subprocess; subprocess.run(['echo', 'x'])",
    "import os; os.system('echo x')",
    "import socket; socket.socket().connect(('127.0.0.1', 9))",
])
def test_guard_blocks_processes_and_network(tmp_path, problem, config, extra):
    path = minimal_plugin(tmp_path, extra)
    with pytest.raises(PluginRuntimeError,
                       match="blocked by the plugin sandbox guard"):
        run_plugin_sandboxed(path, problem, config,
                             limits=SandboxLimits(use_job_object=False))


def test_guard_blocks_writes_outside_work_folder(tmp_path, problem, config):
    target = tmp_path / "evil.txt"
    path = minimal_plugin(
        tmp_path, f"open(r'{target}', 'w').write('x')")
    with pytest.raises(PluginRuntimeError, match="blocked by the plugin"):
        run_plugin_sandboxed(path, problem, config)
    assert not target.exists()


def test_guard_blocks_deleting_outside_files(tmp_path, problem, config):
    victim = tmp_path / "keep.txt"
    victim.write_text("keep")
    path = minimal_plugin(tmp_path, f"import os; os.remove(r'{victim}')")
    with pytest.raises(PluginRuntimeError, match="blocked by the plugin"):
        run_plugin_sandboxed(path, problem, config)
    assert victim.read_text() == "keep"


def test_guard_allows_reads_and_the_work_folder(tmp_path, problem, config):
    path = minimal_plugin(
        tmp_path,
        "open('scratch.txt', 'w').write('hi'); "
        "assert open('scratch.txt').read() == 'hi'; "
        "open(__file__).read(); "
        "import tempfile; tempfile.NamedTemporaryFile().close()")
    score, *_ = run_plugin_sandboxed(path, problem, config)
    assert np.isfinite(score)


def test_guard_can_be_disabled(tmp_path, problem, config):
    target = tmp_path / "allowed.txt"
    path = minimal_plugin(tmp_path, f"open(r'{target}', 'w').write('x')")
    run_plugin_sandboxed(path, problem, config,
                         limits=SandboxLimits(guard_enabled=False))
    assert target.exists()


# ---------------------------------------------------------------------
#  M3: consent store and inspection cache
# ---------------------------------------------------------------------

def test_consent_store_roundtrip_and_hash(tmp_path):
    from wds_optimizer.plugin_sandbox.consent import (
        ConsentStore, file_sha256)
    f = tmp_path / "a.py"
    f.write_text("x = 1")
    sha = file_sha256(f)
    store = ConsentStore(tmp_path)
    assert not store.is_trusted(sha)
    store.trust(sha, "a.py")
    assert store.is_trusted(sha) and sha in store.all()
    f.write_text("x = 2")                       # edited -> new hash
    assert not store.is_trusted(file_sha256(f))
    assert store.revoke(sha) and not store.is_trusted(sha)
    assert store.revoke(sha) is False


def test_consent_and_cache_survive_corrupt_files(tmp_path):
    from wds_optimizer.plugin_sandbox.consent import (
        ConsentStore, InspectCache)
    (tmp_path / "plugin_consent.json").write_text("{not json")
    (tmp_path / "plugin_inspect_cache.json").write_text("[1, 2")
    assert ConsentStore(tmp_path).all() == {}
    assert InspectCache(tmp_path).get("x") is None
    ConsentStore(tmp_path).trust("abc", "p.py")     # recovers
    assert ConsentStore(tmp_path).is_trusted("abc")
    cache = InspectCache(tmp_path)
    cache.put("abc", {"ok": True})
    assert cache.get("abc") == {"ok": True}


# ---------------------------------------------------------------------
#  M3: inspect_plugin (the host never imports plugin files)
# ---------------------------------------------------------------------

def test_inspect_reports_metadata(tmp_path):
    from wds_optimizer.plugin_sandbox import inspect_plugin
    info = inspect_plugin(REPO / "plugins" / "sample_plugin.py")
    assert info["ok"] and info["has_meta"] and info["has_run"]
    assert info["meta"]["short_id"] == "MyRandomSearch"
    assert "progress_callback" in info["run_info"]["names"]


@pytest.mark.parametrize("body, expected", [
    ("def run(:\n", "Syntax error at line 1"),
    ("raise ValueError('boom')\n", "ValueError: boom"),
    ("import os\nos.system('echo x')\n", "blocked by the plugin sandbox"),
    ("from wds_optimizer.api import run_optimization\n",
     "not available inside the plugin sandbox"),
    ("from wds_optimizer.optimization.evaluate import evaluate_population\n"
     "evaluate_population([[0]], {}, {})\n", "being loaded"),
])
def test_inspect_reports_import_failures(tmp_path, body, expected):
    from wds_optimizer.plugin_sandbox import inspect_plugin
    info = inspect_plugin(write_plugin(tmp_path, body))
    assert info["ok"] is False
    assert expected in info["error"]


def test_inspect_times_out_on_import_time_loop(tmp_path):
    from wds_optimizer.plugin_sandbox import inspect_plugin
    path = write_plugin(tmp_path, "while True:\n    pass\n")
    with pytest.raises(SandboxTimeout):
        inspect_plugin(path, limits=SandboxLimits(inspect_timeout_s=1.0))


# ---------------------------------------------------------------------
#  M3: plugin loading with consent
# ---------------------------------------------------------------------

_sample_ns: dict = {}
exec(compile((REPO / "plugins" / "sample_plugin.py").read_text(
    encoding="utf-8"), "sample_plugin.py", "exec"), _sample_ns)


def meta_text(short_id="Sbx", **overrides) -> str:
    """A complete, valid ALGORITHM_META assignment (from the sample)."""
    meta = dict(_sample_ns["ALGORITHM_META"])
    meta.update(short_id=short_id, params=[])
    meta.update(overrides)
    return "ALGORITHM_META = " + repr(meta) + "\n"


VALID_META = meta_text()
VALID_RUN = """
def run(problem, config, *, progress_callback=None,
        cancel_callback=None, meta=None):
    return 0.0, None, None, True
"""


@pytest.fixture
def sandboxed(clean_plugins, monkeypatch):
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "1")
    return clean_plugins


def test_unapproved_plugin_is_pending_and_never_executed(
        sandboxed, tmp_path):
    marker = tmp_path / "ran.txt"
    f = sandboxed / "p.py"
    f.write_text(VALID_META + VALID_RUN
                 + f"\nopen(r'{marker}', 'w').write('x')\n")
    result = plugins_mod.load_plugin_from_file(f)
    assert result.status == "pending" and result.sha256
    assert not marker.exists()
    assert "Sbx" not in ALGORITHM_REGISTRY
    report = plugins_mod.restore_registered_plugins()
    assert report.pending == []
    assert report.loaded == []
    assert not marker.exists()


def test_approved_plugin_loads_without_running_in_host(sandboxed):
    import builtins
    f = sandboxed / "p.py"
    f.write_text("import builtins\nbuiltins._WDS_LEAK = True\n"
                 + VALID_META + VALID_RUN)
    result = plugins_mod.load_plugin_from_file(f, trust=True)
    assert result.status == "loaded", result.error
    assert plugins_mod.is_plugin_trusted(f)
    assert not hasattr(builtins, "_WDS_LEAK")   # ran only in the worker
    assert getattr(ALGORITHM_REGISTRY["Sbx"]["run"], "_wds_sandboxed")


def test_inspection_is_cached_and_edit_requires_new_approval(
        sandboxed, monkeypatch):
    f = sandboxed / "p.py"
    f.write_text(VALID_META + VALID_RUN)
    assert plugins_mod.load_plugin_from_file(f, trust=True).status == "loaded"

    plugins_mod.reset_plugins()
    monkeypatch.setattr(
        plugins_mod, "inspect_plugin",
        lambda *a, **k: pytest.fail("worker should not be started again"))
    assert plugins_mod.load_plugin_from_file(f).status == "loaded"

    plugins_mod.reset_plugins()
    f.write_text(VALID_META + VALID_RUN + "\n# edited\n")
    assert plugins_mod.load_plugin_from_file(f).status == "pending"


def test_manifest_restore_after_approval_loads_the_plugin(sandboxed):
    f = sandboxed / "p.py"
    f.write_text(VALID_META + VALID_RUN)
    registered = plugins_mod.register_plugin(f)
    assert registered.status == "pending"
    assert "Sbx" not in ALGORITHM_REGISTRY

    approved = plugins_mod.approve_registered_plugin(f)
    assert approved.status == "loaded"

    plugins_mod.reset_plugins()
    report = plugins_mod.restore_registered_plugins()
    assert report.loaded == ["Sbx"] and not report.pending


@pytest.mark.parametrize("body, status, expected", [
    ("def run(:\n", "failed", "Syntax error at line 1"),
    (VALID_RUN, "failed", "missing ALGORITHM_META"),
    (meta_text(api_version=99) + VALID_RUN, "skipped", "api_version=99"),
    (VALID_META, "failed", "missing callable 'run'"),
    (VALID_META + "def run(a):\n    pass\n", "failed", "at least"),
    (VALID_META + "def run(problem, config):\n    pass\n", "failed",
     "missing keyword arguments"),
    (VALID_META + "raise RuntimeError('at import')\n", "failed",
     "RuntimeError: at import"),
])
def test_validation_errors_match_in_process_behaviour(
        sandboxed, body, status, expected):
    f = sandboxed / "p.py"
    f.write_text(body)
    result = plugins_mod.load_plugin_from_file(f, trust=True)
    assert result.status == status
    assert expected in result.error


def test_loaded_sandboxed_plugin_runs(sandboxed, problem, config):
    f = sandboxed / "rs.py"
    f.write_text(meta_text("RS") + textwrap.dedent(HONEST))
    assert plugins_mod.load_plugin_from_file(f, trust=True).status == "loaded"
    run = ALGORITHM_REGISTRY["RS"]["run"]
    score, pos, conv, feasible = run(problem, config, meta={})
    assert np.isfinite(score) and pos.shape == (NVAR + 1,)


# ---------------------------------------------------------------------
#  M3: frozen build / launcher dispatch
# ---------------------------------------------------------------------

def test_launcher_runs_the_worker(tmp_path, problem, config):
    path = write_plugin(tmp_path, HONEST)
    cmd = [sys.executable, str(REPO / "launcher.py"), "--plugin-worker",
           str(SANDBOX_SRC / "worker_main.py")]
    score, *_ = run_plugin_sandboxed(path, problem, config,
                                     _worker_command=cmd)
    assert np.isfinite(score)


def test_frozen_command_uses_the_bundled_worker(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    cmd = host_mod._default_command()
    assert cmd[1] == "--plugin-worker"
    assert Path(cmd[2]) == (tmp_path / "wds_optimizer" / "plugin_sandbox"
                            / "worker_main.py")


# ---------------------------------------------------------------------
#  M3: CLI
# ---------------------------------------------------------------------

def test_cli_load_requires_approval_and_trust_command(
        sandboxed, tmp_path, capsys, monkeypatch):
    from wds_optimizer import cli
    src = tmp_path / "src" / "cli_plug.py"
    src.parent.mkdir()
    src.write_text(meta_text("CliP") + VALID_RUN)

    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    rc = cli.main(["plugins", "load", str(src)])
    load_output = capsys.readouterr().out
    assert rc == 0
    assert "Registered 'CliP'" in load_output
    assert "Execution is still disabled" in load_output
    assert "CliP" not in ALGORITHM_REGISTRY

    assert cli.main(["plugins", "list"]) == 0
    list_output = capsys.readouterr().out
    assert "approval required" in list_output
    assert str(src.resolve()) in list_output

    assert cli.main(["plugins", "trust", str(src), "--yes"]) == 0
    assert "CliP" in ALGORITHM_REGISTRY


def test_restore_never_executes_unapproved_plugin_in_host(
        clean_plugins, monkeypatch, tmp_path):
    """Regression (M12 F1): CLI/Streamlit restore with the old opt-out set."""
    from wds_optimizer.plugin_manifest import register_plugin_source
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "0")
    marker = tmp_path / "executed.txt"
    path = write_plugin(tmp_path, f"""
    try:
        open(r"{marker}", "w").write("x")
    except PermissionError:
        pass
    ALGORITHM_META = {{"short_id": "Probe"}}
    def run(problem, config, *, evaluator, context):
        pass
    """)
    register_plugin_source(
        path,
        metadata={"api_version": 2, "short_id": "Probe",
                  "display_name": "Probe", "description": "d", "params": []},
        sha256=plugins_mod.file_sha256(path))

    report = plugins_mod.restore_registered_plugins()

    assert not marker.exists()
    assert report.loaded == []
    assert len(report.pending) == 1
    assert "Probe" not in ALGORITHM_REGISTRY


def test_plugin_code_runs_only_after_the_process_lock(
        tmp_path, problem, config, fake_job, monkeypatch):
    job = fake_job()
    marker = tmp_path / "imported.txt"
    seen = {}

    def lock(n):
        time.sleep(0.5)  # ample time for an unsynchronised worker to import
        seen["imported_before_lock"] = marker.exists()

    monkeypatch.setattr(job, "limit_active_processes", lock)
    path = write_plugin(tmp_path, HONEST)
    path.write_text(f'open(r"{marker}", "w").write("x")\n'
                    + path.read_text(encoding="utf-8"), encoding="utf-8")
    run_plugin_sandboxed(path, problem, config,
                         limits=SandboxLimits(guard_enabled=False))
    assert seen == {"imported_before_lock": False}
    assert marker.exists()


def test_worker_does_not_receive_the_user_profile_paths(tmp_path, monkeypatch):
    for name in ("USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(tmp_path / "real-profile"))
    monkeypatch.setattr(host_mod, "_needs_user_site", lambda: False)
    env = host_mod._clean_env(str(tmp_path / "work"))
    for name in ("USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA"):
        assert env[name] == str(tmp_path / "work")
    assert "-I" in host_mod._default_command()


def test_user_site_install_keeps_the_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", "x")
    monkeypatch.setattr(host_mod, "_needs_user_site", lambda: True)
    assert host_mod._clean_env(str(tmp_path))["APPDATA"] == "x"
    assert "-E" in host_mod._default_command()
