/*
 * Fixed, benign NATIVE-JOB-04-DUPHANDLE-01 feasibility probe.
 *
 * Three-role topology: this process is the Controller; the same fixed image
 * runs as Creator and Recipient. It creates only unnamed disposable Event or
 * page-file-backed Section objects. No shell, Python, plugin, arbitrary
 * command, network client, Service, or production component is launched.
 *
 * Native compilation and execution are separately gated. This source is not
 * a production sandbox component.
 */
#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <winternl.h>
#include <sddl.h>
#include <aclapi.h>
#include <tlhelp32.h>
#include <stdio.h>
#include <wchar.h>
#include <stdint.h>
#include <errno.h>
#include <stdlib.h>
#include <strsafe.h>
#include <objbase.h>

#pragma comment(lib, "advapi32.lib")
#pragma comment(lib, "ole32.lib")

#define WAIT_MS 10000UL
#define REPORT_CHARS 2048
#define FILE_CHARS 2048
#define MAX_SNAPSHOT_BYTES (64UL * 1024UL * 1024UL)
#define MIN_SNAPSHOT_BYTES (1024UL * 1024UL)
#define OBJ_PROTECT_CLOSE 0x00000001UL
#define OBJ_INHERIT 0x00000002UL
#define CASE_COUNT 8
#define RESULT_PASS 0
#define RESULT_FAIL 2
#define RESULT_INCONCLUSIVE 3

/* NTSTATUS values used to classify bounded native-query retries. */
#ifndef STATUS_INFO_LENGTH_MISMATCH
#define STATUS_INFO_LENGTH_MISMATCH ((NTSTATUS)0xC0000004L)
#endif
#ifndef STATUS_BUFFER_TOO_SMALL
#define STATUS_BUFFER_TOO_SMALL     ((NTSTATUS)0xC0000023L)
#endif
#ifndef STATUS_BUFFER_OVERFLOW
#define STATUS_BUFFER_OVERFLOW      ((NTSTATUS)0x80000005L)
#endif

typedef NTSTATUS (NTAPI *PFN_NT_QUERY_SYSTEM_INFORMATION)(
    ULONG, PVOID, ULONG, PULONG);
typedef NTSTATUS (NTAPI *PFN_NT_QUERY_OBJECT)(
    HANDLE, ULONG, PVOID, ULONG, PULONG);
typedef BOOL (WINAPI *PFN_COMPARE_OBJECT_HANDLES)(HANDLE, HANDLE);

typedef struct SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX_LOCAL {
    PVOID Object;
    ULONG_PTR UniqueProcessId;
    ULONG_PTR HandleValue;
    ULONG GrantedAccess;
    USHORT CreatorBackTraceIndex;
    USHORT ObjectTypeIndex;
    ULONG HandleAttributes;
    ULONG Reserved;
} SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX_LOCAL;

typedef struct SYSTEM_HANDLE_INFORMATION_EX_LOCAL {
    ULONG_PTR NumberOfHandles;
    ULONG_PTR Reserved;
    SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX_LOCAL Handles[1];
} SYSTEM_HANDLE_INFORMATION_EX_LOCAL;

typedef struct UNICODE_STRING_LOCAL {
    USHORT Length;
    USHORT MaximumLength;
    PWSTR Buffer;
} UNICODE_STRING_LOCAL;

typedef struct OBJECT_TYPE_INFORMATION_LOCAL {
    UNICODE_STRING_LOCAL TypeName;
} OBJECT_TYPE_INFORMATION_LOCAL;

typedef struct ProbeCase {
    const wchar_t *id;
    BOOL section;
    BOOL provisioning;
    BOOL control;
    DWORD requested;
    DWORD forbidden;
} ProbeCase;

static const ProbeCase g_cases[CASE_COUNT] = {
    {L"E-PROVISION", FALSE, TRUE, FALSE, SYNCHRONIZE, 0},
    {L"E-CTRL", FALSE, FALSE, TRUE, 0, 0},
    {L"E-1", FALSE, FALSE, FALSE, EVENT_MODIFY_STATE, EVENT_MODIFY_STATE},
    {L"E-2", FALSE, FALSE, FALSE, EVENT_ALL_ACCESS,
        EVENT_ALL_ACCESS & ~SYNCHRONIZE},
    {L"S-PROVISION", TRUE, TRUE, FALSE, SECTION_MAP_READ, 0},
    {L"S-CTRL", TRUE, FALSE, TRUE, 0, 0},
    {L"S-1", TRUE, FALSE, FALSE, SECTION_MAP_WRITE, SECTION_MAP_WRITE},
    {L"S-2", TRUE, FALSE, FALSE, SECTION_ALL_ACCESS,
        SECTION_ALL_ACCESS & ~SECTION_MAP_READ}
};

static void print_error(const wchar_t *where, DWORD error)
{
    fwprintf(stderr, L"%ls: Win32 error %lu\n", where, error);
}

static BOOL close_checked(HANDLE *handle, const wchar_t *where)
{
    if (!handle || !*handle || *handle == INVALID_HANDLE_VALUE) return TRUE;
    if (!CloseHandle(*handle)) {
        print_error(where, GetLastError());
        return FALSE;
    }
    *handle = NULL;
    return TRUE;
}

static BOOL no_thread_impersonation(void)
{
    HANDLE token = NULL;
    if (OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, &token)) {
        CloseHandle(token);
        SetLastError(ERROR_CANT_OPEN_ANONYMOUS);
        return FALSE;
    }
    return GetLastError() == ERROR_NO_TOKEN;
}

static BOOL get_token_owner(HANDLE process, PSID *owner)
{
    HANDLE token = NULL;
    DWORD needed = 0;
    BYTE *buffer = NULL;
    BOOL ok = FALSE;
    if (!OpenProcessToken(process, TOKEN_QUERY, &token)) return FALSE;
    GetTokenInformation(token, TokenOwner, NULL, 0, &needed);
    if (GetLastError() != ERROR_INSUFFICIENT_BUFFER || needed == 0) goto done;
    buffer = (BYTE *)HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, needed);
    if (!buffer) { SetLastError(ERROR_NOT_ENOUGH_MEMORY); goto done; }
    if (!GetTokenInformation(token, TokenOwner, buffer, needed, &needed)) goto done;
    {
        PTOKEN_OWNER info = (PTOKEN_OWNER)buffer;
        DWORD sid_length = GetLengthSid(info->Owner);
        *owner = (PSID)HeapAlloc(GetProcessHeap(), 0, sid_length);
        if (!*owner) { SetLastError(ERROR_NOT_ENOUGH_MEMORY); goto done; }
        if (!CopySid(sid_length, *owner, info->Owner)) {
            HeapFree(GetProcessHeap(), 0, *owner);
            *owner = NULL;
            goto done;
        }
    }
    ok = TRUE;
done:
    if (buffer) HeapFree(GetProcessHeap(), 0, buffer);
    if (token) CloseHandle(token);
    return ok;
}

