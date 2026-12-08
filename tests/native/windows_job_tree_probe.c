/*
 * Fixed, benign NATIVE-JOB-02 feasibility probe.
 *
 * The owner creates one unnamed Job with KILL_ON_JOB_CLOSE. An observer is
 * started outside the Job and retains SYNCHRONIZE-only handles to the exact
 * root/child/grandchild processes. The owner then closes its sole Job handle.
 * The observer independently verifies that all three process handles signal.
 *
 * No shell, Python, plugin, arbitrary command, caller-selected path, or
 * production component is launched. Native execution is separately gated.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
#include <stdint.h>
#include <strsafe.h>
#include <objbase.h>

#pragma comment(lib, "ole32.lib")

#ifndef PROC_THREAD_ATTRIBUTE_JOB_LIST
#define PROC_THREAD_ATTRIBUTE_JOB_LIST \
    ProcThreadAttributeValue(13, FALSE, TRUE, FALSE)
#endif

#define WAIT_MS 10000UL
#define ID_CHARS 39
#define REPORT_TEXT L"ROOT=SIGNALED\r\nCHILD=SIGNALED\r\nGRANDCHILD=SIGNALED\r\n"
#define PID_LINE_CHARS 32

typedef struct ProbeNames {
    wchar_t directory[MAX_PATH];
    wchar_t hold_event[MAX_PATH];
    wchar_t ready_root[MAX_PATH];
    wchar_t ready_child[MAX_PATH];
    wchar_t ready_grandchild[MAX_PATH];
    wchar_t observer_go[MAX_PATH];
    wchar_t observer_ready[MAX_PATH];
    wchar_t observer_done[MAX_PATH];
    wchar_t root_pid[MAX_PATH];
    wchar_t child_pid[MAX_PATH];
    wchar_t grandchild_pid[MAX_PATH];
    wchar_t report[MAX_PATH];
} ProbeNames;

static int fail(const wchar_t *operation)
{
    DWORD error = GetLastError();
    fwprintf(stderr, L"FAIL: %ls (Win32 error %lu)\n", operation, error);
    return 2;
}

static BOOL make_names(const wchar_t *id, ProbeNames *n)
{
    wchar_t temp[MAX_PATH];
    DWORD length = GetTempPathW(ARRAYSIZE(temp), temp);
    if (length == 0 || length >= ARRAYSIZE(temp)) return FALSE;
    if (FAILED(StringCchPrintfW(n->directory, ARRAYSIZE(n->directory),
            L"%lsWDS-P2-JOB02-%ls", temp, id))) return FALSE;
#define NAME(field, suffix) \
    if (FAILED(StringCchPrintfW(n->field, ARRAYSIZE(n->field), \
            L"Local\\WDS-P2-JOB02-%ls-%ls", id, suffix))) return FALSE
    NAME(hold_event, L"hold");
    NAME(ready_root, L"root-ready");
    NAME(ready_child, L"child-ready");
    NAME(ready_grandchild, L"grandchild-ready");
    NAME(observer_go, L"observer-go");
    NAME(observer_ready, L"observer-ready");
    NAME(observer_done, L"observer-done");
#undef NAME
#define FILE_NAME(field, suffix) \
    if (FAILED(StringCchPrintfW(n->field, ARRAYSIZE(n->field), \
            L"%ls\\%ls", n->directory, suffix))) return FALSE
    FILE_NAME(root_pid, L"root.pid");
    FILE_NAME(child_pid, L"child.pid");
    FILE_NAME(grandchild_pid, L"grandchild.pid");
    FILE_NAME(report, L"observer-report.txt");
#undef FILE_NAME
    return TRUE;
}

static HANDLE open_event(const wchar_t *name, DWORD access)
{
    return OpenEventW(access, FALSE, name);
}

static BOOL write_pid_file(const wchar_t *path, DWORD pid)
{
    wchar_t line[PID_LINE_CHARS];
    HANDLE file;
    DWORD written = 0;
    if (FAILED(StringCchPrintfW(line, ARRAYSIZE(line), L"%lu\r\n", pid)))
        return FALSE;
    file = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_NEW,
                       FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    if (!WriteFile(file, line, (DWORD)(wcslen(line) * sizeof(wchar_t)),
                   &written, NULL) ||
        written != (DWORD)(wcslen(line) * sizeof(wchar_t)) ||
        !FlushFileBuffers(file)) {
        DWORD error = GetLastError();
        CloseHandle(file);
        SetLastError(error);
        return FALSE;
    }
    return CloseHandle(file);
}

static BOOL read_pid_file(const wchar_t *path, DWORD *pid)
{
    wchar_t line[PID_LINE_CHARS];
    DWORD read_count = 0;
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL,
                              OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    wchar_t *end = NULL;
    unsigned long value;
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    if (!ReadFile(file, line, sizeof(line) - sizeof(wchar_t),
                  &read_count, NULL) || read_count < 4 ||
        read_count % sizeof(wchar_t) != 0) {
        CloseHandle(file);
        SetLastError(ERROR_INVALID_DATA);
        return FALSE;
    }
    line[read_count / sizeof(wchar_t)] = L'\0';
    if (!CloseHandle(file)) return FALSE;
    value = wcstoul(line, &end, 10);
    if (end == line || value == 0 || value > MAXDWORD ||
        (*end != L'\r' && *end != L'\n')) {
        SetLastError(ERROR_INVALID_DATA);
        return FALSE;
    }
    *pid = (DWORD)value;
    return TRUE;
}

static BOOL quote_executable(wchar_t *out, size_t capacity)
{
    wchar_t path[MAX_PATH];
    DWORD length = GetModuleFileNameW(NULL, path, ARRAYSIZE(path));
    if (length == 0 || length >= ARRAYSIZE(path)) return FALSE;
    return SUCCEEDED(StringCchPrintfW(out, capacity, L"\"%ls\"", path));
}

static BOOL make_command(const wchar_t *mode, const wchar_t *id,
                         wchar_t *command, size_t capacity)
{
    wchar_t quoted[MAX_PATH * 2];
    if (!quote_executable(quoted, ARRAYSIZE(quoted))) return FALSE;
    return SUCCEEDED(StringCchPrintfW(command, capacity,
                                      L"%ls %ls %ls", quoted, mode, id));
}

static BOOL wait_named_event(const wchar_t *name)
{
    HANDLE event = open_event(name, SYNCHRONIZE);
    DWORD wait_result;
    DWORD error = ERROR_SUCCESS;
    if (!event) return FALSE;
    wait_result = WaitForSingleObject(event, WAIT_MS);
    if (wait_result == WAIT_TIMEOUT) {
        error = WAIT_TIMEOUT;
    } else if (wait_result == WAIT_FAILED) {
        error = GetLastError();
    } else if (wait_result != WAIT_OBJECT_0) {
        error = ERROR_INVALID_FUNCTION;
    }
    if (!CloseHandle(event) && error == ERROR_SUCCESS) {
        error = GetLastError();
    }
    if (error != ERROR_SUCCESS) {
        SetLastError(error);
        return FALSE;
    }
    return TRUE;
}

static BOOL wait_event(HANDLE event)
{
    DWORD result = WaitForSingleObject(event, WAIT_MS);
    if (result == WAIT_OBJECT_0) return TRUE;
    if (result == WAIT_FAILED) return FALSE;
    SetLastError(WAIT_TIMEOUT);
    return FALSE;
}

static BOOL confirm_process_exit(HANDLE process, const wchar_t *operation)
{
    DWORD result = WaitForSingleObject(process, WAIT_MS);
    if (result == WAIT_OBJECT_0) return TRUE;
    if (result == WAIT_FAILED) {
        fail(operation);
    } else {
        SetLastError(WAIT_TIMEOUT);
        fail(operation);
    }
    fwprintf(stderr, L"FATAL: process exit remains unconfirmed\n");
    return FALSE;
}

static BOOL confirm_job_empty(HANDLE job)
{
    ULONGLONG deadline = GetTickCount64() + WAIT_MS;
    JOBOBJECT_BASIC_ACCOUNTING_INFORMATION accounting;

    for (;;) {
        if (!QueryInformationJobObject(job,
                JobObjectBasicAccountingInformation,
                &accounting, sizeof(accounting), NULL)) {
            {
                fail(L"QueryInformationJobObject(cleanup)");
                return FALSE;
            }
        }
        if (accounting.ActiveProcesses == 0) return TRUE;
        if (GetTickCount64() >= deadline) {
            SetLastError(WAIT_TIMEOUT);
            fail(L"Job ActiveProcesses did not reach zero within timeout");
            fwprintf(stderr, L"FATAL: Job member exit remains unconfirmed\\n");
            return FALSE;
        }
        Sleep(50);
    }
}

static int tree_process(const wchar_t *mode, const wchar_t *id)
{
    ProbeNames names;
    HANDLE hold = NULL, ready = NULL;
    STARTUPINFOW startup;
    PROCESS_INFORMATION child;
    wchar_t command[MAX_PATH * 5];
    const wchar_t *pid_path;
    int result = 2;

    ZeroMemory(&names, sizeof(names));
    ZeroMemory(&startup, sizeof(startup));
    ZeroMemory(&child, sizeof(child));
    startup.cb = sizeof(startup);
    if (!make_names(id, &names)) return fail(L"make_names(tree)");
    hold = open_event(names.hold_event, SYNCHRONIZE);
    if (!hold) return fail(L"OpenEvent(hold)");
    if (wcscmp(mode, L"--root") == 0) {
        pid_path = names.root_pid;
        ready = open_event(names.ready_root, EVENT_MODIFY_STATE);
    } else if (wcscmp(mode, L"--child") == 0) {
        pid_path = names.child_pid;
        ready = open_event(names.ready_child, EVENT_MODIFY_STATE);
    } else {
        pid_path = names.grandchild_pid;
        ready = open_event(names.ready_grandchild, EVENT_MODIFY_STATE);
    }
    if (!ready) { fail(L"OpenEvent(tree ready)"); goto done; }

    if (wcscmp(mode, L"--root") == 0 || wcscmp(mode, L"--child") == 0) {
        const wchar_t *child_mode =
            wcscmp(mode, L"--root") == 0 ? L"--child" : L"--grandchild";
        if (!make_command(child_mode, id, command, ARRAYSIZE(command))) {
            SetLastError(ERROR_INSUFFICIENT_BUFFER);
            fail(L"make_command(tree)");
            goto done;
        }
        if (!CreateProcessW(NULL, command, NULL, NULL, FALSE,
                CREATE_UNICODE_ENVIRONMENT, NULL, names.directory,
                &startup, &child)) {
            fail(L"CreateProcessW(tree descendant)");
            goto done;
        }
        CloseHandle(child.hThread);
        child.hThread = NULL;
    }

    if (!write_pid_file(pid_path, GetCurrentProcessId())) {
        fail(L"write_pid_file(tree)");
        goto done;
    }
    if (!SetEvent(ready)) { fail(L"SetEvent(tree ready)"); goto done; }

    if (wcscmp(mode, L"--root") == 0) {
        if (!wait_named_event(names.ready_child)) {
            fail(L"wait child readiness"); goto done;
        }
    } else if (wcscmp(mode, L"--child") == 0) {
        if (!wait_named_event(names.ready_grandchild)) {
            fail(L"wait grandchild readiness"); goto done;
        }
    }

    if (wait_event(hold)) result = 0;
    else fail(L"WaitForSingleObject(tree hold)");

done:
    if (child.hProcess) CloseHandle(child.hProcess);
    if (ready) CloseHandle(ready);
    if (hold) CloseHandle(hold);
    return result;
}

static BOOL write_observer_report(const wchar_t *path, BOOL all_signaled)
{
    HANDLE file;
    DWORD written = 0;
    const wchar_t *content = all_signaled ? REPORT_TEXT : L"RESULT=FAIL\r\n";
    DWORD bytes = (DWORD)(wcslen(content) * sizeof(wchar_t));
    file = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_NEW,
                       FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    if (!WriteFile(file, content, bytes, &written, NULL) ||
        written != bytes || !FlushFileBuffers(file)) {
        DWORD error = GetLastError();
        CloseHandle(file);
        SetLastError(error);
        return FALSE;
    }
    return CloseHandle(file);
}

static int observer_process(const wchar_t *id)
{
    ProbeNames n;
    HANDLE go = NULL, ready = NULL, done = NULL;
    HANDLE processes[3] = { NULL, NULL, NULL };
    DWORD pids[3] = { 0, 0, 0 };
    DWORD wait_result;
    BOOL signaled = FALSE;
    int result = 2;
    ZeroMemory(&n, sizeof(n));
    if (!make_names(id, &n)) return fail(L"make_names(observer)");
    go = open_event(n.observer_go, SYNCHRONIZE);
    ready = open_event(n.observer_ready, EVENT_MODIFY_STATE);
    done = open_event(n.observer_done, EVENT_MODIFY_STATE);
    if (!go || !ready || !done) { fail(L"OpenEvent(observer coordination)"); goto finish; }
    if (!wait_event(go)) { fail(L"observer wait go"); goto finish; }

    if (!read_pid_file(n.root_pid, &pids[0]) ||
        !read_pid_file(n.child_pid, &pids[1]) ||
        !read_pid_file(n.grandchild_pid, &pids[2])) {
        fail(L"observer read PID records"); goto finish;
    }
    for (int i = 0; i < 3; ++i) {
        processes[i] = OpenProcess(SYNCHRONIZE, FALSE, pids[i]);
        if (!processes[i]) { fail(L"OpenProcess(observer SYNCHRONIZE)"); goto finish; }
    }
    if (!SetEvent(ready)) { fail(L"SetEvent(observer ready)"); goto finish; }
    wait_result = WaitForMultipleObjects(3, processes, TRUE, WAIT_MS);
    signaled = wait_result == WAIT_OBJECT_0;
    if (!signaled && wait_result == WAIT_FAILED) fail(L"WaitForMultipleObjects(observer)");
    if (!write_observer_report(n.report, signaled)) {
        fail(L"write observer report"); goto finish;
    }
    result = signaled ? 0 : 3;

finish:
    if (result != 0 && GetFileAttributesW(n.report) == INVALID_FILE_ATTRIBUTES) {
        (void)write_observer_report(n.report, FALSE);
    }
    if (done) (void)SetEvent(done);
    for (int i = 0; i < 3; ++i) if (processes[i]) CloseHandle(processes[i]);
    if (go) CloseHandle(go);
    if (ready) CloseHandle(ready);
    if (done) CloseHandle(done);
    return result;
}

static BOOL report_matches(const wchar_t *path)
{
    wchar_t buffer[128];
    DWORD bytes = 0;
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL,
                              OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    BOOL matches = FALSE;
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    if (ReadFile(file, buffer, sizeof(buffer) - sizeof(wchar_t), &bytes, NULL) &&
        bytes == (DWORD)(wcslen(REPORT_TEXT) * sizeof(wchar_t))) {
        buffer[bytes / sizeof(wchar_t)] = L'\0';
        matches = wcscmp(buffer, REPORT_TEXT) == 0;
    }
    CloseHandle(file);
    return matches;
}

static int owner_process(const wchar_t *id)
{
    ProbeNames n;
    HANDLE hold = NULL, ready_root = NULL, ready_child = NULL;
    HANDLE ready_grandchild = NULL, observer_go = NULL, observer_ready = NULL;
    HANDLE observer_done = NULL, job = NULL;
    HANDLE tree_processes[3] = { NULL, NULL, NULL };
    HANDLE attribute_heap = NULL;
    LPPROC_THREAD_ATTRIBUTE_LIST attributes = NULL;
    SIZE_T attribute_bytes = 0;
    STARTUPINFOW observer_startup;
    STARTUPINFOEXW startup;
    PROCESS_INFORMATION observer, root;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits;
    JOBOBJECT_BASIC_ACCOUNTING_INFORMATION accounting;
    HANDLE jobs[1];
    DWORD observer_pids[3] = { 0, 0, 0 }, wait_result;
    wchar_t command[MAX_PATH * 5];
    BOOL attr_initialized = FALSE, job_closed = FALSE;
    int result = 3;

    ZeroMemory(&n, sizeof(n));
    ZeroMemory(&observer_startup, sizeof(observer_startup));
    ZeroMemory(&startup, sizeof(startup));
    ZeroMemory(&observer, sizeof(observer)); ZeroMemory(&root, sizeof(root));
    ZeroMemory(&limits, sizeof(limits)); ZeroMemory(&accounting, sizeof(accounting));
    observer_startup.cb = sizeof(observer_startup);
    startup.StartupInfo.cb = sizeof(startup);
    if (!make_names(id, &n)) return fail(L"make_names(owner)");
    if (!CreateDirectoryW(n.directory, NULL)) return fail(L"CreateDirectoryW(run)");
#define CREATE_EVENT(var, name, manual) \
    SetLastError(ERROR_SUCCESS); \
    var = CreateEventW(NULL, manual, FALSE, name); \
    if (!(var) || GetLastError() == ERROR_ALREADY_EXISTS) { \
        fail(L"CreateEventW(unique)"); goto cleanup; \
    }
    CREATE_EVENT(hold, n.hold_event, TRUE);
    CREATE_EVENT(ready_root, n.ready_root, TRUE);
    CREATE_EVENT(ready_child, n.ready_child, TRUE);
    CREATE_EVENT(ready_grandchild, n.ready_grandchild, TRUE);
    CREATE_EVENT(observer_go, n.observer_go, TRUE);
    CREATE_EVENT(observer_ready, n.observer_ready, TRUE);
    CREATE_EVENT(observer_done, n.observer_done, TRUE);
#undef CREATE_EVENT

    if (!make_command(L"--observer", id, command, ARRAYSIZE(command))) {
        SetLastError(ERROR_INSUFFICIENT_BUFFER); fail(L"make observer command"); goto cleanup;
    }
    if (!CreateProcessW(NULL, command, NULL, NULL, FALSE,
            CREATE_UNICODE_ENVIRONMENT, NULL, n.directory,
            &observer_startup, &observer)) {
        fail(L"CreateProcessW(observer)"); goto cleanup;
    }

    job = CreateJobObjectW(NULL, NULL);
    if (!job) { fail(L"CreateJobObjectW"); goto cleanup; }
    if (!SetHandleInformation(job, HANDLE_FLAG_INHERIT, 0)) {
        fail(L"SetHandleInformation(job)"); goto cleanup;
    }
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation,
            &limits, sizeof(limits))) {
        fail(L"SetInformationJobObject"); goto cleanup;
    }
    {
        BOOL observer_in_test_job = TRUE;
        if (!IsProcessInJob(observer.hProcess, job, &observer_in_test_job) ||
            observer_in_test_job) {
            fail(L"verify observer is outside test Job"); goto cleanup;
        }
    }
    InitializeProcThreadAttributeList(NULL, 1, 0, &attribute_bytes);
    if (GetLastError() != ERROR_INSUFFICIENT_BUFFER || attribute_bytes == 0) {
        fail(L"InitializeProcThreadAttributeList(size)"); goto cleanup;
    }
    attribute_heap = HeapAlloc(GetProcessHeap(), 0, attribute_bytes);
    if (!attribute_heap) { SetLastError(ERROR_NOT_ENOUGH_MEMORY); fail(L"HeapAlloc"); goto cleanup; }
    attributes = (LPPROC_THREAD_ATTRIBUTE_LIST)attribute_heap;
    if (!InitializeProcThreadAttributeList(attributes, 1, 0, &attribute_bytes)) {
        fail(L"InitializeProcThreadAttributeList"); goto cleanup;
    }
    attr_initialized = TRUE;
    jobs[0] = job;
    if (!UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST,
            jobs, sizeof(jobs), NULL, NULL)) {
        fail(L"UpdateProcThreadAttribute(JOB_LIST)"); goto cleanup;
    }
    if (!make_command(L"--root", id, command, ARRAYSIZE(command))) {
        SetLastError(ERROR_INSUFFICIENT_BUFFER); fail(L"make root command"); goto cleanup;
    }
    startup.lpAttributeList = attributes;
    if (!CreateProcessW(NULL, command, NULL, NULL, FALSE,
            CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT |
                EXTENDED_STARTUPINFO_PRESENT,
            NULL, n.directory, &startup.StartupInfo, &root)) {
        fail(L"CreateProcessW(root suspended in Job)"); goto cleanup;
    }
    {
        BOOL in_job = FALSE;
        if (!IsProcessInJob(root.hProcess, job, &in_job) || !in_job) {
            fail(L"IsProcessInJob(root before resume)"); goto cleanup;
        }
    }
    if (ResumeThread(root.hThread) != 1) {
        fail(L"ResumeThread(root)"); goto cleanup;
    }
    CloseHandle(root.hThread); root.hThread = NULL;

    if (!wait_event(ready_root) || !wait_event(ready_child) ||
        !wait_event(ready_grandchild)) {
        fail(L"wait tree readiness"); goto cleanup;
    }
    if (!read_pid_file(n.root_pid, &observer_pids[0]) ||
        !read_pid_file(n.child_pid, &observer_pids[1]) ||
        !read_pid_file(n.grandchild_pid, &observer_pids[2])) {
        fail(L"owner read PID records"); goto cleanup;
    }
    for (int i = 0; i < 3; ++i) {
        BOOL in_job = FALSE;
        tree_processes[i] = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION |
                                         SYNCHRONIZE | PROCESS_TERMINATE,
                                         FALSE, observer_pids[i]);
        if (!tree_processes[i] ||
            !IsProcessInJob(tree_processes[i], job, &in_job) || !in_job) {
            fail(L"verify tree process Job membership"); goto cleanup;
        }
    }
    if (!QueryInformationJobObject(job, JobObjectBasicAccountingInformation,
            &accounting, sizeof(accounting), NULL) ||
        accounting.ActiveProcesses != 3) {
        fail(L"verify exactly three active Job processes"); goto cleanup;
    }
    if (!SetEvent(observer_go) || !wait_event(observer_ready)) {
        fail(L"observer handle-ready handshake"); goto cleanup;
    }
    if (!CloseHandle(job)) { fail(L"CloseHandle(last Job handle)"); goto cleanup; }
    job = NULL; job_closed = TRUE;
    fwprintf(stdout, L"PASS: owner closed its sole Job handle\n");

    if (!wait_event(observer_done)) { fail(L"observer completion"); goto cleanup; }
    wait_result = WaitForSingleObject(observer.hProcess, WAIT_MS);
    if (wait_result != WAIT_OBJECT_0 || !report_matches(n.report)) {
        if (wait_result == WAIT_FAILED) fail(L"WaitForSingleObject(observer)");
        else fwprintf(stderr, L"FAIL: observer did not independently confirm all three exits\n");
        goto cleanup;
    }
    fwprintf(stdout, L"PASS: observer confirmed root, child, and grandchild exited\n");
    result = 0;

cleanup:
    if (result != 0) {
        BOOL cleanup_confirmed = TRUE;
        /* Emergency termination is restricted to exact handles opened by this Owner. */
        for (int i = 0; i < 3; ++i) {
            if (tree_processes[i] && !TerminateProcess(tree_processes[i], 3) &&
                GetLastError() != ERROR_ACCESS_DENIED) {
                fail(L"TerminateProcess(exact tree process)");
                cleanup_confirmed = FALSE;
            }
        }
        if (job && !job_closed) {
            if (!TerminateJobObject(job, 3)) {
                fail(L"TerminateJobObject(cleanup)");
                cleanup_confirmed = FALSE;
            }
            /* Query the Job itself so unrecorded descendants are included. */
            if (!confirm_job_empty(job)) cleanup_confirmed = FALSE;
        }
        /* Closing the still-owned Job is also the configured kill-on-close fallback. */
        if (job) {
            if (CloseHandle(job)) job = NULL;
            else {
                fail(L"CloseHandle(Job during cleanup)");
                cleanup_confirmed = FALSE;
            }
        }
        for (int i = 0; i < 3; ++i) {
            if (tree_processes[i] &&
                !confirm_process_exit(tree_processes[i],
                                      L"WaitForSingleObject(tree cleanup)")) {
                cleanup_confirmed = FALSE;
            }
        }
        /* Root may still be suspended and not yet represented by a PID record. */
        if (root.hProcess &&
            !confirm_process_exit(root.hProcess,
                                  L"WaitForSingleObject(root cleanup)")) {
            cleanup_confirmed = FALSE;
        }
        if (observer.hProcess) {
            if (!TerminateProcess(observer.hProcess, 3) &&
                GetLastError() != ERROR_ACCESS_DENIED) {
                fail(L"TerminateProcess(observer cleanup)");
                cleanup_confirmed = FALSE;
            }
            if (!confirm_process_exit(observer.hProcess,
                                      L"WaitForSingleObject(observer cleanup)")) {
                cleanup_confirmed = FALSE;
            }
        }
        if (!cleanup_confirmed) result = 3;
    }
    if (job) CloseHandle(job);
    if (attr_initialized) DeleteProcThreadAttributeList(attributes);
    if (attribute_heap) HeapFree(GetProcessHeap(), 0, attribute_heap);
    for (int i = 0; i < 3; ++i) if (tree_processes[i]) CloseHandle(tree_processes[i]);
    if (root.hThread) CloseHandle(root.hThread);
    if (root.hProcess) CloseHandle(root.hProcess);
    if (observer.hThread) CloseHandle(observer.hThread);
    if (observer.hProcess) {
        if (result == 0 &&
            !confirm_process_exit(observer.hProcess,
                                  L"WaitForSingleObject(observer final)")) {
            result = 3;
        }
        CloseHandle(observer.hProcess);
    }
    if (hold) CloseHandle(hold);
    if (ready_root) CloseHandle(ready_root);
    if (ready_child) CloseHandle(ready_child);
    if (ready_grandchild) CloseHandle(ready_grandchild);
    if (observer_go) CloseHandle(observer_go);
    if (observer_ready) CloseHandle(observer_ready);
    if (observer_done) CloseHandle(observer_done);
    fwprintf(stdout, L"Evidence directory retained for review: %ls\n", n.directory);
    return result;
}

int wmain(int argc, wchar_t **argv)
{
    if (argc == 3 && wcslen(argv[2]) == ID_CHARS - 1) {
        if (wcscmp(argv[1], L"--observer") == 0) return observer_process(argv[2]);
        if (wcscmp(argv[1], L"--root") == 0 ||
            wcscmp(argv[1], L"--child") == 0 ||
            wcscmp(argv[1], L"--grandchild") == 0)
            return tree_process(argv[1], argv[2]);
    }
    if (argc == 1) {
        GUID guid;
        wchar_t id[ID_CHARS];
        if (FAILED(CoCreateGuid(&guid))) return fail(L"CoCreateGuid");
        if (StringFromGUID2(&guid, id, ARRAYSIZE(id)) != ID_CHARS)
            return fail(L"StringFromGUID2");
        return owner_process(id);
    }
    fwprintf(stderr, L"Usage: windows_job_tree_probe.exe [internal fixed mode]\n");
    return 64;
}
