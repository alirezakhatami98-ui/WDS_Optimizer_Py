from __future__ import annotations

from pathlib import Path
import re


SOURCE = Path(__file__).parent / "native" / "windows_job_probe.c"


def _source() -> str:
    return SOURCE.read_text(encoding="utf-8")


def test_fixed_windows_probe_source_exists_and_is_standalone():
    source = _source()

    assert "#include <windows.h>" in source
    assert "int wmain(" in source
    assert "WDS_FIXED_JOB_PROBE_V1" in source
    assert "This executable is test-only" in source


def test_job_membership_is_configured_and_verified_before_resume():
    source = _source()

    assert "PROC_THREAD_ATTRIBUTE_JOB_LIST" in source
    assert "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE" in source
    assert "CREATE_SUSPENDED" in source
    assert "EXTENDED_STARTUPINFO_PRESENT" in source

    configure = source.index("UpdateProcThreadAttribute(")
    create = source.index("CreateProcessW(")
    verify = source.index("IsProcessInJob(")
    resume = source.index("ResumeThread(")

    assert configure < create < verify < resume


def test_fixed_child_has_no_caller_selected_executable_or_file_path():
    source = _source()

    assert 'wcscmp(argv[1], L"--fixed-marker-child")' in source
    assert "write_fixed_marker();" in source
    assert "GetCurrentProcessId()" in source
    assert "argv[2]" not in source
    assert "lpApplicationName" not in source
    assert "CreateProcessW" in source


def test_probe_disables_handle_inheritance_and_bounds_wait():
    source = _source()

    assert "SetHandleInformation(job, HANDLE_FLAG_INHERIT, 0)" in source
    assert "CREATE_SUSPENDED" in source
    assert "CreateProcessW(" in source
    assert "NULL, NULL, FALSE," in source
    assert re.search(r"#define PROBE_TIMEOUT_MS\s+10000UL", source)
    assert "WaitForSingleObject(process.hProcess, PROBE_TIMEOUT_MS)" in source
    assert "BOOL attributes_initialized = FALSE;" in source
    assert "if (attributes_initialized) DeleteProcThreadAttributeList(attributes);" in source


def test_probe_contains_no_shell_python_or_user_command_dispatch():
    source = _source().casefold()

    forbidden = (
        "cmd.exe",
        "powershell.exe",
        "python.exe",
        "winexec(",
        "shellexecute",
        "system(",
        "createprocessasuser",
        "createprocesswithlogon",
    )
    for token in forbidden:
        assert token not in source


def test_probe_reports_failure_and_only_deletes_its_own_success_marker():
    source = _source()

    assert "GetLastError()" in source
    assert "DeleteFileW(marker_path)" in source
    assert "if (result == 0 && !DeleteFileW(marker_path))" in source
    assert 'fail(L"DeleteFileW(marker)");' in source


def test_failure_cleanup_waits_for_process_exit_before_closing_process_handle():
    source = _source()

    terminate = source.index("TerminateJobObject(job, 2)")
    wait_after_terminate = source.index("WaitForSingleObject(process.hProcess, PROBE_TIMEOUT_MS)", terminate)
    force_terminate = source.index("TerminateProcess(process.hProcess, 2)", wait_after_terminate)
    wait_after_force = source.index("WaitForSingleObject(process.hProcess, PROBE_TIMEOUT_MS)", force_terminate)
    close_process = source.index("CloseHandle(process.hProcess)", wait_after_force)

    assert terminate < wait_after_terminate < force_terminate < wait_after_force < close_process
    assert "CloseHandle(job during cleanup)" in source
    assert "WaitForSingleObject(after Job close)" in source


def test_job_configuration_does_not_enable_breakaway():
    source = _source()

    assert "JOB_OBJECT_LIMIT_BREAKAWAY_OK" not in source
    assert "JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK" not in source
    assert "CREATE_BREAKAWAY_FROM_JOB" not in source
    assert "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE" in source
