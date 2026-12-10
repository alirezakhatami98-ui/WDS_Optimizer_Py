/*
 * Fixed NATIVE-JOB-04-HANDLE-AUDIT-01 feasibility helper.
 * Win32-only, single-threaded, self-auditing. No CRT entry point or console.
 * Build/execute authorization is separate; this source is not production code.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winternl.h>
#include <stdint.h>

typedef char REQUIRE_X64_POINTERS[(sizeof(void *) == 8) ? 1 : -1];

void __cdecl __security_init_cookie(void);

#define SNAPSHOT_CLASS 0x40UL
#define OBJECT_TYPE_INFORMATION_CLASS 2UL
#define MAX_SNAPSHOT_BYTES (64UL * 1024UL * 1024UL)
#define MAX_REPORT_BYTES 16384UL
#define RESULT_PASS 0
#define RESULT_REJECT 2
#define RESULT_INCONCLUSIVE 3
#define EVENT_ACCESS_EXPECTED (0x001F0003UL)
#define SECTION_ACCESS_EXPECTED (0x000F001FUL)
#define JOB_ACCESS_EXPECTED (0x001F003FUL)
#define PROCESS_ACCESS_EXPECTED (0x00101000UL)
#define THREAD_ACCESS_EXPECTED (0x00100800UL)
#define ATTR_INHERIT 0x2UL
#define ATTR_PROTECT 0x1UL

typedef NTSTATUS (NTAPI *PFN_NT_QUERY_SYSTEM_INFORMATION)(
    ULONG, PVOID, ULONG, PULONG);
typedef NTSTATUS (NTAPI *PFN_NT_QUERY_OBJECT)(
    HANDLE, ULONG, PVOID, ULONG, PULONG);
typedef BOOL (WINAPI *PFN_COMPARE_OBJECT_HANDLES)(HANDLE, HANDLE);

typedef struct _HANDLE_ENTRY_EX_LOCAL {
    PVOID Object;
    ULONG_PTR UniqueProcessId;
    ULONG_PTR HandleValue;
    ULONG GrantedAccess;
    USHORT CreatorBackTraceIndex;
    USHORT ObjectTypeIndex;
    ULONG HandleAttributes;
    ULONG Reserved;
} HANDLE_ENTRY_EX_LOCAL;

typedef struct _HANDLE_SNAPSHOT_LOCAL {
    ULONG_PTR NumberOfHandles;
    ULONG_PTR Reserved;
    HANDLE_ENTRY_EX_LOCAL Handles[1];
} HANDLE_SNAPSHOT_LOCAL;

typedef struct _UNICODE_STRING_LOCAL {
    USHORT Length;
    USHORT MaximumLength;
    PWSTR Buffer;
} UNICODE_STRING_LOCAL;

typedef struct _OBJECT_TYPE_INFORMATION_PREFIX {
    UNICODE_STRING_LOCAL TypeName;
} OBJECT_TYPE_INFORMATION_PREFIX;

typedef struct _FIXTURE_SLOT {
    const WCHAR *name;
    const WCHAR *type_name;
    HANDLE primary;
    HANDLE reference;
    ULONG expected_primary_access;
    ULONG expected_reference_access;
    ULONG expected_attributes;
    USHORT type_index;
} FIXTURE_SLOT;

static HMODULE g_ntdll;
static HMODULE g_kernelbase;
static PFN_NT_QUERY_SYSTEM_INFORMATION g_query_system;
static PFN_NT_QUERY_OBJECT g_query_object;
static PFN_COMPARE_OBJECT_HANDLES g_compare;
static ULONG_PTR g_expected_handle_values[10];
static FIXTURE_SLOT g_fixture[5];
static DWORD g_pid;
static FILETIME g_creation;
static DWORD g_tid;
static WCHAR g_case[16];
static WCHAR g_report_path[MAX_PATH];
static WCHAR g_report[MAX_REPORT_BYTES];
static DWORD g_report_used;
static BOOL g_report_overflow;
static BOOL g_expected_reject;
static BOOL g_audit_leak;
static HANDLE g_leaked_audit_copy;
static HANDLE g_unlisted_handle;
static ULONG g_last_snapshot_capacity;
static ULONG g_last_snapshot_retries;
static ULONG g_last_ntstatus;
static ULONG g_last_win32_error;
static BOOL g_pair_identity_ok[5];
static BOOL g_type_identity_ok[5];
static ULONG g_audit_duplicates_created;
static ULONG g_audit_duplicates_closed;

static SIZE_T wlen(const WCHAR *s)
{
    SIZE_T n = 0;
    while (s && s[n]) ++n;
    return n;
}

static BOOL weq(const WCHAR *a, const WCHAR *b)
{
    SIZE_T i = 0;
    if (!a || !b) return FALSE;
    while (a[i] && b[i] && a[i] == b[i]) ++i;
    return a[i] == b[i];
}

static void append_text(const WCHAR *s)
{
    SIZE_T n, room;
    if (!s) return;
    if (g_report_used >= MAX_REPORT_BYTES / sizeof(WCHAR)) {
        g_report_overflow = TRUE;
        return;
    }
    n = wlen(s);
    room = MAX_REPORT_BYTES / sizeof(WCHAR) - g_report_used - 1;
    if (n > room) {
        n = room;
        g_report_overflow = TRUE;
    }
    for (SIZE_T i = 0; i < n; ++i) g_report[g_report_used++] = s[i];
    g_report[g_report_used] = L'\0';
}

static void append_hex(const WCHAR *label, ULONG value)
{
    WCHAR line[96];
    const WCHAR digits[] = L"0123456789ABCDEF";
    SIZE_T p = 0;
    while (label[p] && p < 55) { line[p] = label[p]; ++p; }
    line[p++] = L'=';
    line[p++] = L'0'; line[p++] = L'x';
    for (int shift = 28; shift >= 0; shift -= 4)
        line[p++] = digits[(value >> shift) & 0xF];
    line[p++] = L'\r'; line[p++] = L'\n'; line[p] = 0;
    append_text(line);
}

static void append_ptrhex(const WCHAR *label, ULONG_PTR value)
{
    WCHAR line[112];
    const WCHAR digits[] = L"0123456789ABCDEF";
    SIZE_T p = 0;
    while (label[p] && p < 55) { line[p] = label[p]; ++p; }
    line[p++] = L'=';
    line[p++] = L'0'; line[p++] = L'x';
    for (int shift = (int)(sizeof(ULONG_PTR) * 8) - 4; shift >= 0; shift -= 4)
        line[p++] = digits[(value >> shift) & 0xF];
    line[p++] = L'\r'; line[p++] = L'\n'; line[p] = 0;
    append_text(line);
}

static void append_decimal(const WCHAR *label, ULONG value)
{
    WCHAR line[96], reverse[16];
    SIZE_T p = 0, n = 0;
    while (label[p] && p < 55) { line[p] = label[p]; ++p; }
    line[p++] = L'=';
    do { reverse[n++] = (WCHAR)(L'0' + value % 10); value /= 10; } while (value && n < 15);
    while (n) line[p++] = reverse[--n];
    line[p++] = L'\r'; line[p++] = L'\n'; line[p] = 0;
    append_text(line);
}

static BOOL append_report_file(void)
{
    HANDLE file;
    DWORD bytes, written = 0;
    if (g_report_overflow) return FALSE;
    file = CreateFileW(g_report_path, GENERIC_WRITE, 0, NULL, CREATE_NEW,
                       FILE_ATTRIBUTE_NORMAL | FILE_FLAG_WRITE_THROUGH, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    bytes = g_report_used * (DWORD)sizeof(WCHAR);
    if (!WriteFile(file, g_report, bytes, &written, NULL) || written != bytes ||
        !FlushFileBuffers(file)) {
        CloseHandle(file);
        return FALSE;
    }
    if (!CloseHandle(file)) return FALSE;
    return TRUE;
}

static BOOL get_creation_time(HANDLE process, FILETIME *created)
{
    FILETIME exit_time, kernel_time, user_time;
    return GetProcessTimes(process, created, &exit_time, &kernel_time, &user_time);
}

static BOOL resolve_apis(void)
{
    FARPROC query_system_address, query_object_address, compare_address;
    g_ntdll = GetModuleHandleW(L"ntdll.dll");
    g_kernelbase = GetModuleHandleW(L"KernelBase.dll");
    if (!g_ntdll || !g_kernelbase) return FALSE;
    query_system_address = GetProcAddress(g_ntdll, "NtQuerySystemInformation");
    query_object_address = GetProcAddress(g_ntdll, "NtQueryObject");
    compare_address = GetProcAddress(g_kernelbase, "CompareObjectHandles");
    if (!query_system_address || !query_object_address || !compare_address ||
        sizeof(query_system_address) != sizeof(g_query_system) ||
        sizeof(query_object_address) != sizeof(g_query_object) ||
        sizeof(compare_address) != sizeof(g_compare)) return FALSE;
    for (SIZE_T i = 0; i < sizeof(query_system_address); ++i) {
        ((BYTE *)&g_query_system)[i] = ((BYTE *)&query_system_address)[i];
        ((BYTE *)&g_query_object)[i] = ((BYTE *)&query_object_address)[i];
        ((BYTE *)&g_compare)[i] = ((BYTE *)&compare_address)[i];
    }
    return g_query_system && g_query_object && g_compare;
}

static BOOL snapshot(HANDLE *buffer_out, ULONG *returned_out,
                     ULONG_PTR *target_count_out)
{
    ULONG size = 1024UL * 1024UL, returned = 0;
    ULONG retries = 0;
    NTSTATUS status;
    HANDLE buffer = NULL;
    HANDLE_SNAPSHOT_LOCAL *info;
    ULONG_PTR count, capacity, target = 0;
    if (!buffer_out || !returned_out || !target_count_out) return FALSE;
    for (;;) {
        if (size > MAX_SNAPSHOT_BYTES) return FALSE;
        buffer = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, size);
        if (!buffer) { g_last_win32_error = GetLastError(); return FALSE; }
        returned = 0;
        status = g_query_system(SNAPSHOT_CLASS, buffer, size, &returned);
        g_last_ntstatus = (ULONG)status;
        if (status >= 0) break;
        HeapFree(GetProcessHeap(), 0, buffer);
        buffer = NULL;
        if ((ULONG)status != 0xC0000004UL &&
            (ULONG)status != 0xC0000023UL &&
            (ULONG)status != 0x80000005UL) return FALSE;
        if (size > MAX_SNAPSHOT_BYTES / 2) return FALSE;
        size *= 2;
        ++retries;
    }
    if (returned < (ULONG)(sizeof(ULONG_PTR) * 2) || returned > size) goto fail;
    info = (HANDLE_SNAPSHOT_LOCAL *)buffer;
    count = info->NumberOfHandles;
    capacity = (returned - sizeof(ULONG_PTR) * 2) / sizeof(HANDLE_ENTRY_EX_LOCAL);
    if (count > capacity) goto fail;
    for (ULONG_PTR i = 0; i < count; ++i) {
        HANDLE_ENTRY_EX_LOCAL *entry = &info->Handles[i];
        if (entry->UniqueProcessId == (ULONG_PTR)g_pid) ++target;
    }
    g_last_snapshot_capacity = size;
    g_last_snapshot_retries = retries;
    *buffer_out = buffer;
    *returned_out = returned;
    *target_count_out = target;
    return TRUE;
fail:
    HeapFree(GetProcessHeap(), 0, buffer);
    return FALSE;
}

static HANDLE_ENTRY_EX_LOCAL *find_entry(
    HANDLE_SNAPSHOT_LOCAL *info, ULONG returned, HANDLE handle)
{
    ULONG_PTR count, capacity, found = 0;
    HANDLE_ENTRY_EX_LOCAL *match = NULL;
    if (!info || returned < sizeof(ULONG_PTR) * 2) return NULL;
    count = info->NumberOfHandles;
    capacity = (returned - sizeof(ULONG_PTR) * 2) / sizeof(HANDLE_ENTRY_EX_LOCAL);
    if (count > capacity) return NULL;
    for (ULONG_PTR i = 0; i < count; ++i) {
        HANDLE_ENTRY_EX_LOCAL *entry = &info->Handles[i];
        if (entry->UniqueProcessId == (ULONG_PTR)g_pid &&
            entry->HandleValue == (ULONG_PTR)handle) {
            ++found;
            match = entry;
        }
    }
    return found == 1 ? match : NULL;
}

static BOOL query_type(HANDLE handle, const WCHAR *expected)
{
    __declspec(align(8)) BYTE storage[1024];
    ULONG returned = 0;
    NTSTATUS status = g_query_object(handle, OBJECT_TYPE_INFORMATION_CLASS,
                                     storage, sizeof(storage), &returned);
    g_last_ntstatus = (ULONG)status;
    OBJECT_TYPE_INFORMATION_PREFIX *type;
    uintptr_t base, limit, name;
    SIZE_T expected_len = wlen(expected) * sizeof(WCHAR);
    if (status < 0 || returned < sizeof(*type) || returned > sizeof(storage))
        return FALSE;
    type = (OBJECT_TYPE_INFORMATION_PREFIX *)storage;
    base = (uintptr_t)storage;
    limit = base + returned;
    name = (uintptr_t)type->TypeName.Buffer;
    if (name < base || name > limit ||
        type->TypeName.Length != expected_len ||
        type->TypeName.MaximumLength < type->TypeName.Length ||
        (uintptr_t)type->TypeName.MaximumLength > limit - name)
        return FALSE;
    for (SIZE_T i = 0; i < expected_len / sizeof(WCHAR); ++i)
        if (type->TypeName.Buffer[i] != expected[i]) return FALSE;
    return TRUE;
}

static BOOL close_checked(HANDLE *handle)
{
    if (!handle || !*handle || *handle == INVALID_HANDLE_VALUE) return FALSE;
    if (!CloseHandle(*handle)) return FALSE;
    *handle = NULL;
    return TRUE;
}

static BOOL no_thread_impersonation(void)
{
    HANDLE token = NULL;
    if (OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, &token)) {
        if (!CloseHandle(token)) return FALSE;
        return FALSE;
    }
    return GetLastError() == ERROR_NO_TOKEN;
}

static BOOL make_fixture(void)
{
    SECURITY_ATTRIBUTES sa;
    HANDLE self_process = NULL, self_thread = NULL;
    HANDLE audit_section = NULL;
    BOOL inherit_event = weq(g_case, L"HAT-05");
    for (SIZE_T z = 0; z < sizeof(sa); ++z) ((BYTE *)&sa)[z] = 0;
    sa.nLength = sizeof(sa);
    sa.bInheritHandle = inherit_event;

    g_fixture[0].name = L"event";
    g_fixture[0].type_name = L"Event";
    g_fixture[0].expected_primary_access = EVENT_ACCESS_EXPECTED;
    g_fixture[0].expected_reference_access = EVENT_ACCESS_EXPECTED;
    g_fixture[0].expected_attributes = 0;
    g_fixture[1].name = L"section";
    g_fixture[1].type_name = L"Section";
    g_fixture[1].expected_primary_access = SECTION_ACCESS_EXPECTED;
    g_fixture[1].expected_reference_access = SECTION_ACCESS_EXPECTED;
    g_fixture[1].expected_attributes = 0;
    g_fixture[2].name = L"process";
    g_fixture[2].type_name = L"Process";
    g_fixture[2].expected_primary_access = PROCESS_ACCESS_EXPECTED;
    g_fixture[2].expected_reference_access = PROCESS_ACCESS_EXPECTED;
    g_fixture[2].expected_attributes = 0;
    g_fixture[3].name = L"thread";
    g_fixture[3].type_name = L"Thread";
    g_fixture[3].expected_primary_access = THREAD_ACCESS_EXPECTED;
    g_fixture[3].expected_reference_access = THREAD_ACCESS_EXPECTED;
    g_fixture[3].expected_attributes = 0;
    g_fixture[4].name = L"job";
    g_fixture[4].type_name = L"Job";
    g_fixture[4].expected_primary_access = JOB_ACCESS_EXPECTED;
    g_fixture[4].expected_reference_access = JOB_ACCESS_EXPECTED;
    g_fixture[4].expected_attributes = 0;

    g_fixture[0].primary = CreateEventW(&sa, TRUE, FALSE, NULL);
    if (!g_fixture[0].primary) return FALSE;
    if (!DuplicateHandle(GetCurrentProcess(), g_fixture[0].primary,
                         GetCurrentProcess(), &g_fixture[0].reference,
                         0, FALSE, DUPLICATE_SAME_ACCESS)) return FALSE;

    sa.bInheritHandle = FALSE;
    g_fixture[1].primary = CreateFileMappingW(INVALID_HANDLE_VALUE, &sa,
        PAGE_READWRITE, 0, 4096, NULL);
    if (!g_fixture[1].primary) return FALSE;
    if (!DuplicateHandle(GetCurrentProcess(), g_fixture[1].primary,
                         GetCurrentProcess(), &g_fixture[1].reference,
                         0, FALSE, DUPLICATE_SAME_ACCESS)) return FALSE;

    self_process = GetCurrentProcess();
    g_fixture[2].primary = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION |
                                       SYNCHRONIZE, FALSE, g_pid);
    g_fixture[2].reference = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION |
                                         SYNCHRONIZE, FALSE, g_pid);
    if (!g_fixture[2].primary || !g_fixture[2].reference) return FALSE;
    (void)self_process;

    self_thread = GetCurrentThread();
    g_fixture[3].primary = OpenThread(THREAD_QUERY_LIMITED_INFORMATION |
                                      SYNCHRONIZE, FALSE, g_tid);
    g_fixture[3].reference = OpenThread(THREAD_QUERY_LIMITED_INFORMATION |
                                        SYNCHRONIZE, FALSE, g_tid);
    if (!g_fixture[3].primary || !g_fixture[3].reference) return FALSE;
    (void)self_thread;

    g_fixture[4].primary = CreateJobObjectW(&sa, NULL);
    if (!g_fixture[4].primary) return FALSE;
    if (!DuplicateHandle(GetCurrentProcess(), g_fixture[4].primary,
                         GetCurrentProcess(), &g_fixture[4].reference,
                         0, FALSE, DUPLICATE_SAME_ACCESS)) return FALSE;

    if (weq(g_case, L"HAT-02")) {
        g_unlisted_handle = CreateEventW(&sa, TRUE, FALSE, NULL);
        if (!g_unlisted_handle) return FALSE;
        /* Intentionally unlisted: never close or repair this negative fixture. */
    }
    if (weq(g_case, L"HAT-03")) {
        HANDLE restricted_event = NULL;
        if (!DuplicateHandle(GetCurrentProcess(), g_fixture[0].primary,
                             GetCurrentProcess(), &restricted_event,
                             SYNCHRONIZE, FALSE, 0)) return FALSE;
        if (!close_checked(&g_fixture[0].primary)) return FALSE;
        g_fixture[0].primary = restricted_event;
        /* Keep the frozen EVENT_ALL_ACCESS expectation; the observed access is wrong. */
    }
    if (weq(g_case, L"HAT-04")) {
        audit_section = CreateFileMappingW(INVALID_HANDLE_VALUE, &sa,
            PAGE_READWRITE, 0, 4096, NULL);
        if (!audit_section || !close_checked(&g_fixture[0].primary)) return FALSE;
        g_fixture[0].primary = audit_section;
        /* Keep Event type/access expectations; the replacement must be rejected. */
    }
    for (ULONG i = 0; i < 10; ++i) {
        HANDLE h = (i % 2) ? g_fixture[i / 2].reference
                           : g_fixture[i / 2].primary;
        g_expected_handle_values[i] = (ULONG_PTR)h;
    }
    if (weq(g_case, L"HAT-06")) {
        if (!close_checked(&g_fixture[3].primary)) return FALSE;
    }
    return TRUE;
}

