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

    assert "if (CloseHandle(job)) {\n                    job = NULL;\n                } else {" in source
    assert "if (job) {\n        if (CloseHandle(job)) {\n            job = NULL;" in source


def test_cleanup_failures_and_unconfirmed_exit_are_nonzero():
    source = _source()

    assert 'fail(L"TerminateJobObject(cleanup)");\n            result = 3;' in source
    assert 'fail(L"TerminateProcess(cleanup)");\n                result = 3;' in source
    assert 'fail(L"HeapFree(attribute list)");\n        result = 3;' in source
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
    assert len(re.findall(r"^\s*job = NULL;$", source, flags=re.MULTILINE)) == 2
    assert "if (job) {\n        if (CloseHandle(job)) {\n            job = NULL;" in source


TREE_SOURCE = Path(__file__).parent / "native" / "windows_job_tree_probe.c"


def _tree_source() -> str:
    return TREE_SOURCE.read_text(encoding="utf-8")


def test_job02_probe_is_separate_and_fixed_mode_only():
    source = _tree_source()

    assert "Fixed, benign NATIVE-JOB-02 feasibility probe" in source
    assert "int wmain(" in source
    assert 'L"--observer"' in source
    assert 'L"--root"' in source
    assert 'L"--child"' in source
    assert 'L"--grandchild"' in source
    assert "parse_handle(argv[3], &mapping)" in source
    assert "parse_handle(argv[6], &owner_process)" in source
    assert "cmd.exe" not in source.casefold()
    assert "python.exe" not in source.casefold()
    assert "system(" not in source.casefold()


def test_job02_observer_is_created_before_test_job_and_verified_outside():
    source = _tree_source()
    owner = source[source.index("static int owner_process") :]

    observer_create = owner.index(
        "if (!CreateProcessW(NULL, command, NULL, NULL, FALSE,"
    )
    job_create = owner.index("job = CreateJobObjectW")
    outside_check = owner.index(
        "IsProcessInJob(observer.hProcess, job, &observer_in_test_job)"
    )
    assert observer_create < job_create < outside_check
    assert re.search(r"\|\|\s*observer_in_test_job\)", owner)


def test_job02_root_is_suspended_and_assigned_before_resume():
    source = _tree_source()
    owner = source[source.index("static int owner_process") :]

    configure = owner.index("UpdateProcThreadAttribute(attributes")
    create = owner.index(
        "if (!CreateProcessW(NULL, command, NULL, NULL, FALSE,\n"
        "            CREATE_SUSPENDED"
    )
    verify = owner.index("IsProcessInJob(root.hProcess, job, &in_job)")
    resume = owner.index("ResumeThread(root)")
    assert configure < create < verify < resume
    assert "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE" in owner


def test_job02_tree_processes_open_their_matching_ready_events():
    source = _tree_source()

    assert "ready = open_event(names.ready_root, EVENT_MODIFY_STATE);" in source
    assert "ready = open_event(names.ready_child, EVENT_MODIFY_STATE);" in source
    assert "ready = open_event(names.ready_grandchild, EVENT_MODIFY_STATE);" in source
    assert "ready_name" not in source


def test_job02_named_event_wait_preserves_timeout_and_wait_errors():
    source = _tree_source()
    wait_helper = source[
        source.index("static BOOL wait_named_event") :
        source.index("static BOOL wait_event")
    ]

    assert "wait_result == WAIT_TIMEOUT" in wait_helper
    assert "wait_result == WAIT_FAILED" in wait_helper
    assert "error = GetLastError();" in wait_helper
    assert "CloseHandle(event)" in wait_helper
    assert "GetLastError() == ERROR_SUCCESS" not in wait_helper


def test_job02_tree_is_bounded_and_exactly_three_processes_are_required():
    source = _tree_source()

    assert 'child_mode =\n            wcscmp(mode, L"--root") == 0 ? L"--child" : L"--grandchild";' in source
    assert "accounting.ActiveProcesses != 3" in source
    assert "WaitForMultipleObjects(3, processes, TRUE, WAIT_MS)" in source
    assert "REPORT_TEXT" in source


