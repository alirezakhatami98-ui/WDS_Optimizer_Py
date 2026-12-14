import os
import subprocess
import sys
from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.sandbox.windows_pipes import (
    create_windows_host_pipe_endpoints,
)


@pytest.mark.skipif(sys.platform != "win32", reason="Native anonymous pipes require Windows")
def test_windows_host_pipe_endpoints_are_directional_and_only_child_ends_inheritable():
    import ctypes
    import msvcrt
    from ctypes import wintypes

    endpoints = create_windows_host_pipe_endpoints()
    child_reader = child_writer = None
    child_read_stream = child_write_stream = None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_info = kernel32.GetHandleInformation
        get_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        get_info.restype = wintypes.BOOL

        child_handles = endpoints.inherited_handles
        flags = []
        for handle in child_handles:
            value = wintypes.DWORD()
            assert get_info(wintypes.HANDLE(handle), ctypes.byref(value))
            flags.append(value.value)
        assert all(flag & 1 for flag in flags)

        # Host endpoints are intentionally not inheritable.
        host_handle_values = (
            msvcrt.get_osfhandle(endpoints.host_to_worker.fileno()),
            msvcrt.get_osfhandle(endpoints.worker_to_host.fileno()),
        )
        for handle in host_handle_values:
            value = wintypes.DWORD()
            assert get_info(wintypes.HANDLE(handle), ctypes.byref(value))
            assert not (value.value & 1)

        child_reader = msvcrt.open_osfhandle(child_handles[0], os.O_BINARY)
        child_writer = msvcrt.open_osfhandle(child_handles[1], os.O_BINARY)
        # Ownership of both child HANDLEs moved into their CRT descriptors.
        endpoints._child_read_closed = True
        endpoints._child_write_closed = True
        endpoints._child_closed = True
        child_read_stream = os.fdopen(child_reader, "rb", buffering=0)
        child_reader = None
        child_write_stream = os.fdopen(child_writer, "wb", buffering=0)
        child_writer = None

        endpoints.host_to_worker.write(b"host-to-worker")
        assert child_read_stream.read(14) == b"host-to-worker"
        child_write_stream.write(b"worker-to-host")
        assert endpoints.worker_to_host.read(14) == b"worker-to-host"
    finally:
        for stream in (child_write_stream, child_read_stream):
            if stream is not None:
                stream.close()
        for fd in (child_writer, child_reader):
            if fd is not None:
                os.close(fd)
        endpoints.close()