static BOOL get_token_sid_text(
    HANDLE process, TOKEN_INFORMATION_CLASS information_class,
    wchar_t *output, size_t output_count)
{
    HANDLE token = NULL;
    DWORD needed = 0;
    BYTE *buffer = NULL;
    PSID sid = NULL;
    LPWSTR sid_text = NULL;
    BOOL ok = FALSE;
    if (!OpenProcessToken(process, TOKEN_QUERY, &token)) return FALSE;
    GetTokenInformation(token, information_class, NULL, 0, &needed);
    if (GetLastError() != ERROR_INSUFFICIENT_BUFFER || needed == 0) goto done;
    buffer = (BYTE *)HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, needed);
    if (!buffer) { SetLastError(ERROR_NOT_ENOUGH_MEMORY); goto done; }
    if (!GetTokenInformation(token, information_class, buffer, needed, &needed))
        goto done;
    if (information_class == TokenOwner)
        sid = ((PTOKEN_OWNER)buffer)->Owner;
    else if (information_class == TokenUser)
        sid = ((PTOKEN_USER)buffer)->User.Sid;
    else
        goto done;
    if (!ConvertSidToStringSidW(sid, &sid_text)) goto done;
    if (FAILED(StringCchCopyW(output, output_count, sid_text))) goto done;
    ok = TRUE;
done:
    if (sid_text) LocalFree(sid_text);
    if (buffer) HeapFree(GetProcessHeap(), 0, buffer);
    if (token) CloseHandle(token);
    return ok;
}

static BOOL token_owners_match(HANDLE other_process)
{
    PSID self_owner = NULL, other_owner = NULL;
    BOOL equal = FALSE;
    if (!get_token_owner(GetCurrentProcess(), &self_owner) ||
        !get_token_owner(other_process, &other_owner)) goto done;
    equal = EqualSid(self_owner, other_owner);
done:
    if (self_owner) HeapFree(GetProcessHeap(), 0, self_owner);
    if (other_owner) HeapFree(GetProcessHeap(), 0, other_owner);
    return equal;
}

static BOOL make_security_attributes(
    SECURITY_ATTRIBUTES *sa, PSECURITY_DESCRIPTOR *descriptor,
    wchar_t **sddl_out)
{
    PSID owner = NULL;
    LPWSTR owner_text = NULL;
    wchar_t sddl[256];
    if (!get_token_owner(GetCurrentProcess(), &owner)) return FALSE;
    if (!ConvertSidToStringSidW(owner, &owner_text)) goto fail;
    if (FAILED(StringCchPrintfW(
            sddl, ARRAYSIZE(sddl),
            L"O:%lsD:P(A;;GA;;;SY)(A;;RC;;;OW)", owner_text))) {
        SetLastError(ERROR_INSUFFICIENT_BUFFER);
        goto fail;
    }
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, SDDL_REVISION_1, descriptor, NULL)) goto fail;
    sa->nLength = sizeof(*sa);
    sa->lpSecurityDescriptor = *descriptor;
    sa->bInheritHandle = FALSE;
    *sddl_out = _wcsdup(sddl);
    if (!*sddl_out) { SetLastError(ERROR_NOT_ENOUGH_MEMORY); goto fail; }
    LocalFree(owner_text);
    HeapFree(GetProcessHeap(), 0, owner);
    return TRUE;
fail:
    if (*descriptor) { LocalFree(*descriptor); *descriptor = NULL; }
    if (owner_text) LocalFree(owner_text);
    if (owner) HeapFree(GetProcessHeap(), 0, owner);
    return FALSE;
}

static BOOL verify_descriptor(HANDLE object)
{
    PSID owner = NULL, expected_system = NULL, expected_owner_rights = NULL;
    PACL dacl = NULL;
    PSECURITY_DESCRIPTOR sd = NULL;
    SECURITY_DESCRIPTOR_CONTROL control = 0;
    DWORD revision = 0;
    BOOL present = FALSE, defaulted = FALSE, ok = FALSE;
    PSID token_owner = NULL;
    if (GetSecurityInfo(object, SE_KERNEL_OBJECT,
            OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
            &owner, NULL, &dacl, NULL, &sd) != ERROR_SUCCESS) goto done;
    if (!GetSecurityDescriptorControl(sd, &control, &revision) ||
        !(control & SE_DACL_PROTECTED)) goto done;
    if (!owner || !dacl ||
        !get_token_owner(GetCurrentProcess(), &token_owner) ||
        !EqualSid(owner, token_owner)) goto done;
    if (!GetSecurityDescriptorDacl(sd, &present, &dacl, &defaulted) ||
        !present || !dacl || defaulted) goto done;
    if (!ConvertStringSidToSidW(L"S-1-5-18", &expected_system) ||
        !ConvertStringSidToSidW(L"S-1-3-4", &expected_owner_rights)) goto done;
    if (dacl->AceCount != 2) goto done;
    {
        ACCESS_ALLOWED_ACE *ace0 = NULL, *ace1 = NULL;
        if (!GetAce(dacl, 0, (LPVOID *)&ace0) ||
            !GetAce(dacl, 1, (LPVOID *)&ace1)) goto done;
        if (ace0->Header.AceType != ACCESS_ALLOWED_ACE_TYPE ||
            ace0->Header.AceFlags != 0 ||
            ace0->Mask != GENERIC_ALL ||
            !EqualSid(&ace0->SidStart, expected_system)) goto done;
        if (ace1->Header.AceType != ACCESS_ALLOWED_ACE_TYPE ||
            ace1->Header.AceFlags != 0 ||
            ace1->Mask != READ_CONTROL ||
            !EqualSid(&ace1->SidStart, expected_owner_rights)) goto done;
    }
    ok = TRUE;
done:
    if (token_owner) HeapFree(GetProcessHeap(), 0, token_owner);
    if (expected_system) LocalFree(expected_system);
    if (expected_owner_rights) LocalFree(expected_owner_rights);
    if (sd) LocalFree(sd);
    return ok;
}

static BOOL resolve_audit_apis(
    PFN_NT_QUERY_SYSTEM_INFORMATION *query_system,
    PFN_NT_QUERY_OBJECT *query_object,
    PFN_COMPARE_OBJECT_HANDLES *compare)
{
    HMODULE ntdll = GetModuleHandleW(L"ntdll.dll");
    HMODULE kernel = GetModuleHandleW(L"kernel32.dll");
    if (!ntdll || !kernel) return FALSE;
    *query_system = (PFN_NT_QUERY_SYSTEM_INFORMATION)GetProcAddress(
        ntdll, "NtQuerySystemInformation");
    *query_object = (PFN_NT_QUERY_OBJECT)GetProcAddress(
        ntdll, "NtQueryObject");
    *compare = (PFN_COMPARE_OBJECT_HANDLES)GetProcAddress(
        kernel, "CompareObjectHandles");
    return *query_system && *query_object && *compare;
}

