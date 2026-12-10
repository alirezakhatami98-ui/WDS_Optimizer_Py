from __future__ import annotations

from pathlib import Path
import re


SOURCE = Path(__file__).parent / "native" / "windows_job04_handle_audit_probe.c"


def source() -> str:
    return SOURCE.read_text(encoding="utf-8")


def test_helper_is_fixed_win32_only_custom_entrypoint():
    text = source()
    assert "void WINAPI AuditEntry(void)" in text
    assert "/ENTRY:AuditEntry /SUBSYSTEM:WINDOWS /NODEFAULTLIB" in text
    assert "__security_init_cookie();" in text
    assert "REQUIRE_X64_POINTERS[(sizeof(void *) == 8) ? 1 : -1]" in text
    assert "CreateProcessW(" not in text
    assert "CreateProcessAsUser" not in text
    assert "WinExec(" not in text
    assert not re.search(r"\bsystem\s*\(", text)
    assert "cmd.exe" not in text.casefold()
    assert "python.exe" not in text.casefold()


def test_helper_resolves_only_required_native_audit_apis_dynamically():
    text = source()
    assert 'GetProcAddress(g_ntdll, "NtQuerySystemInformation")' in text
    assert 'GetProcAddress(g_ntdll, "NtQueryObject")' in text
    assert 'GetProcAddress(g_kernelbase, "CompareObjectHandles")' in text
    assert "(PFN_NT_QUERY_SYSTEM_INFORMATION)GetProcAddress" not in text
    assert "return g_query_system && g_query_object && g_compare;" in text

def test_snapshot_query_is_bounded_and_validates_returned_extent():
    text = source()
    snap = text[text.index("static BOOL snapshot("):text.index("static HANDLE_ENTRY_EX_LOCAL *find_entry")]
    assert "MAX_SNAPSHOT_BYTES" in snap
    assert "status >= 0" in snap
    assert "0xC0000004UL" in snap
    assert "0xC0000023UL" in snap
    assert "0x80000005UL" in snap
    assert "returned < (ULONG)(sizeof(ULONG_PTR) * 2)" in snap
    assert "returned > size" in snap
    assert "count > capacity" in snap


def test_exact_allowlist_rejects_unknown_missing_and_duplicate_handles():
    text = source()
    assert "g_expected_handle_values[10]" in text
    assert "entry->HandleValue == (ULONG_PTR)handle" in text
    assert "return found == 1 ? match : NULL;" in text
    assert "if (seen != 10) return FALSE;" in text
    assert "if (!listed) return FALSE;" in text
    assert "if (!entry || !handle) return FALSE;" in text
    assert "prior->HandleValue == entry->HandleValue" in text


def test_fixture_has_exact_five_types_and_ten_persistent_handles():
    text = source()
    for type_name in ('L"Event"', 'L"Section"', 'L"Process"', 'L"Thread"', 'L"Job"'):
        assert type_name in text
    assert "g_fixture[5]" in text
    assert "g_expected_handle_values[10]" in text
    assert "OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION |" in text
    assert "OpenThread(THREAD_QUERY_LIMITED_INFORMATION |" in text
    assert "CreateFileMappingW(INVALID_HANDLE_VALUE, &sa" in text
    assert "4096, NULL" in text
    assert "CreateJobObjectW(&sa, NULL)" in text


def test_audit_duplicate_is_zero_access_noninheritable_and_not_same_access():
    text = source()
    inspect = text[text.index("static BOOL inspect_fixture("):text.index("static BOOL snapshots_equal(")]
    assert "GetCurrentProcess(), &audit_copy," in inspect
    assert "0, FALSE, 0" in inspect
    assert "DUPLICATE_SAME_ACCESS" not in inspect
    assert "HANDLE handles[2] = { slot->primary, slot->reference };" in inspect
    assert "HANDLE comparison_reference = j ? slot->primary : slot->reference;" in inspect
    assert "g_compare(audit_copy, comparison_reference)" in inspect
    assert "query_type(audit_copy, slot->type_name)" in inspect
    assert "g_audit_duplicates_created" in inspect
    assert "g_audit_duplicates_closed" in inspect
    assert "CloseHandle(audit_copy)" in inspect


def test_type_information_string_bounds_are_validated():
    text = source()
    query = text[text.index("static BOOL query_type("):text.index("static BOOL close_checked(")]
    assert "uintptr_t base" in query
    assert "limit = base + returned" in query
    assert "name < base || name > limit" in query
    assert "type->TypeName.MaximumLength < type->TypeName.Length" in query
    assert "(uintptr_t)type->TypeName.MaximumLength > limit - name" in query


