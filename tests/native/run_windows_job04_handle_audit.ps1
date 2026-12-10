[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$Executable,
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$Source,
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[0-9A-Fa-f]{64}

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if (-not (Test-Path -LiteralPath $Executable -PathType Leaf)) {
    throw 'The exact native helper executable does not exist.'
}
if (-not (Test-Path -LiteralPath $Source -PathType Leaf)) {
    throw 'The exact native helper source file does not exist.'
}
$resolvedExe = (Resolve-Path -LiteralPath $Executable).Path
$resolvedSource = (Resolve-Path -LiteralPath $Source).Path
if ([IO.Path]::GetFileName($resolvedExe) -ne 'windows_job04_handle_audit_probe.exe' -or
    [IO.Path]::GetFileName($resolvedSource) -ne 'windows_job04_handle_audit_probe.c') {
    throw 'Controller accepts only the fixed NATIVE-JOB-04-HANDLE-AUDIT-01 helper and source names.'
}
$os = Get-CimInstance Win32_OperatingSystem
if ($os.BuildNumber -ne '19045' -or [Environment]::Is64BitOperatingSystem -ne $true -or
    [Environment]::Is64BitProcess -ne $true) {
    throw 'Controller supports only the reviewed Windows 10 build 19045 x64 reference host.'
}
$tempPath = [IO.Path]::GetTempPath()
$tempRoot = [IO.Path]::GetPathRoot($tempPath)
$volume = [IO.DriveInfo]::new($tempRoot)
if ($volume.DriveType -ne [IO.DriveType]::Fixed -or
    $volume.DriveFormat -ne 'NTFS' -or $volume.AvailableFreeSpace -lt 16777216) {
    throw 'The effective TEMP volume must be local NTFS with at least 16 MiB free.'
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Elevated execution is not permitted.'
}
$root = Join-Path ([IO.Path]::GetTempPath()) ('WDS-P2-HANDLE-AUDIT-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($root)

$native = @'
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class HandleAuditControllerNative {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct STARTUPINFO {
        public int cb;
        public string lpReserved;
        public string lpDesktop;
        public string lpTitle;
        public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars;
        public int dwFillAttribute;
        public int dwFlags;
        public short wShowWindow, cbReserved2;
        public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
    }
    [StructLayout(LayoutKind.Sequential)]
    public struct FILETIME {
        public uint dwLowDateTime;
        public uint dwHighDateTime;
    }
    [StructLayout(LayoutKind.Sequential)]
    public struct PROCESS_INFORMATION {
        public IntPtr hProcess, hThread;
        public int dwProcessId, dwThreadId;
    }
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool CreateProcessW(
        string app, StringBuilder command, IntPtr processAttributes,
        IntPtr threadAttributes, bool inheritHandles, uint flags,
        IntPtr environment, string currentDirectory,
        ref STARTUPINFO startup, out PROCESS_INFORMATION info);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool DuplicateHandle(
        IntPtr sourceProcess, IntPtr sourceHandle, IntPtr targetProcess,
        out IntPtr targetHandle, uint desiredAccess, bool inheritHandle,
        uint options);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetExitCodeProcess(IntPtr process, out uint exitCode);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetProcessTimes(
        IntPtr process, out FILETIME creation, out FILETIME exit,
        out FILETIME kernel, out FILETIME user);
}
'@
Add-Type -TypeDefinition $native -Language CSharp

$cases = @(
    @{ Id = 'HAT-01'; Expected = 'RESULT=PASS' },
    @{ Id = 'HAT-02'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-03'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-04'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-05'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-06'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-10'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' }
)

$sourceHash = (Get-FileHash -LiteralPath $resolvedSource -Algorithm SHA256).Hash
$exeHash = (Get-FileHash -LiteralPath $resolvedExe -Algorithm SHA256).Hash
if ($sourceHash -ne $ExpectedSourceSha256.ToUpperInvariant() -or
    $exeHash -ne $ExpectedExecutableSha256.ToUpperInvariant()) {
    throw 'Source or executable SHA-256 does not match the separately reviewed preflight values.'
}
$controllerResults = [Collections.Generic.List[object]]::new()

foreach ($case in $cases) {
    $caseDir = Join-Path $root $case.Id
    [void][IO.Directory]::CreateDirectory($caseDir)
    $reportPath = Join-Path $caseDir 'helper-report.txt'
    $sidecarPath = Join-Path $caseDir 'controller-sidecar.json'
    $quotedReport = '"' + $reportPath + '"'
    $command = '"' + $resolvedExe + '" ' + $case.Id + ' ' + $quotedReport

    $si = [HandleAuditControllerNative+STARTUPINFO]::new()
    $si.cb = [Runtime.InteropServices.Marshal]::SizeOf($si)
    $pi = [HandleAuditControllerNative+PROCESS_INFORMATION]::new()
    $created = [HandleAuditControllerNative]::CreateProcessW(
        $resolvedExe, [Text.StringBuilder]::new($command),
        [IntPtr]::Zero, [IntPtr]::Zero, $false, 0x00000004,
        [IntPtr]::Zero, (Split-Path -Parent $resolvedExe), [ref]$si, [ref]$pi
    )
    if (-not $created) {
        throw "CreateProcessW failed for $($case.Id): $([Runtime.InteropServices.Marshal]::GetLastWin32Error())"
    }

    $restrictedProcess = [IntPtr]::Zero
    $restrictedThread = [IntPtr]::Zero
    $signaled = $false
    try {
        $current = [HandleAuditControllerNative]::GetCurrentProcess()
        if (-not [HandleAuditControllerNative]::DuplicateHandle(
            $current, $pi.hProcess, $current, [ref]$restrictedProcess,
            0x00101000, $false, 0)) {
            throw "Could not narrow process handle for $($case.Id)."
        }
        if (-not [HandleAuditControllerNative]::DuplicateHandle(
            $current, $pi.hThread, $current, [ref]$restrictedThread,
            0x00000002, $false, 0)) {
            throw "Could not narrow primary-thread handle for $($case.Id)."
        }
        if (-not [HandleAuditControllerNative]::CloseHandle($pi.hProcess)) {
            throw "Could not close original broad process handle for $($case.Id)."
        }
        $pi.hProcess = [IntPtr]::Zero
        if (-not [HandleAuditControllerNative]::CloseHandle($pi.hThread)) {
            throw "Could not close original broad thread handle for $($case.Id)."
        }
        $pi.hThread = [IntPtr]::Zero

        $resume = [HandleAuditControllerNative]::ResumeThread($restrictedThread)
        if ($resume -ne 1) {
            throw "ResumeThread did not return exactly one for $($case.Id): $resume"
        }
        $wait = [HandleAuditControllerNative]::WaitForSingleObject($restrictedProcess, 10000)
        while ($wait -ne 0) {
            # Fail-stop: keep the exact process/thread handles and wait again.
            # No retry or next case: timeout/WAIT_FAILED never authorizes handle release.
            if ($wait -eq 0xFFFFFFFF) { Start-Sleep -Seconds 1 }
            $wait = [HandleAuditControllerNative]::WaitForSingleObject($restrictedProcess, 10000)
        }
        $signaled = $true
        [uint32]$exitCode = 0
        if (-not [HandleAuditControllerNative]::GetExitCodeProcess($restrictedProcess, [ref]$exitCode)) {
            throw "GetExitCodeProcess failed for $($case.Id)."
        }
        $created = [HandleAuditControllerNative+FILETIME]::new()
        $exited = [HandleAuditControllerNative+FILETIME]::new()
        $kernel = [HandleAuditControllerNative+FILETIME]::new()
        $user = [HandleAuditControllerNative+FILETIME]::new()
        if (-not [HandleAuditControllerNative]::GetProcessTimes(
            $restrictedProcess, [ref]$created, [ref]$exited, [ref]$kernel, [ref]$user)) {
            throw "GetProcessTimes failed for $($case.Id)."
        }
        if (-not (Test-Path -LiteralPath $reportPath -PathType Leaf)) {
            throw "Helper report is missing for $($case.Id)."
        }
        $reportInfo = Get-Item -LiteralPath $reportPath
        if ($reportInfo.Length -gt 16384 -or ($reportInfo.Length % 2) -ne 0) {
            throw "Helper report exceeds the UTF-16 byte limit for $($case.Id)."
        }
        $report = [IO.File]::ReadAllText($reportPath, [Text.Encoding]::Unicode)
        $pidMatch = [regex]::Match($report, '(?m)^PID=(\d+)$')
        if (-not $pidMatch.Success -or [int]$pidMatch.Groups[1].Value -ne $pi.dwProcessId) {
            throw "Helper report PID does not match the exact launched process for $($case.Id)."
        }
        $lowMatch = [regex]::Match($report, '(?m)^CREATION_TIME_LOW=0x([0-9A-F]{8}) [regex]::Escape($case.Expected) -or $exitCode -ne 0) {
            throw "Unexpected helper result for $($case.Id); stopping without another case."
        }
        $reportHash = (Get-FileHash -LiteralPath $reportPath -Algorithm SHA256).Hash
        $sidecar = [ordered]@{
            test_id = 'NATIVE-JOB-04-HANDLE-AUDIT-01'
            case_id = $case.Id
            executable = $resolvedExe
            executable_sha256 = $exeHash
            source = $resolvedSource
            source_sha256 = $sourceHash
            process_id = $pi.dwProcessId
            process_creation_time_low = $created.dwLowDateTime
            process_creation_time_high = $created.dwHighDateTime
            process_signaled = $true
            observed_exit_code = $exitCode
            expected_report_marker = $case.Expected
            report_sha256 = $reportHash
            os_build = $os.BuildNumber
            architecture = 'x64'
        } | ConvertTo-Json -Depth 4
        $stream = [IO.File]::Open($sidecarPath, [IO.FileMode]::CreateNew,
            [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $bytes = [Text.Encoding]::UTF8.GetBytes($sidecar)
            $stream.Write($bytes, 0, $bytes.Length)
            $stream.Flush($true)
        } finally { $stream.Dispose() }
        $controllerResults.Add([pscustomobject]@{
            Case = $case.Id; ExitCode = $exitCode; ReportSha256 = $reportHash
            Result = $case.Expected
        })
    } finally {
        if (-not $signaled) {
            # If any post-creation step becomes ambiguous, retain every remaining
            # exact process/thread handle and wait fail-stop for this same process.
            $holdProcess = $restrictedProcess
            if ($holdProcess -eq [IntPtr]::Zero) { $holdProcess = $pi.hProcess }
            if ($holdProcess -eq [IntPtr]::Zero) {
                throw 'No exact process handle remains; controller cannot safely release or continue.'
            }
            while ($true) {
                $holdWait = [HandleAuditControllerNative]::WaitForSingleObject($holdProcess, 10000)
                if ($holdWait -eq 0) { $signaled = $true; break }
                if ($holdWait -eq 0xFFFFFFFF) { Start-Sleep -Seconds 1 }
            }
        }
        if ($pi.hProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hProcess)
        }
        if ($pi.hThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hThread)
        }
        if ($restrictedProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedProcess)
        }
        if ($restrictedThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedThread)
        }
    }
}

