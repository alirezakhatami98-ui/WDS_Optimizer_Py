/*
 * Fixed, benign NATIVE-JOB-03 breakaway-denial probe.
 *
 * The Owner creates a disposable Job without either breakaway limit, starts
 * this same executable suspended in that Job, verifies exact membership,
 * then resumes it. The in-Job probe makes exactly one fixed
 * CREATE_BREAKAWAY_FROM_JOB attempt. An unexpectedly created child remains
 * suspended and is terminated through its exact process handle.
 *
 * No shell, Python, plugin, arbitrary command, caller-selected path, or
 * production component is launched. Compile and native execution are gated
 * separately from this source implementation.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
#include <strsafe.h>
#include <objbase.h>

#pragma comment(lib, "ole32.lib")

#ifndef PROC_THREAD_ATTRIBUTE_JOB_LIST
#define PROC_THREAD_ATTRIBUTE_JOB_LIST \
    ProcThreadAttributeValue(13, FALSE, TRUE, FALSE)
#endif

#define WAIT_MS 10000UL
#define ID_CHARS 39
#define REPORT_CHARS 512

typedef struct ProbePaths {
    wchar_t directory[MAX_PATH];
    wchar_t report[MAX_PATH];
} ProbePaths;

static int fail(const wchar_t *operation)
{
    DWORD error = GetLastError();
    fwprintf(stderr, L"FAIL: %ls (Win32 error %lu)\n", operation, error);
    return 2;
}

/* A failed close is a cleanup failure; retain the handle value for diagnosis. */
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

