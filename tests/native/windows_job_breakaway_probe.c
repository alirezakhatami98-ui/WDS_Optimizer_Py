/*
 * Fixed, benign NATIVE-JOB-03 breakaway-denial probe.
 *
 * The Owner starts this executable suspended in a controlling Job and
 * verifies membership before resuming it. The Probe makes exactly one fixed
 * CREATE_BREAKAWAY_FROM_JOB attempt. An unexpected child is never resumed.
 *
 * The revised failure path uses a Probe-owned emergency kill-on-close Job,
 * plus an explicit, bounded coordination-handle list and a restricted child
 * process-handle duplicate into the Owner. No shell, Python, plugin, arbitrary
 * command, caller-selected path, or production component is launched.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
#include <stdlib.h>
#include <strsafe.h>
#include <objbase.h>

#pragma comment(lib, "ole32.lib")

#ifndef PROC_THREAD_ATTRIBUTE_JOB_LIST
#define PROC_THREAD_ATTRIBUTE_JOB_LIST ProcThreadAttributeValue(13, FALSE, TRUE, FALSE)
#endif
#ifndef PROC_THREAD_ATTRIBUTE_HANDLE_LIST
#define PROC_THREAD_ATTRIBUTE_HANDLE_LIST ProcThreadAttributeValue(2, FALSE, TRUE, FALSE)
#endif

#define WAIT_MS 10000UL
#define PROBE_ACK_WAIT_MS 20000UL
#define PROBE_CLEANUP_WAIT_MS 25000UL
#define ID_CHARS 39
#define REPORT_CHARS 512
#define CONTROL_READY 1L

typedef struct ProbePaths {
    wchar_t directory[MAX_PATH];
    wchar_t report[MAX_PATH];
} ProbePaths;

typedef struct ProbeControl {
    volatile LONG state;
    DWORD child_pid;
    ULONG_PTR probe_child_handle;
    FILETIME child_creation_time;
    LONG emergency_job_assigned;
    LONG child_exit_confirmed;
} ProbeControl;

static int fail(const wchar_t *operation)
{
    DWORD error = GetLastError();
    fwprintf(stderr, L"FAIL: %ls (Win32 error %lu)\n", operation, error);
    return 2;
}

static BOOL close_handle_checked(HANDLE *handle, const wchar_t *operation)
{
    if (!handle || !*handle || *handle == INVALID_HANDLE_VALUE) return TRUE;
    if (!CloseHandle(*handle)) {
        fail(operation);
        return FALSE;
    }
    *handle = NULL;
    return TRUE;
}

static BOOL make_paths(const wchar_t *id, ProbePaths *paths)
{
    wchar_t temp[MAX_PATH];
    DWORD length = GetTempPathW(ARRAYSIZE(temp), temp);
    if (length == 0 || length >= ARRAYSIZE(temp)) return FALSE;
    if (FAILED(StringCchPrintfW(paths->directory, ARRAYSIZE(paths->directory),
            L"%lsWDS-P2-JOB03-%ls", temp, id))) return FALSE;
    return SUCCEEDED(StringCchPrintfW(paths->report, ARRAYSIZE(paths->report),
            L"%ls\\breakaway-report.txt", paths->directory));
}

static BOOL executable_command(const wchar_t *mode, const wchar_t *id,
                               wchar_t *command, size_t capacity)
{
    wchar_t path[MAX_PATH];
    wchar_t quoted[MAX_PATH * 2];
    DWORD length = GetModuleFileNameW(NULL, path, ARRAYSIZE(path));
    if (length == 0 || length >= ARRAYSIZE(path)) return FALSE;
    if (FAILED(StringCchPrintfW(quoted, ARRAYSIZE(quoted), L"\"%ls\"", path)))
        return FALSE;
    return SUCCEEDED(StringCchPrintfW(command, capacity,
                                      L"%ls %ls %ls", quoted, mode, id));
}

static BOOL executable_probe_command(
    const wchar_t *id, HANDLE mapping, HANDLE ready, HANDLE acknowledgement,
    wchar_t *command, size_t capacity)
{
    wchar_t path[MAX_PATH];
    wchar_t quoted[MAX_PATH * 2];
    DWORD length = GetModuleFileNameW(NULL, path, ARRAYSIZE(path));
    if (length == 0 || length >= ARRAYSIZE(path)) return FALSE;
    if (FAILED(StringCchPrintfW(quoted, ARRAYSIZE(quoted), L"\"%ls\"", path)))
        return FALSE;
    return SUCCEEDED(StringCchPrintfW(
        command, capacity, L"%ls --probe %ls %llu %llu %llu",
        quoted, id,
        (unsigned long long)(ULONG_PTR)mapping,
        (unsigned long long)(ULONG_PTR)ready,
        (unsigned long long)(ULONG_PTR)acknowledgement));
}

static BOOL parse_handle(const wchar_t *text, HANDLE *handle)
{
    wchar_t *end = NULL;
    unsigned long long value;
    if (!text || !*text || !handle) return FALSE;
    value = _wcstoui64(text, &end, 10);
    if (!end || *end != L'\0' || value == 0 ||
        value > (unsigned long long)(ULONG_PTR)(~(ULONG_PTR)0)) return FALSE;
    *handle = (HANDLE)(ULONG_PTR)value;
    return TRUE;
}

static BOOL write_report(const wchar_t *path, const wchar_t *result,
                         DWORD error, DWORD child_pid,
                         const wchar_t *child_job_state,
                         BOOL child_exit_confirmed)
{
    wchar_t report[REPORT_CHARS];
    HANDLE file;
    DWORD written = 0;
    if (FAILED(StringCchPrintfW(report, ARRAYSIZE(report),
            L"RESULT=%ls\r\nWIN32_ERROR=%lu\r\nCHILD_PID=%lu\r\n"
            L"CHILD_IN_ANY_JOB=%ls\r\nCHILD_EXIT_CONFIRMED=%ls\r\n",
            result, error, child_pid, child_job_state,
            child_exit_confirmed ? L"TRUE" : L"FALSE"))) return FALSE;
    file = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_NEW,
                       FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    if (!WriteFile(file, report,
            (DWORD)(wcslen(report) * sizeof(wchar_t)), &written, NULL) ||
        written != (DWORD)(wcslen(report) * sizeof(wchar_t)) ||
        !FlushFileBuffers(file)) {
        DWORD write_error = GetLastError();
        CloseHandle(file);
        SetLastError(write_error);
        return FALSE;
    }
    return CloseHandle(file);
}

static BOOL validate_owner_child_handle(
    ProbeControl *control, HANDLE candidate)
{
    DWORD pid;
    FILETIME creation, exit_time, kernel_time, user_time;
    if (InterlockedCompareExchange(&control->state, 0, 0) != CONTROL_READY)
        return FALSE;
    if (!candidate || candidate == INVALID_HANDLE_VALUE) return FALSE;
    pid = GetProcessId(candidate);
    if (pid == 0 || pid != control->child_pid) return FALSE;
    if (!GetProcessTimes(candidate, &creation, &exit_time,
                         &kernel_time, &user_time)) return FALSE;
    if (CompareFileTime(&creation, &control->child_creation_time) != 0)
        return FALSE;
    return TRUE;
}

static int breakaway_probe(
    const wchar_t *id, HANDLE mapping, HANDLE ready,
    HANDLE acknowledgement)
{
    ProbePaths paths;
    wchar_t command[MAX_PATH * 4];
    PROCESS_INFORMATION unexpected;
    STARTUPINFOW child_startup;
    ProbeControl *control = NULL;
    HANDLE emergency_job = NULL;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION emergency_limits;
    BOOL in_any_job = FALSE;
    BOOL emergency_assigned = FALSE;
    BOOL child_exit_confirmed = FALSE;
    BOOL remote_published = FALSE;
    const wchar_t *child_job_state = L"UNKNOWN";
    DWORD create_error = ERROR_SUCCESS;
    DWORD wait_result;
    int result = 3;

    ZeroMemory(&paths, sizeof(paths));
    ZeroMemory(&unexpected, sizeof(unexpected));
    ZeroMemory(&child_startup, sizeof(child_startup));
    child_startup.cb = sizeof(child_startup);
    ZeroMemory(&emergency_limits, sizeof(emergency_limits));
    control = (ProbeControl *)MapViewOfFile(
        mapping, FILE_MAP_READ | FILE_MAP_WRITE, 0, 0, sizeof(*control));
    if (!control) return fail(L"MapViewOfFile(ProbeControl)");
    ZeroMemory(control, sizeof(*control));
    if (!make_paths(id, &paths)) goto cleanup;

    emergency_job = CreateJobObjectW(NULL, NULL);
    if (!emergency_job) { fail(L"CreateJobObjectW(emergency)"); goto cleanup; }
    if (!SetHandleInformation(emergency_job, HANDLE_FLAG_INHERIT, 0)) {
        fail(L"SetHandleInformation(emergency Job non-inheritable)");
        goto cleanup;
    }
    emergency_limits.BasicLimitInformation.LimitFlags =
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(emergency_job,
            JobObjectExtendedLimitInformation, &emergency_limits,
            sizeof(emergency_limits))) {
        fail(L"SetInformationJobObject(emergency Job)");
        goto cleanup;
    }

    if (!executable_command(L"--unexpected-child", id,
                            command, ARRAYSIZE(command))) {
        SetLastError(ERROR_INSUFFICIENT_BUFFER);
        fail(L"build fixed breakaway child command");
        (void)write_report(paths.report, L"INCONCLUSIVE_COMMAND_BUILD",
                           ERROR_INSUFFICIENT_BUFFER, 0, L"FALSE", FALSE);
        goto cleanup;
    }

    if (!IsProcessInJob(GetCurrentProcess(), NULL, &in_any_job)) {
        DWORD membership_error = GetLastError();
        fail(L"IsProcessInJob(current probe)");
        (void)write_report(paths.report, L"INCONCLUSIVE_MEMBERSHIP_QUERY",
                           membership_error, 0, L"UNKNOWN", FALSE);
        goto cleanup;
    }
    if (!in_any_job) {
        SetLastError(ERROR_INVALID_STATE);
        fail(L"probe is not in a Job immediately before breakaway attempt");
        (void)write_report(paths.report, L"INCONCLUSIVE_CALLER_NOT_IN_JOB",
                           ERROR_INVALID_STATE, 0, L"FALSE", FALSE);
        goto cleanup;
    }

    if (!CreateProcessW(NULL, command, NULL, NULL, FALSE,
            CREATE_BREAKAWAY_FROM_JOB | CREATE_SUSPENDED |
                CREATE_UNICODE_ENVIRONMENT,
            NULL, paths.directory, &child_startup, &unexpected)) {
        create_error = GetLastError();
        if (create_error == ERROR_ACCESS_DENIED) {
            fwprintf(stdout, L"PASS: breakaway creation denied with ERROR_ACCESS_DENIED\n");
            if (!write_report(paths.report, L"EXPECTED_ACCESS_DENIED",
                              create_error, 0, L"NOT_CREATED", FALSE)) {
                fail(L"write expected-denial report");
                goto cleanup;
            }
            result = 0;
            goto cleanup;
        }
        fwprintf(stderr, L"INCONCLUSIVE: breakaway creation failed with Win32 error %lu\n",
                 create_error);
        (void)write_report(paths.report, L"INCONCLUSIVE_OTHER_CREATE_ERROR",
                           create_error, 0, L"NOT_CREATED", FALSE);
        goto cleanup;
    }

    /* The unexpected child remains suspended for its entire lifetime. */
    if (IsProcessInJob(unexpected.hProcess, NULL, &in_any_job))
        child_job_state = in_any_job ? L"TRUE" : L"FALSE";
    else
        fail(L"IsProcessInJob(unexpected suspended child)");

    if (AssignProcessToJobObject(emergency_job, unexpected.hProcess)) {
        BOOL in_emergency = FALSE;
        if (IsProcessInJob(unexpected.hProcess, emergency_job, &in_emergency) &&
            in_emergency) {
            emergency_assigned = TRUE;
            InterlockedExchange(&control->emergency_job_assigned, 1);
        } else {
            fail(L"verify emergency Job membership");
        }
    } else {
        fail(L"AssignProcessToJobObject(emergency Job)");
    }

    {
        FILETIME exit_time, kernel_time, user_time;
        if (!GetProcessTimes(unexpected.hProcess,
                &control->child_creation_time, &exit_time,
                &kernel_time, &user_time)) {
            fail(L"GetProcessTimes(unexpected child)");
        } else {
            control->child_pid = unexpected.dwProcessId;
            control->probe_child_handle = (ULONG_PTR)unexpected.hProcess;
            InterlockedExchange(&control->state, CONTROL_READY);
            remote_published = TRUE;
            if (!SetEvent(ready))
                fail(L"SetEvent(child ready)");
            else
                (void)WaitForSingleObject(acknowledgement, PROBE_ACK_WAIT_MS);
        }
    }

    /* Probe independently attempts exact-handle termination as well. */
    if (!TerminateProcess(unexpected.hProcess, 73)) {
        DWORD terminate_error = GetLastError();
        if (terminate_error != ERROR_ACCESS_DENIED) {
            SetLastError(terminate_error);
            fail(L"TerminateProcess(exact unexpected suspended child)");
        }
    }
    wait_result = WaitForSingleObject(unexpected.hProcess, WAIT_MS);
    child_exit_confirmed = wait_result == WAIT_OBJECT_0;
    if (!child_exit_confirmed) {
        if (wait_result == WAIT_FAILED) fail(L"wait unexpected child exit");
        else { SetLastError(WAIT_TIMEOUT); fail(L"unexpected child exit timeout"); }
        if (!TerminateProcess(unexpected.hProcess, 74) &&
            GetLastError() != ERROR_ACCESS_DENIED)
            fail(L"TerminateProcess(retry exact unexpected suspended child)");
        wait_result = WaitForSingleObject(unexpected.hProcess, WAIT_MS);
        child_exit_confirmed = wait_result == WAIT_OBJECT_0;
        if (!child_exit_confirmed) {
            if (wait_result == WAIT_FAILED)
                fail(L"final wait unexpected child after exact termination retry");
            else {
                SetLastError(WAIT_TIMEOUT);
                fail(L"FATAL: unexpected child exit remains unconfirmed");
            }
        }
    }
    InterlockedExchange(&control->child_exit_confirmed,
                        child_exit_confirmed ? 1 : 0);
    (void)write_report(paths.report,
        remote_published ? L"FAIL_UNEXPECTED_CHILD_CREATED_HANDLE_PUBLISHED" :
                           L"FAIL_UNEXPECTED_CHILD_CREATED_NO_OWNER_HANDLE",
        ERROR_SUCCESS, unexpected.dwProcessId, child_job_state,
        child_exit_confirmed);

    if (!close_handle_checked(&unexpected.hThread,
                              L"CloseHandle(unexpected child thread)"))
        result = 3;
    if (child_exit_confirmed) {
        if (!close_handle_checked(&unexpected.hProcess,
                                  L"CloseHandle(unexpected child process)"))
            result = 3;
    } else {
        fwprintf(stderr, L"FATAL: child exit unconfirmed; retaining exact process handle until Probe exit\n");
        /* If assigned, the emergency Job's last-handle close is the fallback. */
        if (!emergency_assigned)
            fwprintf(stderr, L"FATAL: emergency Job assignment also failed; a suspended child may remain\n");
    }
    fwprintf(stderr, L"FAIL: breakaway child was unexpectedly created; it was never resumed\n");
    result = 3;