$controllerResults | Format-Table -AutoSize
"Evidence retained: $root"
)
        $highMatch = [regex]::Match($report, '(?m)^CREATION_TIME_HIGH=0x([0-9A-F]{8}) [regex]::Escape($case.Expected) -or $exitCode -ne 0) {
            throw "Unexpected helper result for $($case.Id); stopping without another case."
        }
        $reportHash = (Get-FileHash -LiteralPath $reportPath -Algorithm SHA256).Hash
        $sidecar = [ordered]@{
            test_id = 'NATIVE-JOB-04-HANDLE-AUDIT-01'
            case_id = $case.Id
            executable = $resolvedExe
            executable_sha256 = $exeHash
            source = $resolvedSource
            source_sha256 = $sourceHash
            process_id = $pi.dwProcessId
            process_signaled = $true
            observed_exit_code = $exitCode
            expected_report_marker = $case.Expected
            report_sha256 = $reportHash
            os_build = $os.BuildNumber
            architecture = 'x64'
        } | ConvertTo-Json -Depth 4
        $stream = [IO.File]::Open($sidecarPath, [IO.FileMode]::CreateNew,
            [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $bytes = [Text.Encoding]::UTF8.GetBytes($sidecar)
            $stream.Write($bytes, 0, $bytes.Length)
            $stream.Flush($true)
        } finally { $stream.Dispose() }
        $controllerResults.Add([pscustomobject]@{
            Case = $case.Id; ExitCode = $exitCode; ReportSha256 = $reportHash
            Result = $case.Expected
        })
    } finally {
        if ($pi.hProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hProcess)
        }
        if ($pi.hThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hThread)
        }
        if ($signaled -and $restrictedProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedProcess)
        }
        if ($signaled -and $restrictedThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedThread)
        }
    }
}

