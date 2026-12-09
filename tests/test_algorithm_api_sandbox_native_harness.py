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
    for mode in ("--observer", "--root", "--child", "--grandchild"):
        assert f'L"{mode}"' in source
    assert "if (argc == 3 && wcslen(argv[2]) == ID_CHARS - 1)" in source
    assert "parse_handle(" not in source
    assert "owner_process_handle" not in source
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
    observer_create = owner.index(
        "if (!CreateProcessW(NULL, command, NULL, NULL, FALSE,\n"
        "            CREATE_UNICODE_ENVIRONMENT, NULL, n.directory,\n"
        "            &observer_startup, &observer))"
    )
    observer_block = owner[observer_create : owner.index(
        'fail(L"CreateProcessW(observer)")', observer_create
    )]
    assert "FALSE," in observer_block
    assert "CREATE_UNICODE_ENVIRONMENT" in observer_block
    assert "EXTENDED_STARTUPINFO_PRESENT" not in observer_block
    assert "&observer_startup, &observer" in observer_block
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


def test_job03_probe_is_fixed_mode_and_has_no_arbitrary_dispatch():
    source = _breakaway_source()
    folded = source.casefold()

    assert "Fixed, benign NATIVE-JOB-03 breakaway-denial probe" in source
    assert "int wmain(" in source
    assert 'L"--probe"' in source
    assert 'L"--unexpected-child"' in source
    assert "parse_handle(argv[3], &mapping)" in source
    assert "parse_handle(argv[4], &ready)" in source
    assert "parse_handle(argv[5], &acknowledgement)" in source
    assert "argc == 6" in source
    for forbidden in ("cmd.exe", "powershell.exe", "python.exe", "winexec(",
                      "shellexecute", "system(", "createprocessasuser"):
        assert forbidden not in folded


def test_job03_probe_never_receives_owner_process_handle_or_duplication_right():
    source = _breakaway_source()
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]
    owner = source[source.index("static int owner_process") :]

    assert "HANDLE owner_process" not in source
    assert "owner_process_handle" not in source
    assert "OpenProcess(" not in source
    assert "PROCESS_DUP_HANDLE" not in source
    assert "control->owner_child_handle" not in source
    assert "DuplicateHandle(" not in probe
    assert "HANDLE inherited_handles[3];" in owner
    assert "inherited_handles[0] = mapping;" in owner
    assert "inherited_handles[1] = ready;" in owner
    assert "inherited_handles[2] = acknowledgement;" in owner
    assert "PROC_THREAD_ATTRIBUTE_HANDLE_LIST, inherited_handles" in owner
    assert "bInheritHandle = TRUE;" in owner
    assert "SetHandleInformation(job, HANDLE_FLAG_INHERIT, 0)" in owner
    assert "jobs[0] = job;" in owner


def test_job03_probe_publishes_only_its_local_suspended_child_handle():
    source = _breakaway_source()
    control = source[source.index("typedef struct ProbeControl") :
                     source.index("} ProbeControl;")]
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]

    assert "ULONG_PTR probe_child_handle;" in control
    assert "ULONG_PTR owner_child_handle;" not in control
    assert "control->probe_child_handle = (ULONG_PTR)unexpected.hProcess;" in probe
    assert "control->child_pid = unexpected.dwProcessId;" in probe
    assert "control->child_creation_time" in probe
    assert "InterlockedExchange(&control->state, CONTROL_READY)" in probe
    assert "ResumeThread(" not in probe


def test_job03_owner_pulls_restricted_child_handle_from_exact_probe_process():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]

    duplicate = owner[owner.index("DuplicateHandle(") :
                      owner.index("validate_owner_child_handle(control, remote_child)")]
    assert "DuplicateHandle(probe.hProcess, probe_child" in duplicate
    assert "GetCurrentProcess(), &remote_child" in duplicate
    assert "PROCESS_TERMINATE | SYNCHRONIZE" in duplicate
    assert "PROCESS_QUERY_LIMITED_INFORMATION" in duplicate
    assert "FALSE, 0" in duplicate
    assert source.count("DuplicateHandle(") == 2  # normal path + bounded cleanup recovery
    assert "DuplicateHandle(GetCurrentProcess(), unexpected.hProcess" not in source


def test_job03_owner_validates_pulled_handle_by_pid_and_creation_time():
    source = _breakaway_source()
    helper = source[
        source.index("static BOOL validate_owner_child_handle") :
        source.index("static int breakaway_probe")
    ]
    owner = source[source.index("static int owner_process") :]

    assert "ProbeControl *control, HANDLE candidate" in helper
    assert "GetProcessId(candidate)" in helper
    assert "pid != control->child_pid" in helper
    assert "GetProcessTimes(candidate" in helper
    assert "CompareFileTime(&creation, &control->child_creation_time)" in helper
    assert "validate_owner_child_handle(control, remote_child)" in owner
    assert "TerminateProcess(remote_child" in owner
    assert "WaitForSingleObject(remote_child" in owner