static BOOL capture_identity(void)
{
    HANDLE self = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE,
                              FALSE, g_pid);
    BOOL ok;
    if (!self) return FALSE;
    ok = get_creation_time(self, &g_creation);
    if (!CloseHandle(self)) return FALSE;
    return ok;
}

static BOOL verify_identity(void)
{
    FILETIME created, exit_time, kernel_time, user_time;
    HANDLE process = g_fixture[2].primary;
    if (!process || GetCurrentThreadId() != g_tid ||
        !GetProcessTimes(process, &created, &exit_time, &kernel_time, &user_time))
        return FALSE;
    return CompareFileTime(&created, &g_creation) == 0;
}

static BOOL same_entry_fields(
    const HANDLE_ENTRY_EX_LOCAL *a, const HANDLE_ENTRY_EX_LOCAL *b)
{
    return a && b &&
        a->Object == b->Object &&
        a->GrantedAccess == b->GrantedAccess &&
        a->ObjectTypeIndex == b->ObjectTypeIndex &&
        a->HandleAttributes == b->HandleAttributes;
}

static BOOL is_fixture_handle(ULONG_PTR value)
{
    for (ULONG i = 0; i < 10; ++i)
        if (g_expected_handle_values[i] == value) return TRUE;
    return FALSE;
}

