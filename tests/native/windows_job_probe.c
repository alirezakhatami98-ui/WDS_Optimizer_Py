/*
 * Fixed, benign Windows Job Object feasibility probe.
 *
 * This executable is test-only. It does not launch a shell, Python, plugins,
 * user-supplied commands, or arbitrary child executables. Its only child mode
 * writes one fixed marker file and exits.
 *
 * Build (from a Visual Studio Developer Command Prompt):
 *   cl /nologo /W4 /WX /DUNICODE /D_UNICODE /TC windows_job_probe.c
 *
 * Native execution is separately gated by the reviewed T8.3-C procedure.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
#include <stdint.h>
#include <string.h>
#include <strsafe.h>

#ifndef PROC_THREAD_ATTRIBUTE_JOB_LIST
#define PROC_THREAD_ATTRIBUTE_JOB_LIST \
    ProcThreadAttributeValue(13, FALSE, TRUE, FALSE)
#endif

#define PROBE_TIMEOUT_MS 10000UL
#define MARKER_TEXT L"WDS_FIXED_JOB_PROBE_V1\r\n"

static int fail(const wchar_t *operation)
{
    DWORD error = GetLastError();
    fwprintf(stderr, L"FAIL: %ls (Win32 error %lu)\n", operation, error);
    return 2;
}

static int write_fixed_marker(void)
{
    wchar_t temp_directory[MAX_PATH];
    wchar_t path[MAX_PATH];
    DWORD temp_length;
    HANDLE file;
    DWORD written = 0;
    DWORD expected = (DWORD)(wcslen(MARKER_TEXT) * sizeof(wchar_t));
    BOOL ok;
    temp_length = GetTempPathW(MAX_PATH, temp_directory);
    if (temp_length == 0 || temp_length >= MAX_PATH) return fail(L"GetTempPathW(child)");
    if (FAILED(StringCchPrintfW(
            path, ARRAYSIZE(path), L"%lsWDS-fixed-job-probe-%lu.txt",
            temp_directory, GetCurrentProcessId()
        ))) {
        SetLastError(ERROR_INSUFFICIENT_BUFFER);
        return fail(L"construct child marker path");
    }
    file = CreateFileW(
        path, GENERIC_WRITE, 0, NULL, CREATE_NEW,
        FILE_ATTRIBUTE_NORMAL, NULL
    );
    if (file == INVALID_HANDLE_VALUE) return fail(L"CreateFileW(marker)");
    ok = WriteFile(file, MARKER_TEXT, expected, &written, NULL);
    if (!ok || written != expected) {
        DWORD error = ok ? ERROR_WRITE_FAULT : GetLastError();
        CloseHandle(file);
        SetLastError(error);
        return fail(L"WriteFile(marker)");
    }
    if (!FlushFileBuffers(file)) {
        DWORD error = GetLastError();
        CloseHandle(file);
        SetLastError(error);
        return fail(L"FlushFileBuffers(marker)");
    }
    if (!CloseHandle(file)) return fail(L"CloseHandle(marker)");
    return 0;
}

static BOOL marker_matches(const wchar_t *path)
{
    wchar_t buffer[64];
    DWORD read_count = 0;
    DWORD expected = (DWORD)(wcslen(MARKER_TEXT) * sizeof(wchar_t));
    HANDLE file = CreateFileW(
        path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
        FILE_ATTRIBUTE_NORMAL, NULL
    );
    BOOL result = FALSE;
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    if (ReadFile(file, buffer, sizeof(buffer), &read_count, NULL) &&
        read_count == expected &&
        memcmp(buffer, MARKER_TEXT, expected) == 0) {
        result = TRUE;
    }
    if (!CloseHandle(file)) return FALSE;
    return result;
}

static BOOL quote_argument(const wchar_t *input, wchar_t *output, size_t capacity)
{
    size_t used = 0;
    const wchar_t *p;
    if (capacity < 3) return FALSE;
    output[used++] = L'"';
    for (p = input; *p; ++p) {
        if (*p == L'"') {
            if (used + 2 >= capacity) return FALSE;
            output[used++] = L'\\';
            output[used++] = L'"';
        } else {
            if (used + 1 >= capacity) return FALSE;
            output[used++] = *p;
        }
    }
    if (used + 2 > capacity) return FALSE;
    output[used++] = L'"';
    output[used] = L'\0';
    return TRUE;
}

static int run_job_list_marker_probe(void)
{
    HANDLE job = NULL;
    HANDLE attribute_heap = NULL;
    LPPROC_THREAD_ATTRIBUTE_LIST attributes = NULL;
    SIZE_T attribute_bytes = 0;
    STARTUPINFOEXW startup;
    PROCESS_INFORMATION process;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits;
    HANDLE jobs[1];
    wchar_t executable[MAX_PATH];
    wchar_t temp_directory[MAX_PATH];
    wchar_t marker_path[MAX_PATH];
    DWORD executable_length;
    DWORD temp_length;
    wchar_t quoted_executable[MAX_PATH * 2];
    wchar_t command_line[MAX_PATH * 5];
    DWORD wait_result;
    DWORD exit_code = 0;
    DWORD resume_count;
    BOOL in_job = FALSE;
    BOOL created = FALSE;
    BOOL attributes_initialized = FALSE;
    int result = 2;

    ZeroMemory(&startup, sizeof(startup));
    ZeroMemory(&process, sizeof(process));
    ZeroMemory(&limits, sizeof(limits));
    startup.StartupInfo.cb = sizeof(startup);

    executable_length = GetModuleFileNameW(NULL, executable, MAX_PATH);
    if (executable_length == 0 || executable_length >= MAX_PATH) {
        return fail(L"GetModuleFileNameW");
    }
    temp_length = GetTempPathW(MAX_PATH, temp_directory);
    if (temp_length == 0 || temp_length >= MAX_PATH) return fail(L"GetTempPathW");
    if (!quote_argument(executable, quoted_executable, ARRAYSIZE(quoted_executable)) ||
        FAILED(StringCchPrintfW(
            command_line, ARRAYSIZE(command_line),
            L"%ls --fixed-marker-child",
            quoted_executable
        ))) {
        SetLastError(ERROR_INSUFFICIENT_BUFFER);
        return fail(L"construct fixed command line");
    }

    job = CreateJobObjectW(NULL, NULL);
    if (!job) return fail(L"CreateJobObjectW");
    if (!SetHandleInformation(job, HANDLE_FLAG_INHERIT, 0)) {
        fail(L"SetHandleInformation(job)");
        goto cleanup;
    }

    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(
            job, JobObjectExtendedLimitInformation,
            &limits, sizeof(limits)
        )) {
        fail(L"SetInformationJobObject");
        goto cleanup;
    }

    InitializeProcThreadAttributeList(NULL, 1, 0, &attribute_bytes);
    if (GetLastError() != ERROR_INSUFFICIENT_BUFFER || attribute_bytes == 0) {
        fail(L"InitializeProcThreadAttributeList(size)");
        goto cleanup;
    }
    attribute_heap = HeapAlloc(GetProcessHeap(), 0, attribute_bytes);
    if (!attribute_heap) {
        SetLastError(ERROR_NOT_ENOUGH_MEMORY);
        fail(L"HeapAlloc(attribute list)");
        goto cleanup;
    }
    attributes = (LPPROC_THREAD_ATTRIBUTE_LIST)attribute_heap;
    if (!InitializeProcThreadAttributeList(attributes, 1, 0, &attribute_bytes)) {
        fail(L"InitializeProcThreadAttributeList");
        goto cleanup;
    }
    attributes_initialized = TRUE;
    jobs[0] = job;
    if (!UpdateProcThreadAttribute(
            attributes, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST,
            jobs, sizeof(jobs), NULL, NULL
        )) {
        fail(L"UpdateProcThreadAttribute(JOB_LIST)");
        goto cleanup;
    }

    startup.lpAttributeList = attributes;
    if (!CreateProcessW(
            executable, command_line, NULL, NULL, FALSE,
            CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT |
                EXTENDED_STARTUPINFO_PRESENT,
            NULL, temp_directory, &startup.StartupInfo, &process
        )) {
        fail(L"CreateProcessW(CREATE_SUSPENDED, JOB_LIST)");
        goto cleanup;
    }
    created = TRUE;
    if (FAILED(StringCchPrintfW(
            marker_path, ARRAYSIZE(marker_path),
            L"%lsWDS-fixed-job-probe-%lu.txt",
            temp_directory, process.dwProcessId
        ))) {
        SetLastError(ERROR_INSUFFICIENT_BUFFER);
        fail(L"construct expected marker path");
        goto cleanup;
    }

    if (!IsProcessInJob(process.hProcess, job, &in_job)) {
        fail(L"IsProcessInJob(before ResumeThread)");
        goto cleanup;
    }
    if (!in_job) {
        fwprintf(stderr, L"FAIL: process was not in the expected Job before resume\n");
        goto cleanup;
    }
    fwprintf(stdout, L"PASS: IsProcessInJob=TRUE while primary thread is suspended\n");

    resume_count = ResumeThread(process.hThread);
    if (resume_count == (DWORD)-1) {
        fail(L"ResumeThread");
        goto cleanup;
    }
    if (resume_count != 1) {
        fwprintf(stderr, L"FAIL: unexpected previous suspend count %lu\n", resume_count);
        goto cleanup;
    }

    wait_result = WaitForSingleObject(process.hProcess, PROBE_TIMEOUT_MS);
    if (wait_result != WAIT_OBJECT_0) {
        if (wait_result == WAIT_FAILED) fail(L"WaitForSingleObject(child)");
        else fwprintf(stderr, L"FAIL: child wait timed out\n");
        goto cleanup;
    }
    if (!GetExitCodeProcess(process.hProcess, &exit_code)) {
        fail(L"GetExitCodeProcess");
        goto cleanup;
    }
    if (exit_code != 0 || !marker_matches(marker_path)) {
        fwprintf(stderr, L"FAIL: fixed child did not produce the expected marker (exit=%lu)\n", exit_code);
        goto cleanup;
    }
    fwprintf(stdout, L"PASS: fixed child ran only after Job membership verification\n");
    result = 0;

cleanup:
    if (created && result != 0) {
        DWORD cleanup_wait;

        if (job && !TerminateJobObject(job, 2)) {
            fail(L"TerminateJobObject(cleanup)");
            result = 3;
        }

        cleanup_wait = WaitForSingleObject(process.hProcess, PROBE_TIMEOUT_MS);
        if (cleanup_wait != WAIT_OBJECT_0) {
            if (cleanup_wait == WAIT_FAILED) {
                fail(L"WaitForSingleObject(cleanup)");
                result = 3;
            } else {
                fwprintf(stderr, L"WARNING: process did not exit after Job termination; forcing termination\n");
            }

            if (!TerminateProcess(process.hProcess, 2)) {
                fail(L"TerminateProcess(cleanup)");
                result = 3;
            }
            cleanup_wait = WaitForSingleObject(process.hProcess, PROBE_TIMEOUT_MS);
        }

        if (cleanup_wait != WAIT_OBJECT_0) {
            if (cleanup_wait == WAIT_FAILED) {
                fail(L"WaitForSingleObject(after force)");
                result = 3;
            } else {
                fwprintf(stderr, L"WARNING: process still active; closing the final Job handle to enforce kill-on-close\n");
            }

            if (job) {
                if (CloseHandle(job)) {
                    job = NULL;
                } else {
                    fail(L"CloseHandle(job during cleanup)");
                    result = 3;
                }
            }

            cleanup_wait = WaitForSingleObject(process.hProcess, PROBE_TIMEOUT_MS);
        }

        if (cleanup_wait != WAIT_OBJECT_0) {
            if (cleanup_wait == WAIT_FAILED) {
                fail(L"WaitForSingleObject(after Job close)");
            } else {
                fwprintf(stderr, L"FATAL: process exit remains unconfirmed after termination attempts; preserve this test environment and any marker evidence\n");
            }
            result = 3;
        }
    }

    if (process.hThread && !CloseHandle(process.hThread)) {
        fail(L"CloseHandle(thread)");
        result = 3;
    }

    if (process.hProcess && !CloseHandle(process.hProcess)) {
        fail(L"CloseHandle(process)");
        result = 3;
    }

    if (attributes_initialized) DeleteProcThreadAttributeList(attributes);

    if (attribute_heap && !HeapFree(GetProcessHeap(), 0, attribute_heap)) {
        fail(L"HeapFree(attribute list)");
        result = 3;
    }

    if (job) {
        if (CloseHandle(job)) {
            job = NULL;
        } else {
            fail(L"CloseHandle(job)");
            result = 3;
        }
    }

    if (created && result != 0 && process.hProcess) {
        DWORD final_wait = WaitForSingleObject(process.hProcess, 0);
        if (final_wait != WAIT_OBJECT_0) {
            if (final_wait == WAIT_FAILED) {
                fail(L"WaitForSingleObject(final confirmation)");
            } else {
                fwprintf(stderr, L"FATAL: process exit could not be confirmed; do not treat cleanup as successful\n");
            }
            result = 3;
        }
    }

    if (result == 0 && !DeleteFileW(marker_path)) {
        fail(L"DeleteFileW(marker)");
        result = 3;
    }
    return result;
}

int wmain(int argc, wchar_t **argv)
{
    if (argc == 2 && wcscmp(argv[1], L"--fixed-marker-child") == 0) {
        return write_fixed_marker();
    }
    if (argc == 1) {
        return run_job_list_marker_probe();
    }
    fwprintf(stderr, L"Usage: windows_job_probe.exe [internal fixed mode]\n");
    return 64;
}