def test_job02_observer_uses_only_synchronize_handles_and_reports_independently():
    source = _tree_source()

    assert "OpenProcess(SYNCHRONIZE, FALSE, pids[i])" in source
    assert "SetEvent(ready)" in source
    assert "WaitForMultipleObjects(3, processes, TRUE, WAIT_MS)" in source
    assert "observer-report.txt" in source
    assert "report_matches(n.report)" in source


def test_job02_last_job_handle_close_precedes_observer_confirmation():
    source = _tree_source()

    close_job = source.index("CloseHandle(last Job handle)")
    observer_done = source.index("wait_event(observer_done)")
    report_check = source.index("report_matches(n.report)")
    assert close_job < observer_done < report_check
    assert "job = NULL; job_closed = TRUE;" in source


def test_job02_never_inherits_handles_or_uses_breakaway():
    source = _tree_source()

    assert source.count("CreateProcessW(") >= 3
    assert "FALSE," in source
    assert "bInheritHandles" not in source
    assert "CREATE_BREAKAWAY_FROM_JOB" not in source
    assert "JOB_OBJECT_LIMIT_BREAKAWAY_OK" not in source
    assert "DuplicateHandle(" not in source


def test_job02_evidence_is_retained_and_failure_cleanup_is_handle_scoped():
    source = _tree_source()

    assert "Evidence directory retained for review" in source
    assert "TerminateProcess(tree_processes[i], 3)" in source
    assert "TerminateJobObject(job, 3)" in source
    assert "DeleteFileW(" not in source
    assert "RemoveDirectoryW(" not in source

def test_job02_failure_cleanup_confirms_tree_root_and_observer_exit():
    source = _tree_source()
    owner = source[source.index("static int owner_process") :]
    cleanup = owner[owner.index("cleanup:") :]

    assert "confirm_process_exit(tree_processes[i]" in cleanup
    assert "confirm_process_exit(root.hProcess" in cleanup
    assert "confirm_process_exit(observer.hProcess" in cleanup
    assert "if (!cleanup_confirmed) result = 3;" in cleanup
    assert "FATAL: process exit remains unconfirmed" in source
    assert "(void)WaitForSingleObject(tree_processes[i], WAIT_MS)" not in cleanup

def test_job02_observer_uses_standard_startup_info_without_extended_flag():
    source = _tree_source()
    owner = source[source.index("static int owner_process") :]

    assert "STARTUPINFOW observer_startup;" in owner
    assert "STARTUPINFOEXW startup;" in owner
    assert "observer_startup.cb = sizeof(observer_startup);" in owner
    observer_create = owner.index("CreateProcessW(NULL, command, NULL, NULL, TRUE,")
    assert "&observer_startup, &observer" in owner[observer_create:]
    assert "startup.StartupInfo.cb = sizeof(startup);" in owner



def test_job02_cleanup_queries_job_accounting_until_all_members_exit():
    source = _tree_source()
    helper = source[
        source.index("static BOOL confirm_job_empty") :
        source.index("static int tree_process")
    ]
    cleanup = source[source.index("cleanup:") :]

    assert "QueryInformationJobObject(job" in helper
    assert "JobObjectBasicAccountingInformation" in helper
    assert "accounting.ActiveProcesses == 0" in helper
    assert "GetTickCount64() + WAIT_MS" in helper
    assert "Sleep(50);" in helper
    assert "FATAL: Job member exit remains unconfirmed" in helper
    assert "if (!confirm_job_empty(job)) cleanup_confirmed = FALSE;" in cleanup


def test_job02_job_empty_confirmation_occurs_before_last_owned_job_handle_close():
    source = _tree_source()
    cleanup = source[source.index("cleanup:") :]

    terminate = cleanup.index("TerminateJobObject(job, 3)")
    confirm_empty = cleanup.index("confirm_job_empty(job)")
    close_job = cleanup.index("CloseHandle(job)")
    assert terminate < confirm_empty < close_job