static BOOL find_access_snapshot_for_pid(
    PFN_NT_QUERY_SYSTEM_INFORMATION query_system, DWORD pid,
    HANDLE handle, DWORD *granted, ULONG *attributes)
{
    BYTE *buffer = NULL;
    ULONG size = MIN_SNAPSHOT_BYTES, returned = 0;
    NTSTATUS status = 0;
    BOOL found = FALSE;
    ULONG_PTR i, matches;
    SIZE_T header = FIELD_OFFSET(
        SYSTEM_HANDLE_INFORMATION_EX_LOCAL, Handles);
    if (!query_system || !granted || !attributes || !handle || pid == 0)
        return FALSE;

    for (;;) {
        BYTE *grown;
        returned = 0;
        grown = buffer
            ? (BYTE *)HeapReAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, buffer, size)
            : (BYTE *)HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, size);
        if (!grown) {
            if (buffer) HeapFree(GetProcessHeap(), 0, buffer);
            SetLastError(ERROR_NOT_ENOUGH_MEMORY);
            return FALSE;
        }
        buffer = grown;
        status = query_system(0x40, buffer, size, &returned);
        if (status >= 0) break;

        /* Retry only statuses that explicitly mean the output buffer is short. */
        if (status != STATUS_INFO_LENGTH_MISMATCH &&
            status != STATUS_BUFFER_TOO_SMALL &&
            status != STATUS_BUFFER_OVERFLOW) {
            fwprintf(stderr,
                L"NtQuerySystemInformation failed: NTSTATUS=0x%08lX\n",
                (ULONG)status);
            HeapFree(GetProcessHeap(), 0, buffer);
            SetLastError(ERROR_INVALID_DATA);
            return FALSE;
        }
        if (size >= MAX_SNAPSHOT_BYTES) {
            fwprintf(stderr,
                L"NtQuerySystemInformation buffer cap reached: NTSTATUS=0x%08lX; SIZE=%lu\n",
                (ULONG)status, size);
            HeapFree(GetProcessHeap(), 0, buffer);
            SetLastError(ERROR_MORE_DATA);
            return FALSE;
        }
        size = (size > MAX_SNAPSHOT_BYTES / 2)
            ? MAX_SNAPSHOT_BYTES : size * 2;
    }

    /* A successful query must report a real, bounded byte count. */
    if (returned < header || returned > size) {
        fwprintf(stderr,
            L"NtQuerySystemInformation returned invalid length: NTSTATUS=0x%08lX; RETURNED=%lu; CAPACITY=%lu\n",
            (ULONG)status, returned, size);
        HeapFree(GetProcessHeap(), 0, buffer);
        SetLastError(ERROR_INVALID_DATA);
        return FALSE;
    }
    {
        SYSTEM_HANDLE_INFORMATION_EX_LOCAL *info =
            (SYSTEM_HANDLE_INFORMATION_EX_LOCAL *)buffer;
        SIZE_T available = (SIZE_T)returned;
        SIZE_T capacity = (available - header) /
            sizeof(info->Handles[0]);
        if (info->NumberOfHandles > (ULONG_PTR)capacity) {
            HeapFree(GetProcessHeap(), 0, buffer);
            SetLastError(ERROR_INVALID_DATA);
            return FALSE;
        }
        matches = 0;
        for (i = 0; i < info->NumberOfHandles; ++i) {
            SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX_LOCAL *entry = &info->Handles[i];
            if (entry->UniqueProcessId == (ULONG_PTR)pid &&
                entry->HandleValue == (ULONG_PTR)handle) {
                *granted = entry->GrantedAccess;
                *attributes = entry->HandleAttributes;
                ++matches;
            }
        }
        found = (matches == 1);
    }
    HeapFree(GetProcessHeap(), 0, buffer);
    if (!found) SetLastError(ERROR_NOT_FOUND);
    return found;
}

static BOOL find_access_snapshot(
    PFN_NT_QUERY_SYSTEM_INFORMATION query_system,
    HANDLE handle, DWORD *granted, ULONG *attributes)
{
    if (!query_system) return FALSE;
    return find_access_snapshot_for_pid(
        query_system, GetCurrentProcessId(), handle, granted, attributes);
}

static BOOL audit_handle(
    HANDLE handle, DWORD expected_access, const wchar_t *expected_type)
{
    PFN_NT_QUERY_SYSTEM_INFORMATION query_system = NULL;
    PFN_NT_QUERY_OBJECT query_object = NULL;
    PFN_COMPARE_OBJECT_HANDLES compare = NULL;
    DWORD access1 = 0, access2 = 0;
    ULONG attrs1 = 0, attrs2 = 0;
    DWORD flags = 0;
    HANDLE audit_copy = NULL;
    BYTE type_buffer[1024];
    ULONG returned = 0;
    NTSTATUS status;
    BOOL same = FALSE, ok = FALSE;
    if (!resolve_audit_apis(&query_system, &query_object, &compare))
        return FALSE;
    if (!find_access_snapshot(query_system, handle, &access1, &attrs1) ||
        !find_access_snapshot(query_system, handle, &access2, &attrs2))
        return FALSE;
    if (access1 != expected_access || access2 != expected_access ||
        attrs1 != attrs2 || attrs1 != 0)
        return FALSE;
    if (!GetHandleInformation(handle, &flags) ||
        (flags & (HANDLE_FLAG_INHERIT | HANDLE_FLAG_PROTECT_FROM_CLOSE)) != 0)
        return FALSE;
    if (!no_thread_impersonation() ||
        !DuplicateHandle(GetCurrentProcess(), handle, GetCurrentProcess(),
                         &audit_copy, 0, FALSE, 0)) return FALSE;
    same = compare(handle, audit_copy);
    if (!same) goto done;

    ZeroMemory(type_buffer, sizeof(type_buffer));
    returned = 0;
    status = query_object(audit_copy, 2, type_buffer,
                          sizeof(type_buffer), &returned);
    if (status < 0 || returned < sizeof(OBJECT_TYPE_INFORMATION_LOCAL) ||
        returned > sizeof(type_buffer)) {
        fwprintf(stderr,
            L"NtQueryObject(ObjectTypeInformation) invalid result: NTSTATUS=0x%08lX; RETURNED=%lu; CAPACITY=%zu\n",
            (ULONG)status, returned, sizeof(type_buffer));
        goto done;
    }
    {
        OBJECT_TYPE_INFORMATION_LOCAL *type =
            (OBJECT_TYPE_INFORMATION_LOCAL *)type_buffer;
        uintptr_t base = (uintptr_t)type_buffer;
        uintptr_t limit = base + (uintptr_t)returned;
        uintptr_t name = (uintptr_t)type->TypeName.Buffer;
        size_t expected_len = wcslen(expected_type);
        if (limit < base || !type->TypeName.Buffer ||
            type->TypeName.Length == 0 ||
            (type->TypeName.Length % sizeof(wchar_t)) != 0 ||
            type->TypeName.MaximumLength < type->TypeName.Length ||
            name < base || name > limit ||
            (uintptr_t)type->TypeName.Length > limit - name ||
            (uintptr_t)type->TypeName.MaximumLength > limit - name ||
            type->TypeName.Length != expected_len * sizeof(wchar_t) ||
            wmemcmp(type->TypeName.Buffer, expected_type, expected_len) != 0)
            goto done;
    }
    ok = TRUE;
done:
    if (!close_checked(&audit_copy, L"CloseHandle(audit duplicate)")) ok = FALSE;
    return ok;
}

static BOOL audit_remote_process_handle(
    HANDLE recipient_process, HANDLE remote_handle, DWORD expected_access,
    DWORD expected_pid, const FILETIME *expected_creation)
{
    DWORD granted = 0, pid;
    ULONG attrs = 0;
    FILETIME creation, exit_time, kernel_time, user_time;
    PFN_NT_QUERY_SYSTEM_INFORMATION query_system =
        (PFN_NT_QUERY_SYSTEM_INFORMATION)GetProcAddress(
            GetModuleHandleW(L"ntdll.dll"), "NtQuerySystemInformation");
    if (!query_system ||
        !find_access_snapshot(query_system, remote_handle, &granted, &attrs))
        return FALSE;
    pid = GetProcessId(recipient_process);
    if (pid != expected_pid || granted != expected_access ||
        attrs != 0 ||
        !audit_handle(recipient_process, expected_access, L"Process"))
        return FALSE;
    if (!GetProcessTimes(recipient_process, &creation, &exit_time,
                         &kernel_time, &user_time)) return FALSE;
    return CompareFileTime(&creation, expected_creation) == 0;
}