static void count_manifest_differences(
    HANDLE buffer, ULONG returned, HANDLE baseline_buffer,
    ULONG baseline_returned, ULONG_PTR *unexpected_count,
    ULONG_PTR *missing_count)
{
    HANDLE_SNAPSHOT_LOCAL *info = (HANDLE_SNAPSHOT_LOCAL *)buffer;
    HANDLE_SNAPSHOT_LOCAL *baseline = (HANDLE_SNAPSHOT_LOCAL *)baseline_buffer;
    ULONG_PTR count = info->NumberOfHandles;
    ULONG_PTR baseline_count = baseline->NumberOfHandles;
    ULONG_PTR unexpected = 0, missing = 0;
    for (ULONG_PTR i = 0; i < count; ++i) {
        HANDLE_ENTRY_EX_LOCAL *entry = &info->Handles[i];
        if (entry->UniqueProcessId != (ULONG_PTR)g_pid) continue;
        if (!find_entry(baseline, baseline_returned,
                        (HANDLE)entry->HandleValue) &&
            !is_fixture_handle(entry->HandleValue) &&
            !(g_case[4] == L'2' && g_unlisted_handle &&
              entry->HandleValue == (ULONG_PTR)g_unlisted_handle) &&
            !(g_audit_leak && g_leaked_audit_copy &&
              entry->HandleValue == (ULONG_PTR)g_leaked_audit_copy))
            ++unexpected;
    }
    for (ULONG i = 0; i < 10; ++i) {
        HANDLE handle = (HANDLE)g_expected_handle_values[i];
        if (!find_entry(info, returned, handle)) ++missing;
    }
    (void)baseline_count;
    if (unexpected_count) *unexpected_count = unexpected;
    if (missing_count) *missing_count = missing;
}