$controllerResults | Format-Table -AutoSize
"Evidence retained: $root"
)
        if (-not $lowMatch.Success -or -not $highMatch.Success -or
            [Convert]::ToUInt32($lowMatch.Groups[1].Value, 16) -ne $created.dwLowDateTime -or
            [Convert]::ToUInt32($highMatch.Groups[1].Value, 16) -ne $created.dwHighDateTime) {
            throw "Helper report creation time does not match the exact process handle for $($case.Id)."
        }
        if ($report -notmatch [regex]::Escape($case.Expected) -or $exitCode -ne 0) {
            throw "Unexpected helper result for $($case.Id); stopping without another case."
        }
        $reportHash = (Get-FileHash -LiteralPath $reportPath -Algorithm SHA256).Hash
        $sidecar = [ordered]@{
            test_id = 'NATIVE-JOB-04-HANDLE-AUDIT-01'
            case_id = $case.Id
            executable = $resolvedExe
            executable_sha256 = $exeHash
            source = $resolvedSource
            source_sha256 = $sourceHash
            process_id = $pi.dwProcessId
            process_signaled = $true
            observed_exit_code = $exitCode
            expected_report_marker = $case.Expected
            report_sha256 = $reportHash
            os_build = $os.BuildNumber
            architecture = 'x64'
        } | ConvertTo-Json -Depth 4
        $stream = [IO.File]::Open($sidecarPath, [IO.FileMode]::CreateNew,
            [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $bytes = [Text.Encoding]::UTF8.GetBytes($sidecar)
            $stream.Write($bytes, 0, $bytes.Length)
            $stream.Flush($true)
        } finally { $stream.Dispose() }
        $controllerResults.Add([pscustomobject]@{
            Case = $case.Id; ExitCode = $exitCode; ReportSha256 = $reportHash
            Result = $case.Expected
        })
    } finally {
        if ($pi.hProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hProcess)
        }
        if ($pi.hThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hThread)
        }
        if ($signaled -and $restrictedProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedProcess)
        }
        if ($signaled -and $restrictedThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedThread)
        }
    }
}