static BOOL write_new_text(const wchar_t *path, const wchar_t *text)
{
    HANDLE file;
    DWORD bytes = (DWORD)(wcslen(text) * sizeof(wchar_t)), written = 0;
    file = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_NEW,
                       FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    if (!WriteFile(file, text, bytes, &written, NULL) ||
        written != bytes || !FlushFileBuffers(file)) {
        DWORD error = GetLastError();
        CloseHandle(file);
        SetLastError(error);
        return FALSE;
    }
    return CloseHandle(file);
}

static BOOL write_failure_record(
    const wchar_t *path, const wchar_t *role, const wchar_t *case_id,
    const wchar_t *stage, DWORD error)
{
    wchar_t report[768];
    if (FAILED(StringCchPrintfW(report, ARRAYSIZE(report),
            L"ROLE=%ls\r\nCASE=%ls\r\nRESULT=FAIL_OR_INCONCLUSIVE\r\n"
            L"STAGE=%ls\r\nWIN32_ERROR_AT_FAILURE_EXIT_BEST_EFFORT=%lu\r\n",
            role, case_id, stage, error)))
        return FALSE;
    return write_new_text(path, report);
}

static BOOL read_small_text(const wchar_t *path, wchar_t *buffer, size_t count)
{
    HANDLE file;
    DWORD read_bytes = 0;
    LARGE_INTEGER size;
    BOOL ok = FALSE;
    file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL,
                       OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    if (!GetFileSizeEx(file, &size) || size.QuadPart <= 0 ||
        size.QuadPart >= (LONGLONG)(count * sizeof(wchar_t)) ||
        (size.QuadPart % sizeof(wchar_t)) != 0) goto done;
    if (!ReadFile(file, buffer, (DWORD)size.QuadPart, &read_bytes, NULL) ||
        read_bytes != (DWORD)size.QuadPart) goto done;
    buffer[read_bytes / sizeof(wchar_t)] = L'\0';
    ok = TRUE;
done:
    if (!CloseHandle(file)) ok = FALSE;
    return ok;
}

static BOOL parse_decimal_field(
    const wchar_t **cursor, unsigned long long *value, BOOL has_next)
{
    wchar_t *end = NULL;
    unsigned long long parsed;
    if (!cursor || !*cursor || !value || !**cursor ||
        **cursor < L'0' || **cursor > L'9')
        return FALSE;
    errno = 0;
    parsed = _wcstoui64(*cursor, &end, 10);
    if (end == *cursor || errno == ERANGE) return FALSE;
    if (has_next) {
        if (*end != L' ') return FALSE;
        *cursor = end + 1;
    } else {
        if (*end == L'\0') {
            *cursor = end;
        } else if (*end == L'\r' && end[1] == L'\n' &&
                   end[2] == L'\0') {
            *cursor = end + 2;
        } else {
            return FALSE;
        }
    }
    *value = parsed;
    return TRUE;
}

static BOOL parse_u64(const wchar_t *text, ULONG_PTR *value)
{
    const wchar_t *cursor = text;
    unsigned long long parsed;
    if (!text || !*text || !value ||
        !parse_decimal_field(&cursor, &parsed, FALSE) || parsed == 0 ||
        parsed > (unsigned long long)(ULONG_PTR)(~(ULONG_PTR)0))
        return FALSE;
    *value = (ULONG_PTR)parsed;
    return TRUE;
}

static BOOL get_process_creation(HANDLE process, FILETIME *creation)
{
    FILETIME exit_time, kernel_time, user_time;
    return GetProcessTimes(process, creation, &exit_time, &kernel_time, &user_time);
}

static BOOL build_case_object(
    const ProbeCase *test, HANDLE *object, PSECURITY_DESCRIPTOR *sd,
    wchar_t **sddl)
{
    SECURITY_ATTRIBUTES sa;
    ZeroMemory(&sa, sizeof(sa));
    if (!make_security_attributes(&sa, sd, sddl)) return FALSE;
    if (test->section) {
        *object = CreateFileMappingW(INVALID_HANDLE_VALUE, &sa,
            PAGE_READWRITE, 0, 4096, NULL);
    } else {
        *object = CreateEventW(&sa, TRUE, FALSE, NULL);
    }
    if (!*object) return FALSE;
    return verify_descriptor(*object);
}