static BOOL validate_snapshot_manifest(
    HANDLE buffer, ULONG returned, HANDLE baseline_buffer,
    ULONG baseline_returned, ULONG_PTR *observed_count)
{
    HANDLE_SNAPSHOT_LOCAL *info = (HANDLE_SNAPSHOT_LOCAL *)buffer;
    HANDLE_SNAPSHOT_LOCAL *baseline = (HANDLE_SNAPSHOT_LOCAL *)baseline_buffer;
    ULONG_PTR capacity, count, seen = 0, baseline_count, fixture_seen = 0;
    if (!info || !baseline || returned < sizeof(ULONG_PTR) * 2 ||
        baseline_returned < sizeof(ULONG_PTR) * 2) return FALSE;
    count = info->NumberOfHandles;
    baseline_count = baseline->NumberOfHandles;
    capacity = (returned - sizeof(ULONG_PTR) * 2) / sizeof(HANDLE_ENTRY_EX_LOCAL);
    if (count > capacity) return FALSE;
    capacity = (baseline_returned - sizeof(ULONG_PTR) * 2) /
               sizeof(HANDLE_ENTRY_EX_LOCAL);
    if (baseline_count > capacity) return FALSE;

    /* Reject duplicate target handle values in either captured inventory. */
    for (ULONG_PTR i = 0; i < count; ++i) {
        HANDLE_ENTRY_EX_LOCAL *entry = &info->Handles[i];
        if (entry->UniqueProcessId != (ULONG_PTR)g_pid) continue;
        ++seen;
        for (ULONG_PTR j = 0; j < i; ++j) {
            HANDLE_ENTRY_EX_LOCAL *prior = &info->Handles[j];
            if (prior->UniqueProcessId == (ULONG_PTR)g_pid &&
                prior->HandleValue == entry->HandleValue) return FALSE;
        }
    }
    for (ULONG_PTR i = 0; i < baseline_count; ++i) {
        HANDLE_ENTRY_EX_LOCAL *entry = &baseline->Handles[i];
        if (entry->UniqueProcessId != (ULONG_PTR)g_pid) continue;
        for (ULONG_PTR j = 0; j < i; ++j) {
            HANDLE_ENTRY_EX_LOCAL *prior = &baseline->Handles[j];
            if (prior->UniqueProcessId == (ULONG_PTR)g_pid &&
                prior->HandleValue == entry->HandleValue) return FALSE;
        }
        HANDLE_ENTRY_EX_LOCAL *current = find_entry(
            info, returned, (HANDLE)entry->HandleValue);
        if (!same_entry_fields(entry, current)) return FALSE;
    }
    if (observed_count) *observed_count = seen;

    /* Every post-baseline handle must be a declared fixture handle. */
    for (ULONG_PTR i = 0; i < count; ++i) {
        HANDLE_ENTRY_EX_LOCAL *entry = &info->Handles[i];
        if (entry->UniqueProcessId != (ULONG_PTR)g_pid) continue;
        if (find_entry(baseline, baseline_returned,
                       (HANDLE)entry->HandleValue)) continue;
        if (!is_fixture_handle(entry->HandleValue)) return FALSE;
    }

    /* Validate each fixture slot against its frozen access/type/attribute policy. */
    for (ULONG i = 0; i < 10; ++i) {
        FIXTURE_SLOT *slot = &g_fixture[i / 2];
        HANDLE handle = (i % 2) ? slot->reference : slot->primary;
        HANDLE_ENTRY_EX_LOCAL *entry = find_entry(
            info, returned, (HANDLE)g_expected_handle_values[i]);
        DWORD flags = 0;
        ULONG expected_attrs = slot->expected_attributes;
        ULONG expected_access = (i % 2)
            ? slot->expected_reference_access : slot->expected_primary_access;
        BOOL intentional_missing = weq(g_case, L"HAT-06") && i == 6;
        if (!entry || !handle) {
            if (intentional_missing) continue;
            return FALSE;
        }
        ++fixture_seen;
        if (entry->GrantedAccess != expected_access ||
            !GetHandleInformation(handle, &flags)) return FALSE;
        if ((flags & (HANDLE_FLAG_INHERIT | HANDLE_FLAG_PROTECT_FROM_CLOSE)) != 0)
            return FALSE;
        if (entry->HandleAttributes != expected_attrs) return FALSE;
        if (i % 2 == 0) {
            slot->type_index = entry->ObjectTypeIndex;
            if (slot->type_index == 0) return FALSE;
        } else if (slot->type_index != entry->ObjectTypeIndex) return FALSE;
    }
    if (fixture_seen != (weq(g_case, L"HAT-06") ? 9UL : 10UL))
        return FALSE;
    return TRUE;
}

