from __future__ import annotations

from pathlib import Path
import re


SOURCE = (
    Path(__file__).parent
    / "native"
    / "windows_job04_duplicatehandle_probe.c"
)


def _source() -> str:
    return SOURCE.read_text(encoding="utf-8")


def test_probe_is_a_fixed_three_role_native_helper():
    source = _source()

    assert "Fixed, benign NATIVE-JOB-04-DUPHANDLE-01 feasibility probe" in source
    assert "static BOOL controller_run(void)" in source
    assert "static BOOL creator_mode(" in source
    assert "static BOOL recipient_mode(" in source
    assert "CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT" in source
    assert "CreateProcessW(exe, command, NULL, NULL, FALSE," in source
    assert "return controller_run()" in source


def test_probe_covers_exact_event_and_section_case_matrix():
    source = _source()

    for case in (
        "E-PROVISION",
        "E-CTRL",
        "E-1",
        "E-2",
        "S-PROVISION",
        "S-CTRL",
        "S-1",
        "S-2",
    ):
        assert f'L"{case}"' in source

    assert "EVENT_MODIFY_STATE" in source
    assert "EVENT_ALL_ACCESS" in source
    assert "SECTION_MAP_WRITE" in source
    assert "SECTION_ALL_ACCESS" in source
    assert "EVENT_ALL_ACCESS & ~SYNCHRONIZE" in source
    assert "SECTION_ALL_ACCESS & ~SECTION_MAP_READ" in source


def test_probe_uses_exact_owner_rights_dacl_and_unnamed_objects():
    source = _source()

    assert 'L"O:%lsD:P(A;;GA;;;SY)(A;;RC;;;OW)"' in source
    assert "GetTokenInformation(token, TokenOwner" in source
    assert "CreateEventW(&sa, TRUE, FALSE, NULL)" in source
    assert "CreateFileMappingW(INVALID_HANDLE_VALUE, &sa" in source
    assert "sa->bInheritHandle = FALSE;" in source
    assert "verify_descriptor(*object)" in source
    assert "SE_DACL_PROTECTED" in source
    assert "dacl->AceCount != 2" in source
    assert "SetSecurityInfo(" not in source
    assert "SetKernelObjectSecurity(" not in source


def test_creator_receives_only_the_fixed_recipient_process_capability():
    source = _source()

    assert (
        "PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION |\n"
        "                    SYNCHRONIZE, FALSE, 0"
    ) in source
    assert "GetProcessId(recipient)" in source
    assert "GetProcessTimes(recipient" in source
    assert "CompareFileTime(&actual_creation, &expected_creation)" in source
    assert "token_owners_match(recipient)" in source
    assert "audit_remote_process_handle(recipient, recipient" in source


def test_creator_provisions_exact_restricted_handle_before_recipient_resume():
    source = _source()
    controller = source[source.index("static BOOL controller_run(void)") :]
    creator = source[source.index("static BOOL creator_mode(") :
                     source.index("static BOOL recipient_operation(")]

    assert "DuplicateHandle(GetCurrentProcess(), object, recipient," in creator
    assert "desired, FALSE, 0" in creator
    assert "granted != desired" in creator
    assert "write_new_text(handoff_path, handoff)" in creator
    assert "CloseHandle(Creator broad object)" in creator
    assert "CloseHandle(Creator recipient process)" in creator
    assert "CREATOR_TOKEN_USER=%ls" in creator
    assert "RECIPIENT_TOKEN_OWNER=%ls" in creator
    assert "SDDL=%ls" in creator
    assert "CREATOR_RECIPIENT_PROCESS_HANDLE_ACCESS=0x%08lX" in creator
    assert "CREATOR_BROAD_HANDLE_CLOSED=TRUE" in creator
    assert "CREATOR_RECIPIENT_PROCESS_HANDLE_CLOSED=TRUE" in creator
    assert "CREATOR_OBJECT_ACCESS=0x%08lX" in creator
    assert "RECIPIENT_HANDLE_ACCESS=0x%08lX" in creator
    assert creator.index("CloseHandle(Creator broad object)") < creator.index(
        "write_new_text(handoff_path, handoff)"
    )

    creator_wait = controller.index("wait_exit(creator.hProcess")
    recipient_resume = controller.index("ResumeThread(recipient.hThread)")
    assert creator_wait < recipient_resume