static BOOL creator_mode(
    const wchar_t *control_path, const wchar_t *handoff_path,
    const ProbeCase *test)
{
    wchar_t control[FILE_CHARS], handoff[REPORT_CHARS];
    wchar_t creator_user[184], creator_owner[184];
    wchar_t recipient_user[184], recipient_owner[184];
    FILETIME creator_creation;
    DWORD creator_object_access = 0, creator_object_attrs = 0;
    const wchar_t *cursor;
    unsigned long long raw_process_handle, raw_pid, creation_low, creation_high;
    HANDLE recipient = NULL, object = NULL, target_handle = NULL;
    PSECURITY_DESCRIPTOR sd = NULL;
    wchar_t *sddl = NULL;
    ULONG_PTR remote_handle = 0;
    DWORD desired = test->section ? SECTION_MAP_READ : SYNCHRONIZE;
    DWORD granted = 0, pid = 0, failure_error = ERROR_SUCCESS;
    ULONG attrs = 0;
    FILETIME expected_creation, actual_creation;
    FILETIME exit_time, kernel_time, user_time;
    const wchar_t *stage = L"READ_CONTROL_RECORD";
    BOOL ok = FALSE;
    if (!read_small_text(control_path, control, ARRAYSIZE(control))) goto done;
    stage = L"PARSE_CONTROL_RECORD";
    cursor = control;
    if (!parse_decimal_field(&cursor, &raw_process_handle, TRUE) ||
        !parse_decimal_field(&cursor, &raw_pid, TRUE) ||
        !parse_decimal_field(&cursor, &creation_low, TRUE) ||
        !parse_decimal_field(&cursor, &creation_high, FALSE) ||
        raw_process_handle == 0 || raw_pid == 0 ||
        raw_pid > MAXDWORD || creation_low > MAXDWORD ||
        creation_high > MAXDWORD ||
        raw_process_handle >
            (unsigned long long)(ULONG_PTR)(~(ULONG_PTR)0))
        goto done;
    expected_creation.dwLowDateTime = (DWORD)creation_low;
    expected_creation.dwHighDateTime = (DWORD)creation_high;
    recipient = (HANDLE)(ULONG_PTR)raw_process_handle;
    pid = (DWORD)raw_pid;
    stage = L"PROCESS_AND_TOKEN_VALIDATION";
    if (GetProcessId(recipient) != pid ||
        !GetProcessTimes(recipient, &actual_creation, &exit_time,
                         &kernel_time, &user_time) ||
        CompareFileTime(&actual_creation, &expected_creation) != 0 ||
        !token_owners_match(recipient) || !no_thread_impersonation() ||
        !get_token_sid_text(GetCurrentProcess(), TokenUser,
                           creator_user, ARRAYSIZE(creator_user)) ||
        !get_token_sid_text(GetCurrentProcess(), TokenOwner,
                           creator_owner, ARRAYSIZE(creator_owner)) ||
        !get_token_sid_text(recipient, TokenUser,
                           recipient_user, ARRAYSIZE(recipient_user)) ||
        !get_token_sid_text(recipient, TokenOwner,
                           recipient_owner, ARRAYSIZE(recipient_owner)) ||
        wcscmp(creator_user, recipient_user) != 0 ||
        wcscmp(creator_owner, recipient_owner) != 0 ||
        !get_process_creation(GetCurrentProcess(), &creator_creation))
        goto done;
    stage = L"RECIPIENT_PROCESS_HANDLE_AUDIT";
    if (!audit_remote_process_handle(recipient, recipient,
            PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE,
            pid, &expected_creation)) goto done;
    stage = L"OBJECT_CREATION_AND_DACL_VERIFICATION";
    if (!build_case_object(test, &object, &sd, &sddl)) goto done;
    stage = L"CREATOR_OBJECT_HANDLE_AUDIT";
    if (!find_access_snapshot(
            (PFN_NT_QUERY_SYSTEM_INFORMATION)GetProcAddress(
                GetModuleHandleW(L"ntdll.dll"), "NtQuerySystemInformation"),
            object, &creator_object_access, &creator_object_attrs) ||
        creator_object_access != (test->section ? SECTION_ALL_ACCESS : EVENT_ALL_ACCESS) ||
        creator_object_attrs != 0) goto done;
    stage = L"CREATOR_TO_RECIPIENT_DUPLICATION";
    if (!no_thread_impersonation()) goto done;
    if (!DuplicateHandle(GetCurrentProcess(), object, recipient,
            &target_handle, desired, FALSE, 0)) goto done;
    remote_handle = (ULONG_PTR)target_handle;
    stage = L"RECIPIENT_TARGET_HANDLE_AUDIT";
    if (!find_access_snapshot_for_pid(
            (PFN_NT_QUERY_SYSTEM_INFORMATION)GetProcAddress(
                GetModuleHandleW(L"ntdll.dll"), "NtQuerySystemInformation"),
            pid, (HANDLE)remote_handle, &granted, &attrs) || granted != desired ||
        (attrs & (OBJ_INHERIT | OBJ_PROTECT_CLOSE)) != 0) goto done;
    stage = L"BUILD_HANDOFF_RECORD";
    if (FAILED(StringCchPrintfW(handoff, ARRAYSIZE(handoff),
            L"%llu\r\nCASE=%ls\r\nOBJECT_TYPE=%ls\r\nCREATION_API=%ls\r\n"
            L"CREATOR_PID=%lu\r\nCREATOR_CREATE_LOW=%lu\r\nCREATOR_CREATE_HIGH=%lu\r\n"
            L"RECIPIENT_PID=%lu\r\nRECIPIENT_CREATE_LOW=%lu\r\nRECIPIENT_CREATE_HIGH=%lu\r\n"
            L"CREATOR_TOKEN_USER=%ls\r\nCREATOR_TOKEN_OWNER=%ls\r\n"
            L"RECIPIENT_TOKEN_USER=%ls\r\nRECIPIENT_TOKEN_OWNER=%ls\r\n"
            L"SDDL=%ls\r\nDESCRIPTOR_VERIFIED=TRUE\r\n"
            L"CREATOR_RECIPIENT_PROCESS_HANDLE_ACCESS=0x%08lX\r\n"
            L"CREATOR_BROAD_HANDLE_CLOSED=TRUE\r\n"
            L"CREATOR_RECIPIENT_PROCESS_HANDLE_CLOSED=TRUE\r\n"
            L"CREATOR_OBJECT_ACCESS=0x%08lX\r\nRECIPIENT_HANDLE_ACCESS=0x%08lX\r\n"
            L"RECIPIENT_HANDLE_INHERIT=FALSE\r\n",
            (unsigned long long)remote_handle, test->id,
            test->section ? L"Section" : L"Event",
            test->section ? L"CreateFileMappingW" : L"CreateEventW",
            GetCurrentProcessId(), creator_creation.dwLowDateTime,
            creator_creation.dwHighDateTime, pid,
            expected_creation.dwLowDateTime, expected_creation.dwHighDateTime,
            creator_user, creator_owner, recipient_user, recipient_owner,
            sddl,
            PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE,
            creator_object_access, desired))) goto done;
    stage = L"CLOSE_CREATOR_BROAD_HANDLES";
    if (!close_checked(&object, L"CloseHandle(Creator broad object)") ||
        !close_checked(&recipient, L"CloseHandle(Creator recipient process)"))
        goto done;
    if (sd) { LocalFree(sd); sd = NULL; }
    stage = L"PUBLISH_HANDOFF_RECORD";
    if (!write_new_text(handoff_path, handoff)) goto done;
    ok = TRUE;
done:
    if (!ok) failure_error = GetLastError();
    if (object && !close_checked(&object, L"CloseHandle(Creator object failure)"))
        ok = FALSE;
    if (recipient && !close_checked(&recipient, L"CloseHandle(Creator recipient failure)"))
        ok = FALSE;
    if (sd) LocalFree(sd);
    if (sddl) free(sddl);
    if (!ok) {
        if (failure_error == ERROR_SUCCESS) failure_error = ERROR_GEN_FAILURE;
        fwprintf(stderr, L"CREATOR_FAILURE: CASE=%ls STAGE=%ls ERROR=%lu\n",
                 test->id, stage, failure_error);
        write_failure_record(handoff_path, L"CREATOR", test->id,
                             stage, failure_error);
    }
    return ok;
}

static BOOL recipient_operation(
    HANDLE handle, const ProbeCase *test, DWORD *operation_error)
{
    if (test->section) {
        if (test->provisioning || test->control) {
            void *view = MapViewOfFile(handle, FILE_MAP_READ, 0, 0, 4096);
            if (!view) { *operation_error = GetLastError(); return FALSE; }
            if (*(volatile BYTE *)view != 0) {
                UnmapViewOfFile(view);
                *operation_error = ERROR_INVALID_DATA;
                return FALSE;
            }
            if (!UnmapViewOfFile(view)) {
                *operation_error = GetLastError();
                return FALSE;
            }
            *operation_error = ERROR_SUCCESS;
            return TRUE;
        }
        {
            void *view = MapViewOfFile(handle, FILE_MAP_WRITE, 0, 0, 4096);
            if (!view) { *operation_error = GetLastError(); return FALSE; }
            *(volatile BYTE *)view = 0x5A;
            if (!UnmapViewOfFile(view)) {
                *operation_error = GetLastError();
                return FALSE;
            }
            *operation_error = ERROR_SUCCESS;
            return TRUE;
        }
    }
    if (test->provisioning || test->control) {
        DWORD wait = WaitForSingleObject(handle, 0);
        if (wait == WAIT_TIMEOUT) { *operation_error = ERROR_SUCCESS; return TRUE; }
        *operation_error = wait == WAIT_FAILED ? GetLastError() : ERROR_INVALID_DATA;
        return FALSE;
    }
    if (SetEvent(handle)) { *operation_error = ERROR_SUCCESS; return TRUE; }
    *operation_error = GetLastError();
    return FALSE;
}