cleanup:
    if (unexpected.hThread)
        (void)close_handle_checked(&unexpected.hThread,
                                   L"CloseHandle(unexpected thread cleanup)");
    if (unexpected.hProcess) {
        DWORD final_wait = WaitForSingleObject(unexpected.hProcess, WAIT_MS);
        if (final_wait == WAIT_OBJECT_0) {
            (void)close_handle_checked(&unexpected.hProcess,
                                       L"CloseHandle(unexpected process cleanup)");
        } else {
            fwprintf(stderr, L"FATAL: retaining unexpected child handle until Probe exit\n");
        }
    }
    if (emergency_job) {
        if (!unexpected.hProcess || child_exit_confirmed) {
            if (!close_handle_checked(&emergency_job,
                                      L"CloseHandle(emergency Job)"))
                result = 3;
        }
        else if (emergency_assigned)
            fwprintf(stderr, L"Emergency Job handle retained until Probe exit\n");
        else
            fwprintf(stderr, L"No emergency containment was established; a suspended child may remain\n");
    }
    if (control && !UnmapViewOfFile(control)) {
        fail(L"UnmapViewOfFile(ProbeControl)");
        result = 3;
    }
    return result;
}

static BOOL read_expected_report(const wchar_t *path)
{
    wchar_t report[REPORT_CHARS];
    DWORD bytes = 0;
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL,
                              OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    static const wchar_t expected[] =
        L"RESULT=EXPECTED_ACCESS_DENIED\r\n"
        L"WIN32_ERROR=5\r\n"
        L"CHILD_PID=0\r\n"
        L"CHILD_IN_ANY_JOB=NOT_CREATED\r\n"
        L"CHILD_EXIT_CONFIRMED=FALSE\r\n";
    BOOL matches = FALSE;
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    if (ReadFile(file, report, sizeof(report) - sizeof(wchar_t), &bytes, NULL) &&
        bytes == (DWORD)(wcslen(expected) * sizeof(wchar_t))) {
        report[bytes / sizeof(wchar_t)] = L'\0';
        matches = wcscmp(report, expected) == 0;
    }
    if (!CloseHandle(file)) return FALSE;
    return matches;
}

