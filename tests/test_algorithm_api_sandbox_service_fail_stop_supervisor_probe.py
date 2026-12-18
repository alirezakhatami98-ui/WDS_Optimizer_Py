"""Opt-in proof that an independent Windows process can fail-stop a target.

The test launches two disposable child processes:
- a target surrogate that remains alive and does not cooperate;
- a separate supervisor process that opens the target process handle,
  terminates it, waits for kernel-observed exit, and reads its exit code.

This is a test harness only. It is not the production Service supervisor,
does not impersonate, does not install a Service, and does not alter machine
configuration. The supervisor control input is an inherited stdin pipe and is
not an authenticated production control channel.

Run on Windows only after reviewing the test:
  $env:WDS_RUN_WINDOWS_FAIL_STOP_SUPERVISOR_PROBE = "1"
  python -m pytest -vv -s -rs tests/test_algorithm_api_sandbox_service_fail_stop_supervisor_probe.py
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest


pytestmark = [
    pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows process APIs"),
    pytest.mark.skipif(
        os.environ.get("WDS_RUN_WINDOWS_FAIL_STOP_SUPERVISOR_PROBE") != "1",
        reason="explicit opt-in disposable process fail-stop probe",
    ),
]

_SUPERVISOR_SCRIPT = r"""
import ctypes
import json
import sys

pid = int(sys.argv[1])
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102
FAIL_STOP_EXIT_CODE = 0xE0424242

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
kernel32.OpenProcess.restype = ctypes.c_void_p
kernel32.TerminateProcess.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
kernel32.TerminateProcess.restype = ctypes.c_int
kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
kernel32.WaitForSingleObject.restype = ctypes.c_uint32
kernel32.GetExitCodeProcess.argtypes = (
    ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)
)
kernel32.GetExitCodeProcess.restype = ctypes.c_int
kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
kernel32.CloseHandle.restype = ctypes.c_int

signal = sys.stdin.readline()
if signal != "FAIL_STOP\n":
    print(json.dumps({"status": "error", "reason": "invalid control signal"}))
    raise SystemExit(2)

handle = kernel32.OpenProcess(
    PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE,
    0,
    pid,
)
if not handle:
    error = ctypes.get_last_error()
    print(json.dumps({"status": "error", "operation": "OpenProcess", "winerror": error}))
    raise SystemExit(3)

try:
    if signal == "FAIL_STOP\\n":
        if not kernel32.TerminateProcess(handle, FAIL_STOP_EXIT_CODE):
            error = ctypes.get_last_error()
            print(json.dumps({"status": "error", "operation": "TerminateProcess", "winerror": error}))
            raise SystemExit(4)

    wait_result = int(kernel32.WaitForSingleObject(handle, 5000))
    if wait_result != WAIT_OBJECT_0:
        print(json.dumps({
            "status": "error",
            "operation": "WaitForSingleObject",
            "wait_result": wait_result,
        }))
        raise SystemExit(5)

    exit_code = ctypes.c_uint32()
    if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
        error = ctypes.get_last_error()
        print(json.dumps({"status": "error", "operation": "GetExitCodeProcess", "winerror": error}))
        raise SystemExit(6)

    print(json.dumps({
        "status": "ok",
        "target_pid": pid,
        "wait_result": wait_result,
        "exit_code": int(exit_code.value),
        "mode": "terminated" if signal == "FAIL_STOP\\n" else "observed",
    }))
finally:
    kernel32.CloseHandle(handle)