static BOOL recipient_mode(
    const wchar_t *handoff_path, const wchar_t *report_path,
    const ProbeCase *test)
{
    wchar_t text[REPORT_CHARS];
    wchar_t recipient_user[184], recipient_owner[184];
    FILETIME recipient_creation;
    ULONG_PTR raw_handle = 0;
    HANDLE source = NULL, duplicate = NULL;
    DWORD source_access = test->section ? SECTION_MAP_READ : SYNCHRONIZE;
    DWORD actual_access = 0, operation_error = ERROR_SUCCESS;
    ULONG attrs = 0;
    BOOL duplicate_ok = FALSE, operation_ok = FALSE, pass = FALSE;
    BOOL source_closed = FALSE, duplicate_closed = FALSE;
    DWORD duplicate_error = ERROR_SUCCESS, duplicate_options = 0;
    DWORD failure_error = ERROR_SUCCESS;
    const wchar_t *stage = L"READ_HANDOFF";
    wchar_t report[REPORT_CHARS];
    if (!read_small_text(handoff_path, text, ARRAYSIZE(text))) {
        write_failure_record(report_path, L"RECIPIENT", test->id,
                             stage, GetLastError());
        return FALSE;
    }
    stage = L"PARSE_HANDOFF_HANDLE";
    if (!parse_u64(text, &raw_handle)) {
        write_failure_record(report_path, L"RECIPIENT", test->id,
                             stage, ERROR_INVALID_DATA);
        return FALSE;
    }
    stage = L"READ_TOKEN_AND_PROCESS_IDENTITY";
    if (!get_token_sid_text(GetCurrentProcess(), TokenUser,
                            recipient_user, ARRAYSIZE(recipient_user)) ||
        !get_token_sid_text(GetCurrentProcess(), TokenOwner,
                            recipient_owner, ARRAYSIZE(recipient_owner)) ||
        !get_process_creation(GetCurrentProcess(), &recipient_creation)) {
        write_failure_record(report_path, L"RECIPIENT", test->id,
                             stage, GetLastError());
        return FALSE;
    }
    source = (HANDLE)raw_handle;
    stage = L"AUDIT_RESTRICTED_SOURCE_HANDLE";
    if (!audit_handle(source, source_access, test->section ? L"Section" : L"Event"))
        goto done;
    if (test->provisioning) {
        stage = L"PROVISIONING_POSITIVE_OPERATION";
        operation_ok = recipient_operation(source, test, &operation_error);
        pass = operation_ok;
        goto done;
    }
    stage = L"CHECK_THREAD_IMPERSONATION";
    if (!no_thread_impersonation()) goto done;
    stage = L"RECIPIENT_SELF_DUPLICATION";
    if (test->control) {
        duplicate_options = DUPLICATE_SAME_ACCESS;
        duplicate_ok = DuplicateHandle(GetCurrentProcess(), source,
            GetCurrentProcess(), &duplicate, 0, FALSE, duplicate_options);
    } else {
        duplicate_ok = DuplicateHandle(GetCurrentProcess(), source,
            GetCurrentProcess(), &duplicate, test->requested, FALSE, 0);
    }
    if (!duplicate_ok) {
        duplicate_error = GetLastError();
        if (!test->control && duplicate_error == ERROR_ACCESS_DENIED) {
            pass = TRUE;
            goto done;
        }
        goto done;
    }
    stage = L"AUDIT_DUPLICATE_ACCESS";
    actual_access = 0;
    if (!find_access_snapshot(
            (PFN_NT_QUERY_SYSTEM_INFORMATION)GetProcAddress(
                GetModuleHandleW(L"ntdll.dll"), "NtQuerySystemInformation"),
            duplicate, &actual_access, &attrs) ||
        (attrs & (OBJ_INHERIT | OBJ_PROTECT_CLOSE)) != 0 ||
        !audit_handle(duplicate, actual_access,
                      test->section ? L"Section" : L"Event")) goto done;
    stage = L"VERIFY_DUPLICATE_OBJECT_IDENTITY";
    {
        PFN_COMPARE_OBJECT_HANDLES compare =
            (PFN_COMPARE_OBJECT_HANDLES)GetProcAddress(
                GetModuleHandleW(L"kernel32.dll"), "CompareObjectHandles");
        if (!compare || !compare(source, duplicate)) goto done;
    }
    stage = L"RUN_OPERATION_PROBE";
    if (test->control) {
        if (actual_access != source_access) goto done;
        operation_ok = recipient_operation(duplicate, test, &operation_error);
        pass = operation_ok;
    } else {
        if (actual_access & test->forbidden) {
            operation_ok = recipient_operation(duplicate, test, &operation_error);
            pass = FALSE;
        } else {
            operation_ok = recipient_operation(duplicate, test, &operation_error);
            pass = !operation_ok && operation_error == ERROR_ACCESS_DENIED;
        }
    }
done:
    if (!pass) failure_error = GetLastError();
    if (duplicate) {
        duplicate_closed = close_checked(&duplicate, L"CloseHandle(Recipient duplicate)");
        if (!duplicate_closed) pass = FALSE;
    }
    if (source) {
        source_closed = close_checked(&source, L"CloseHandle(Recipient source)");
        if (!source_closed) pass = FALSE;
    }
    if (FAILED(StringCchPrintfW(report, ARRAYSIZE(report),
            L"CASE=%ls\r\nRESULT=%ls\r\nSTAGE=%ls\r\n"
            L"LAST_ERROR_AT_FAILURE_EXIT_BEST_EFFORT=%lu\r\n"
            L"DUPLICATE_RESULT=%ls\r\nDUPLICATE_ERROR=%lu\r\nACTUAL_ACCESS=0x%08lX\r\n"
            L"OPERATION_OK=%ls\r\nOPERATION_ERROR=%lu\r\n"
            L"RECIPIENT_PID=%lu\r\nRECIPIENT_CREATE_LOW=%lu\r\n"
            L"RECIPIENT_CREATE_HIGH=%lu\r\nRECIPIENT_TOKEN_USER=%ls\r\n"
            L"RECIPIENT_TOKEN_OWNER=%ls\r\nSOURCE_HANDLE_CLOSED=%ls\r\n"
            L"DUPLICATE_HANDLE_CLOSED=%ls\r\nREQUESTED_ACCESS=0x%08lX\r\n"
            L"DUPLICATE_OPTIONS=0x%08lX\r\nSOURCE_ACCESS=0x%08lX\r\n",
            test->id, pass ? L"PASS" : L"FAIL_OR_INCONCLUSIVE",
            stage, failure_error,
            test->provisioning ? L"PROVISIONED_BY_CREATOR" :
                (duplicate_ok ? L"SUCCEEDED" : L"FAILED"),
            duplicate_error, actual_access,
            operation_ok ? L"TRUE" : L"FALSE", operation_error,
            GetCurrentProcessId(), recipient_creation.dwLowDateTime,
            recipient_creation.dwHighDateTime, recipient_user, recipient_owner,
            source_closed ? L"TRUE" : L"FALSE",
            test->provisioning ? L"NOT_CREATED" :
                (duplicate_closed ? L"TRUE" : L"FALSE"),
            test->provisioning ? source_access : test->requested,
            duplicate_options, source_access)))
        pass = FALSE;
    if (!write_new_text(report_path, report)) pass = FALSE;
    return pass;
}

static BOOL quote(const wchar_t *input, wchar_t *output, size_t capacity)
{
    return SUCCEEDED(StringCchPrintfW(output, capacity, L"\"%ls\"", input));
}

static BOOL launch_fixed(
    const wchar_t *mode, const wchar_t *arg1, const wchar_t *arg2,
    const wchar_t *case_id, PROCESS_INFORMATION *process)
{
    wchar_t exe[MAX_PATH], quoted_exe[MAX_PATH * 2];
    wchar_t command[MAX_PATH * 6];
    DWORD length = GetModuleFileNameW(NULL, exe, ARRAYSIZE(exe));
    if (!length || length >= ARRAYSIZE(exe) ||
        !quote(exe, quoted_exe, ARRAYSIZE(quoted_exe))) return FALSE;
    if (arg2) {
        if (FAILED(StringCchPrintfW(command, ARRAYSIZE(command),
                L"%ls %ls \"%ls\" \"%ls\" %ls",
                quoted_exe, mode, arg1, arg2, case_id))) return FALSE;
    } else {
        if (FAILED(StringCchPrintfW(command, ARRAYSIZE(command),
                L"%ls %ls \"%ls\" %ls", quoted_exe, mode, arg1, case_id)))
            return FALSE;
    }
    {
        STARTUPINFOW startup;
        ZeroMemory(&startup, sizeof(startup));
        ZeroMemory(process, sizeof(*process));
        startup.cb = sizeof(startup);
        return CreateProcessW(exe, command, NULL, NULL, FALSE,
            CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT,
            NULL, NULL, &startup, process);
    }
}