def test_job02_job_query_failure_or_timeout_keeps_cleanup_unconfirmed():
    source = _tree_source()
    helper = source[
        source.index("static BOOL confirm_job_empty") :
        source.index("static int tree_process")
    ]
    cleanup = source[source.index("cleanup:") :]

    assert "QueryInformationJobObject(cleanup)" in helper
    assert "SetLastError(WAIT_TIMEOUT);" in helper
    assert "return FALSE;" in helper
    assert "if (!confirm_job_empty(job)) cleanup_confirmed = FALSE;" in cleanup
    assert "if (!cleanup_confirmed) result = 3;" in cleanup


BREAKAWAY_SOURCE = Path(__file__).parent / "native" / "windows_job_breakaway_probe.c"


def _breakaway_source() -> str:
    return BREAKAWAY_SOURCE.read_text(encoding="utf-8")


def test_job03_probe_is_separate_fixed_mode_and_has_no_arbitrary_dispatch():
    source = _breakaway_source()
    folded = source.casefold()

    assert "Fixed, benign NATIVE-JOB-03 breakaway-denial probe" in source
    assert "int wmain(" in source
    assert 'L"--probe"' in source
    assert 'L"--unexpected-child"' in source
    assert "argv[3]" not in source
    for forbidden in ("cmd.exe", "powershell.exe", "python.exe", "winexec(",
                      "shellexecute", "system(", "createprocessasuser"):
        assert forbidden not in folded


def test_job03_job_has_kill_on_close_and_no_breakaway_limits():
    source = _breakaway_source()

    assert "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE" in source
    assert "JOB_OBJECT_LIMIT_BREAKAWAY_OK" not in source
    assert "JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK" not in source
    assert "CREATE_BREAKAWAY_FROM_JOB" in source


def test_job03_probe_is_suspended_and_exact_job_membership_precedes_resume():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]

    configure = owner.index("UpdateProcThreadAttribute(attributes")
    create = owner.index("CreateProcessW(NULL, command, NULL, NULL, FALSE,")
    verify = owner.index("IsProcessInJob(probe.hProcess, job, &in_job)")
    resume = owner.index("ResumeThread(probe)")
    assert configure < create < verify < resume
    assert "CREATE_SUSPENDED" in owner
    assert "EXTENDED_STARTUPINFO_PRESENT" in owner


def test_job03_job_handle_is_non_inheritable_and_process_creation_is_explicit():
    source = _breakaway_source()

    assert "SetHandleInformation(job, HANDLE_FLAG_INHERIT, 0)" in source
    assert source.count("CreateProcessW(NULL, command, NULL, NULL, FALSE,") == 1
    assert "CreateProcessW(NULL, command, NULL, NULL, TRUE," in source
    assert "CREATE_BREAKAWAY_FROM_JOB | CREATE_SUSPENDED" in source
    assert "NULL, NULL, FALSE," in source
    assert source.count("DuplicateHandle(") == 1
    assert "PROC_THREAD_ATTRIBUTE_HANDLE_LIST" in source


def test_job03_breakaway_caller_checks_job_membership_immediately_before_attempt():
    source = _breakaway_source()
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]

    query_failure_check = probe.index(
        "if (!IsProcessInJob(GetCurrentProcess(), NULL, &in_any_job))"
    )
    membership = probe.index("IsProcessInJob(GetCurrentProcess(), NULL, &in_any_job)")
    not_in_job_check = probe.index("if (!in_any_job)")
    attempt = probe.index("CreateProcessW(NULL, command")
    assert query_failure_check < membership < not_in_job_check < attempt


def test_job03_only_access_denied_is_expected_and_other_errors_are_inconclusive():
    source = _breakaway_source()
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]

    assert "create_error = GetLastError();" in probe
    assert "create_error == ERROR_ACCESS_DENIED" in probe
    assert "INCONCLUSIVE_OTHER_CREATE_ERROR" in probe
    assert "EXPECTED_ACCESS_DENIED" in probe