$controllerResults | Format-Table -AutoSize
"Evidence retained: $root"
)]
    [string]$ExpectedExecutableSha256,
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[0-9A-Fa-f]{64}

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if (-not (Test-Path -LiteralPath $Executable -PathType Leaf)) {
    throw 'The exact native helper executable does not exist.'
}
if (-not (Test-Path -LiteralPath $Source -PathType Leaf)) {
    throw 'The exact native helper source file does not exist.'
}
$resolvedExe = (Resolve-Path -LiteralPath $Executable).Path
$resolvedSource = (Resolve-Path -LiteralPath $Source).Path
$os = Get-CimInstance Win32_OperatingSystem
if ($os.BuildNumber -ne '19045' -or [Environment]::Is64BitOperatingSystem -ne $true -or
    [Environment]::Is64BitProcess -ne $true) {
    throw 'Controller supports only the reviewed Windows 10 build 19045 x64 reference host.'
}
$tempPath = [IO.Path]::GetTempPath()
$tempRoot = [IO.Path]::GetPathRoot($tempPath)
$volume = [IO.DriveInfo]::new($tempRoot)
if ($volume.DriveType -ne [IO.DriveType]::Fixed -or
    $volume.DriveFormat -ne 'NTFS' -or $volume.AvailableFreeSpace -lt 16777216) {
    throw 'The effective TEMP volume must be local NTFS with at least 16 MiB free.'
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Elevated execution is not permitted.'
}
$root = Join-Path ([IO.Path]::GetTempPath()) ('WDS-P2-HANDLE-AUDIT-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($root)

$native = @'
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class HandleAuditControllerNative {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct STARTUPINFO {
        public int cb;
        public string lpReserved;
        public string lpDesktop;
        public string lpTitle;
        public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars;
        public int dwFillAttribute;
        public int dwFlags;
        public short wShowWindow, cbReserved2;
        public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
    }
    [StructLayout(LayoutKind.Sequential)]
    public struct FILETIME {
        public uint dwLowDateTime;
        public uint dwHighDateTime;
    }
    [StructLayout(LayoutKind.Sequential)]
    public struct PROCESS_INFORMATION {
        public IntPtr hProcess, hThread;
        public int dwProcessId, dwThreadId;
    }
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool CreateProcessW(
        string app, StringBuilder command, IntPtr processAttributes,
        IntPtr threadAttributes, bool inheritHandles, uint flags,
        IntPtr environment, string currentDirectory,
        ref STARTUPINFO startup, out PROCESS_INFORMATION info);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool DuplicateHandle(
        IntPtr sourceProcess, IntPtr sourceHandle, IntPtr targetProcess,
        out IntPtr targetHandle, uint desiredAccess, bool inheritHandle,
        uint options);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetExitCodeProcess(IntPtr process, out uint exitCode);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetProcessTimes(
        IntPtr process, out FILETIME creation, out FILETIME exit,
        out FILETIME kernel, out FILETIME user);
}
'@
Add-Type -TypeDefinition $native -Language CSharp

$cases = @(
    @{ Id = 'HAT-01'; Expected = 'RESULT=PASS' },
    @{ Id = 'HAT-02'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-03'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-04'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-05'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-06'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-10'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' }
)

$sourceHash = (Get-FileHash -LiteralPath $resolvedSource -Algorithm SHA256).Hash
$exeHash = (Get-FileHash -LiteralPath $resolvedExe -Algorithm SHA256).Hash
$controllerResults = [Collections.Generic.List[object]]::new()

foreach ($case in $cases) {
    $caseDir = Join-Path $root $case.Id
    [void][IO.Directory]::CreateDirectory($caseDir)
    $reportPath = Join-Path $caseDir 'helper-report.txt'
    $sidecarPath = Join-Path $caseDir 'controller-sidecar.json'
    $quotedReport = '"' + $reportPath + '"'
    $command = '"' + $resolvedExe + '" ' + $case.Id + ' ' + $quotedReport

    $si = [HandleAuditControllerNative+STARTUPINFO]::new()
    $si.cb = [Runtime.InteropServices.Marshal]::SizeOf($si)
    $pi = [HandleAuditControllerNative+PROCESS_INFORMATION]::new()
    $created = [HandleAuditControllerNative]::CreateProcessW(
        $resolvedExe, [Text.StringBuilder]::new($command),
        [IntPtr]::Zero, [IntPtr]::Zero, $false, 0x00000004,
        [IntPtr]::Zero, (Split-Path -Parent $resolvedExe), [ref]$si, [ref]$pi
    )
    if (-not $created) {
        throw "CreateProcessW failed for $($case.Id): $([Runtime.InteropServices.Marshal]::GetLastWin32Error())"
    }

    $restrictedProcess = [IntPtr]::Zero
    $restrictedThread = [IntPtr]::Zero
    $signaled = $false
    try {
        $current = [HandleAuditControllerNative]::GetCurrentProcess()
        if (-not [HandleAuditControllerNative]::DuplicateHandle(
            $current, $pi.hProcess, $current, [ref]$restrictedProcess,
            0x00101000, $false, 0)) {
            throw "Could not narrow process handle for $($case.Id)."
        }
        if (-not [HandleAuditControllerNative]::DuplicateHandle(
            $current, $pi.hThread, $current, [ref]$restrictedThread,
            0x00000002, $false, 0)) {
            throw "Could not narrow primary-thread handle for $($case.Id)."
        }
        if (-not [HandleAuditControllerNative]::CloseHandle($pi.hProcess)) {
            throw "Could not close original broad process handle for $($case.Id)."
        }
        $pi.hProcess = [IntPtr]::Zero
        if (-not [HandleAuditControllerNative]::CloseHandle($pi.hThread)) {
            throw "Could not close original broad thread handle for $($case.Id)."
        }
        $pi.hThread = [IntPtr]::Zero

        $resume = [HandleAuditControllerNative]::ResumeThread($restrictedThread)
        if ($resume -ne 1) {
            throw "ResumeThread did not return exactly one for $($case.Id): $resume"
        }
        $wait = [HandleAuditControllerNative]::WaitForSingleObject($restrictedProcess, 10000)
        if ($wait -ne 0) {
            throw "Helper did not signal within the bounded wait for $($case.Id); no retry or next case."
        }
        $signaled = $true
        [uint32]$exitCode = 0
        if (-not [HandleAuditControllerNative]::GetExitCodeProcess($restrictedProcess, [ref]$exitCode)) {
            throw "GetExitCodeProcess failed for $($case.Id)."
        }
        $created = [HandleAuditControllerNative+FILETIME]::new()
        $exited = [HandleAuditControllerNative+FILETIME]::new()
        $kernel = [HandleAuditControllerNative+FILETIME]::new()
        $user = [HandleAuditControllerNative+FILETIME]::new()
        if (-not [HandleAuditControllerNative]::GetProcessTimes(
            $restrictedProcess, [ref]$created, [ref]$exited, [ref]$kernel, [ref]$user)) {
            throw "GetProcessTimes failed for $($case.Id)."
        }
        if (-not (Test-Path -LiteralPath $reportPath -PathType Leaf)) {
            throw "Helper report is missing for $($case.Id)."
        }
        $reportInfo = Get-Item -LiteralPath $reportPath
        if ($reportInfo.Length -gt 16384 -or ($reportInfo.Length % 2) -ne 0) {
            throw "Helper report exceeds the UTF-16 byte limit for $($case.Id)."
        }
        $report = [IO.File]::ReadAllText($reportPath, [Text.Encoding]::Unicode)
        $pidMatch = [regex]::Match($report, '(?m)^PID=(\d+)$')
        if (-not $pidMatch.Success -or [int]$pidMatch.Groups[1].Value -ne $pi.dwProcessId) {
            throw "Helper report PID does not match the exact launched process for $($case.Id)."
        }
        $lowMatch = [regex]::Match($report, '(?m)^CREATION_TIME_LOW=0x([0-9A-F]{8}) [regex]::Escape($case.Expected) -or $exitCode -ne 0) {
            throw "Unexpected helper result for $($case.Id); stopping without another case."
        }
        $reportHash = (Get-FileHash -LiteralPath $reportPath -Algorithm SHA256).Hash
        $sidecar = [ordered]@{
            test_id = 'NATIVE-JOB-04-HANDLE-AUDIT-01'
            case_id = $case.Id
            executable = $resolvedExe
            executable_sha256 = $exeHash
            source = $resolvedSource
            source_sha256 = $sourceHash
            process_id = $pi.dwProcessId
            process_creation_time_low = $created.dwLowDateTime
            process_creation_time_high = $created.dwHighDateTime
            process_signaled = $true
            observed_exit_code = $exitCode
            expected_report_marker = $case.Expected
            report_sha256 = $reportHash
            os_build = $os.BuildNumber
            architecture = 'x64'
        } | ConvertTo-Json -Depth 4
        $stream = [IO.File]::Open($sidecarPath, [IO.FileMode]::CreateNew,
            [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $bytes = [Text.Encoding]::UTF8.GetBytes($sidecar)
            $stream.Write($bytes, 0, $bytes.Length)
            $stream.Flush($true)
        } finally { $stream.Dispose() }
        $controllerResults.Add([pscustomobject]@{
            Case = $case.Id; ExitCode = $exitCode; ReportSha256 = $reportHash
            Result = $case.Expected
        })
    } finally {
        if ($pi.hProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hProcess)
        }
        if ($pi.hThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hThread)
        }
        if ($signaled -and $restrictedProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedProcess)
        }
        if ($signaled -and $restrictedThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedThread)
        }
    }
}