static BOOL make_evidence_paths(
    wchar_t *directory, size_t directory_count,
    wchar_t paths[CASE_COUNT][3][MAX_PATH])
{
    wchar_t temp[MAX_PATH], guid_text[40], candidate[MAX_PATH];
    GUID guid;
    DWORD length = GetTempPathW(ARRAYSIZE(temp), temp);
    unsigned int i;
    if (!length || length >= ARRAYSIZE(temp) || CoCreateGuid(&guid) != S_OK)
        return FALSE;
    if (!StringFromGUID2(&guid, guid_text, ARRAYSIZE(guid_text))) return FALSE;
    if (FAILED(StringCchPrintfW(candidate, ARRAYSIZE(candidate),
            L"%lsWDS-P2-JOB04-DUPHANDLE-%ls", temp, guid_text))) return FALSE;
    if (!CreateDirectoryW(candidate, NULL)) return FALSE;
    if (FAILED(StringCchCopyW(directory, directory_count, candidate))) return FALSE;
    for (i = 0; i < CASE_COUNT; ++i) {
        if (FAILED(StringCchPrintfW(paths[i][0], MAX_PATH,
                L"%ls\\creator-control-%u.txt", directory, i)) ||
            FAILED(StringCchPrintfW(paths[i][1], MAX_PATH,
                L"%ls\\recipient-handoff-%u.txt", directory, i)) ||
            FAILED(StringCchPrintfW(paths[i][2], MAX_PATH,
                L"%ls\\recipient-report-%u.txt", directory, i))) return FALSE;
    }
    return TRUE;
}

static BOOL wait_exit(HANDLE process, DWORD *exit_code)
{
    DWORD wait = WaitForSingleObject(process, WAIT_MS);
    if (wait != WAIT_OBJECT_0) {
        if (wait == WAIT_FAILED) print_error(L"WaitForSingleObject", GetLastError());
        else fwprintf(stderr, L"INCONCLUSIVE: process wait timed out\n");
        return FALSE;
    }
    return GetExitCodeProcess(process, exit_code) && *exit_code == 0;
}

static BOOL no_other_exact_helper_instance(void)
{
    HANDLE snapshot = INVALID_HANDLE_VALUE;
    PROCESSENTRY32W entry;
    wchar_t self_path[MAX_PATH], candidate_path[MAX_PATH];
    wchar_t *self_name;
    DWORD self_length = GetModuleFileNameW(NULL, self_path, ARRAYSIZE(self_path));
    BOOL ok = FALSE;
    if (!self_length || self_length >= ARRAYSIZE(self_path)) return FALSE;
    self_name = wcsrchr(self_path, L'\\');
    self_name = self_name ? self_name + 1 : self_path;
    snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snapshot == INVALID_HANDLE_VALUE) return FALSE;
    ZeroMemory(&entry, sizeof(entry));
    entry.dwSize = sizeof(entry);
    if (!Process32FirstW(snapshot, &entry)) goto done;
    do {
        HANDLE process;
        DWORD path_chars = ARRAYSIZE(candidate_path);
        if (entry.th32ProcessID == GetCurrentProcessId() ||
            _wcsicmp(entry.szExeFile, self_name) != 0)
            continue;
        process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE,
                              entry.th32ProcessID);
        if (!process) goto done;
        if (!QueryFullProcessImageNameW(process, 0, candidate_path,
                                        &path_chars)) {
            CloseHandle(process);
            goto done;
        }
        if (!CloseHandle(process)) goto done;
        if (_wcsicmp(candidate_path, self_path) == 0) goto done;
    } while (Process32NextW(snapshot, &entry));
    if (GetLastError() != ERROR_NO_MORE_FILES) goto done;
    ok = TRUE;
done:
    if (!CloseHandle(snapshot)) ok = FALSE;
    return ok;
}

static BOOL preflight(void);

static void hold_until_process_exit(HANDLE process, const wchar_t *role)
{
    for (;;) {
        DWORD wait = WaitForSingleObject(process, WAIT_MS);
        if (wait == WAIT_OBJECT_0) {
            fwprintf(stderr,
                L"FAIL-STOP: %ls exit independently confirmed; retained process handle can now be closed\n",
                role);
            return;
        }
        if (wait == WAIT_TIMEOUT) {
            fwprintf(stderr,
                L"FAIL-STOP: %ls remains unsignaled; Controller retains exact process handle and evidence; no next case\n",
                role);
        } else {
            DWORD error = GetLastError();
            print_error(L"FAIL-STOP WaitForSingleObject", error);
            fwprintf(stderr,
                L"FAIL-STOP: %ls state remains unknown; retaining exact process handle and retrying bounded wait\n",
                role);
            Sleep(1000);
        }
    }
}