def test_recipient_has_no_creator_process_handle_and_uses_self_duplication():
    source = _source()
    recipient = source[source.index("static BOOL recipient_mode(") :
                       source.index("static BOOL quote(")]

    assert "GetCurrentProcess(), source," in recipient
    assert "GetCurrentProcess(), &duplicate" in recipient
    assert "DUPLICATE_SAME_ACCESS" in recipient
    assert "PROCESS_DUP_HANDLE" not in recipient
    assert "OpenProcess(" not in recipient


def test_handle_audit_uses_system_extended_snapshot_and_zero_access_identity_check():
    source = _source()
    audit = source[source.index("static BOOL audit_handle(") :
                   source.index("static BOOL audit_remote_process_handle(")]

    assert 'ntdll, "NtQuerySystemInformation"' in source
    assert "query_system(0x40, buffer, size, &returned)" in source
    assert "entry->GrantedAccess" in source
    assert "DuplicateHandle(GetCurrentProcess(), handle, GetCurrentProcess()," in audit
    assert "&audit_copy, 0, FALSE, 0" in audit
    assert "CompareObjectHandles" in source
    assert "query_object(audit_copy, 2" in audit
    assert "GetHandleInformation(handle, &flags)" in audit
    assert "attrs1 != attrs2" in audit
    recipient = source[source.index("static BOOL recipient_mode(") :
                       source.index("static BOOL quote(")]
    assert "CompareObjectHandles" in recipient
    operation_gate = recipient.index(
        "if (test->control) {\n        if (actual_access != source_access)"
    )
    assert recipient.index("CompareObjectHandles") < operation_gate


def test_each_tested_duplicate_requires_nonimpersonating_thread():
    source = _source()

    assert "OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, &token)" in source
    assert "GetLastError() == ERROR_NO_TOKEN" in source
    assert source.count("no_thread_impersonation()") >= 5
    recipient = source[source.index("static BOOL recipient_mode(") :
                       source.index("static BOOL quote(")]
    check = recipient.index("if (!no_thread_impersonation()) goto done;")
    duplicate = recipient.index("duplicate_ok = DuplicateHandle(")
    assert check < duplicate


def test_probe_bounds_process_waits_and_preserves_evidence():
    source = _source()

    assert "#define WAIT_MS 10000UL" in source
    assert "WaitForSingleObject(process, WAIT_MS)" in source
    assert "WaitForSingleObject(creator.hProcess, WAIT_MS)" in source
    assert "WaitForSingleObject(recipient.hProcess, WAIT_MS)" in source
    assert "creator_exit_confirmed" in source
    assert "recipient_exit_confirmed" in source
    assert "CreateDirectoryW(candidate, NULL)" in source
    assert "CREATE_NEW" in source
    assert "FlushFileBuffers(file)" in source
    assert "Evidence directory retained" in source
    assert "DeleteFileW(" not in source
    assert "RemoveDirectoryW(" not in source


def test_probe_has_read_only_reference_build_preflight():
    source = _source()
    preflight = source[source.index("static BOOL preflight(void)\n{") :
                       source.index("int wmain(")]

    assert '"RtlGetVersion"' in preflight
    assert "actual.dwBuildNumber != 19045" in preflight
    assert "PROCESSOR_ARCHITECTURE_AMD64" in preflight
    assert "TokenElevation" in preflight
    assert "GetProductInfo(10, 0, 0, 0, &product)" in preflight
    assert "PRODUCT_PROFESSIONAL" in preflight
    assert "GetDiskFreeSpaceExW" in preflight
    assert "GetVolumePathNameW" in preflight
    assert "GetVolumeInformationW" in preflight
    assert '_wcsicmp(file_system, L"NTFS") != 0' in preflight
    assert "PREFLIGHT_READ_ONLY=PASS" in preflight
    assert "CreateProcessW(" not in preflight
    assert "CreateEventW(" not in preflight
    assert "CreateFileMappingW(" not in preflight