static BOOL inspect_fixture(void)
{
    BOOL all_ok = TRUE;
    for (ULONG i = 0; i < 5; ++i) {
        FIXTURE_SLOT *slot = &g_fixture[i];
        HANDLE handles[2] = { slot->primary, slot->reference };
        BOOL slot_type_ok = TRUE;
        if (!slot->primary || !slot->reference) return FALSE;
        g_pair_identity_ok[i] = g_compare(slot->primary, slot->reference);
        if (!g_pair_identity_ok[i]) all_ok = FALSE;

        for (ULONG j = 0; j < 2; ++j) {
            HANDLE audit_copy = NULL;
            HANDLE comparison_reference = j ? slot->primary : slot->reference;
            BOOL identity_ok, type_ok;
            if (!DuplicateHandle(GetCurrentProcess(), handles[j],
                                 GetCurrentProcess(), &audit_copy,
                                 0, FALSE, 0)) return FALSE;
            if (!audit_copy) return FALSE;
            ++g_audit_duplicates_created;
            identity_ok = g_compare(audit_copy, comparison_reference);
            type_ok = query_type(audit_copy, slot->type_name);
            if (!identity_ok) all_ok = FALSE;
            if (!type_ok) { slot_type_ok = FALSE; all_ok = FALSE; }
            if (weq(g_case, L"HAT-10") && i == 0 && j == 0) {
                g_leaked_audit_copy = audit_copy;
                g_audit_leak = TRUE;
            } else {
                if (!CloseHandle(audit_copy)) return FALSE;
                ++g_audit_duplicates_closed;
            }
        }
        g_type_identity_ok[i] = slot_type_ok;
    }
    return all_ok;
}

static void append_fixture_evidence(HANDLE snapshot_buffer, ULONG returned)
{
    static const WCHAR *prefixes[5] = {
        L"EVENT", L"SECTION", L"PROCESS", L"THREAD", L"JOB"
    };
    HANDLE_SNAPSHOT_LOCAL *info = (HANDLE_SNAPSHOT_LOCAL *)snapshot_buffer;
    for (ULONG i = 0; i < 5; ++i) {
        FIXTURE_SLOT *slot = &g_fixture[i];
        WCHAR label[64];
        SIZE_T p = 0;
        for (SIZE_T k = 0; prefixes[i][k] && p < 20; ++k) label[p++] = prefixes[i][k];
        for (SIZE_T k = 0; L"_EXPECTED_TYPE="[k] && p < 63; ++k) label[p++] = L"_EXPECTED_TYPE="[k];
        label[p] = 0;
        append_text(label); append_text(slot->type_name); append_text(L"\r\n");

        p = 0;
        for (SIZE_T k = 0; prefixes[i][k] && p < 20; ++k) label[p++] = prefixes[i][k];
        for (SIZE_T k = 0; L"_EXPECTED_ATTRIBUTES"[k] && p < 63; ++k) label[p++] = L"_EXPECTED_ATTRIBUTES"[k];
        label[p] = 0;
        append_hex(label, slot->expected_attributes);

        HANDLE handles[2] = { slot->primary, slot->reference };
        for (ULONG j = 0; j < 2; ++j) {
            WCHAR handle_label[64], access_label[64], expected_access_label[64], attr_label[64], flags_label[64];
            SIZE_T q = 0;
            const WCHAR *handle_suffix = j ? L"_REFERENCE_HANDLE" : L"_PRIMARY_HANDLE";
            const WCHAR *access_suffix = j ? L"_REFERENCE_ACCESS" : L"_PRIMARY_ACCESS";
            const WCHAR *expected_access_suffix = j ? L"_REFERENCE_EXPECTED_ACCESS" : L"_PRIMARY_EXPECTED_ACCESS";
            const WCHAR *attr_suffix = j ? L"_REFERENCE_ATTRIBUTES" : L"_PRIMARY_ATTRIBUTES";
            const WCHAR *flags_suffix = j ? L"_REFERENCE_FLAGS" : L"_PRIMARY_FLAGS";
            for (SIZE_T k = 0; prefixes[i][k] && q < 20; ++k) handle_label[q++] = prefixes[i][k];
            for (SIZE_T k = 0; handle_suffix[k] && q < 63; ++k) handle_label[q++] = handle_suffix[k];
            handle_label[q] = 0;
            append_ptrhex(handle_label, g_expected_handle_values[i * 2 + j]);

            q = 0;
            for (SIZE_T k = 0; prefixes[i][k] && q < 20; ++k) expected_access_label[q++] = prefixes[i][k];
            for (SIZE_T k = 0; expected_access_suffix[k] && q < 63; ++k) expected_access_label[q++] = expected_access_suffix[k];
            expected_access_label[q] = 0;
            append_hex(expected_access_label, j ? slot->expected_reference_access : slot->expected_primary_access);

            q = 0;
            for (SIZE_T k = 0; prefixes[i][k] && q < 20; ++k) access_label[q++] = prefixes[i][k];
            for (SIZE_T k = 0; access_suffix[k] && q < 63; ++k) access_label[q++] = access_suffix[k];
            access_label[q] = 0;

            q = 0;
            for (SIZE_T k = 0; prefixes[i][k] && q < 20; ++k) attr_label[q++] = prefixes[i][k];
            for (SIZE_T k = 0; attr_suffix[k] && q < 63; ++k) attr_label[q++] = attr_suffix[k];
            attr_label[q] = 0;

            q = 0;
            for (SIZE_T k = 0; prefixes[i][k] && q < 20; ++k) flags_label[q++] = prefixes[i][k];
            for (SIZE_T k = 0; flags_suffix[k] && q < 63; ++k) flags_label[q++] = flags_suffix[k];
            flags_label[q] = 0;

            HANDLE_ENTRY_EX_LOCAL *entry = find_entry(
                info, returned, (HANDLE)g_expected_handle_values[i * 2 + j]);
            if (entry) {
                DWORD flags = 0;
                WCHAR type_index_label[64];
                SIZE_T type_label_length = 0;
                append_hex(access_label, entry->GrantedAccess);
                append_hex(attr_label, entry->HandleAttributes);
                for (SIZE_T k = 0; prefixes[i][k] && type_label_length < 20; ++k)
                    type_index_label[type_label_length++] = prefixes[i][k];
                for (SIZE_T k = 0; L"_TYPE_INDEX"[k] && type_label_length < 63; ++k)
                    type_index_label[type_label_length++] = L"_TYPE_INDEX"[k];
                type_index_label[type_label_length] = 0;
                append_hex(type_index_label, entry->ObjectTypeIndex);
                if (handles[j] && GetHandleInformation(handles[j], &flags))
                    append_hex(flags_label, flags);
            }
            if (!handles[j]) append_text(L"FIXTURE_HANDLE_CLOSED=TRUE\r\n");
        }
    }
}