static int owner_process(const wchar_t *id)
{
    ProbePaths paths;
    HANDLE job = NULL, mapping = NULL, ready = NULL, acknowledgement = NULL;
    HANDLE remote_child = NULL;
    HANDLE attribute_heap = NULL;
    LPPROC_THREAD_ATTRIBUTE_LIST attributes = NULL;
    SIZE_T attribute_bytes = 0;
    STARTUPINFOEXW startup;
    PROCESS_INFORMATION probe;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits;
    SECURITY_ATTRIBUTES inheritable_sa;
    HANDLE jobs[1];
    HANDLE inherited_handles[3];
    HANDLE waits[2];
    ProbeControl *control = NULL;
    wchar_t command[MAX_PATH * 4];
    BOOL attributes_initialized = FALSE;
    BOOL in_job = FALSE;
    BOOL remote_valid = FALSE;
    BOOL probe_exit_confirmed = FALSE;
    DWORD wait_result;
    int result = 3;

    ZeroMemory(&paths, sizeof(paths));
    ZeroMemory(&startup, sizeof(startup));
    ZeroMemory(&probe, sizeof(probe));
    ZeroMemory(&limits, sizeof(limits));
    ZeroMemory(&inheritable_sa, sizeof(inheritable_sa));
    startup.StartupInfo.cb = sizeof(startup);
    inheritable_sa.nLength = sizeof(inheritable_sa);
    inheritable_sa.bInheritHandle = TRUE;
    if (!make_paths(id, &paths)) return fail(L"make_paths(owner)");
    if (!CreateDirectoryW(paths.directory, NULL))
        return fail(L"CreateDirectoryW(unique run directory)");

    job = CreateJobObjectW(NULL, NULL);
    if (!job) { fail(L"CreateJobObjectW(controlling)"); goto cleanup; }
    if (!SetHandleInformation(job, HANDLE_FLAG_INHERIT, 0)) {
        fail(L"SetHandleInformation(controlling Job non-inheritable)");
        goto cleanup;
    }
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation,
            &limits, sizeof(limits))) {
        fail(L"SetInformationJobObject(controlling Job)"); goto cleanup;
    }

    mapping = CreateFileMappingW(INVALID_HANDLE_VALUE, &inheritable_sa,
        PAGE_READWRITE, 0, (DWORD)sizeof(ProbeControl), NULL);
    if (!mapping) { fail(L"CreateFileMappingW(control)"); goto cleanup; }
    control = (ProbeControl *)MapViewOfFile(mapping, FILE_MAP_READ | FILE_MAP_WRITE,
                                            0, 0, sizeof(*control));
    if (!control) { fail(L"MapViewOfFile(owner control)"); goto cleanup; }
    ZeroMemory(control, sizeof(*control));
    ready = CreateEventW(&inheritable_sa, TRUE, FALSE, NULL);
    acknowledgement = CreateEventW(&inheritable_sa, TRUE, FALSE, NULL);
    if (!ready || !acknowledgement) {
        fail(L"CreateEventW(coordination)"); goto cleanup;
    }
    InitializeProcThreadAttributeList(NULL, 2, 0, &attribute_bytes);
    if (GetLastError() != ERROR_INSUFFICIENT_BUFFER || attribute_bytes == 0) {
        fail(L"InitializeProcThreadAttributeList(size)"); goto cleanup;
    }
    attribute_heap = HeapAlloc(GetProcessHeap(), 0, attribute_bytes);
    if (!attribute_heap) {
        SetLastError(ERROR_NOT_ENOUGH_MEMORY);
        fail(L"HeapAlloc(attribute list)"); goto cleanup;
    }
    attributes = (LPPROC_THREAD_ATTRIBUTE_LIST)attribute_heap;
    if (!InitializeProcThreadAttributeList(attributes, 2, 0, &attribute_bytes)) {
        fail(L"InitializeProcThreadAttributeList"); goto cleanup;
    }
    attributes_initialized = TRUE;
    jobs[0] = job;
    if (!UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST,
            jobs, sizeof(jobs), NULL, NULL)) {
        fail(L"UpdateProcThreadAttribute(JOB_LIST)"); goto cleanup;
    }
    inherited_handles[0] = mapping;
    inherited_handles[1] = ready;
    inherited_handles[2] = acknowledgement;
    if (!UpdateProcThreadAttribute(attributes, 0,
            PROC_THREAD_ATTRIBUTE_HANDLE_LIST, inherited_handles,
            sizeof(inherited_handles), NULL, NULL)) {
        fail(L"UpdateProcThreadAttribute(non-Job HANDLE_LIST)"); goto cleanup;
    }
    if (!executable_probe_command(id, mapping, ready, acknowledgement,
            command, ARRAYSIZE(command))) {
        SetLastError(ERROR_INSUFFICIENT_BUFFER);
        fail(L"build fixed probe command"); goto cleanup;
    }
    startup.lpAttributeList = attributes;
    if (!CreateProcessW(NULL, command, NULL, NULL, TRUE,
            CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT |
                EXTENDED_STARTUPINFO_PRESENT,
            NULL, paths.directory, &startup.StartupInfo, &probe)) {
        fail(L"CreateProcessW(suspended Probe with explicit handle list)");
        goto cleanup;
    }
    if (!IsProcessInJob(probe.hProcess, job, &in_job) || !in_job) {
        fail(L"verify exact controlling Job membership before ResumeThread");
        goto cleanup;
    }
    fwprintf(stdout, L"PASS: probe assigned to intended Job while suspended\n");
    if (ResumeThread(probe.hThread) != 1) {
        fail(L"ResumeThread(probe)"); goto cleanup;
    }
    if (!close_handle_checked(&probe.hThread,
                              L"CloseHandle(probe thread)")) goto cleanup;

    waits[0] = ready;
    waits[1] = probe.hProcess;
    wait_result = WaitForMultipleObjects(2, waits, FALSE, WAIT_MS);
    if (wait_result == WAIT_OBJECT_0 ||
        InterlockedCompareExchange(&control->state, 0, 0) == CONTROL_READY) {
        HANDLE probe_child = (HANDLE)control->probe_child_handle;
        if (probe_child && DuplicateHandle(probe.hProcess, probe_child,
                GetCurrentProcess(), &remote_child,
                PROCESS_TERMINATE | SYNCHRONIZE |
                    PROCESS_QUERY_LIMITED_INFORMATION,
                FALSE, 0) &&
            validate_owner_child_handle(control, remote_child)) {
            remote_valid = TRUE;
            if (!TerminateProcess(remote_child, 81) &&
                GetLastError() != ERROR_ACCESS_DENIED)
                fail(L"Owner TerminateProcess(exact duplicated child handle)");
            wait_result = WaitForSingleObject(remote_child, WAIT_MS);
            if (wait_result != WAIT_OBJECT_0) {
                if (wait_result == WAIT_FAILED) fail(L"Owner wait duplicated child");
                else { SetLastError(WAIT_TIMEOUT); fail(L"Owner child wait timeout"); }
            }
        } else {
            fail(L"Owner could not duplicate/validate Probe child handle");
        }
        if (!SetEvent(acknowledgement))
            fail(L"SetEvent(Owner acknowledgement)");
        /* Unexpected child creation is always a failure, even after cleanup. */
        result = 3;
    } else if (wait_result == WAIT_FAILED) {
        fail(L"wait for Probe handoff or exit");
    } else if (wait_result == WAIT_TIMEOUT) {
        SetLastError(WAIT_TIMEOUT);
        fail(L"Probe handoff/exit timeout");
    }

    if (probe.hProcess) {
        DWORD probe_wait = WaitForSingleObject(probe.hProcess, WAIT_MS);
        probe_exit_confirmed = probe_wait == WAIT_OBJECT_0;
        if (!probe_exit_confirmed) {
            if (probe_wait == WAIT_FAILED) fail(L"wait Probe exit");
            else { SetLastError(WAIT_TIMEOUT); fail(L"Probe exit timeout"); }
        }
    }

    if (remote_valid) {
        DWORD child_wait = WaitForSingleObject(remote_child, WAIT_MS);
        if (child_wait != WAIT_OBJECT_0) {
            if (!TerminateProcess(remote_child, 82) &&
                GetLastError() != ERROR_ACCESS_DENIED)
                fail(L"Owner retry TerminateProcess(exact duplicated child)");
            child_wait = WaitForSingleObject(remote_child, WAIT_MS);
        }
        if (child_wait != WAIT_OBJECT_0) {
            if (child_wait == WAIT_FAILED) fail(L"final Owner wait duplicated child");
            else { SetLastError(WAIT_TIMEOUT); fail(L"FATAL: child exit unconfirmed by Owner"); }
            result = 3;
        }
    }

    if (probe_exit_confirmed && GetExitCodeProcess(probe.hProcess, &wait_result) &&
        wait_result == 0 && read_expected_report(paths.report) &&
        InterlockedCompareExchange(&control->state, 0, 0) == 0) {
        fwprintf(stdout, L"PASS: one breakaway attempt returned ERROR_ACCESS_DENIED\n");
        result = 0;
    } else if (result != 0) {
        fwprintf(stderr, L"FAIL/INCONCLUSIVE: Probe did not produce the exact expected report\n");
    }