static BOOL write_report(const wchar_t *path, const wchar_t *result,
                         DWORD error, DWORD child_pid, const wchar_t *child_job_state,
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

static int breakaway_probe(const wchar_t *id)
{
    ProbePaths paths;
    wchar_t command[MAX_PATH * 4];
    PROCESS_INFORMATION unexpected;
    BOOL in_any_job = FALSE;
    const wchar_t *child_job_state = L"UNKNOWN";
    DWORD create_error = ERROR_SUCCESS;
    DWORD wait_result;
    BOOL child_exit_confirmed = FALSE;
    int result = 3;

    ZeroMemory(&paths, sizeof(paths));
    ZeroMemory(&unexpected, sizeof(unexpected));
    if (!make_paths(id, &paths)) return fail(L"make_paths(probe)");

    if (!executable_command(L"--unexpected-child", id,
                            command, ARRAYSIZE(command))) {
        SetLastError(ERROR_INSUFFICIENT_BUFFER);
        fail(L"build fixed breakaway child command");
        (void)write_report(paths.report, L"INCONCLUSIVE_COMMAND_BUILD",
                           ERROR_INSUFFICIENT_BUFFER, 0, L"FALSE", FALSE);
        return 3;
    }

    /* The Owner separately verified membership in this exact Job pre-resume. */
    if (!IsProcessInJob(GetCurrentProcess(), NULL, &in_any_job)) {
        DWORD membership_error = GetLastError();
        fail(L"IsProcessInJob(current probe)");
        (void)write_report(paths.report, L"INCONCLUSIVE_MEMBERSHIP_QUERY",
                           membership_error, 0, L"FALSE", FALSE);
        return 3;
    }
    if (!in_any_job) {
        SetLastError(ERROR_INVALID_STATE);
        fail(L"probe is not in a Job immediately before breakaway attempt");
        (void)write_report(paths.report, L"INCONCLUSIVE_CALLER_NOT_IN_JOB",
                           ERROR_INVALID_STATE, 0, L"FALSE", FALSE);
        return 3;
    }

    if (!CreateProcessW(NULL, command, NULL, NULL, FALSE,
            CREATE_BREAKAWAY_FROM_JOB | CREATE_SUSPENDED |
                CREATE_UNICODE_ENVIRONMENT,
            NULL, paths.directory, NULL, &unexpected)) {
        create_error = GetLastError();
        if (create_error == ERROR_ACCESS_DENIED) {
            fwprintf(stdout, L"PASS: breakaway creation denied with ERROR_ACCESS_DENIED\n");
            if (!write_report(paths.report, L"EXPECTED_ACCESS_DENIED",
                              create_error, 0, L"NOT_CREATED", FALSE)) {
                fail(L"write expected-denial report");
                return 3;
            }
            return 0;
        }
        fwprintf(stderr, L"INCONCLUSIVE: breakaway creation failed with Win32 error %lu\n",
                 create_error);
        (void)write_report(paths.report, L"INCONCLUSIVE_OTHER_CREATE_ERROR",
                           create_error, 0, L"NOT_CREATED", FALSE);
        return 3;
    }

    /* Unexpected child is still suspended. Never call ResumeThread. */
    if (IsProcessInJob(unexpected.hProcess, NULL, &in_any_job)) {
        child_job_state = in_any_job ? L"TRUE" : L"FALSE";
    } else {
        fail(L"IsProcessInJob(unexpected suspended child)");
    }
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
        else {
            SetLastError(WAIT_TIMEOUT);
            fail(L"unexpected child exit timeout");
        }

        /* Retry only through the exact process handle; never use its PID. */
        if (!TerminateProcess(unexpected.hProcess, 74)) {
            DWORD terminate_error = GetLastError();
            if (terminate_error != ERROR_ACCESS_DENIED) {
                SetLastError(terminate_error);
                fail(L"TerminateProcess(retry exact unexpected suspended child)");
            }
        }
        wait_result = WaitForSingleObject(unexpected.hProcess, WAIT_MS);
        child_exit_confirmed = wait_result == WAIT_OBJECT_0;
        if (!child_exit_confirmed) {
            if (wait_result == WAIT_FAILED)
                fail(L"final wait unexpected child exit after exact termination retry");
            else {
                SetLastError(WAIT_TIMEOUT);
                fail(L"FATAL: unexpected child exit remains unconfirmed after exact termination retry");
            }
        }
    }
    result = 3;
    (void)write_report(paths.report, L"FAIL_UNEXPECTED_CHILD_CREATED",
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
        fwprintf(stderr, L"FATAL: retaining unexpected child process handle until Probe exit; child exit is unconfirmed\n");
    }
    fwprintf(stderr, L"FAIL: breakaway child was unexpectedly created; it was never resumed\n");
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
    HANDLE job = NULL, attribute_heap = NULL;
    LPPROC_THREAD_ATTRIBUTE_LIST attributes = NULL;
    SIZE_T attribute_bytes = 0;
    STARTUPINFOEXW startup;
    PROCESS_INFORMATION probe;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits;
    HANDLE jobs[1];
    wchar_t command[MAX_PATH * 4];
    BOOL attributes_initialized = FALSE;
    BOOL in_job = FALSE;
    DWORD wait_result;
    int result = 3;

    ZeroMemory(&paths, sizeof(paths));
    ZeroMemory(&startup, sizeof(startup));
    ZeroMemory(&probe, sizeof(probe));
    ZeroMemory(&limits, sizeof(limits));
    startup.StartupInfo.cb = sizeof(startup);
    if (!make_paths(id, &paths)) return fail(L"make_paths(owner)");
    if (!CreateDirectoryW(paths.directory, NULL))
        return fail(L"CreateDirectoryW(unique run directory)");

    job = CreateJobObjectW(NULL, NULL);
    if (!job) { fail(L"CreateJobObjectW"); goto cleanup; }
    if (!SetHandleInformation(job, HANDLE_FLAG_INHERIT, 0)) {
        fail(L"SetHandleInformation(non-inheritable Job)"); goto cleanup;
    }
    /* Intentionally do not enable either breakaway limit. */
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation,
            &limits, sizeof(limits))) {
        fail(L"SetInformationJobObject"); goto cleanup;
    }

    InitializeProcThreadAttributeList(NULL, 1, 0, &attribute_bytes);
    if (GetLastError() != ERROR_INSUFFICIENT_BUFFER || attribute_bytes == 0) {
        fail(L"InitializeProcThreadAttributeList(size)"); goto cleanup;
    }
    attribute_heap = HeapAlloc(GetProcessHeap(), 0, attribute_bytes);
    if (!attribute_heap) {
        SetLastError(ERROR_NOT_ENOUGH_MEMORY);
        fail(L"HeapAlloc(attribute list)"); goto cleanup;
    }
    attributes = (LPPROC_THREAD_ATTRIBUTE_LIST)attribute_heap;
    if (!InitializeProcThreadAttributeList(attributes, 1, 0, &attribute_bytes)) {
        fail(L"InitializeProcThreadAttributeList"); goto cleanup;
    }
    attributes_initialized = TRUE;
    jobs[0] = job;
    if (!UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST,
            jobs, sizeof(jobs), NULL, NULL)) {
        fail(L"UpdateProcThreadAttribute(JOB_LIST)"); goto cleanup;
    }
    if (!executable_command(L"--probe", id, command, ARRAYSIZE(command))) {
        SetLastError(ERROR_INSUFFICIENT_BUFFER);
        fail(L"build fixed probe command"); goto cleanup;
    }
    startup.lpAttributeList = attributes;
    if (!CreateProcessW(NULL, command, NULL, NULL, FALSE,
            CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT |
                EXTENDED_STARTUPINFO_PRESENT,
            NULL, paths.directory, &startup.StartupInfo, &probe)) {
        fail(L"CreateProcessW(suspended in Job)"); goto cleanup;
    }
    if (!IsProcessInJob(probe.hProcess, job, &in_job) || !in_job) {
        fail(L"verify exact Job membership before ResumeThread"); goto cleanup;
    }
    fwprintf(stdout, L"PASS: probe assigned to intended Job while suspended\n");
    if (ResumeThread(probe.hThread) != 1) {
        fail(L"ResumeThread(probe)"); goto cleanup;
    }
    if (!close_handle_checked(&probe.hThread,
                              L"CloseHandle(probe thread)")) {
        result = 3;
        goto cleanup;
    }

    wait_result = WaitForSingleObject(probe.hProcess, WAIT_MS);
    if (wait_result != WAIT_OBJECT_0) {
        if (wait_result == WAIT_FAILED) fail(L"wait probe process");
        else {
            SetLastError(WAIT_TIMEOUT);
            fail(L"probe process timeout");
        }
        goto cleanup;
    }
    if (GetExitCodeProcess(probe.hProcess, &wait_result) &&
        wait_result == 0 && read_expected_report(paths.report)) {
        fwprintf(stdout, L"PASS: one breakaway attempt returned ERROR_ACCESS_DENIED\n");
        result = 0;
    } else {
        fwprintf(stderr, L"FAIL/INCONCLUSIVE: probe did not produce the exact expected report\n");
    }