def test_report_overflow_is_fail_closed():
    text = source()
    append = text[text.index("static void append_text("):text.index("static void append_hex(")]
    writer = text[text.index("static BOOL append_report_file("):text.index("static BOOL get_creation_time(")]
    assert "g_report_overflow = TRUE;" in append
    assert "if (g_report_overflow) return FALSE;" in writer


def test_helper_command_line_requires_absolute_fixed_report_path_and_no_extra_args():
    text = source()
    parser = text[text.index("static BOOL report_path_is_absolute_and_fixed("):text.index("static int run_case(")]
    assert 'return weq(leaf, L"helper-report.txt");' in parser
    assert "path[1] == L':' && path[2] == L'\\\\'" in parser
    assert "path[0] == L'\\\\' && path[1] == L'\\\\'" in parser
    assert "if (*p != L'\\0') return FALSE;" in parser
    assert "return report_path_is_absolute_and_fixed(g_report_path);" in parser


def test_pointer_report_uses_real_line_terminators():
    text = source()
    pointer_writer = text[text.index("static void append_ptrhex("):text.index("static void append_decimal(")]
    assert r"line[p++] = L'\r';" in pointer_writer
    assert r"line[p++] = L'\n';" in pointer_writer
    assert r"line[p++] = L'\\r';" not in pointer_writer
    assert r"line[p++] = L'\\n';" not in pointer_writer


def test_wrong_type_fixture_still_queries_each_audit_duplicate():
    text = source()
    inspect = text[text.index("static BOOL inspect_fixture("):text.index("static void append_fixture_evidence(")]
    assert "g_pair_identity_ok[i] = g_compare(slot->primary, slot->reference);" in inspect
    assert "identity_ok = g_compare(audit_copy, comparison_reference);" in inspect
    assert "type_ok = query_type(audit_copy, slot->type_name);" in inspect
    assert "if (!type_ok) { slot_type_ok = FALSE; all_ok = FALSE; }" in inspect


def test_original_handle_attributes_and_exact_access_are_checked():
    text = source()
    assert "entry->GrantedAccess != expected_access" in text
    assert "GetHandleInformation(handle, &flags)" in text
    assert "HANDLE_FLAG_INHERIT | HANDLE_FLAG_PROTECT_FROM_CLOSE" in text
    assert "entry->HandleAttributes != expected_attrs" in text
    assert "g_compare(slot->primary, slot->reference)" in text


def test_pre_post_snapshots_compare_exact_sets_and_relevant_fields():
    text = source()
    compare = text[text.index("static BOOL snapshots_equal("):text.index("static BOOL parse_command_line(")]
    assert "xe->GrantedAccess != match->GrantedAccess" in compare
    assert "xe->ObjectTypeIndex != match->ObjectTypeIndex" in compare
    assert "xe->HandleAttributes != match->HandleAttributes" in compare
    assert "xe->Object != match->Object" in compare
    assert "if (!find_entry(x, alen, (HANDLE)ye->HandleValue)) return FALSE;" in compare
    assert "verify_identity()" in text


def test_negative_native_fixtures_are_explicit_and_fail_closed():
    text = source()
    for case in ("HAT-01", "HAT-02", "HAT-03", "HAT-04", "HAT-05", "HAT-06", "HAT-10"):
        assert f'L"{case}"' in text
    assert "g_fixture[0].expected_primary_access = SYNCHRONIZE;" in text
    assert "g_fixture[0].primary = audit_section;" in text
    assert "g_fixture[0].expected_primary_access = SECTION_ACCESS_EXPECTED;" in text
    assert "g_expected_reject = TRUE;" in text
    assert "RESULT_INVALID_FIXTURE_ACCEPTED" not in text
    assert "RESULT=INVALID_FIXTURE_ACCEPTED" in text


def test_h10_intentionally_retains_only_the_declared_audit_duplicate():
    text = source()
    inspect = text[text.index("static BOOL inspect_fixture("):text.index("static BOOL snapshots_equal(")]
    assert "g_leaked_audit_copy = audit_copy;" in inspect
    assert "g_audit_leak = TRUE;" in inspect
    assert 'weq(g_case, L"HAT-10")' in inspect