cleanup:
    /* Recover a published remote handle even if its wake-up event failed. */
    if (!remote_valid && !remote_child && control &&
        InterlockedCompareExchange(&control->state, 0, 0) == CONTROL_READY) {
        if (control->probe_child_handle &&
            DuplicateHandle(probe.hProcess, (HANDLE)control->probe_child_handle,
                GetCurrentProcess(), &remote_child,
                PROCESS_TERMINATE | SYNCHRONIZE |
                    PROCESS_QUERY_LIMITED_INFORMATION,
                FALSE, 0) &&
            validate_owner_child_handle(control, remote_child))
            remote_valid = TRUE;
        else
            fail(L"validate published child handle during Owner cleanup");
    }
    if (result != 0 && job && probe.hProcess &&
        WaitForSingleObject(probe.hProcess, 0) != WAIT_OBJECT_0) {
        /*
         * Give Probe time to perform its own two exact-handle termination
         * attempts before the containing Job is used as the final fallback.
         * This matters when emergency-Job assignment and Owner-side handle
         * duplication both fail.
         */
        if (InterlockedCompareExchange(&control->state, 0, 0) == CONTROL_READY &&
            !SetEvent(acknowledgement))
            fail(L"SetEvent(Owner cleanup acknowledgement)");
        wait_result = WaitForSingleObject(probe.hProcess, PROBE_CLEANUP_WAIT_MS);
        if (wait_result != WAIT_OBJECT_0) {
            if (wait_result == WAIT_FAILED) fail(L"wait Probe self-cleanup");
            else { SetLastError(WAIT_TIMEOUT); fail(L"Probe self-cleanup timeout"); }
            if (!TerminateJobObject(job, 91))
                fail(L"TerminateJobObject(failure cleanup)");
            wait_result = WaitForSingleObject(probe.hProcess, WAIT_MS);
            if (wait_result != WAIT_OBJECT_0) {
                if (wait_result == WAIT_FAILED) fail(L"wait Probe after Job termination");
                else { SetLastError(WAIT_TIMEOUT); fail(L"Probe exit unconfirmed after Job termination"); }
                if (!TerminateProcess(probe.hProcess, 92) &&
                    GetLastError() != ERROR_ACCESS_DENIED)
                    fail(L"TerminateProcess(exact Probe cleanup)");
                wait_result = WaitForSingleObject(probe.hProcess, WAIT_MS);
            }
        }
        probe_exit_confirmed = wait_result == WAIT_OBJECT_0;
        if (!probe_exit_confirmed) result = 3;
    } else if (probe.hProcess &&
               WaitForSingleObject(probe.hProcess, 0) == WAIT_OBJECT_0) {
        probe_exit_confirmed = TRUE;
    }

    if (remote_valid && remote_child) {
        DWORD child_wait = WaitForSingleObject(remote_child, WAIT_MS);
        if (child_wait != WAIT_OBJECT_0) {
            if (!TerminateProcess(remote_child, 93) &&
                GetLastError() != ERROR_ACCESS_DENIED)
                fail(L"TerminateProcess(exact remote child final cleanup)");
            child_wait = WaitForSingleObject(remote_child, WAIT_MS);
        }
        if (child_wait == WAIT_OBJECT_0) {
            if (!close_handle_checked(&remote_child,
                                      L"CloseHandle(remote child)"))
                result = 3;
        }
        else
            fwprintf(stderr, L"FATAL: retaining Owner child handle; exit unconfirmed\n");
    }

    if (remote_child && !remote_valid) {
        if (!close_handle_checked(&remote_child,
                                  L"CloseHandle(unvalidated duplicated child)"))
            result = 3;
    }
    if (job) {
        if (!close_handle_checked(&job, L"CloseHandle(controlling Job)"))
            result = 3;
    }
    if (attributes_initialized) DeleteProcThreadAttributeList(attributes);
    if (attribute_heap && !HeapFree(GetProcessHeap(), 0, attribute_heap)) {
        fail(L"HeapFree(attribute list)"); result = 3;
    }
    if (probe.hThread)
        (void)close_handle_checked(&probe.hThread, L"CloseHandle(Probe thread cleanup)");
    if (probe.hProcess) {
        if (WaitForSingleObject(probe.hProcess, WAIT_MS) == WAIT_OBJECT_0)
            (void)close_handle_checked(&probe.hProcess, L"CloseHandle(Probe process)");
        else
            fwprintf(stderr, L"FATAL: retaining Probe process handle until Owner exit\n");
    }
    if (control && !UnmapViewOfFile(control)) {
        fail(L"UnmapViewOfFile(Owner control)");
        result = 3;
    }
    if (!close_handle_checked(&acknowledgement, L"CloseHandle(ack event)"))
        result = 3;
    if (!close_handle_checked(&ready, L"CloseHandle(ready event)"))
        result = 3;
    if (!close_handle_checked(&mapping, L"CloseHandle(control mapping)"))
        result = 3;
    fwprintf(stdout, L"Evidence directory retained for review: %ls\n", paths.directory);
    return result;
}