cleanup:
    if (result != 0 && probe.hProcess) {
        DWORD cleanup_wait;

        if (job && !TerminateJobObject(job, 91))
            fail(L"TerminateJobObject(failure cleanup)");

        cleanup_wait = WaitForSingleObject(probe.hProcess, WAIT_MS);
        if (cleanup_wait != WAIT_OBJECT_0) {
            if (cleanup_wait == WAIT_FAILED)
                fail(L"wait probe after Job termination");
            else {
                SetLastError(WAIT_TIMEOUT);
                fail(L"probe exit unconfirmed after Job termination");
            }

            /* Independently target the exact probe process if Job cleanup did
               not produce a confirmed exit. This is never a PID-based action. */
            if (!TerminateProcess(probe.hProcess, 92) &&
                GetLastError() != ERROR_ACCESS_DENIED)
                fail(L"TerminateProcess(exact probe process cleanup)");

            cleanup_wait = WaitForSingleObject(probe.hProcess, WAIT_MS);
            if (cleanup_wait != WAIT_OBJECT_0) {
                if (cleanup_wait == WAIT_FAILED)
                    fail(L"final wait after exact probe termination");
                else {
                    SetLastError(WAIT_TIMEOUT);
                    fail(L"FATAL: probe exit remains unconfirmed after exact termination");
                }
            }
        }
    }
    if (job && !close_handle_checked(&job, L"CloseHandle(Job)"))
        result = 3;
    if (attributes_initialized) DeleteProcThreadAttributeList(attributes);
    if (attribute_heap && !HeapFree(GetProcessHeap(), 0, attribute_heap)) {
        fail(L"HeapFree(attribute list)");
        result = 3;
    }
    if (probe.hThread &&
        !close_handle_checked(&probe.hThread, L"CloseHandle(probe thread cleanup)"))
        result = 3;
    if (probe.hProcess) {
        BOOL probe_exit_confirmed = FALSE;
        DWORD final_wait = WaitForSingleObject(probe.hProcess, WAIT_MS);
        if (final_wait == WAIT_OBJECT_0) {
            probe_exit_confirmed = TRUE;
        } else {
            if (final_wait == WAIT_FAILED) fail(L"wait probe before final handle close");
            else {
                SetLastError(WAIT_TIMEOUT);
                fail(L"FATAL: probe exit remains unconfirmed before final handle close");
            }
            result = 3;
        }

        if (probe_exit_confirmed &&
            !close_handle_checked(&probe.hProcess,
                                 L"CloseHandle(probe process cleanup)"))
            result = 3;
        else if (!probe_exit_confirmed)
            fwprintf(stderr, L"FATAL: retaining probe process handle until Owner exit; process exit is unconfirmed\n");
    }
    fwprintf(stdout, L"Evidence directory retained for review: %ls\n", paths.directory);
    return result;
}

int wmain(int argc, wchar_t **argv)
{
    if (argc == 3 && wcslen(argv[2]) == ID_CHARS - 1) {
        if (wcscmp(argv[1], L"--probe") == 0) return breakaway_probe(argv[2]);
        if (wcscmp(argv[1], L"--unexpected-child") == 0) {
            /* This mode must never execute: every such child is created suspended. */
            fwprintf(stderr, L"FATAL: unexpected child mode executed\n");
            return 90;
        }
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