def test_probe_does_not_dispatch_arbitrary_commands_or_touch_machine_configuration():
    folded = _source().casefold()

    forbidden = (
        "cmd.exe",
        "powershell.exe",
        "python.exe",
        "winexec(",
        "shellexecute",
        "createprocessasuser",
        "createprocesswithlogon",
        "createservice",
        "changeserviceconfig",
        "regsetvalue",
        "setnamedsecurityinfo",
        "fsutil",
        "formatvolume",
    )
    for token in forbidden:
        assert token not in folded
    assert re.search(r"\bsystem\s*\(", folded) is None



def test_native_snapshot_retries_only_explicit_buffer_size_statuses():
    source = _source()
    snapshot = source[
        source.index("static BOOL find_access_snapshot_for_pid(") :
        source.index("static BOOL find_access_snapshot(")
    ]

    assert "status != STATUS_INFO_LENGTH_MISMATCH" in snapshot
    assert "status != STATUS_BUFFER_TOO_SMALL" in snapshot
    assert "status != STATUS_BUFFER_OVERFLOW" in snapshot
    assert "if (returned < header || returned > size)" in snapshot
    assert "SIZE_T capacity = (available - header)" in snapshot
    assert "if (info->NumberOfHandles > (ULONG_PTR)capacity)" in snapshot
    assert "returned ? returned : size" not in snapshot


def test_native_object_type_string_is_validated_inside_returned_buffer():
    source = _source()
    audit = source[source.index("static BOOL audit_handle(") :
                   source.index("static BOOL audit_remote_process_handle(")]

    assert "uintptr_t base = (uintptr_t)type_buffer" in audit
    assert "uintptr_t limit = base + (uintptr_t)returned" in audit
    assert "name < base || name > limit" in audit
    assert "(uintptr_t)type->TypeName.Length > limit - name" in audit
    assert "(uintptr_t)type->TypeName.MaximumLength > limit - name" in audit
    assert "type->TypeName.MaximumLength < type->TypeName.Length" in audit


def test_preflight_rejects_another_instance_of_the_exact_helper():
    source = _source()
    duplicate_check = source[
        source.index("static BOOL no_other_exact_helper_instance(void)") :
        source.index("static BOOL preflight(void);")
    ]
    preflight = source[
        source.index("static BOOL preflight(void)\n{") :
        source.index("int wmain(")
    ]

    assert "CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)" in duplicate_check
    assert "QueryFullProcessImageNameW" in duplicate_check
    assert "_wcsicmp(candidate_path, self_path) == 0" in duplicate_check
    assert "OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION" in duplicate_check
    assert "if (!process) goto done;" in duplicate_check
    assert "!no_other_exact_helper_instance()" in preflight
    assert "EXACT_HELPER_DUPLICATE=NONE" in preflight



def test_controller_fail_stops_until_uncertain_process_is_signaled():
    source = _source()
    controller = source[
        source.index("static void hold_until_process_exit(") :
        source.index("static BOOL controller_run(void)")
    ]

    assert "WaitForSingleObject(process, WAIT_MS)" in controller
    assert "if (wait == WAIT_OBJECT_0)" in controller
    assert "if (wait == WAIT_TIMEOUT)" in controller
    assert "retaining exact process handle" in controller
    assert "no next case" in controller
    assert "for (;;)" in controller