def test_job03_unexpected_child_is_created_suspended_never_resumed_and_terminated_exactly():
    source = _breakaway_source()
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]

    assert "CREATE_BREAKAWAY_FROM_JOB | CREATE_SUSPENDED" in probe
    assert "TerminateProcess(unexpected.hProcess, 73)" in probe
    assert "TerminateProcess(unexpected.hProcess, 74)" in probe
    assert probe.count("WaitForSingleObject(unexpected.hProcess, WAIT_MS)") >= 2
    assert "ResumeThread(" not in probe
    assert "FAIL_UNEXPECTED_CHILD_CREATED" in probe


def test_job03_report_is_exclusive_bounded_and_flushed():
    source = _breakaway_source()
    report = source[
        source.index("static BOOL write_report") :
        source.index("static int breakaway_probe")
    ]

    assert "#define REPORT_CHARS 512" in source
    assert "CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_NEW" in report
    assert "WriteFile(file, report" in report
    assert "FlushFileBuffers(file)" in report
    assert "CloseHandle(file)" in report


def test_job03_report_write_failure_preserves_last_error_without_shadowing_parameter():
    source = _breakaway_source()
    report = source[
        source.index("static BOOL write_report") :
        source.index("static int breakaway_probe")
    ]

    assert "DWORD error, DWORD child_pid" in report
    assert "DWORD write_error = GetLastError();" in report
    assert "SetLastError(write_error);" in report
    assert "DWORD error = GetLastError();" not in report
    assert report.index("GetLastError()") < report.index("CloseHandle(file)")
    assert report.index("CloseHandle(file)") < report.index("SetLastError(write_error)")


def test_job03_owner_accepts_only_exact_access_denied_report_and_zero_exit():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]

    assert "GetExitCodeProcess(probe.hProcess, &wait_result)" in owner
    assert "wait_result == 0 && read_expected_report(paths.report)" in owner
    assert "RESULT=EXPECTED_ACCESS_DENIED" in source
    assert "WIN32_ERROR=5" in source


def test_job03_failure_path_terminates_job_and_bounds_probe_exit_wait():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]

    cleanup = owner[owner.index("cleanup:") :]
    assert "TerminateJobObject(job, 91)" in cleanup
    assert "WaitForSingleObject(probe.hProcess, WAIT_MS)" in cleanup
    assert "CloseHandle(controlling Job)" in cleanup
    assert "Evidence directory retained for review" in cleanup
    assert "DeleteFileW(" not in source
    assert "RemoveDirectoryW(" not in source


def test_job03_has_no_production_or_machine_configuration_side_effects():
    source = _breakaway_source().casefold()

    forbidden = (
        "createservice",
        "changeserviceconfig",
        "regsetvalue",
        "setsecurityinfo",
        "setnamedsecurityinfo",
        "fsutil",
        "formatvolume",
        "createprocessasuser",
        "createprocesswithlogon",
    )
    for token in forbidden:
        assert token not in source



def test_job03_expected_report_marks_child_as_not_created_and_unknown_is_not_false():
    source = _breakaway_source()

    assert 'L"CHILD_IN_ANY_JOB=NOT_CREATED\\r\\n"' in source
    assert 'const wchar_t *child_job_state = L"UNKNOWN";' in source
    assert 'child_job_state = in_any_job ? L"TRUE" : L"FALSE";' in source



def test_job03_unexpected_child_exit_wait_runs_even_if_termination_api_fails():
    source = _breakaway_source()
    probe = source[
        source.index("/* The unexpected child remains suspended for its entire lifetime. */") :
        source.index("static BOOL read_expected_report")
    ]

    terminate = probe.index("TerminateProcess(unexpected.hProcess, 73)")
    wait = probe.index("WaitForSingleObject(unexpected.hProcess, WAIT_MS)")
    assert terminate < wait
    assert "child_exit_confirmed = wait_result == WAIT_OBJECT_0;" in probe