def test_report_is_exclusive_bounded_flushed_and_created_after_snapshot_b():
    text = source()
    writer = text[text.index("static BOOL append_report_file("):text.index("static BOOL get_creation_time(")]
    run = text[text.index("static int run_case("):text.index("/* Link with")]
    assert "CREATE_NEW" in writer
    assert "MAX_REPORT_BYTES" in text
    assert "FlushFileBuffers(file)" in writer
    assert "CloseHandle(file)" in writer
    assert run.index("snapshot(&snap_b") < run.index("append_report_file()")


def test_no_cleanup_or_machine_configuration_apis():
    folded = source().casefold()
    forbidden = (
        "deletefilew(", "removedirectoryw(", "createservicew(",
        "changeserviceconfig", "setsecurityinfo(", "setkernelobjectsecurity(",
        "regsetvalue", "formatvolume", "fsutil", "adjusttokenprivileges(",
        "duplicate_close_source",
    )
    for token in forbidden:
        assert token not in folded


def test_command_line_requires_fixed_case_and_quoted_report_path():
    text = source()
    assert "GetCommandLineW()" in text
    assert """if (*p != L'"') return FALSE;""" in text
    assert "MAX_PATH - 1" in text
    assert "HAT-10" in text


CONTROLLER = Path(__file__).parent / "native" / "run_windows_job04_handle_audit.ps1"


def test_helper_records_process_handle_count_as_secondary_cross_check():
    text = source()
    assert "GetProcessHandleCount(self, &handle_count_a)" in text
    assert "GetProcessHandleCount(self, &handle_count_b)" in text
    assert "PROCESS_HANDLE_COUNT_BEFORE" in text
    assert "PROCESS_HANDLE_COUNT_AFTER" in text


def test_controller_is_single_complete_script_with_closed_parameters():
    text = CONTROLLER.read_text(encoding="utf-8")
    assert text.count("[CmdletBinding()]") == 1
    assert text.count("\nparam(") == 1
    assert text.count("foreach ($case in $cases)") == 1
    assert text.count('$controllerResults | Format-Table -AutoSize') == 1
    assert text.endswith('"Evidence retained: $root"\n')
    assert "[ValidatePattern('^[0-9A-Fa-f]{64}def test_controller_never_retains_process_duplication_capability_or_retries():
    text = CONTROLLER.read_text(encoding="utf-8").casefold()
    assert "process_dup_handle" not in text
    assert "duplicate_close_source" not in text
    assert "no retry or next case" in text
    assert "createprocessw" in text
    assert "terminateprocess" not in text


def test_controller_binds_report_and_sidecar_to_exact_process_and_hashes():
    text = CONTROLLER.read_text(encoding="utf-8")
    assert "Get-FileHash -LiteralPath $resolvedSource -Algorithm SHA256" in text
    assert "Get-FileHash -LiteralPath $resolvedExe -Algorithm SHA256" in text
    assert "$ExpectedExecutableSha256" in text
    assert "$ExpectedSourceSha256" in text
    assert "windows_job04_handle_audit_probe.exe" in text
    assert "windows_job04_handle_audit_probe.c" in text
    assert "Get-FileHash -LiteralPath $reportPath -Algorithm SHA256" in text
    assert "process_signaled = $true" in text
    assert "observed_exit_code = $exitCode" in text
    assert "pidMatch" in text
    assert "GetProcessTimes" in text
    assert "CREATION_TIME_LOW=0x" in text
    assert "CREATION_TIME_HIGH=0x" in text
    assert "process_creation_time_low" in text
    assert "Length -gt 16384" in text
    assert "CreateNew" in text
    assert "Flush($true)" in text


def test_controller_is_limited_to_reference_host_nonadmin_and_retains_evidence():
    text = CONTROLLER.read_text(encoding="utf-8")
    assert "$os.BuildNumber -ne '19045'" in text
    assert "[Environment]::Is64BitProcess -ne $true" in text
    assert "Administrator" in text
    assert "DriveType]::Fixed" in text
    assert "DriveFormat -ne 'NTFS'" in text
    assert "AvailableFreeSpace" in text
    assert "Directory]::CreateDirectory($root)" in text
    assert "Evidence retained:" in text
    assert "Remove-Item" not in text
    assert "DeleteFile" not in text


def test_helper_checks_no_thread_impersonation_before_fixture_creation():
    text = source()
    check = text[text.index("static BOOL no_thread_impersonation("):text.index("static BOOL make_fixture(")]
    run = text[text.index("static int run_case("):text.index("/* Link with")]
    assert "OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, &token)" in check
    assert "ERROR_NO_TOKEN" in check
    assert "CloseHandle(token)" in check
    assert run.index("no_thread_impersonation()") < run.index("make_fixture()")
    assert "ZeroMemory(" not in text