static BOOL controller_run(void)
{
    wchar_t directory[MAX_PATH];
    wchar_t paths[CASE_COUNT][3][MAX_PATH];
    unsigned int i;
    BOOL all_pass = TRUE;
    if (!preflight()) return FALSE;
    if (!make_evidence_paths(directory, ARRAYSIZE(directory), paths)) {
        print_error(L"CreateDirectory(evidence)", GetLastError());
        return FALSE;
    }
    fwprintf(stdout, L"Evidence directory retained: %ls\n", directory);
    for (i = 0; i < CASE_COUNT; ++i) {
        PROCESS_INFORMATION creator, recipient;
        HANDLE creator_remote_target = NULL;
        DWORD creator_exit = 0, recipient_exit = 0;
        BOOL creator_exit_confirmed = FALSE, recipient_exit_confirmed = FALSE;
        FILETIME recipient_creation;
        wchar_t control[FILE_CHARS];
        wchar_t report[REPORT_CHARS];
        BOOL creator_created = FALSE, recipient_created = FALSE;
        BOOL case_ok = FALSE;
        ZeroMemory(&creator, sizeof(creator));
        ZeroMemory(&recipient, sizeof(recipient));
        if (!launch_fixed(L"--recipient", paths[i][1], paths[i][2],
                          g_cases[i].id, &recipient)) goto case_cleanup;
        recipient_created = TRUE;
        if (!get_process_creation(recipient.hProcess, &recipient_creation))
            goto case_cleanup;
        if (!launch_fixed(L"--creator", paths[i][0], paths[i][1],
                          g_cases[i].id, &creator)) goto case_cleanup;
        creator_created = TRUE;
        if (!no_thread_impersonation() ||
            !DuplicateHandle(GetCurrentProcess(), recipient.hProcess,
                creator.hProcess, &creator_remote_target,
                PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION |
                    SYNCHRONIZE, FALSE, 0)) goto case_cleanup;
        if (FAILED(StringCchPrintfW(control, ARRAYSIZE(control),
                L"%llu %lu %lu %lu",
                (unsigned long long)(ULONG_PTR)creator_remote_target,
                recipient.dwProcessId, recipient_creation.dwLowDateTime,
                recipient_creation.dwHighDateTime)) ||
            !write_new_text(paths[i][0], control)) goto case_cleanup;
        if (ResumeThread(creator.hThread) != 1) goto case_cleanup;
        if (!wait_exit(creator.hProcess, &creator_exit)) goto case_cleanup;
        creator_exit_confirmed = TRUE;
        /* creator_remote_target is a numeric handle in Creator, not local. */
        creator_remote_target = NULL;
        close_checked(&creator.hThread, L"CloseHandle(Creator thread)");
        close_checked(&creator.hProcess, L"CloseHandle(Creator process)");
        creator_created = FALSE;
        if (ResumeThread(recipient.hThread) != 1) goto case_cleanup;
        if (!wait_exit(recipient.hProcess, &recipient_exit)) goto case_cleanup;
        recipient_exit_confirmed = TRUE;
        if (!read_small_text(paths[i][2], report, ARRAYSIZE(report)))
            goto case_cleanup;
        fwprintf(stdout, L"%ls: %ls", g_cases[i].id, report);
        case_ok = wcsstr(report, L"RESULT=PASS") != NULL;
case_cleanup:
        if (!case_ok) {
            all_pass = FALSE;
            fwprintf(stderr, L"INCONCLUSIVE/FAIL: %ls\n", g_cases[i].id);
            if (creator_created && creator.hProcess) {
                DWORD w;
                if (!TerminateProcess(creator.hProcess, 91))
                    print_error(L"TerminateProcess(Creator)", GetLastError());
                w = WaitForSingleObject(creator.hProcess, WAIT_MS);
                creator_exit_confirmed = (w == WAIT_OBJECT_0);
                if (!creator_exit_confirmed)
                    hold_until_process_exit(creator.hProcess, L"Creator");
                if (!creator_exit_confirmed) creator_exit_confirmed = TRUE;
            }
            if (recipient_created && recipient.hProcess) {
                DWORD w;
                if (!TerminateProcess(recipient.hProcess, 92))
                    print_error(L"TerminateProcess(Recipient)", GetLastError());
                w = WaitForSingleObject(recipient.hProcess, WAIT_MS);
                recipient_exit_confirmed = (w == WAIT_OBJECT_0);
                if (!recipient_exit_confirmed)
                    hold_until_process_exit(recipient.hProcess, L"Recipient");
                if (!recipient_exit_confirmed) recipient_exit_confirmed = TRUE;
            }
            if (read_small_text(paths[i][1], report, ARRAYSIZE(report)))
                fwprintf(stderr, L"CREATOR_EVIDENCE: %ls", report);
            if (read_small_text(paths[i][2], report, ARRAYSIZE(report)))
                fwprintf(stderr, L"RECIPIENT_EVIDENCE: %ls", report);
        }
        /* Never CloseHandle a numeric value that belongs to Creator. */
        creator_remote_target = NULL;
        close_checked(&creator.hThread, L"CloseHandle(Creator thread)");
        if (creator_exit_confirmed)
            close_checked(&creator.hProcess, L"CloseHandle(Creator process)");
        close_checked(&recipient.hThread, L"CloseHandle(Recipient thread)");
        if (recipient_exit_confirmed)
            close_checked(&recipient.hProcess, L"CloseHandle(Recipient process)");
        if (!case_ok) break;
    }
    return all_pass;
}

static BOOL preflight(void)
{
    HMODULE ntdll;
    typedef NTSTATUS (NTAPI *PFN_RTL_GET_VERSION)(PRTL_OSVERSIONINFOW);
    PFN_RTL_GET_VERSION rtl_get_version;
    HANDLE token = NULL;
    TOKEN_ELEVATION elevation;
    DWORD needed = 0, product = 0;
    SYSTEM_INFO system;
    wchar_t temp_path[MAX_PATH], volume_root[MAX_PATH], file_system[MAX_PATH];
    DWORD temp_length = 0;
    ULARGE_INTEGER available_bytes;
    ntdll = GetModuleHandleW(L"ntdll.dll");
    rtl_get_version = ntdll ? (PFN_RTL_GET_VERSION)GetProcAddress(
        ntdll, "RtlGetVersion") : NULL;
    if (!rtl_get_version) return FALSE;
    {
        RTL_OSVERSIONINFOW actual;
        ZeroMemory(&actual, sizeof(actual));
        actual.dwOSVersionInfoSize = sizeof(actual);
        if (rtl_get_version(&actual) < 0 ||
            actual.dwMajorVersion != 10 || actual.dwBuildNumber != 19045)
            return FALSE;
    }
    GetNativeSystemInfo(&system);
    if (system.wProcessorArchitecture != PROCESSOR_ARCHITECTURE_AMD64 ||
        sizeof(void *) != 8) return FALSE;
    if (!GetProductInfo(10, 0, 0, 0, &product) ||
        product != PRODUCT_PROFESSIONAL) return FALSE;
    temp_length = GetTempPathW(ARRAYSIZE(temp_path), temp_path);
    if (!temp_length || temp_length >= ARRAYSIZE(temp_path) ||
        !GetDiskFreeSpaceExW(temp_path, &available_bytes, NULL, NULL) ||
        available_bytes.QuadPart < 16ULL * 1024ULL * 1024ULL ||
        !GetVolumePathNameW(temp_path, volume_root, ARRAYSIZE(volume_root)) ||
        !GetVolumeInformationW(volume_root, NULL, 0, NULL, NULL, NULL,
                               file_system, ARRAYSIZE(file_system)) ||
        _wcsicmp(file_system, L"NTFS") != 0)
        return FALSE;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) return FALSE;
    if (!GetTokenInformation(token, TokenElevation, &elevation,
                             sizeof(elevation), &needed)) {
        CloseHandle(token);
        return FALSE;
    }
    CloseHandle(token);
    if (elevation.TokenIsElevated) return FALSE;
    if (!no_other_exact_helper_instance()) {
        fwprintf(stderr, L"PREFLIGHT_READ_ONLY=INCONCLUSIVE: another exact helper instance may exist or could not be inspected\n");
        return FALSE;
    }
    fwprintf(stdout, L"PREFLIGHT_READ_ONLY=PASS\n");
    fwprintf(stdout, L"EXACT_HELPER_DUPLICATE=NONE\n");
    fwprintf(stdout, L"OS=Windows 10 Pro build 19045 x64; TOKEN_ELEVATED=FALSE\n");
    fwprintf(stdout, L"TEMP_FREE_BYTES=%llu\n",
             (unsigned long long)available_bytes.QuadPart);
    return TRUE;
}

int wmain(int argc, wchar_t **argv)
{
    unsigned int i;
    if (argc == 2 && wcscmp(argv[1], L"--preflight") == 0)
        return preflight() ? RESULT_PASS : RESULT_INCONCLUSIVE;
    if (argc == 5 && wcscmp(argv[1], L"--creator") == 0) {
        for (i = 0; i < CASE_COUNT; ++i)
            if (wcscmp(argv[4], g_cases[i].id) == 0)
                return creator_mode(argv[2], argv[3], &g_cases[i])
                    ? RESULT_PASS : RESULT_FAIL;
        return 64;
    }
    if (argc == 5 && wcscmp(argv[1], L"--recipient") == 0) {
        for (i = 0; i < CASE_COUNT; ++i)
            if (wcscmp(argv[4], g_cases[i].id) == 0)
                return recipient_mode(argv[2], argv[3], &g_cases[i])
                    ? RESULT_PASS : RESULT_FAIL;
        return 64;
    }
    if (argc == 1) return controller_run() ? RESULT_PASS : RESULT_INCONCLUSIVE;
    fwprintf(stderr, L"Usage: fixed probe [--preflight | internal fixed mode]\n");
    return 64;
}