$controllerResults | Format-Table -AutoSize
"Evidence retained: $root"
)
        $highMatch = [regex]::Match($report, '(?m)^CREATION_TIME_HIGH=0x([0-9A-F]{8}) [regex]::Escape($case.Expected) -or $exitCode -ne 0) {
            throw "Unexpected helper result for $($case.Id); stopping without another case."
        }
        $reportHash = (Get-FileHash -LiteralPath $reportPath -Algorithm SHA256).Hash
        $sidecar = [ordered]@{
            test_id = 'NATIVE-JOB-04-HANDLE-AUDIT-01'
            case_id = $case.Id
            executable = $resolvedExe
            executable_sha256 = $exeHash
            source = $resolvedSource
            source_sha256 = $sourceHash
            process_id = $pi.dwProcessId
            process_signaled = $true
            observed_exit_code = $exitCode
            expected_report_marker = $case.Expected
            report_sha256 = $reportHash
            os_build = $os.BuildNumber
            architecture = 'x64'
        } | ConvertTo-Json -Depth 4
        $stream = [IO.File]::Open($sidecarPath, [IO.FileMode]::CreateNew,
            [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $bytes = [Text.Encoding]::UTF8.GetBytes($sidecar)
            $stream.Write($bytes, 0, $bytes.Length)
            $stream.Flush($true)
        } finally { $stream.Dispose() }
        $controllerResults.Add([pscustomobject]@{
            Case = $case.Id; ExitCode = $exitCode; ReportSha256 = $reportHash
            Result = $case.Expected
        })
    } finally {
        if ($pi.hProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hProcess)
        }
        if ($pi.hThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hThread)
        }
        if ($signaled -and $restrictedProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedProcess)
        }
        if ($signaled -and $restrictedThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedThread)
        }
    }
}

