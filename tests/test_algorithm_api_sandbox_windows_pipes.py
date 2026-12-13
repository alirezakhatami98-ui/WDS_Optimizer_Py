import os
import sys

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