def test_job03_failure_cleanup_falls_back_to_exact_probe_termination():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]
    cleanup = owner[owner.index("cleanup:") :]

    job_terminate = cleanup.index("TerminateJobObject(job, 91)")
    first_wait = cleanup.index("WaitForSingleObject(probe.hProcess, WAIT_MS)")
    exact_terminate = cleanup.index("TerminateProcess(probe.hProcess, 92)")
    second_wait = cleanup.index("WaitForSingleObject(probe.hProcess, WAIT_MS)", first_wait + 1)
    job_close = cleanup.index('close_handle_checked(&job, L"CloseHandle(controlling Job)")')
    assert job_terminate < first_wait < exact_terminate < second_wait < job_close
    assert "Probe exit unconfirmed after Job termination" in cleanup
    assert "FATAL: retaining Probe process handle until Owner exit" in cleanup
    assert "if (probe_exit_confirmed &&" in cleanup
    assert "else if (!probe_exit_confirmed)" in cleanup


def test_job03_all_owned_process_handles_and_heap_cleanup_fail_closed():
    source = _breakaway_source()
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]
    owner = source[source.index("static int owner_process") :]

    assert "close_handle_checked(&unexpected.hThread" in probe
    assert "if (child_exit_confirmed)" in probe
    assert "close_handle_checked(&unexpected.hProcess" in probe
    assert "FATAL: retaining unexpected child handle until Probe exit" in probe
    assert "close_handle_checked(&probe.hThread" in owner
    assert "close_handle_checked(&probe.hProcess" in owner
    assert "close_handle_checked(&job" in owner
    assert "HeapFree(GetProcessHeap(), 0, attribute_heap)" in owner
    assert 'fail(L"HeapFree(attribute list)");' in owner
    assert "result = 3;" in owner
    assert "static BOOL close_handle_checked(HANDLE *handle" in source
    assert "*handle = NULL;" in source


def test_job03_unexpected_child_gets_second_exact_termination_before_handle_close():
    source = _breakaway_source()
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]

    first_terminate = probe.index("TerminateProcess(unexpected.hProcess, 73)")
    first_wait = probe.index("WaitForSingleObject(unexpected.hProcess, WAIT_MS)")
    second_terminate = probe.index("TerminateProcess(unexpected.hProcess, 74)")
    second_wait = probe.index(
        "WaitForSingleObject(unexpected.hProcess, WAIT_MS)", first_wait + 1
    )
    conditional_close = probe.index("if (child_exit_confirmed)")
    process_close = probe.index("close_handle_checked(&unexpected.hProcess")
    assert first_terminate < first_wait < second_terminate < second_wait
    assert second_wait < conditional_close < process_close
    assert "FATAL: unexpected child exit remains unconfirmed" in probe
    assert "FATAL: retaining exact process handle until Probe exit" in probe


def test_job03_owner_cleanup_does_not_keep_unused_termination_state():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]

    assert "job_termination_requested" not in owner
    assert "if (!TerminateJobObject(job, 91))" in owner


def test_job03_explicit_handle_list_contains_only_four_coordination_handles():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]

    assert "HANDLE inherited_handles[4];" in owner
    assert "inherited_handles[0] = mapping;" in owner
    assert "inherited_handles[1] = ready;" in owner
    assert "inherited_handles[2] = acknowledgement;" in owner
    assert "inherited_handles[3] = owner_process_handle;" in owner
    assert "PROC_THREAD_ATTRIBUTE_HANDLE_LIST, inherited_handles" in owner
    assert "bInheritHandle = TRUE;" in owner
    assert "SetHandleInformation(job, HANDLE_FLAG_INHERIT, 0)" in owner
    assert "jobs[0] = job;" in owner
    assert "inherited_handles[4]" not in owner