def test_report_includes_exact_fixture_masks_flags_identity_and_snapshot_metadata():
    text = source()
    assert "EXPECTED_TYPE=" in text
    assert "EXPECTED_ACCESS" in text
    assert "EXPECTED_ATTRIBUTES" in text
    assert "PRIMARY_ACCESS" in text
    assert "REFERENCE_ACCESS" in text
    assert "PRIMARY_FLAGS" in text
    assert "REFERENCE_FLAGS" in text
    assert "PAIR_IDENTITY_EVENT=" in text
    assert "TYPE_EVENT=" in text
    assert "SNAPSHOT_A_CAPACITY_BYTES" in text
    assert "SNAPSHOT_B_RETURNED_BYTES" in text
    assert "SNAPSHOT_A_UNEXPECTED_HANDLES" in text
    assert "SNAPSHOT_A_MISSING_HANDLES" in text
    assert "SNAPSHOT_B_UNEXPECTED_HANDLES" in text
    assert "SNAPSHOT_B_MISSING_HANDLES" in text
    assert "AUDIT_DUPLICATES_CREATED" in text
    assert "AUDIT_DUPLICATES_CLOSED" in text
    assert "CREATION_TIME_LOW" in text
    assert "PROCESS_ARCHITECTURE=x64" in text


def test_negative_cases_require_their_specific_rejection_signal():
    text = source()
    run = text[text.index("static int run_case(void)"):text.index("/* Link with")]
    assert "count_crosscheck = handle_count_a == (DWORD)count_a" in run
    assert "count_a == 11 && count_b == 11" in run
    assert "count_a == 10 && count_b == 10" in run
    assert "count_a == 9 && count_b == 9" in run
    assert "g_audit_duplicates_created == 10 && g_audit_duplicates_closed == 9" in run
    assert "!g_pair_identity_ok[0]" in run
    assert "BOOL accepted = baseline_ok && inspect_ok && final_ok && stable" in run