$controllerResults | Format-Table -AutoSize
"Evidence retained: $root"
)
        if (-not $lowMatch.Success -or -not $highMatch.Success -or
            [Convert]::ToUInt32($lowMatch.Groups[1].Value, 16) -ne $created.dwLowDateTime -or
            [Convert]::ToUInt32($highMatch.Groups[1].Value, 16) -ne $created.dwHighDateTime) {
            throw "Helper report creation time does not match the exact process handle for $($case.Id)."
        }
        if ($report -notmatch [regex]::Escape($case.Expected) -or $exitCode -ne 0) {
            throw "Unexpected helper result for $($case.Id); stopping without another case."
        }
        $reportHash = (Get-FileHash -LiteralPath $reportPath -Algorithm SHA256).Hash
        $sidecar = [ordered]@{
            test_id = 'NATIVE-JOB-04-HANDLE-AUDIT-01'
            case_id = $case.Id
            executable = $resolvedExe
            executable_sha256 = $exeHash
            source = $resolvedSource
            source_sha256 = $sourceHash
            process_id = $pi.dwProcessId
            process_signaled = $true
            observed_exit_code = $exitCode
            expected_report_marker = $case.Expected
            report_sha256 = $reportHash
            os_build = $os.BuildNumber
            architecture = 'x64'
        } | ConvertTo-Json -Depth 4
        $stream = [IO.File]::Open($sidecarPath, [IO.FileMode]::CreateNew,
            [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $bytes = [Text.Encoding]::UTF8.GetBytes($sidecar)
            $stream.Write($bytes, 0, $bytes.Length)
            $stream.Flush($true)
        } finally { $stream.Dispose() }
        $controllerResults.Add([pscustomobject]@{
            Case = $case.Id; ExitCode = $exitCode; ReportSha256 = $reportHash
            Result = $case.Expected
        })
    } finally {
        if ($pi.hProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hProcess)
        }
        if ($pi.hThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hThread)
        }
        if ($signaled -and $restrictedProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedProcess)
        }
        if ($signaled -and $restrictedThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedThread)
        }
    }
}