static BOOL snapshots_equal(HANDLE a, ULONG alen, HANDLE b, ULONG blen)
{
    HANDLE_SNAPSHOT_LOCAL *x = (HANDLE_SNAPSHOT_LOCAL *)a;
    HANDLE_SNAPSHOT_LOCAL *y = (HANDLE_SNAPSHOT_LOCAL *)b;
    ULONG_PTR xc, yc, xcap, ycap;
    if (alen < sizeof(ULONG_PTR) * 2 || blen < sizeof(ULONG_PTR) * 2)
        return FALSE;
    xc = x->NumberOfHandles;
    yc = y->NumberOfHandles;
    xcap = (alen - sizeof(ULONG_PTR) * 2) / sizeof(HANDLE_ENTRY_EX_LOCAL);
    ycap = (blen - sizeof(ULONG_PTR) * 2) / sizeof(HANDLE_ENTRY_EX_LOCAL);
    if (xc > xcap || yc > ycap) return FALSE;
    for (ULONG_PTR i = 0; i < xc; ++i) {
        HANDLE_ENTRY_EX_LOCAL *xe = &x->Handles[i];
        if (xe->UniqueProcessId != (ULONG_PTR)g_pid) continue;
        HANDLE_ENTRY_EX_LOCAL *match = NULL;
        ULONG matches = 0;
        for (ULONG_PTR j = 0; j < yc; ++j) {
            HANDLE_ENTRY_EX_LOCAL *ye = &y->Handles[j];
            if (ye->UniqueProcessId == (ULONG_PTR)g_pid &&
                ye->HandleValue == xe->HandleValue) { match = ye; ++matches; }
        }
        if (matches != 1 || !match ||
            xe->GrantedAccess != match->GrantedAccess ||
            xe->ObjectTypeIndex != match->ObjectTypeIndex ||
            xe->HandleAttributes != match->HandleAttributes ||
            xe->Object != match->Object) return FALSE;
    }
    for (ULONG_PTR j = 0; j < yc; ++j) {
        HANDLE_ENTRY_EX_LOCAL *ye = &y->Handles[j];
        if (ye->UniqueProcessId != (ULONG_PTR)g_pid) continue;
        if (!find_entry(x, alen, (HANDLE)ye->HandleValue)) return FALSE;
    }
    return TRUE;
}

static BOOL report_path_is_absolute_and_fixed(const WCHAR *path)
{
    const WCHAR *leaf = path;
    SIZE_T length = wlen(path);
    if (!path || length < 4) return FALSE;
    if (!(((path[0] >= L'A' && path[0] <= L'Z') ||
           (path[0] >= L'a' && path[0] <= L'z')) &&
          path[1] == L':' && path[2] == L'\\') &&
        !(path[0] == L'\\' && path[1] == L'\\'))
        return FALSE;
    for (SIZE_T i = 0; i < length; ++i)
        if (path[i] == L'\\') leaf = path + i + 1;
    return weq(leaf, L"helper-report.txt");
}

static BOOL parse_command_line(void)
{
    const WCHAR *p = GetCommandLineW();
    SIZE_T n;
    if (!p) return FALSE;
    if (*p == L'"') {
        ++p;
        while (*p && *p != L'"') ++p;
        if (*p != L'"') return FALSE;
        ++p;
    } else {
        while (*p && *p != L' ') ++p;
    }
    while (*p == L' ') ++p;
    n = 0;
    while (p[n] && p[n] != L' ' && n < 15) {
        g_case[n] = p[n];
        ++n;
    }
    g_case[n] = 0;
    if (n == 0 || (p[n] && p[n] != L' ')) return FALSE;
    p += n;
    while (*p == L' ') ++p;
    if (*p != L'"') return FALSE;
    ++p;
    n = 0;
    while (p[n] && p[n] != L'"' && n < MAX_PATH - 1) {
        g_report_path[n] = p[n];
        ++n;
    }
    if (!n || p[n] != L'"') return FALSE;
    g_report_path[n] = 0;
    p += n + 1;
    while (*p == L' ') ++p;
    if (*p != L'\0') return FALSE;
    return report_path_is_absolute_and_fixed(g_report_path);
}