def test_job03_explicit_handle_list_contains_only_three_coordination_handles():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]

    assert "HANDLE inherited_handles[3];" in owner
    assert "inherited_handles[0] = mapping;" in owner
    assert "inherited_handles[1] = ready;" in owner
    assert "inherited_handles[2] = acknowledgement;" in owner
    assert "owner_process_handle" not in owner
    assert "PROC_THREAD_ATTRIBUTE_HANDLE_LIST, inherited_handles" in owner
    assert "CreateProcessW(NULL, command, NULL, NULL, TRUE," in owner
    assert "EXTENDED_STARTUPINFO_PRESENT" in owner


def test_job03_controlling_job_is_noninheritable_kill_on_close_and_no_breakaway_limits():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]

    assert "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE" in source
    assert "JOB_OBJECT_LIMIT_BREAKAWAY_OK" not in source
    assert "JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK" not in source
    assert "SetHandleInformation(job, HANDLE_FLAG_INHERIT, 0)" in owner
    assert "CREATE_BREAKAWAY_FROM_JOB" in source


def test_job03_probe_is_suspended_and_exact_job_membership_precedes_resume():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]

    configure = owner.index("UpdateProcThreadAttribute(attributes")
    create = owner.index("CreateProcessW(NULL, command, NULL, NULL, TRUE,")
    verify = owner.index("IsProcessInJob(probe.hProcess, job, &in_job)")
    resume = owner.index("ResumeThread(probe)")
    assert configure < create < verify < resume
    assert "CREATE_SUSPENDED" in owner


def test_job03_breakaway_caller_checks_job_membership_immediately_before_attempt():
    source = _breakaway_source()
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]

    query = probe.index("IsProcessInJob(GetCurrentProcess(), NULL, &in_any_job)")
    not_in_job = probe.index("if (!in_any_job)")
    attempt = probe.index("CreateProcessW(NULL, command")
    assert query < not_in_job < attempt
    assert "CREATE_BREAKAWAY_FROM_JOB | CREATE_SUSPENDED" in probe
    assert "CreateProcessW(NULL, command, NULL, NULL, FALSE," in probe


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


def test_job03_unexpected_child_stays_suspended_and_uses_exact_handle_cleanup():
    source = _breakaway_source()
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]

    assert "TerminateProcess(unexpected.hProcess, 73)" in probe
    assert "TerminateProcess(unexpected.hProcess, 74)" in probe
    assert probe.count("WaitForSingleObject(unexpected.hProcess, WAIT_MS)") >= 2
    assert "ResumeThread(" not in probe
    assert "FAIL_UNEXPECTED_CHILD_CREATED" in probe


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
    assert "No emergency containment was established; a suspended child may remain" in probe


def test_job03_probe_publishes_before_ready_event_and_waits_for_owner_ack():
    source = _breakaway_source()
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]

    publish = probe.index("InterlockedExchange(&control->state, CONTROL_READY)")
    signal = probe.index("SetEvent(ready)", publish)
    ack_wait = probe.index("WaitForSingleObject(acknowledgement, PROBE_ACK_WAIT_MS)", signal)
    assert publish < signal < ack_wait
    assert "probe_child_handle = (ULONG_PTR)unexpected.hProcess;" in probe
    assert "child_creation_time" in probe


def test_job03_owner_acknowledges_after_duplicate_validation_and_child_wait():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]

    duplicate = owner.index("DuplicateHandle(probe.hProcess, probe_child")
    validation = owner.index("validate_owner_child_handle(control, remote_child)", duplicate)
    terminate = owner.index("TerminateProcess(remote_child, 81)", validation)
    wait_child = owner.index("WaitForSingleObject(remote_child, WAIT_MS)", terminate)
    acknowledgement = owner.index("SetEvent(acknowledgement)", wait_child)
    assert duplicate < validation < terminate < wait_child < acknowledgement


def test_job03_owner_recovers_published_handle_if_ready_event_fails():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]

    recover = owner.index("Recover a published remote handle")
    state_check = owner.index("InterlockedCompareExchange(&control->state", recover)
    duplicate = owner.index("DuplicateHandle(probe.hProcess", state_check)
    validate = owner.index("validate_owner_child_handle(control, remote_child)", duplicate)
    assert recover < state_check < duplicate < validate
    assert "if (!remote_valid && !remote_child && control &&" in owner