int wmain(int argc, wchar_t **argv)
{
    if (argc == 6 && wcslen(argv[2]) == ID_CHARS - 1) {
        HANDLE mapping, ready, acknowledgement;
        if (wcscmp(argv[1], L"--probe") != 0 ||
            !parse_handle(argv[3], &mapping) ||
            !parse_handle(argv[4], &ready) ||
            !parse_handle(argv[5], &acknowledgement)) {
            fwprintf(stderr, L"FAIL: invalid fixed Probe arguments\n");
            return 64;
        }
        return breakaway_probe(argv[2], mapping, ready,
                               acknowledgement);
    }
    if (argc == 3 && wcslen(argv[2]) == ID_CHARS - 1 &&
        wcscmp(argv[1], L"--unexpected-child") == 0) {
        fwprintf(stderr, L"FATAL: unexpected child mode executed\n");
        return 90;
    }
    if (argc == 1) {
        GUID guid;
        wchar_t id[ID_CHARS];
        if (FAILED(CoCreateGuid(&guid))) return fail(L"CoCreateGuid");
        if (StringFromGUID2(&guid, id, ARRAYSIZE(id)) != ID_CHARS)
            return fail(L"StringFromGUID2");
        return owner_process(id);
    }
    fwprintf(stderr, L"Usage: windows_job_breakaway_probe.exe [internal fixed mode]\n");
    return 64;
}