$controllerResults | Format-Table -AutoSize
"Evidence retained: $root"
)]
    [string]$ExpectedSourceSha256
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if (-not (Test-Path -LiteralPath $Executable -PathType Leaf)) {
    throw 'The exact native helper executable does not exist.'
}
if (-not (Test-Path -LiteralPath $Source -PathType Leaf)) {
    throw 'The exact native helper source file does not exist.'
}
$resolvedExe = (Resolve-Path -LiteralPath $Executable).Path
$resolvedSource = (Resolve-Path -LiteralPath $Source).Path
$os = Get-CimInstance Win32_OperatingSystem
if ($os.BuildNumber -ne '19045' -or [Environment]::Is64BitOperatingSystem -ne $true -or
    [Environment]::Is64BitProcess -ne $true) {
    throw 'Controller supports only the reviewed Windows 10 build 19045 x64 reference host.'
}
$tempPath = [IO.Path]::GetTempPath()
$tempRoot = [IO.Path]::GetPathRoot($tempPath)
$volume = [IO.DriveInfo]::new($tempRoot)
if ($volume.DriveType -ne [IO.DriveType]::Fixed -or
    $volume.DriveFormat -ne 'NTFS' -or $volume.AvailableFreeSpace -lt 16777216) {
    throw 'The effective TEMP volume must be local NTFS with at least 16 MiB free.'
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Elevated execution is not permitted.'
}
$root = Join-Path ([IO.Path]::GetTempPath()) ('WDS-P2-HANDLE-AUDIT-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($root)

$native = @'
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class HandleAuditControllerNative {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct STARTUPINFO {
        public int cb;
        public string lpReserved;
        public string lpDesktop;
        public string lpTitle;
        public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars;
        public int dwFillAttribute;
        public int dwFlags;
        public short wShowWindow, cbReserved2;
        public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
    }
    [StructLayout(LayoutKind.Sequential)]
    public struct FILETIME {
        public uint dwLowDateTime;
        public uint dwHighDateTime;
    }
    [StructLayout(LayoutKind.Sequential)]
    public struct PROCESS_INFORMATION {
        public IntPtr hProcess, hThread;
        public int dwProcessId, dwThreadId;
    }
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool CreateProcessW(
        string app, StringBuilder command, IntPtr processAttributes,
        IntPtr threadAttributes, bool inheritHandles, uint flags,
        IntPtr environment, string currentDirectory,
        ref STARTUPINFO startup, out PROCESS_INFORMATION info);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool DuplicateHandle(
        IntPtr sourceProcess, IntPtr sourceHandle, IntPtr targetProcess,
        out IntPtr targetHandle, uint desiredAccess, bool inheritHandle,
        uint options);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetExitCodeProcess(IntPtr process, out uint exitCode);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetProcessTimes(
        IntPtr process, out FILETIME creation, out FILETIME exit,
        out FILETIME kernel, out FILETIME user);
}
'@
Add-Type -TypeDefinition $native -Language CSharp

$cases = @(
    @{ Id = 'HAT-01'; Expected = 'RESULT=PASS' },
    @{ Id = 'HAT-02'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-03'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-04'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-05'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-06'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' },
    @{ Id = 'HAT-10'; Expected = 'RESULT=EXPECTED_REJECTION_OBSERVED' }
)

$sourceHash = (Get-FileHash -LiteralPath $resolvedSource -Algorithm SHA256).Hash
$exeHash = (Get-FileHash -LiteralPath $resolvedExe -Algorithm SHA256).Hash
$controllerResults = [Collections.Generic.List[object]]::new()

foreach ($case in $cases) {
    $caseDir = Join-Path $root $case.Id
    [void][IO.Directory]::CreateDirectory($caseDir)
    $reportPath = Join-Path $caseDir 'helper-report.txt'
    $sidecarPath = Join-Path $caseDir 'controller-sidecar.json'
    $quotedReport = '"' + $reportPath + '"'
    $command = '"' + $resolvedExe + '" ' + $case.Id + ' ' + $quotedReport

    $si = [HandleAuditControllerNative+STARTUPINFO]::new()
    $si.cb = [Runtime.InteropServices.Marshal]::SizeOf($si)
    $pi = [HandleAuditControllerNative+PROCESS_INFORMATION]::new()
    $created = [HandleAuditControllerNative]::CreateProcessW(
        $resolvedExe, [Text.StringBuilder]::new($command),
        [IntPtr]::Zero, [IntPtr]::Zero, $false, 0x00000004,
        [IntPtr]::Zero, (Split-Path -Parent $resolvedExe), [ref]$si, [ref]$pi
    )
    if (-not $created) {
        throw "CreateProcessW failed for $($case.Id): $([Runtime.InteropServices.Marshal]::GetLastWin32Error())"
    }

    $restrictedProcess = [IntPtr]::Zero
    $restrictedThread = [IntPtr]::Zero
    $signaled = $false
    try {
        $current = [HandleAuditControllerNative]::GetCurrentProcess()
        if (-not [HandleAuditControllerNative]::DuplicateHandle(
            $current, $pi.hProcess, $current, [ref]$restrictedProcess,
            0x00101000, $false, 0)) {
            throw "Could not narrow process handle for $($case.Id)."
        }
        if (-not [HandleAuditControllerNative]::DuplicateHandle(
            $current, $pi.hThread, $current, [ref]$restrictedThread,
            0x00000002, $false, 0)) {
            throw "Could not narrow primary-thread handle for $($case.Id)."
        }
        if (-not [HandleAuditControllerNative]::CloseHandle($pi.hProcess)) {
            throw "Could not close original broad process handle for $($case.Id)."
        }
        $pi.hProcess = [IntPtr]::Zero
        if (-not [HandleAuditControllerNative]::CloseHandle($pi.hThread)) {
            throw "Could not close original broad thread handle for $($case.Id)."
        }
        $pi.hThread = [IntPtr]::Zero

        $resume = [HandleAuditControllerNative]::ResumeThread($restrictedThread)
        if ($resume -ne 1) {
            throw "ResumeThread did not return exactly one for $($case.Id): $resume"
        }
        $wait = [HandleAuditControllerNative]::WaitForSingleObject($restrictedProcess, 10000)
        if ($wait -ne 0) {
            throw "Helper did not signal within the bounded wait for $($case.Id); no retry or next case."
        }
        $signaled = $true
        [uint32]$exitCode = 0
        if (-not [HandleAuditControllerNative]::GetExitCodeProcess($restrictedProcess, [ref]$exitCode)) {
            throw "GetExitCodeProcess failed for $($case.Id)."
        }
        $created = [HandleAuditControllerNative+FILETIME]::new()
        $exited = [HandleAuditControllerNative+FILETIME]::new()
        $kernel = [HandleAuditControllerNative+FILETIME]::new()
        $user = [HandleAuditControllerNative+FILETIME]::new()
        if (-not [HandleAuditControllerNative]::GetProcessTimes(
            $restrictedProcess, [ref]$created, [ref]$exited, [ref]$kernel, [ref]$user)) {
            throw "GetProcessTimes failed for $($case.Id)."
        }
        if (-not (Test-Path -LiteralPath $reportPath -PathType Leaf)) {
            throw "Helper report is missing for $($case.Id)."
        }
        $reportInfo = Get-Item -LiteralPath $reportPath
        if ($reportInfo.Length -gt 16384 -or ($reportInfo.Length % 2) -ne 0) {
            throw "Helper report exceeds the UTF-16 byte limit for $($case.Id)."
        }
        $report = [IO.File]::ReadAllText($reportPath, [Text.Encoding]::Unicode)
        $pidMatch = [regex]::Match($report, '(?m)^PID=(\d+)$')
        if (-not $pidMatch.Success -or [int]$pidMatch.Groups[1].Value -ne $pi.dwProcessId) {
            throw "Helper report PID does not match the exact launched process for $($case.Id)."
        }
        $lowMatch = [regex]::Match($report, '(?m)^CREATION_TIME_LOW=0x([0-9A-F]{8}) [regex]::Escape($case.Expected) -or $exitCode -ne 0) {
            throw "Unexpected helper result for $($case.Id); stopping without another case."
        }
        $reportHash = (Get-FileHash -LiteralPath $reportPath -Algorithm SHA256).Hash
        $sidecar = [ordered]@{
            test_id = 'NATIVE-JOB-04-HANDLE-AUDIT-01'
            case_id = $case.Id
            executable = $resolvedExe
            executable_sha256 = $exeHash
            source = $resolvedSource
            source_sha256 = $sourceHash
            process_id = $pi.dwProcessId
            process_creation_time_low = $created.dwLowDateTime
            process_creation_time_high = $created.dwHighDateTime
            process_signaled = $true
            observed_exit_code = $exitCode
            expected_report_marker = $case.Expected
            report_sha256 = $reportHash
            os_build = $os.BuildNumber
            architecture = 'x64'
        } | ConvertTo-Json -Depth 4
        $stream = [IO.File]::Open($sidecarPath, [IO.FileMode]::CreateNew,
            [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $bytes = [Text.Encoding]::UTF8.GetBytes($sidecar)
            $stream.Write($bytes, 0, $bytes.Length)
            $stream.Flush($true)
        } finally { $stream.Dispose() }
        $controllerResults.Add([pscustomobject]@{
            Case = $case.Id; ExitCode = $exitCode; ReportSha256 = $reportHash
            Result = $case.Expected
        })
    } finally {
        if ($pi.hProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hProcess)
        }
        if ($pi.hThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hThread)
        }
        if ($signaled -and $restrictedProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedProcess)
        }
        if ($signaled -and $restrictedThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedThread)
        }
    }
}