def test_job03_report_is_exclusive_bounded_and_flushed():
    source = _breakaway_source()
    report = source[
        source.index("static BOOL write_report") :
        source.index("static BOOL read_expected_report")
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
        source.index("static BOOL read_expected_report")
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
    assert "InterlockedCompareExchange(&control->state, 0, 0) == 0" in owner


def test_job03_failure_path_terminates_containing_job_and_bounds_probe_exit_wait():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]
    cleanup = owner[owner.index("cleanup:") :]

    assert "TerminateJobObject(job, 91)" in cleanup
    assert "WaitForSingleObject(probe.hProcess, WAIT_MS)" in cleanup
    assert 'close_handle_checked(&job, L"CloseHandle(controlling Job)")' in cleanup
    assert "Evidence directory retained for review" in cleanup
    assert "DeleteFileW(" not in source
    assert "RemoveDirectoryW(" not in source


def test_job03_owner_failure_cleanup_retries_exact_probe_handle():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]
    cleanup = owner[owner.index("cleanup:") :]

    first_wait = cleanup.index("WaitForSingleObject(probe.hProcess, PROBE_CLEANUP_WAIT_MS)")
    terminate_job = cleanup.index("TerminateJobObject(job, 91)")
    post_job_wait = cleanup.index("WaitForSingleObject(probe.hProcess, WAIT_MS)", terminate_job)
    exact_terminate = cleanup.index("TerminateProcess(probe.hProcess, 92)")
    second_wait = cleanup.index("WaitForSingleObject(probe.hProcess, WAIT_MS)", exact_terminate)
    job_close = cleanup.index('close_handle_checked(&job, L"CloseHandle(controlling Job)")')
    assert first_wait < terminate_job < post_job_wait < exact_terminate < second_wait < job_close
    assert "SetEvent(acknowledgement)" in cleanup
    assert "FATAL: retaining Probe process handle until Owner exit" in cleanup



def test_job03_probe_cleanup_windows_are_bounded_and_owner_waits_before_job_kill():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]
    cleanup = owner[owner.index("cleanup:") :]

    assert "#define PROBE_ACK_WAIT_MS 20000UL" in source
    assert "#define PROBE_CLEANUP_WAIT_MS 25000UL" in source
    assert "WaitForSingleObject(acknowledgement, PROBE_ACK_WAIT_MS)" in source
    assert "WaitForSingleObject(probe.hProcess, PROBE_CLEANUP_WAIT_MS)" in cleanup
    assert cleanup.index("SetEvent(acknowledgement)") < cleanup.index(
        "WaitForSingleObject(probe.hProcess, PROBE_CLEANUP_WAIT_MS)"
    )
    assert cleanup.index("WaitForSingleObject(probe.hProcess, PROBE_CLEANUP_WAIT_MS)") < cleanup.index(
        "TerminateJobObject(job, 91)"
    )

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
    assert 'close_handle_checked(&job, L"CloseHandle(controlling Job)")' in owner
    assert "HeapFree(GetProcessHeap(), 0, attribute_heap)" in owner
    assert 'fail(L"HeapFree(attribute list)");' in owner
    assert "result = 3;" in owner
    assert "static BOOL close_handle_checked(HANDLE *handle" in source
    assert "*handle = NULL;" in source


def test_job03_ambiguous_handoff_and_unconfirmed_exit_never_pass():
    source = _breakaway_source()
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]
    owner = source[source.index("static int owner_process") :]

    assert "FAIL_UNEXPECTED_CHILD_CREATED_NO_OWNER_HANDLE" in probe
    assert "a suspended child may remain" in probe
    assert "FATAL: retaining Owner child handle; exit unconfirmed" in owner
    assert "FATAL: retaining Probe process handle until Owner exit" in owner
    assert "result = 3;" in probe
    assert "result = 3;" in owner


def test_job03_unvalidated_owner_duplicate_is_closed_and_not_used():
    source = _breakaway_source()
    owner = source[source.index("static int owner_process") :]

    assert "if (remote_child && !remote_valid)" in owner
    assert 'L"CloseHandle(unvalidated duplicated child)"' in owner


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

def test_job03_breakaway_child_create_uses_initialized_standard_startup_info():
    source = _breakaway_source()
    probe = source[
        source.index("static int breakaway_probe") :
        source.index("static BOOL read_expected_report")
    ]

    assert "STARTUPINFOW child_startup;" in probe
    assert "ZeroMemory(&child_startup, sizeof(child_startup));" in probe
    assert "child_startup.cb = sizeof(child_startup);" in probe
    create_call = probe[
        probe.index("if (!CreateProcessW(NULL, command") :
        probe.index("create_error = GetLastError();")
    ]
    assert "NULL, paths.directory, &child_startup, &unexpected" in create_call
    assert "NULL, paths.directory, NULL, &unexpected" not in create_call