def test_native_object_query_status_is_retained_for_evidence():
    text = source()
    query = text[text.index("static BOOL query_type("):text.index("static BOOL close_checked(")]
    assert "g_last_ntstatus = (ULONG)status;" in query
)]" in text
    assert text.count("[ValidatePattern('^[0-9A-Fa-f]{64}def test_controller_never_retains_process_duplication_capability_or_retries():
    text = CONTROLLER.read_text(encoding="utf-8").casefold()
    assert "process_dup_handle" not in text
    assert "duplicate_close_source" not in text
    assert "no retry or next case" in text
    assert "createprocessw" in text
    assert "terminateprocess" not in text


def test_controller_binds_report_and_sidecar_to_exact_process_and_hashes():
    text = CONTROLLER.read_text(encoding="utf-8")
    assert "Get-FileHash -LiteralPath $resolvedSource -Algorithm SHA256" in text
    assert "Get-FileHash -LiteralPath $resolvedExe -Algorithm SHA256" in text
    assert "$ExpectedExecutableSha256" in text
    assert "$ExpectedSourceSha256" in text
    assert "windows_job04_handle_audit_probe.exe" in text
    assert "windows_job04_handle_audit_probe.c" in text
    assert "Get-FileHash -LiteralPath $reportPath -Algorithm SHA256" in text
    assert "process_signaled = $true" in text
    assert "observed_exit_code = $exitCode" in text
    assert "pidMatch" in text
    assert "GetProcessTimes" in text
    assert "CREATION_TIME_LOW=0x" in text
    assert "CREATION_TIME_HIGH=0x" in text
    assert "process_creation_time_low" in text
    assert "Length -gt 16384" in text
    assert "CreateNew" in text
    assert "Flush($true)" in text


def test_controller_is_limited_to_reference_host_nonadmin_and_retains_evidence():
    text = CONTROLLER.read_text(encoding="utf-8")
    assert "$os.BuildNumber -ne '19045'" in text
    assert "[Environment]::Is64BitProcess -ne $true" in text
    assert "Administrator" in text
    assert "DriveType]::Fixed" in text
    assert "DriveFormat -ne 'NTFS'" in text
    assert "AvailableFreeSpace" in text
    assert "Directory]::CreateDirectory($root)" in text
    assert "Evidence retained:" in text
    assert "Remove-Item" not in text
    assert "DeleteFile" not in text


def test_helper_checks_no_thread_impersonation_before_fixture_creation():
    text = source()
    check = text[text.index("static BOOL no_thread_impersonation("):text.index("static BOOL make_fixture(")]
    run = text[text.index("static int run_case("):text.index("/* Link with")]
    assert "OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, &token)" in check
    assert "ERROR_NO_TOKEN" in check
    assert "CloseHandle(token)" in check
    assert run.index("no_thread_impersonation()") < run.index("make_fixture()")
    assert "ZeroMemory(" not in text


def test_report_includes_exact_fixture_masks_flags_identity_and_snapshot_metadata():
    text = source()
    assert "EXPECTED_TYPE=" in text
    assert "EXPECTED_ACCESS" in text
    assert "EXPECTED_ATTRIBUTES" in text
    assert "PRIMARY_ACCESS" in text
    assert "REFERENCE_ACCESS" in text
    assert "PRIMARY_FLAGS" in text
    assert "REFERENCE_FLAGS" in text
    assert "PAIR_IDENTITY_EVENT=" in text
    assert "TYPE_EVENT=" in text
    assert "SNAPSHOT_A_CAPACITY_BYTES" in text
    assert "SNAPSHOT_B_RETURNED_BYTES" in text
    assert "SNAPSHOT_A_UNEXPECTED_HANDLES" in text
    assert "SNAPSHOT_A_MISSING_HANDLES" in text
    assert "SNAPSHOT_B_UNEXPECTED_HANDLES" in text
    assert "SNAPSHOT_B_MISSING_HANDLES" in text
    assert "AUDIT_DUPLICATES_CREATED" in text
    assert "AUDIT_DUPLICATES_CLOSED" in text
    assert "CREATION_TIME_LOW" in text
    assert "PROCESS_ARCHITECTURE=x64" in text


def test_negative_cases_require_their_specific_rejection_signal():
    text = source()
    run = text[text.index("static int run_case(void)"):text.index("/* Link with")]
    assert "count_crosscheck = handle_count_a == (DWORD)count_a" in run
    assert "count_a == 11 && count_b == 11" in run
    assert "count_a == 10 && count_b == 10" in run
    assert "count_a == 9 && count_b == 9" in run
    assert "g_audit_duplicates_created == 10 && g_audit_duplicates_closed == 9" in run
    assert "!g_pair_identity_ok[0]" in run
    assert "BOOL accepted = baseline_ok && inspect_ok && final_ok && stable" in run


def test_native_object_query_status_is_retained_for_evidence():
    text = source()
    query = text[text.index("static BOOL query_type("):text.index("static BOOL close_checked(")]
    assert "g_last_ntstatus = (ULONG)status;" in query
)]") == 2
    assert "[regex]::Escape($case.Expected) -or $exitCode" not in text
    assert "ValidatePattern('^[0-9A-Fa-f]{64}\n" not in text


def test_controller_uses_suspended_noninheriting_creation_and_narrows_handles():
    text = CONTROLLER.read_text(encoding="utf-8")
    assert "CreateProcessW(" in text
    assert "$false,\n        0x00000004" in text
    assert "DuplicateHandle(" in text
    assert "0x00101000" in text
    assert "0x00000002" in text
    assert "CloseHandle($processInfo.hProcess)" in text
    assert "CloseHandle($processInfo.hThread)" in text
    assert "ResumeThread($restrictedThread)" in text
    assert "$resumeCount -ne 1" in text


def test_controller_waits_fail_stop_and_retains_handles_until_signal():
    text = CONTROLLER.read_text(encoding="utf-8")
    wait_start = text.index("$waitResult = [HandleAuditControllerNative]::WaitForSingleObject")
    wait_end = text.index("$signaled = $true", wait_start)
    wait = text[wait_start:wait_end]
    assert "while ($waitResult -ne 0)" in wait
    assert "Start-Sleep -Seconds 1" in wait
    assert "no retry or next case" in text.casefold()
    cleanup = text[text.index("    finally {", wait_end):text.index("$controllerResults | Format-Table")]
    assert "if (-not $signaled)" in cleanup
    assert "while ($true)" in cleanup
    assert "WaitForSingleObject($waitHandle, 10000)" in cleanup
    assert cleanup.index("if (-not $signaled)") < cleanup.index("CloseHandle($processInfo.hProcess)")


def test_controller_never_retains_process_duplication_capability_or_retries():
    text = CONTROLLER.read_text(encoding="utf-8").casefold()
    assert "process_dup_handle" not in text
    assert "duplicate_close_source" not in text
    assert "no retry or next case" in text
    assert "createprocessw" in text
    assert "terminateprocess" not in text