$controllerResults | Format-Table -AutoSize
"Evidence retained: $root"
)
        $highMatch = [regex]::Match($report, '(?m)^CREATION_TIME_HIGH=0x([0-9A-F]{8}) [regex]::Escape($case.Expected) -or $exitCode -ne 0) {
            throw "Unexpected helper result for $($case.Id); stopping without another case."
        }
        $reportHash = (Get-FileHash -LiteralPath $reportPath -Algorithm SHA256).Hash
        $sidecar = [ordered]@{
            test_id = 'NATIVE-JOB-04-HANDLE-AUDIT-01'
            case_id = $case.Id
            executable = $resolvedExe
            executable_sha256 = $exeHash
            source = $resolvedSource
            source_sha256 = $sourceHash
            process_id = $pi.dwProcessId
            process_signaled = $true
            observed_exit_code = $exitCode
            expected_report_marker = $case.Expected
            report_sha256 = $reportHash
            os_build = $os.BuildNumber
            architecture = 'x64'
        } | ConvertTo-Json -Depth 4
        $stream = [IO.File]::Open($sidecarPath, [IO.FileMode]::CreateNew,
            [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $bytes = [Text.Encoding]::UTF8.GetBytes($sidecar)
            $stream.Write($bytes, 0, $bytes.Length)
            $stream.Flush($true)
        } finally { $stream.Dispose() }
        $controllerResults.Add([pscustomobject]@{
            Case = $case.Id; ExitCode = $exitCode; ReportSha256 = $reportHash
            Result = $case.Expected
        })
    } finally {
        if ($pi.hProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hProcess)
        }
        if ($pi.hThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hThread)
        }
        if ($signaled -and $restrictedProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedProcess)
        }
        if ($signaled -and $restrictedThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedThread)
        }
    }
}

$controllerResults | Format-Table -AutoSize
"Evidence retained: $root"
)
        if (-not $lowMatch.Success -or -not $highMatch.Success -or
            [Convert]::ToUInt32($lowMatch.Groups[1].Value, 16) -ne $created.dwLowDateTime -or
            [Convert]::ToUInt32($highMatch.Groups[1].Value, 16) -ne $created.dwHighDateTime) {
            throw "Helper report creation time does not match the exact process handle for $($case.Id)."
        }
        if ($report -notmatch [regex]::Escape($case.Expected) -or $exitCode -ne 0) {
            throw "Unexpected helper result for $($case.Id); stopping without another case."
        }
        $reportHash = (Get-FileHash -LiteralPath $reportPath -Algorithm SHA256).Hash
        $sidecar = [ordered]@{
            test_id = 'NATIVE-JOB-04-HANDLE-AUDIT-01'
            case_id = $case.Id
            executable = $resolvedExe
            executable_sha256 = $exeHash
            source = $resolvedSource
            source_sha256 = $sourceHash
            process_id = $pi.dwProcessId
            process_signaled = $true
            observed_exit_code = $exitCode
            expected_report_marker = $case.Expected
            report_sha256 = $reportHash
            os_build = $os.BuildNumber
            architecture = 'x64'
        } | ConvertTo-Json -Depth 4
        $stream = [IO.File]::Open($sidecarPath, [IO.FileMode]::CreateNew,
            [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $bytes = [Text.Encoding]::UTF8.GetBytes($sidecar)
            $stream.Write($bytes, 0, $bytes.Length)
            $stream.Flush($true)
        } finally { $stream.Dispose() }
        $controllerResults.Add([pscustomobject]@{
            Case = $case.Id; ExitCode = $exitCode; ReportSha256 = $reportHash
            Result = $case.Expected
        })
    } finally {
        if ($pi.hProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hProcess)
        }
        if ($pi.hThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($pi.hThread)
        }
        if ($signaled -and $restrictedProcess -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedProcess)
        }
        if ($signaled -and $restrictedThread -ne [IntPtr]::Zero) {
            [void][HandleAuditControllerNative]::CloseHandle($restrictedThread)
        }
    }
}

$controllerResults | Format-Table -AutoSize
"Evidence retained: $root"