@pytest.mark.skipif(sys.platform != "win32", reason="Native inherited-handle subprocess test requires Windows")
def test_trusted_worker_bootstrap_subprocess_completes_bidirectional_ipc_handshake():
    """Launch the repository's fixed bootstrap with only the two IPC handles."""
    endpoints = create_windows_host_pipe_endpoints()
    process = None
    try:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.lpAttributeList = {
            "handle_list": list(endpoints.inherited_handles),
        }
        bootstrap = (
            Path(__file__).resolve().parents[1]
            / "src" / "wds_optimizer" / "algorithm_api" / "sandbox"
            / "worker_bootstrap.py"
        )
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-S",
                str(bootstrap),
                "--ipc-self-check",
                str(endpoints.inherited_handles[0]),
                str(endpoints.inherited_handles[1]),
                endpoints.run_id,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            startupinfo=startupinfo,
            close_fds=True,
        )

        # Close the parent's copies of child-only endpoints immediately after
        # CreateProcess. Otherwise they would suppress EOF semantics.
        endpoints.close_child_handles()

        from wds_optimizer.algorithm_api.sandbox.ipc import host_handshake

        try:
            host_handshake(
                endpoints.worker_to_host,
                endpoints.host_to_worker,
                run_id=endpoints.run_id,
                timeout_seconds=5.0,
            )
        except Exception as exc:
            # Preserve the child's diagnostic output when startup/handle
            # inheritance fails instead of reporting only a pipe timeout.
            try:
                stdout, stderr = process.communicate(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate(timeout=5)
                state = "still running until forcibly terminated"
            else:
                state = f"exited with return code {process.returncode}"
            raise AssertionError(
                f"Worker bootstrap did not complete IPC handshake; {state}; "
                f"stdout={stdout!r}; stderr={stderr!r}"
            ) from exc

        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 0, (
            f"Worker bootstrap failed with {process.returncode}; "
            f"stdout={stdout!r}; stderr={stderr!r}"
        )
        assert stdout == b""
        assert stderr == b""
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate(timeout=5)
        endpoints.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Native protocol subprocess test requires Windows")
def test_trusted_worker_bootstrap_completes_a22_control_exchange_without_importing_source():
    """Exercise initialize/source verification/execute authorization in a real Worker process."""
    import hashlib
    import json

    from wds_optimizer.algorithm_api.sandbox.ipc import host_handshake
    from wds_optimizer.algorithm_api.sandbox.protocol import ProtocolSession

    endpoints = create_windows_host_pipe_endpoints()
    process = None
    try:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.lpAttributeList = {
            "handle_list": list(endpoints.inherited_handles),
        }
        bootstrap = (
            Path(__file__).resolve().parents[1]
            / "src" / "wds_optimizer" / "algorithm_api" / "sandbox"
            / "worker_bootstrap.py"
        )
        process = subprocess.Popen(
            [
                sys.executable, "-I", "-S", str(bootstrap),
                "--protocol-self-check",
                str(endpoints.inherited_handles[0]),
                str(endpoints.inherited_handles[1]),
                endpoints.run_id,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            startupinfo=startupinfo,
            close_fds=True,
        )
        endpoints.close_child_handles()
        handshake_ids = host_handshake(
            endpoints.worker_to_host,
            endpoints.host_to_worker,
            run_id=endpoints.run_id,
            timeout_seconds=5.0,
        )
        session = ProtocolSession(
            endpoints.run_id,
            handshake_message_ids=handshake_ids,
        )
        initialize = {
            "api_version": 2,
            "problem": {
                "pipes": [
                    {"name": "P-1", "is_variable": True, "initial_diameter": 0.1}
                ],
                "diameters": [0.1, 0.2],
                "junction_names": [],
                "units": "m",
            },
            "config": {
                "seed": 1,
                "population_size": 2,
                "max_generations": 1,
                "params": {},
            },
        }
        session.write_message(
            endpoints.host_to_worker, "host_to_worker", "initialize", initialize
        )
        initialized = session.read_message(
            endpoints.worker_to_host, "worker_to_host", timeout_seconds=5.0
        )
        assert initialized["type"] == "initialized"

        # This source would fail immediately if imported or executed.
        source_text = "raise RuntimeError('plugin source must remain unexecuted')\n"
        source_bytes = source_text.encode("utf-8")
        metadata = {
            "api_version": 2,
            "short_id": "TEST",
            "display_name": "Test",
            "category": "test",
            "paper_faithful": False,
            "description": "Trusted protocol self-check",
            "references": [],
            "params": [],
            "constraint_policy": "deb_prefers",
        }
        source_hash = hashlib.sha256(source_bytes).hexdigest()
        session.write_message(
            endpoints.host_to_worker,
            "host_to_worker",
            "source_snapshot",
            {
                "filename": "test-algorithm.py",
                "source_text": source_text,
                "source_size_bytes": len(source_bytes),
                "source_sha256": source_hash,
                "metadata": metadata,
            },
        )
        verified = session.read_message(
            endpoints.worker_to_host, "worker_to_host", timeout_seconds=5.0
        )
        assert verified["type"] == "source_verified"
        expected_metadata_hash = hashlib.sha256(
            json.dumps(
                metadata, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()
        assert verified["payload"] == {
            "source_sha256": source_hash,
            "metadata_sha256": expected_metadata_hash,
        }

        session.write_message(
            endpoints.host_to_worker,
            "host_to_worker",
            "execute",
            {"entrypoint": "run", "source_sha256": source_hash},
        )
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 0, (
            f"Worker protocol self-check failed with {process.returncode}; "
            f"stdout={stdout!r}; stderr={stderr!r}"
        )
        assert stdout == b""
        assert stderr == b""
        assert session.state.value == "EXECUTING"
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate(timeout=5)
        endpoints.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Native negative protocol subprocess test requires Windows")
def test_trusted_worker_bootstrap_rejects_malformed_initialize_message():
    """The real Worker process must fail closed on an invalid application DTO."""
    import uuid

    from wds_optimizer.algorithm_api.sandbox.ipc import host_handshake
    from wds_optimizer.algorithm_api.sandbox.protocol import write_message_frame

    endpoints = create_windows_host_pipe_endpoints()
    process = None
    try:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.lpAttributeList = {
            "handle_list": list(endpoints.inherited_handles),
        }
        bootstrap = (
            Path(__file__).resolve().parents[1]
            / "src" / "wds_optimizer" / "algorithm_api" / "sandbox"
            / "worker_bootstrap.py"
        )
        process = subprocess.Popen(
            [
                sys.executable, "-I", "-S", str(bootstrap),
                "--protocol-self-check",
                str(endpoints.inherited_handles[0]),
                str(endpoints.inherited_handles[1]),
                endpoints.run_id,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            startupinfo=startupinfo,
            close_fds=True,
        )
        endpoints.close_child_handles()
        host_handshake(
            endpoints.worker_to_host,
            endpoints.host_to_worker,
            run_id=endpoints.run_id,
            timeout_seconds=5.0,
        )
        write_message_frame(
            endpoints.host_to_worker,
            run_id=endpoints.run_id,
            sequence=2,
            message_id=str(uuid.uuid4()),
            correlation_id=None,
            message_type="initialize",
            payload={"api_version": 99, "problem": {}, "config": {}},
            max_frame_bytes=1024 * 1024,
        )
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 78, (
            f"Malformed initialize was not rejected; returncode={process.returncode}; "
            f"stdout={stdout!r}; stderr={stderr!r}"
        )
        assert stdout == b""
        assert b"protocol self-check failed" in stderr
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate(timeout=5)
        endpoints.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Native EOF protocol subprocess test requires Windows")
def test_trusted_worker_bootstrap_fails_closed_on_eof_before_initialize():
    """EOF after hello/ready must fail the application session, not imply success."""
    from wds_optimizer.algorithm_api.sandbox.ipc import host_handshake

    endpoints = create_windows_host_pipe_endpoints()
    process = None
    try:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.lpAttributeList = {
            "handle_list": list(endpoints.inherited_handles),
        }
        bootstrap = (
            Path(__file__).resolve().parents[1]
            / "src" / "wds_optimizer" / "algorithm_api" / "sandbox"
            / "worker_bootstrap.py"
        )
        process = subprocess.Popen(
            [
                sys.executable, "-I", "-S", str(bootstrap),
                "--protocol-self-check",
                str(endpoints.inherited_handles[0]),
                str(endpoints.inherited_handles[1]),
                endpoints.run_id,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            startupinfo=startupinfo,
            close_fds=True,
        )
        endpoints.close_child_handles()
        host_handshake(
            endpoints.worker_to_host,
            endpoints.host_to_worker,
            run_id=endpoints.run_id,
            timeout_seconds=5.0,
        )
        endpoints.close()
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 78, (
            f"Worker treated premature EOF as success; returncode={process.returncode}; "
            f"stdout={stdout!r}; stderr={stderr!r}"
        )
        assert stdout == b""
        assert b"protocol self-check failed" in stderr
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate(timeout=5)
        endpoints.close()


def test_pipe_endpoint_close_retries_only_resources_not_closed_successfully(monkeypatch):
    import ctypes
    from wds_optimizer.algorithm_api.sandbox.windows_pipes import (
        WindowsHostPipeEndpoints,
    )

    class CloseHandle:
        argtypes = None
        restype = None

        def __init__(self):
            self.calls = {}

        def __call__(self, handle):
            value = handle.value
            self.calls[value] = self.calls.get(value, 0) + 1
            return not (value == 101 and self.calls[value] == 1)

    class Kernel32:
        def __init__(self):
            self.CloseHandle = CloseHandle()

    kernel = Kernel32()
    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **kwargs: kernel, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)

    class Stream:
        def __init__(self, *, fail_once=False):
            self.calls = 0
            self.fail_once = fail_once

        def close(self):
            self.calls += 1
            if self.fail_once and self.calls == 1:
                raise OSError("transient close failure")

    host_to_worker = Stream()
    worker_to_host = Stream(fail_once=True)
    endpoints = WindowsHostPipeEndpoints(
        host_to_worker=host_to_worker,
        worker_to_host=worker_to_host,
        child_read_handle=101,
        child_write_handle=102,
    )

    with pytest.raises(Exception, match="Failed to close Host/Worker pipe endpoints"):
        endpoints.close()

    assert host_to_worker.calls == 1
    assert worker_to_host.calls == 1
    assert kernel.CloseHandle.calls == {101: 1, 102: 1}
    assert not endpoints._closed

    endpoints.close()

    assert host_to_worker.calls == 1
    assert worker_to_host.calls == 2
    assert kernel.CloseHandle.calls == {101: 2, 102: 1}
    assert endpoints._closed