static int run_case(void)
{
    HANDLE baseline_a = NULL, baseline_b = NULL, snap_a = NULL, snap_b = NULL;
    ULONG base_len_a = 0, base_len_b = 0, len_a = 0, len_b = 0;
    ULONG_PTR base_count_a = 0, base_count_b = 0, count_a = 0, count_b = 0;
    ULONG base_cap = 0, base_retries = 0;
    ULONG cap_a = 0, cap_b = 0, retries_a = 0, retries_b = 0;
    ULONG_PTR unexpected_a = 0, unexpected_b = 0, missing_a = 0, missing_b = 0;
    DWORD handle_count_a = 0, handle_count_b = 0;
    BOOL baseline_ok = FALSE, fixture_a_ok = FALSE, inspect_ok = FALSE;
    BOOL final_ok = FALSE, stable = FALSE, count_crosscheck = FALSE;
    int result = RESULT_INCONCLUSIVE;
    HANDLE self = GetCurrentProcess();
    g_pid = GetCurrentProcessId();
    g_tid = GetCurrentThreadId();

    if (!resolve_apis() || !no_thread_impersonation() ||
        !capture_identity()) goto done;

    /* Capture a stable pre-fixture inventory; it is a delta baseline, not a safety allowlist. */
    if (!snapshot(&baseline_a, &base_len_a, &base_count_a)) goto done;
    if (!snapshot(&baseline_b, &base_len_b, &base_count_b)) goto done;
    base_cap = g_last_snapshot_capacity;
    base_retries = g_last_snapshot_retries;
    baseline_ok = snapshots_equal(baseline_a, base_len_a, baseline_b, base_len_b);
    if (!baseline_ok || base_count_a != base_count_b) goto report_baseline_failure;

    if (!make_fixture()) goto done;
    if (weq(g_case, L"HAT-02") || weq(g_case, L"HAT-03") ||
        weq(g_case, L"HAT-04") || weq(g_case, L"HAT-05") ||
        weq(g_case, L"HAT-06") || weq(g_case, L"HAT-10"))
        g_expected_reject = TRUE;

    if (!verify_identity() ||
        !GetProcessHandleCount(self, &handle_count_a) ||
        !snapshot(&snap_a, &len_a, &count_a)) goto done;
    cap_a = g_last_snapshot_capacity;
    retries_a = g_last_snapshot_retries;
    fixture_a_ok = validate_snapshot_manifest(
        snap_a, len_a, baseline_a, base_len_a, NULL);
    inspect_ok = inspect_fixture();

    if (!verify_identity() || !snapshot(&snap_b, &len_b, &count_b) ||
        !GetProcessHandleCount(self, &handle_count_b)) goto done;
    cap_b = g_last_snapshot_capacity;
    retries_b = g_last_snapshot_retries;
    final_ok = validate_snapshot_manifest(
        snap_b, len_b, baseline_a, base_len_a, NULL);
    count_manifest_differences(snap_a, len_a, baseline_a, base_len_a,
                               &unexpected_a, &missing_a);
    count_manifest_differences(snap_b, len_b, baseline_a, base_len_a,
                               &unexpected_b, &missing_b);
    stable = snapshots_equal(snap_a, len_a, snap_b, len_b);
    count_crosscheck = handle_count_a == (DWORD)count_a &&
                       handle_count_b == (DWORD)count_b;

    append_text(L"TEST=NATIVE-JOB-04-HANDLE-AUDIT-01\r\n");
    append_text(L"CASE="); append_text(g_case); append_text(L"\r\n");
    append_decimal(L"PID", g_pid);
    append_decimal(L"TID", g_tid);
    append_hex(L"CREATION_TIME_LOW", g_creation.dwLowDateTime);
    append_hex(L"CREATION_TIME_HIGH", g_creation.dwHighDateTime);
    append_text(L"HELPER_VERSION=2\r\n");
    append_text(L"PHASE=POST_SNAPSHOT_B\r\n");
    append_text(L"PROCESS_ARCHITECTURE=x64\r\n");
    append_text(L"API_RESOLUTION=PASS\r\n");
    append_decimal(L"BASELINE_TARGET_HANDLES", (ULONG)base_count_a);
    append_decimal(L"BASELINE_A_RETURNED_BYTES", base_len_a);
    append_decimal(L"BASELINE_B_RETURNED_BYTES", base_len_b);
    append_decimal(L"BASELINE_CAPACITY_BYTES", base_cap);
    append_decimal(L"BASELINE_RETRIES", base_retries);
    append_text(baseline_ok ? L"BASELINE_STABILITY=PASS\r\n" :
                               L"BASELINE_STABILITY=FAIL\r\n");
    append_decimal(L"AUDIT_DUPLICATES_CREATED", g_audit_duplicates_created);
    append_decimal(L"AUDIT_DUPLICATES_CLOSED", g_audit_duplicates_closed);
    append_hex(L"LAST_NTSTATUS", g_last_ntstatus);
    append_hex(L"LAST_WIN32_ERROR", g_last_win32_error);
    append_decimal(L"SNAPSHOT_A_CAPACITY_BYTES", cap_a);
    append_decimal(L"SNAPSHOT_A_RETURNED_BYTES", len_a);
    append_decimal(L"SNAPSHOT_A_RETRIES", retries_a);
    append_decimal(L"SNAPSHOT_B_CAPACITY_BYTES", cap_b);
    append_decimal(L"SNAPSHOT_B_RETURNED_BYTES", len_b);
    append_decimal(L"SNAPSHOT_B_RETRIES", retries_b);
    append_decimal(L"SNAPSHOT_A_TARGET_HANDLES", (ULONG)count_a);
    append_decimal(L"SNAPSHOT_B_TARGET_HANDLES", (ULONG)count_b);
    append_decimal(L"EXPECTED_FIXTURE_HANDLE_COUNT", 10);
    append_decimal(L"SNAPSHOT_A_UNEXPECTED_HANDLES", (ULONG)unexpected_a);
    append_decimal(L"SNAPSHOT_A_MISSING_HANDLES", (ULONG)missing_a);
    append_decimal(L"SNAPSHOT_B_UNEXPECTED_HANDLES", (ULONG)unexpected_b);
    append_decimal(L"SNAPSHOT_B_MISSING_HANDLES", (ULONG)missing_b);
    append_decimal(L"PROCESS_HANDLE_COUNT_BEFORE", handle_count_a);
    append_decimal(L"PROCESS_HANDLE_COUNT_AFTER", handle_count_b);
    append_fixture_evidence(snap_a, len_a);
    append_text(L"PAIR_IDENTITY_EVENT="); append_text(g_pair_identity_ok[0] ? L"PASS\r\n" : L"FAIL\r\n");
    append_text(L"PAIR_IDENTITY_SECTION="); append_text(g_pair_identity_ok[1] ? L"PASS\r\n" : L"FAIL\r\n");
    append_text(L"PAIR_IDENTITY_PROCESS="); append_text(g_pair_identity_ok[2] ? L"PASS\r\n" : L"FAIL\r\n");
    append_text(L"PAIR_IDENTITY_THREAD="); append_text(g_pair_identity_ok[3] ? L"PASS\r\n" : L"FAIL\r\n");
    append_text(L"PAIR_IDENTITY_JOB="); append_text(g_pair_identity_ok[4] ? L"PASS\r\n" : L"FAIL\r\n");
    append_text(L"TYPE_EVENT="); append_text(g_type_identity_ok[0] ? L"PASS\r\n" : L"FAIL\r\n");
    append_text(L"TYPE_SECTION="); append_text(g_type_identity_ok[1] ? L"PASS\r\n" : L"FAIL\r\n");
    append_text(L"TYPE_PROCESS="); append_text(g_type_identity_ok[2] ? L"PASS\r\n" : L"FAIL\r\n");
    append_text(L"TYPE_THREAD="); append_text(g_type_identity_ok[3] ? L"PASS\r\n" : L"FAIL\r\n");
    append_text(L"TYPE_JOB="); append_text(g_type_identity_ok[4] ? L"PASS\r\n" : L"FAIL\r\n");
    append_text(fixture_a_ok ? L"SNAPSHOT_A_FIXTURE=ACCEPT\r\n" :
                               L"SNAPSHOT_A_FIXTURE=REJECT\r\n");
    append_text(inspect_ok ? L"IDENTITY_AND_TYPE=PASS\r\n" : L"IDENTITY_AND_TYPE=REJECT\r\n");
    append_text(final_ok ? L"SNAPSHOT_B_FIXTURE=ACCEPT\r\n" :
                           L"SNAPSHOT_B_FIXTURE=REJECT\r\n");
    append_text(stable ? L"SNAPSHOTS=STABLE\r\n" : L"SNAPSHOTS=INCONSISTENT\r\n");
    append_text(count_crosscheck ? L"HANDLE_COUNT_CROSSCHECK=PASS\r\n" :
                                   L"HANDLE_COUNT_CROSSCHECK=FAIL\r\n");

    if (g_expected_reject) {
        BOOL rejected = FALSE;
        if (weq(g_case, L"HAT-02"))
            rejected = baseline_ok && !fixture_a_ok && !final_ok && stable &&
                count_crosscheck && count_a == base_count_a + 11 &&
                count_b == base_count_a + 11 && unexpected_a == 1 &&
                unexpected_b == 1 && g_audit_duplicates_created == 10 &&
                g_audit_duplicates_closed == 10;
        else if (weq(g_case, L"HAT-03"))
            rejected = baseline_ok && !fixture_a_ok && !final_ok && inspect_ok &&
                stable && count_crosscheck && count_a == base_count_a + 10 &&
                count_b == base_count_a + 10 && g_audit_duplicates_created == 10 &&
                g_audit_duplicates_closed == 10;
        else if (weq(g_case, L"HAT-04"))
            rejected = baseline_ok && !fixture_a_ok && !final_ok && !inspect_ok &&
                stable && count_crosscheck && count_a == base_count_a + 10 &&
                count_b == base_count_a + 10 && !g_pair_identity_ok[0] &&
                !g_type_identity_ok[0] && g_audit_duplicates_created == 10 &&
                g_audit_duplicates_closed == 10;
        else if (weq(g_case, L"HAT-05"))
            rejected = baseline_ok && !fixture_a_ok && !final_ok && inspect_ok &&
                stable && count_crosscheck && count_a == base_count_a + 10 &&
                count_b == base_count_a + 10 && g_audit_duplicates_created == 10 &&
                g_audit_duplicates_closed == 10;
        else if (weq(g_case, L"HAT-06"))
            rejected = baseline_ok && !fixture_a_ok && !final_ok && !inspect_ok &&
                stable && count_crosscheck && count_a == base_count_a + 9 &&
                count_b == base_count_a + 9 && missing_a == 1 && missing_b == 1;
        else if (weq(g_case, L"HAT-10"))
            rejected = baseline_ok && fixture_a_ok && !final_ok && !stable &&
                count_crosscheck && count_a == base_count_a + 10 &&
                count_b == base_count_a + 11 && unexpected_b == 1 &&
                g_audit_duplicates_created == 10 && g_audit_duplicates_closed == 9;
        result = rejected ? RESULT_PASS : RESULT_REJECT;
        append_text(rejected ? L"RESULT=EXPECTED_REJECTION_OBSERVED\r\n" :
                                L"RESULT=INVALID_FIXTURE_ACCEPTED_OR_AMBIGUOUS\r\n");
    } else {
        BOOL accepted = baseline_ok && fixture_a_ok && inspect_ok && final_ok &&
            stable && count_crosscheck && count_a == base_count_a + 10 &&
            count_b == base_count_a + 10 &&
            g_audit_duplicates_created == 10 && g_audit_duplicates_closed == 10;
        result = accepted ? RESULT_PASS : RESULT_REJECT;
        append_text(accepted ? L"RESULT=PASS\r\n" : L"RESULT=FAIL_OR_INCONCLUSIVE\r\n");
    }
    append_decimal(L"PLANNED_EXIT_CODE", (ULONG)result);
    if (!append_report_file()) result = RESULT_INCONCLUSIVE;
    goto done;

report_baseline_failure:
    append_text(L"TEST=NATIVE-JOB-04-HANDLE-AUDIT-01\r\n");
    append_text(L"CASE="); append_text(g_case); append_text(L"\r\n");
    append_decimal(L"PID", g_pid);
    append_decimal(L"BASELINE_A_TARGET_HANDLES", (ULONG)base_count_a);
    append_decimal(L"BASELINE_B_TARGET_HANDLES", (ULONG)base_count_b);
    append_text(L"BASELINE_STABILITY=FAIL\r\n");
    append_text(L"RESULT=INCONCLUSIVE_BASELINE_UNSTABLE\r\n");
    append_decimal(L"PLANNED_EXIT_CODE", RESULT_INCONCLUSIVE);
    if (!append_report_file()) result = RESULT_INCONCLUSIVE;
done:
    if (baseline_a) HeapFree(GetProcessHeap(), 0, baseline_a);
    if (baseline_b) HeapFree(GetProcessHeap(), 0, baseline_b);
    if (snap_a) HeapFree(GetProcessHeap(), 0, snap_a);
    if (snap_b) HeapFree(GetProcessHeap(), 0, snap_b);
    (void)self;
    return result;
}

/* Link with /ENTRY:AuditEntry /SUBSYSTEM:WINDOWS /NODEFAULTLIB.
   No CRT startup, standard handles, or console subsystem are required. */
void WINAPI AuditEntry(void)
{
    int result;
    __security_init_cookie();
    if (!parse_command_line()) ExitProcess(RESULT_INCONCLUSIVE);
    if (!(weq(g_case, L"HAT-01") || weq(g_case, L"HAT-02") ||
          weq(g_case, L"HAT-03") || weq(g_case, L"HAT-04") ||
          weq(g_case, L"HAT-05") || weq(g_case, L"HAT-06") ||
          weq(g_case, L"HAT-10")))
        ExitProcess(RESULT_INCONCLUSIVE);
    result = run_case();
    ExitProcess((UINT)result);
}