def test_native_query_failures_retain_ntstatus_diagnostics():
    source = _source()
    snapshot = source[
        source.index("static BOOL find_access_snapshot_for_pid(") :
        source.index("static BOOL find_access_snapshot(")
    ]
    audit = source[source.index("static BOOL audit_handle(") :
                   source.index("static BOOL audit_remote_process_handle(")]

    assert "NtQuerySystemInformation failed: NTSTATUS=" in snapshot
    assert "NtQuerySystemInformation returned invalid length:" in snapshot
    assert "NtQueryObject(ObjectTypeInformation) invalid result:" in audit
    assert "(ULONG)status" in snapshot
    assert "(ULONG)status" in audit



def test_creator_and_recipient_failures_publish_bounded_phase_records():
    source = _source()
    creator = source[
        source.index("static BOOL creator_mode(") :
        source.index("static BOOL recipient_operation(")
    ]
    recipient = source[
        source.index("static BOOL recipient_mode(") :
        source.index("static BOOL quote(")
    ]

    assert "write_failure_record(handoff_path, L\"CREATOR\"" in creator
    assert "stage = L\"RECIPIENT_TARGET_HANDLE_AUDIT\"" in creator
    assert "WIN32_ERROR_AT_FAILURE_EXIT_BEST_EFFORT" in source
    assert "write_failure_record(report_path, L\"RECIPIENT\"" in recipient
    assert "STAGE=%ls" in recipient
    assert "LAST_ERROR_AT_FAILURE_EXIT_BEST_EFFORT=%lu" in recipient



def test_controller_surfaces_retained_creator_and_recipient_failure_records():
    source = _source()
    controller = source[source.index("static BOOL controller_run(void)") :]

    assert "read_small_text(paths[i][1], report, ARRAYSIZE(report))" in controller
    assert "CREATOR_EVIDENCE: %ls" in controller
    assert "read_small_text(paths[i][2], report, ARRAYSIZE(report))" in controller
    assert "RECIPIENT_EVIDENCE: %ls" in controller



def test_native_diagnostic_strings_use_real_line_terminators():
    source = _source()

    # A doubled backslash followed by "r" is valid in the two Windows
    # recipient paths; do not globally reject it as a CR escape.
    assert r"\\n" not in source



def test_control_records_reject_integer_overflow_and_accept_exact_terminators():
    source = _source()
    parser = source[
        source.index("static BOOL parse_decimal_field(") :
        source.index("static BOOL get_process_creation(")
    ]
    creator = source[
        source.index("static BOOL creator_mode(") :
        source.index("static BOOL recipient_operation(")
    ]

    assert "#include <errno.h>" in source
    assert "errno = 0;" in parser
    assert "errno == ERANGE" in parser
    assert "**cursor < L'0' || **cursor > L'9'" in parser
    assert "end[1] == L'\\n'" in parser
    assert "end[2] == L'\\0'" in parser
    assert "raw_pid > MAXDWORD" in creator
    assert "creation_low > MAXDWORD" in creator
    assert "creation_high > MAXDWORD" in creator



def test_creator_process_capability_is_audited_as_exact_process_object():
    source = _source()
    remote_audit = source[
        source.index("static BOOL audit_remote_process_handle(") :
        source.index("static BOOL write_new_text(")
    ]

    assert "attrs != 0" in remote_audit
    assert 'audit_handle(recipient_process, expected_access, L"Process")' in remote_audit



def test_recipient_evidence_paths_use_escaped_windows_separators():
    source = _source()

    paths = source[
        source.index("static BOOL make_evidence_paths(") :
        source.index("static BOOL wait_exit(")
    ]

    assert 'L"%ls\\\\recipient-handoff-%u.txt"' in paths
    assert 'L"%ls\\\\recipient-report-%u.txt"' in paths
    assert r'L"%ls\recipient-handoff-%u.txt"' not in paths
    assert r'L"%ls\recipient-report-%u.txt"' not in paths
