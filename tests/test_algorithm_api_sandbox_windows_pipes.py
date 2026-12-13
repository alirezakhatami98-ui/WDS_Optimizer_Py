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
