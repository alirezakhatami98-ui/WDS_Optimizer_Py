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
    assert re.search(r"#define PROBE_TIMEOUT_MS\\s+10000UL", source)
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



def test_probe_uses_bounded_string_formatting_for_all_paths():
    source = _source()

    assert "#include <strsafe.h>" in source
    assert source.count("StringCchPrintfW(") == 3
    assert "swprintf(" not in source
    assert "ARRAYSIZE(command_line)" in source
    assert "ARRAYSIZE(marker_path)" in source
    assert "ARRAYSIZE(path)" in source


def test_job_handle_is_retained_when_close_fails():
    source = _source()

    assert "if (CloseHandle(job)) {\\n                    job = NULL;\\n                } else {" in source
    assert "if (job) {\\n        if (CloseHandle(job)) {\\n            job = NULL;" in source


def test_cleanup_failures_and_unconfirmed_exit_are_nonzero():
    source = _source()

    assert 'fail(L"TerminateJobObject(cleanup)");\\n            result = 3;' in source
    assert 'fail(L"TerminateProcess(cleanup)");\\n                result = 3;' in source
    assert 'fail(L"HeapFree(attribute list)");\\n        result = 3;' in source
    assert "FATAL: process exit remains unconfirmed" in source
    assert "WaitForSingleObject(final confirmation)" in source
    assert "if (created && result != 0 && process.hProcess)" in source


def test_final_process_exit_confirmation_precedes_process_handle_close():
    source = _source()

    final_confirmation = source.index("WaitForSingleObject(final confirmation)")
    close_process = source.index("CloseHandle(process.hProcess)")
    assert final_confirmation < close_process

def test_probe_deletes_marker_only_after_successful_cleanup():
    source = _source()

    assert source.count("DeleteFileW(marker_path)") == 1
    assert "if (result == 0 && !DeleteFileW(marker_path))" in source

    process_close = source.index("CloseHandle(process.hProcess)")
    marker_delete = source.index("DeleteFileW(marker_path)")
    assert process_close < marker_delete


def test_probe_has_one_success_transition_after_marker_verification():
    source = _source()

    assert source.count("result = 0;") == 1
    marker_check = source.index("exit_code != 0 || !marker_matches(marker_path)")
    success_transition = source.index("result = 0;", marker_check)
    assert marker_check < success_transition


def test_successful_job_close_clears_handle_for_idempotent_final_cleanup():
    source = _source()

    assert source.count("if (CloseHandle(job)) {") == 2
    # Exclude the HANDLE job = NULL declaration; count only later assignments.
    assert len(re.findall(r"^\\s*job = NULL;$", source, flags=re.MULTILINE)) == 2
    assert "if (job) {\\n        if (CloseHandle(job)) {\\n            job = NULL;" in source