def test_job03_only_owner_probe_launch_enables_inheritance_with_explicit_list():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]

    assert "CreateProcessW(NULL, command, NULL, NULL, TRUE," in owner
    assert "EXTENDED_STARTUPINFO_PRESENT" in owner
    assert "CreateProcessW(NULL, command, NULL, NULL, FALSE," in probe
    assert "CREATE_BREAKAWAY_FROM_JOB | CREATE_SUSPENDED" in probe


def test_job03_emergency_job_is_noninheritable_kill_on_close_and_verified():
    source = _breakaway_source()
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]

    assert "CreateJobObjectW(NULL, NULL)" in probe
    assert "SetHandleInformation(emergency_job, HANDLE_FLAG_INHERIT, 0)" in probe
    assert "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE" in probe
    assert "AssignProcessToJobObject(emergency_job, unexpected.hProcess)" in probe
    assert "IsProcessInJob(unexpected.hProcess, emergency_job, &in_emergency)" in probe
    assert "Emergency Job handle retained until Probe exit" in probe


def test_job03_duplicate_is_only_restricted_child_process_handle_transfer():
    source = _breakaway_source()
    duplicate = source[source.index("DuplicateHandle(") : source.index(") {", source.index("DuplicateHandle("))]

    assert "GetCurrentProcess(), unexpected.hProcess" in duplicate
    assert "owner_process" in duplicate
    assert "PROCESS_TERMINATE | SYNCHRONIZE" in duplicate
    assert "PROCESS_QUERY_LIMITED_INFORMATION" in duplicate
    assert "FALSE, 0" in duplicate
    assert source.count("DuplicateHandle(") == 1


def test_job03_shared_handoff_publishes_before_ready_event_and_waits_for_ack():
    source = _breakaway_source()
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]

    publish = probe.index("InterlockedExchange(&control->state, CONTROL_READY)")
    signal = probe.index("SetEvent(ready)", publish)
    ack_wait = probe.index("WaitForSingleObject(acknowledgement, WAIT_MS)", signal)
    assert publish < signal < ack_wait
    assert "owner_child_handle = (ULONG_PTR)remote;" in probe
    assert "child_creation_time" in probe


def test_job03_owner_validates_remote_handle_by_pid_and_creation_time():
    source = _breakaway_source()
    helper = source[
        source.index("static BOOL validate_owner_child_handle") :
        source.index("static int breakaway_probe")
    ]
    owner = source[source.index("static int owner_process") :]

    assert "GetProcessId(candidate)" in helper
    assert "pid != control->child_pid" in helper
    assert "GetProcessTimes(candidate" in helper
    assert "CompareFileTime(&creation, &control->child_creation_time)" in helper
    assert "TerminateProcess(remote_child" in owner
    assert "WaitForSingleObject(remote_child" in owner


def test_job03_owner_recovers_published_handle_if_ready_event_fails():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]

    recover = owner.index("Recover a published remote handle")
    state_check = owner.index("InterlockedCompareExchange(&control->state", recover)
    validate = owner.index("validate_owner_child_handle(control, &remote_child)", state_check)
    assert recover < state_check < validate
    assert "if (!remote_valid && control &&" in owner


def test_job03_owner_acknowledges_and_probe_retains_emergency_job_until_exit():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]

    assert "SetEvent(acknowledgement)" in owner
    assert "WaitForSingleObject(acknowledgement, WAIT_MS)" in probe
    assert "if (!unexpected.hProcess || child_exit_confirmed)" in probe
    assert "else\n            fwprintf(stderr, L\"Emergency Job handle retained until Probe exit\\n\");" in probe


def test_job03_unexpected_child_is_never_resumed_and_all_ambiguous_paths_fail():
    source = _breakaway_source()
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]

    assert "ResumeThread(" not in probe
    assert "FAIL_UNEXPECTED_CHILD_CREATED_HANDLE_PUBLISHED" in probe
    assert "FAIL_UNEXPECTED_CHILD_CREATED_NO_OWNER_HANDLE" in probe
    assert "a suspended child may remain" in probe
    assert "result = 3;" in probe