"""


def _wait_for_ready_file(path: Path, process: subprocess.Popen, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists() and path.read_text(encoding="utf-8") == "READY":
            return
        if process.poll() is not None:
            raise AssertionError(
                f"target exited before readiness (exit code {process.returncode})"
            )
        time.sleep(0.01)
    raise AssertionError("target process did not become ready before deadline")


def test_independent_supervisor_terminates_and_observes_disposable_target_exit(tmp_path):
    ready_file = tmp_path / "target-ready.txt"
    target_code = (
        "import pathlib,time; "
        f"pathlib.Path({str(ready_file)!r}).write_text('READY', encoding='utf-8'); "
        "time.sleep(120)"
    )
    target = None
    supervisor = None
    try:
        target = subprocess.Popen(
            [sys.executable, "-I", "-c", target_code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        _wait_for_ready_file(ready_file, target, timeout=5.0)

        supervisor = subprocess.Popen(
            [sys.executable, "-I", "-c", _SUPERVISOR_SCRIPT, str(target.pid)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            close_fds=True,
        )
        assert supervisor.pid != target.pid
        stdout, stderr = supervisor.communicate("FAIL_STOP\n", timeout=10.0)

        assert supervisor.returncode == 0, (
            f"independent supervisor failed: rc={supervisor.returncode}, "
            f"stdout={stdout!r}, stderr={stderr!r}"
        )
        result = json.loads(stdout.strip())
        assert result == {
            "status": "ok",
            "target_pid": target.pid,
            "wait_result": 0,
            "exit_code": 0xE0424242,
        }

        target.wait(timeout=5.0)
        assert target.poll() is not None, "target process exit was not observed by the test harness"
    finally:
        if supervisor is not None and supervisor.poll() is None:
            supervisor.kill()
            try:
                supervisor.communicate(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
        if target is not None and target.poll() is None:
            target.kill()
            try:
                target.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass



@pytest.mark.parametrize(
    ("target_kind", "expected_exit_code"),
    [
        ("crash", 0xE0434343),
        ("graceful", 0xE0444444),
    ],
)
def test_independent_supervisor_observes_target_exit_without_terminating_it(
    tmp_path, target_kind, expected_exit_code
):
    """Observe spontaneous crash and graceful shutdown as distinct outcomes."""
    ready_file = tmp_path / f"{target_kind}-ready.txt"
    shutdown_file = tmp_path / f"{target_kind}-shutdown.txt"
    if target_kind == "crash":
        target_code = (
            "import os,pathlib,time; "
            f"pathlib.Path({str(ready_file)!r}).write_text('READY', encoding='utf-8'); "
            "time.sleep(0.25); os._exit(0xE0434343)"
        )
    else:
        target_code = (
            "import pathlib,time,sys; "
            f"ready=pathlib.Path({str(ready_file)!r}); "
            f"stop=pathlib.Path({str(shutdown_file)!r}); "
            "ready.write_text('READY', encoding='utf-8'); "
            "deadline=time.monotonic()+8; "
            "exec('while not stop.exists() and time.monotonic()<deadline: time.sleep(0.01)'); "
            "sys.exit(0xE0444444)"
        )

    target = None
    supervisor = None
    try:
        target = subprocess.Popen(
            [sys.executable, "-I", "-c", target_code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        _wait_for_ready_file(ready_file, target, timeout=5.0)
        supervisor = subprocess.Popen(
            [sys.executable, "-I", "-c", _SUPERVISOR_SCRIPT, str(target.pid)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            close_fds=True,
        )
        assert supervisor.pid != target.pid
        if target_kind == "graceful":
            shutdown_file.write_text("SHUTDOWN", encoding="utf-8")
        stdout, stderr = supervisor.communicate("WAIT_FOR_EXIT\\n", timeout=10.0)
        assert supervisor.returncode == 0, (
            f"observer failed: rc={supervisor.returncode}, stdout={stdout!r}, stderr={stderr!r}"
        )
        result = json.loads(stdout.strip())
        assert result == {
            "status": "ok",
            "target_pid": target.pid,
            "wait_result": 0,
            "exit_code": expected_exit_code,
            "mode": "observed",
        }
        target.wait(timeout=5.0)
        assert target.returncode == expected_exit_code
    finally:
        if supervisor is not None and supervisor.poll() is None:
            supervisor.kill()
            try:
                supervisor.communicate(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
        if target is not None and target.poll() is None:
            target.kill()
            try:
                target.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