def test_controller_binds_report_and_sidecar_to_exact_process_and_hashes():
    text = CONTROLLER.read_text(encoding="utf-8")
    assert "Get-FileHash -LiteralPath $resolvedSource -Algorithm SHA256" in text
    assert "Get-FileHash -LiteralPath $resolvedExe -Algorithm SHA256" in text
    assert "$ExpectedExecutableSha256" in text
    assert "$ExpectedSourceSha256" in text
    assert "windows_job04_handle_audit_probe.exe" in text
    assert "windows_job04_handle_audit_probe.c" in text
    assert "Get-FileHash -LiteralPath $reportPath -Algorithm SHA256" in text
    assert "process_signaled = $true" in text
    assert "observed_exit_code = $exitCode" in text
    assert "pidMatch" in text
    assert "GetProcessTimes" in text
    assert "CREATION_TIME_LOW=0x" in text
    assert "CREATION_TIME_HIGH=0x" in text
    assert "process_creation_time_low" in text
    assert "Length -gt 16384" in text
    assert "CreateNew" in text
    assert "Flush($true)" in text


def test_controller_is_limited_to_reference_host_nonadmin_and_retains_evidence():
    text = CONTROLLER.read_text(encoding="utf-8")
    assert "$os.BuildNumber -ne '19045'" in text
    assert "[Environment]::Is64BitProcess -ne $true" in text
    assert "Administrator" in text
    assert "DriveType]::Fixed" in text
    assert "DriveFormat -ne 'NTFS'" in text
    assert "AvailableFreeSpace" in text
    assert "Directory]::CreateDirectory($root)" in text
    assert "Evidence retained:" in text
    assert "Remove-Item" not in text
    assert "DeleteFile" not in text


def test_helper_checks_no_thread_impersonation_before_fixture_creation():
    text = source()
    check = text[text.index("static BOOL no_thread_impersonation("):text.index("static BOOL make_fixture(")]
    run = text[text.index("static int run_case("):text.index("/* Link with")]
    assert "OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, &token)" in check
    assert "ERROR_NO_TOKEN" in check
    assert "CloseHandle(token)" in check
    assert run.index("no_thread_impersonation()") < run.index("make_fixture()")
    assert "ZeroMemory(" not in text


def test_report_includes_exact_fixture_masks_flags_identity_and_snapshot_metadata():
    text = source()
    assert "EXPECTED_TYPE=" in text
    assert "EXPECTED_ACCESS" in text
    assert "EXPECTED_ATTRIBUTES" in text
    assert "PRIMARY_ACCESS" in text
    assert "REFERENCE_ACCESS" in text
    assert "PRIMARY_FLAGS" in text
    assert "REFERENCE_FLAGS" in text
    assert "PAIR_IDENTITY_EVENT=" in text
    assert "TYPE_EVENT=" in text
    assert "SNAPSHOT_A_CAPACITY_BYTES" in text
    assert "SNAPSHOT_B_RETURNED_BYTES" in text
    assert "SNAPSHOT_A_UNEXPECTED_HANDLES" in text
    assert "SNAPSHOT_A_MISSING_HANDLES" in text
    assert "SNAPSHOT_B_UNEXPECTED_HANDLES" in text
    assert "SNAPSHOT_B_MISSING_HANDLES" in text
    assert "AUDIT_DUPLICATES_CREATED" in text
    assert "AUDIT_DUPLICATES_CLOSED" in text
    assert "CREATION_TIME_LOW" in text
    assert "PROCESS_ARCHITECTURE=x64" in text


def test_negative_cases_require_their_specific_rejection_signal():
    text = source()
    run = text[text.index("static int run_case(void)"):text.index("/* Link with")]
    assert "count_crosscheck = handle_count_a == (DWORD)count_a" in run
    assert "count_a == 11 && count_b == 11" in run
    assert "count_a == 10 && count_b == 10" in run
    assert "count_a == 9 && count_b == 9" in run
    assert "g_audit_duplicates_created == 10 && g_audit_duplicates_closed == 9" in run
    assert "!g_pair_identity_ok[0]" in run
    assert "BOOL accepted = baseline_ok && inspect_ok && final_ok && stable" in run


def test_native_object_query_status_is_retained_for_evidence():
    text = source()
    query = text[text.index("static BOOL query_type("):text.index("static BOOL close_checked(")]
    assert "g_last_ntstatus = (ULONG)status;" in query
