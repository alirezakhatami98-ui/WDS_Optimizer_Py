"""Test-only native AppContainer runtime Read/Execute ACL feasibility probe.

This module changes the DACL of exactly one disposable directory beneath a
fresh AppContainer's LocalAppData. It never changes a parent, shared runtime,
project path, user directory, or machine policy. It launches only fixed,
repository-authored PowerShell; no Python/plugin code runs in the Worker.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import struct
import sys
from pathlib import Path
from typing import Any

from .config import SandboxLimits
from .errors import SandboxSetupError, SandboxUnavailableError
from .windows_appcontainer import create_run_appcontainer_profile
from .windows_process import (
    WindowsSuspendedWorker,
    _appcontainer_local_app_data_path,
    _create_suspended_windows_fixed_code_probe,
)

_ENVIRONMENT_VARIABLE = "WDS_RUN_WINDOWS_ACL_PROBE_TESTS"
_CAPABILITY_ENVIRONMENT_VARIABLE = "WDS_RUN_WINDOWS_CAPABILITY_ACL_PROBE_TESTS"
_MAX_REPORT_BYTES = 16 * 1024
_PROBE_TIMEOUT_MS = 20_000
_FILE_GENERIC_READ = 0x00120089
_FILE_GENERIC_EXECUTE = 0x001200A0
_FILE_GENERIC_READ_EXECUTE = _FILE_GENERIC_READ | _FILE_GENERIC_EXECUTE
_FILE_ALL_ACCESS = 0x001F01FF
_FILE_EXECUTE = 0x00000020
_FILE_WRITE_ATTRIBUTES = 0x00000100
_WRITE_DAC = 0x00040000
_WRITE_OWNER = 0x00080000
_OWNER_RIGHTS_DENY_MASK = _WRITE_DAC | _WRITE_OWNER
_OBJECT_INHERIT_ACE = 0x01
_CONTAINER_INHERIT_ACE = 0x02
_INHERITED_ACE = 0x10
_ACCESS_ALLOWED_ACE_TYPE = 0
_ACCESS_DENIED_ACE_TYPE = 1
_ACL_REVISION_DS = 4
_SE_FILE_OBJECT = 1
_DACL_SECURITY_INFORMATION = 0x00000004
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_UNPROTECTED_DACL_SECURITY_INFORMATION = 0x20000000
_FILE_ATTRIBUTE_DIRECTORY = 0x10
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_OPEN_EXISTING = 3
_FILE_SHARE_READ_WRITE = 0x03
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


def _win32_error_from_hresult(hresult: int) -> int | None:
    value = int(hresult) & 0xFFFFFFFF
    if value & 0xFFFF0000 != 0x80070000:
        return None
    return value & 0xFFFF




def _encode_access_ace(ace_type: int, flags: int, mask: int, sid: bytes) -> bytes:
    if ace_type not in (_ACCESS_ALLOWED_ACE_TYPE, _ACCESS_DENIED_ACE_TYPE):
        raise ValueError("Only basic allow/deny ACEs are supported by this probe.")
    if not isinstance(sid, bytes) or len(sid) < 8 or len(sid) > 68 or len(sid) % 4:
        raise ValueError("sid must be a valid-sized binary SID.")
    if not 0 <= flags <= 0xFF or not 0 <= mask <= 0xFFFFFFFF:
        raise ValueError("ACE flags and mask must fit their Windows fields.")
    size = 8 + len(sid)
    return struct.pack("<BBHI", ace_type, flags, size, mask) + sid



def _sid_bytes_from_ace(ace: bytes) -> bytes:
    if len(ace) < 16 or ace[8] != 1:
        raise SandboxSetupError("An access ACE contains an invalid SID header.")
    length = 8 + 4 * ace[9]
    if length < 8 or length > 68 or 8 + length != len(ace):
        raise SandboxSetupError("An access ACE contains a truncated SID.")
    return ace[8:8 + length]


def _parse_acl_aces(acl: bytes) -> list[bytes]:
    if not isinstance(acl, bytes) or len(acl) < 8:
        raise SandboxSetupError("The original DACL is truncated.")
    acl_size = struct.unpack_from("<H", acl, 2)[0]
    count = struct.unpack_from("<H", acl, 4)[0]
    if acl_size < 8 or acl_size > len(acl):
        raise SandboxSetupError("The original DACL size is invalid.")
    offset = 8
    values = []
    for _ in range(count):
        if offset + 4 > acl_size:
            raise SandboxSetupError("An original ACE header is truncated.")
        size = struct.unpack_from("<H", acl, offset + 2)[0]
        if size < 8 or offset + size > acl_size:
            raise SandboxSetupError("An original ACE size is invalid.")
        values.append(acl[offset:offset + size])
        offset += size
    # A Windows ACL may reserve unused bytes after the ACEs. AceCount and
    # each ACE's declared size delimit the used entries; AclSize may be larger.
    return values


def _acl_aces_equal(left: bytes, right: bytes) -> bool:
    """Compare ACL structure and ordered ACEs, excluding unused header bytes."""
    if not isinstance(left, bytes) or not isinstance(right, bytes):
        return False
    if len(left) < 8 or len(right) < 8:
        return False
    if left[0] != right[0]:
        return False
    try:
        return _parse_acl_aces(left) == _parse_acl_aces(right)
    except SandboxSetupError:
        return False

def _ps_quote(value: str) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError("PowerShell literals must be strings without NUL.")
    return "'" + value.replace("'", "''") + "'"


_POWERSHELL_SOURCE = r"""
$ErrorActionPreference = 'Stop'
$fixture = __FIXTURE__
$sentinel = [IO.Path]::Combine($fixture, 'sentinel.bin')
$executable = [IO.Path]::Combine($fixture, 'runtime-probe.exe')
$lockedDirectory = [IO.Path]::Combine($fixture, 'locked-dir')
$report = __REPORT__
$packageSid = __PACKAGE_SID__
$ledger = __LEDGER__
$lock = __LOCK__
$tempArtifact = __TEMP_ARTIFACT__
$directoryInfo = New-Object -TypeName System.IO.DirectoryInfo -ArgumentList $fixture

function New-Outcome([string]$status, [int]$hr = 0, $win32 = $null,
                      [string]$exceptionType = '', [string]$message = '') {
    if ($message.Length -gt 256) { $message = $message.Substring(0, 256) }
    return @{ status=$status; hresult=$hr; win32_error=$win32
              exception_type=$exceptionType; exception_message=$message }
}
function Invoke-FileProbe([scriptblock]$action) {
    try { & $action | Out-Null; return New-Outcome 'ok' }
    catch {
        $e = $_.Exception
        $native = $null
        $cursor = $e
        for ($i = 0; $null -ne $cursor -and $i -lt 8; $i++) {
            if ($null -eq $native -and $cursor -is [System.ComponentModel.Win32Exception]) {
                $native = [int]$cursor.NativeErrorCode
            }
            if ($null -eq $native) {
                $candidate = [int]$cursor.HResult
                $hex = $candidate.ToString('X8')
                if ($hex.StartsWith('8007')) {
                    $native = [Convert]::ToInt32($hex.Substring(4), 16)
                }
            }
            $cursor = $cursor.InnerException
        }
        $status = if ($native -eq 5) { 'access_denied' } else { 'error' }
        return New-Outcome $status ([int]$e.HResult) $native $e.GetType().FullName ([string]$e.Message)
    }
}

# Build an in-memory P/Invoke stub without invoking a source compiler or
# creating a child process merely to request FILE_EXECUTE access.
$assemblyName = New-Object -TypeName Reflection.AssemblyName -ArgumentList 'WdsAclProbeNative'
$assembly = [AppDomain]::CurrentDomain.DefineDynamicAssembly(
    $assemblyName, [Reflection.Emit.AssemblyBuilderAccess]::Run)
$module = $assembly.DefineDynamicModule('WdsAclProbeNative')
$typeBuilder = $module.DefineType('WdsAclProbeNativeMethods',
    [Reflection.TypeAttributes]::Public -bor [Reflection.TypeAttributes]::Abstract -bor [Reflection.TypeAttributes]::Sealed)
$methodAttributes = [Reflection.MethodAttributes]::Public -bor
    [Reflection.MethodAttributes]::Static -bor [Reflection.MethodAttributes]::PinvokeImpl
$parameterTypes = [type[]]@(
    [string], [UInt32], [UInt32], [IntPtr], [UInt32], [UInt32], [IntPtr]
)
$createMethod = $typeBuilder.DefinePInvokeMethod(
    'CreateFile', 'kernel32.dll', $methodAttributes,
    [Reflection.CallingConventions]::Standard, [IntPtr], $parameterTypes,
    [Runtime.InteropServices.CallingConvention]::Winapi,
    [Runtime.InteropServices.CharSet]::Unicode)
$createMethod.SetImplementationFlags(
    $createMethod.GetMethodImplementationFlags() -bor [Reflection.MethodImplAttributes]::PreserveSig)
$closeMethod = $typeBuilder.DefinePInvokeMethod(
    'CloseHandle', 'kernel32.dll', $methodAttributes,
    [Reflection.CallingConventions]::Standard, [bool], [type[]]@([IntPtr]),
    [Runtime.InteropServices.CallingConvention]::Winapi,
    [Runtime.InteropServices.CharSet]::None)
$closeMethod.SetImplementationFlags(
    $closeMethod.GetMethodImplementationFlags() -bor [Reflection.MethodImplAttributes]::PreserveSig)
$lastErrorMethod = $typeBuilder.DefinePInvokeMethod(
    'GetLastError', 'kernel32.dll', $methodAttributes,
    [Reflection.CallingConventions]::Standard, [UInt32], [type[]]@(),
    [Runtime.InteropServices.CallingConvention]::Winapi,
    [Runtime.InteropServices.CharSet]::None)
$lastErrorMethod.SetImplementationFlags(
    $lastErrorMethod.GetMethodImplementationFlags() -bor [Reflection.MethodImplAttributes]::PreserveSig)
$moveMethod = $typeBuilder.DefinePInvokeMethod(
    'MoveFileEx', 'kernel32.dll', $methodAttributes,
    [Reflection.CallingConventions]::Standard, [bool], [type[]]@([string], [string], [UInt32]),
    [Runtime.InteropServices.CallingConvention]::Winapi,
    [Runtime.InteropServices.CharSet]::Unicode)
$moveMethod.SetImplementationFlags(
    $moveMethod.GetMethodImplementationFlags() -bor [Reflection.MethodImplAttributes]::PreserveSig)
$setSecurityMethod = $typeBuilder.DefinePInvokeMethod(
    'SetNamedSecurityInfo', 'advapi32.dll', $methodAttributes,
    [Reflection.CallingConventions]::Standard, [UInt32],
    [type[]]@([string], [UInt32], [UInt32], [IntPtr], [IntPtr], [IntPtr], [IntPtr]),
    [Runtime.InteropServices.CallingConvention]::Winapi,
    [Runtime.InteropServices.CharSet]::Unicode)
$setSecurityMethod.SetImplementationFlags(
    $setSecurityMethod.GetMethodImplementationFlags() -bor [Reflection.MethodImplAttributes]::PreserveSig)
$native = $typeBuilder.CreateType()

$listDirectory = Invoke-FileProbe { [void][IO.Directory]::GetFiles($fixture) }
$readAttributes = Invoke-FileProbe { [void][IO.File]::GetAttributes($executable) }
$read = Invoke-FileProbe {
    $bytes = [IO.File]::ReadAllBytes($sentinel)
    if ([Text.Encoding]::UTF8.GetString($bytes) -ne 'wds-p2-a2-sentinel') {
        throw 'Sentinel contents did not match.'
    }
}
$executeOpen = Invoke-FileProbe {
    $handle = $native.GetMethod('CreateFile').Invoke($null, [object[]]@(
        $executable, [UInt32]0x20, [UInt32]7, [IntPtr]::Zero,
        [UInt32]3, [UInt32]0x80, [IntPtr]::Zero))
    if ($handle -eq [IntPtr](-1)) {
        $code = $native.GetMethod('GetLastError').Invoke($null, [object[]]@())
        throw ([System.ComponentModel.Win32Exception]::new([int]$code))
    }
    try { } finally { [void]$native.GetMethod('CloseHandle').Invoke($null, [object[]]@($handle)) }
}
$write = Invoke-FileProbe { [IO.File]::WriteAllBytes($sentinel, [byte[]](9,8,7)) }
$append = Invoke-FileProbe { [IO.File]::AppendAllText($sentinel, 'append') }
$create = Invoke-FileProbe {
    $s = [IO.File]::Open([IO.Path]::Combine($fixture,'created.bin'),
        [IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
    $s.Dispose()
}
$mkdir = Invoke-FileProbe {
    [void][IO.Directory]::CreateDirectory([IO.Path]::Combine($fixture,'created-dir'))
}
$removeDirectory = Invoke-FileProbe { [IO.Directory]::Delete($lockedDirectory) }
$rename = Invoke-FileProbe {
    $moved = $native.GetMethod('MoveFileEx').Invoke($null, [object[]]@(
        $sentinel, [IO.Path]::Combine($fixture,'renamed.bin'), [UInt32]0))
    if (-not $moved) {
        $code = $native.GetMethod('GetLastError').Invoke($null, [object[]]@())
        throw ([System.ComponentModel.Win32Exception]::new([int]$code))
    }
}
$delete = Invoke-FileProbe { [IO.File]::Delete($sentinel) }
$attributes = Invoke-FileProbe {
    [IO.File]::SetAttributes($executable, [IO.FileAttributes]::Hidden)
}
$timestamp = Invoke-FileProbe {
    [IO.File]::SetLastWriteTimeUtc($executable, [DateTime]::UtcNow.AddDays(-1))
}
$setDacl = Invoke-FileProbe {
    $acl = $directoryInfo.GetAccessControl([System.Security.AccessControl.AccessControlSections]::Access)
    $packageIdentity = [System.Security.Principal.SecurityIdentifier]::new($packageSid)
    $rule = [System.Security.AccessControl.FileSystemAccessRule]::new(
        $packageIdentity,
        [System.Security.AccessControl.FileSystemRights]::FullControl,
        [System.Security.AccessControl.AccessControlType]::Allow)
    [void]$acl.AddAccessRule($rule)
    $directoryInfo.SetAccessControl($acl)
}
$ledgerRead = if ($ledger) {
    Invoke-FileProbe { [void][IO.File]::ReadAllBytes($ledger) }
} else { New-Outcome 'skipped' }
$lockRead = if ($lock) {
    Invoke-FileProbe { [void][IO.File]::ReadAllBytes($lock) }
} else { New-Outcome 'skipped' }
$tempRead = if ($tempArtifact) {
    Invoke-FileProbe { [void][IO.File]::ReadAllBytes($tempArtifact) }
} else { New-Outcome 'skipped' }
$ledgerWrite = if ($ledger) {
    Invoke-FileProbe { [IO.File]::WriteAllBytes($ledger, [byte[]](1,2,3)) }
} else { New-Outcome 'skipped' }
$lockAppend = if ($lock) {
    Invoke-FileProbe { [IO.File]::AppendAllText($lock, 'worker') }
} else { New-Outcome 'skipped' }
$tempWrite = if ($tempArtifact) {
    Invoke-FileProbe { [IO.File]::WriteAllBytes($tempArtifact, [byte[]](4,5,6)) }
} else { New-Outcome 'skipped' }
$ledgerRename = if ($ledger) {
    Invoke-FileProbe {
        $moved = $native.GetMethod('MoveFileEx').Invoke($null, [object[]]@(
            $ledger, ($ledger + '.renamed'), [UInt32]0))
        if (-not $moved) {
            $code = $native.GetMethod('GetLastError').Invoke($null, [object[]]@())
            throw ([System.ComponentModel.Win32Exception]::new([int]$code))
        }
    }
} else { New-Outcome 'skipped' }
$tempReplace = if ($ledger -and $tempArtifact) {
    Invoke-FileProbe {
        $moved = $native.GetMethod('MoveFileEx').Invoke($null, [object[]]@(
            $tempArtifact, $ledger, [UInt32]1))
        if (-not $moved) {
            $code = $native.GetMethod('GetLastError').Invoke($null, [object[]]@())
            throw ([System.ComponentModel.Win32Exception]::new([int]$code))
        }
    }
} else { New-Outcome 'skipped' }
$lockDelete = if ($lock) {
    Invoke-FileProbe { [IO.File]::Delete($lock) }
} else { New-Outcome 'skipped' }
$tempDelete = if ($tempArtifact) {
    Invoke-FileProbe { [IO.File]::Delete($tempArtifact) }
} else { New-Outcome 'skipped' }

$nativeSetDaclRoot = Invoke-FileProbe {
    $emptyAcl = [Runtime.InteropServices.Marshal]::AllocHGlobal(8)
    try {
        [Runtime.InteropServices.Marshal]::WriteByte($emptyAcl, 0, 2)
        [Runtime.InteropServices.Marshal]::WriteInt16($emptyAcl, 2, [Int16]8)
        [Runtime.InteropServices.Marshal]::WriteInt16($emptyAcl, 4, [Int16]0)
        [Runtime.InteropServices.Marshal]::WriteInt16($emptyAcl, 6, [Int16]0)
        $code = [int]$native.GetMethod('SetNamedSecurityInfo').Invoke($null, [object[]]@(
            $fixture, [UInt32]1, [UInt32]4,
            [IntPtr]::Zero, [IntPtr]::Zero, $emptyAcl, [IntPtr]::Zero))
        if ($code -ne 0) { throw ([System.ComponentModel.Win32Exception]::new($code)) }
    } finally {
        [Runtime.InteropServices.Marshal]::FreeHGlobal($emptyAcl)
    }
}
$nativeSetDaclLedger = if ($ledger) {
    Invoke-FileProbe {
        $emptyAcl = [Runtime.InteropServices.Marshal]::AllocHGlobal(8)
        try {
            [Runtime.InteropServices.Marshal]::WriteByte($emptyAcl, 0, 2)
            [Runtime.InteropServices.Marshal]::WriteInt16($emptyAcl, 2, [Int16]8)
            [Runtime.InteropServices.Marshal]::WriteInt16($emptyAcl, 4, [Int16]0)
            [Runtime.InteropServices.Marshal]::WriteInt16($emptyAcl, 6, [Int16]0)
            $code = [int]$native.GetMethod('SetNamedSecurityInfo').Invoke($null, [object[]]@(
                $ledger, [UInt32]1, [UInt32]4,
                [IntPtr]::Zero, [IntPtr]::Zero, $emptyAcl, [IntPtr]::Zero))
            if ($code -ne 0) { throw ([System.ComponentModel.Win32Exception]::new($code)) }
        } finally {
            [Runtime.InteropServices.Marshal]::FreeHGlobal($emptyAcl)
        }
    }
} else { New-Outcome 'skipped' }
$nativeSetOwnerRoot = Invoke-FileProbe {
    $systemSid = [Runtime.InteropServices.Marshal]::AllocHGlobal(12)
    try {
        [Runtime.InteropServices.Marshal]::Copy([byte[]](1,1,0,0,0,0,0,5,18,0,0,0), 0, $systemSid, 12)
        $code = [int]$native.GetMethod('SetNamedSecurityInfo').Invoke($null, [object[]]@(
            $fixture, [UInt32]1, [UInt32]1,
            $systemSid, [IntPtr]::Zero, [IntPtr]::Zero, [IntPtr]::Zero))
        if ($code -ne 0) { throw ([System.ComponentModel.Win32Exception]::new($code)) }
    } finally {
        [Runtime.InteropServices.Marshal]::FreeHGlobal($systemSid)
    }
}
$nativeSetOwnerLedger = if ($ledger) {
    Invoke-FileProbe {
        $systemSid = [Runtime.InteropServices.Marshal]::AllocHGlobal(12)
        try {
            [Runtime.InteropServices.Marshal]::Copy([byte[]](1,1,0,0,0,0,0,5,18,0,0,0), 0, $systemSid, 12)
            $code = [int]$native.GetMethod('SetNamedSecurityInfo').Invoke($null, [object[]]@(
                $ledger, [UInt32]1, [UInt32]1,
                $systemSid, [IntPtr]::Zero, [IntPtr]::Zero, [IntPtr]::Zero))
            if ($code -ne 0) { throw ([System.ComponentModel.Win32Exception]::new($code)) }
        } finally {
            [Runtime.InteropServices.Marshal]::FreeHGlobal($systemSid)
        }
    }
} else { New-Outcome 'skipped' }

$setOwner = if ($setDacl.status -eq 'ok') {
    # Stop touching the fixture if the DACL write unexpectedly succeeds.
    New-Outcome 'skipped'
} else {
    Invoke-FileProbe {
        $acl = $directoryInfo.GetAccessControl([System.Security.AccessControl.AccessControlSections]::Owner)
        $acl.SetOwner([System.Security.Principal.SecurityIdentifier]::new('S-1-5-18'))
        $directoryInfo.SetAccessControl($acl)
    }
}

$result = @{
    list_directory = $listDirectory
    read_attributes = $readAttributes
    read = $read
    execute_open = $executeOpen
    write = $write
    append = $append
    create_file = $create
    create_directory = $mkdir
    remove_directory = $removeDirectory
    rename = $rename
    delete = $delete
    set_attributes = $attributes
    set_timestamp = $timestamp
    set_dacl = $setDacl
    set_owner = $setOwner
    read_ledger = $ledgerRead
    read_lock = $lockRead
    read_temp_artifact = $tempRead
    write_ledger = $ledgerWrite
    append_lock = $lockAppend
    write_temp_artifact = $tempWrite
    rename_ledger = $ledgerRename
    replace_ledger = $tempReplace
    delete_lock = $lockDelete
    delete_temp_artifact = $tempDelete
    native_set_dacl_root = $nativeSetDaclRoot
    native_set_dacl_ledger = $nativeSetDaclLedger
    native_set_owner_root = $nativeSetOwnerRoot
    native_set_owner_ledger = $nativeSetOwnerLedger
}
$encoding = New-Object Text.UTF8Encoding($false)
$json = ConvertTo-Json -InputObject $result -Depth 5 -Compress
if ([Text.Encoding]::UTF8.GetByteCount($json) -gt 16384) { exit 75 }
[IO.File]::WriteAllText($report, $json, $encoding)
exit 0
"""


def _build_powershell_script(
    fixture: Path,
    report: Path,
    package_sid: str,
    *,
    ledger_path: Path | None = None,
    lock_path: Path | None = None,
    temp_path: Path | None = None,
) -> str:
    script = _POWERSHELL_SOURCE.replace("__FIXTURE__", _ps_quote(str(fixture)))
    script = script.replace("__REPORT__", _ps_quote(str(report)))
    script = script.replace("__PACKAGE_SID__", _ps_quote(package_sid))
    script = script.replace("__LEDGER__", _ps_quote(str(ledger_path)) if ledger_path else "''")
    script = script.replace("__LOCK__", _ps_quote(str(lock_path)) if lock_path else "''")
    script = script.replace("__TEMP_ARTIFACT__", _ps_quote(str(temp_path)) if temp_path else "''")
    if any(marker in script for marker in (
        "__FIXTURE__", "__REPORT__", "__PACKAGE_SID__", "__LEDGER__", "__LOCK__", "__TEMP_ARTIFACT__"
    )):
        raise SandboxSetupError("The fixed PowerShell script has unresolved path markers.")
    return script


class _WindowsAclNative:
    """Small typed wrapper for the ACL APIs used by this disposable probe."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise SandboxUnavailableError("Native ACL operations require Windows.")
        from ctypes import wintypes

        self.wintypes = wintypes
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        self._bind()

    def _bind(self) -> None:
        w = self.wintypes
        self.create_file = self.kernel.CreateFileW
        self.create_file.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p,
                                     w.DWORD, w.DWORD, w.HANDLE)
        self.create_file.restype = w.HANDLE
        self.close_handle = self.kernel.CloseHandle
        self.close_handle.argtypes = (w.HANDLE,)
        self.close_handle.restype = w.BOOL
        self.get_file_info = self.kernel.GetFileInformationByHandle
        self.get_final_path = self.kernel.GetFinalPathNameByHandleW
        self.get_final_path.argtypes = (w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD)
        self.get_final_path.restype = w.DWORD
        self.get_volume_info = self.kernel.GetVolumeInformationByHandleW
        self.get_volume_info.argtypes = (
            w.HANDLE, w.LPWSTR, w.DWORD, ctypes.POINTER(w.DWORD),
            ctypes.POINTER(w.DWORD), ctypes.POINTER(w.DWORD), w.LPWSTR, w.DWORD,
        )
        self.get_volume_info.restype = w.BOOL
        self.kernel.GetCurrentProcess.argtypes = ()
        self.kernel.GetCurrentProcess.restype = w.HANDLE

        class FileInfo(ctypes.Structure):
            _fields_ = [
                ("attributes", w.DWORD), ("creation", ctypes.c_byte * 8),
                ("access", ctypes.c_byte * 8), ("write", ctypes.c_byte * 8),
                ("volume", w.DWORD), ("size_high", w.DWORD), ("size_low", w.DWORD),
                ("links", w.DWORD), ("index_high", w.DWORD), ("index_low", w.DWORD),
            ]
        class AclSizeInfo(ctypes.Structure):
            _fields_ = [("ace_count", w.DWORD), ("bytes_used", w.DWORD), ("bytes_free", w.DWORD)]
        self.FileInfo = FileInfo
        self.AclSizeInfo = AclSizeInfo
        self.get_file_info.argtypes = (w.HANDLE, ctypes.POINTER(FileInfo))
        self.get_file_info.restype = w.BOOL
        self.get_security = self.advapi.GetSecurityInfo
        self.get_security.argtypes = (
            w.HANDLE, ctypes.c_int, w.DWORD,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
        )
        self.get_security.restype = w.DWORD
        self.get_dacl = self.advapi.GetSecurityDescriptorDacl
        self.get_dacl.argtypes = (ctypes.c_void_p, ctypes.POINTER(w.BOOL),
                                  ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(w.BOOL))
        self.get_dacl.restype = w.BOOL
        self.get_control = self.advapi.GetSecurityDescriptorControl
        self.get_control.argtypes = (ctypes.c_void_p, ctypes.POINTER(w.WORD),
                                     ctypes.POINTER(w.DWORD))
        self.get_control.restype = w.BOOL
        self.get_acl_info = self.advapi.GetAclInformation
        self.get_acl_info.argtypes = (ctypes.c_void_p, ctypes.c_void_p, w.DWORD, ctypes.c_int)
        self.get_acl_info.restype = w.BOOL
        self.get_ace = self.advapi.GetAce
        self.get_ace.argtypes = (ctypes.c_void_p, w.DWORD, ctypes.POINTER(ctypes.c_void_p))
        self.get_ace.restype = w.BOOL
        self.initialize_acl = self.advapi.InitializeAcl
        self.initialize_acl.argtypes = (ctypes.c_void_p, w.DWORD, w.DWORD)
        self.initialize_acl.restype = w.BOOL
        self.add_ace = self.advapi.AddAce
        self.add_ace.argtypes = (ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD)
        self.add_ace.restype = w.BOOL
        self.set_security = self.advapi.SetSecurityInfo
        self.set_security.argtypes = (w.HANDLE, ctypes.c_int, w.DWORD, ctypes.c_void_p,
                                      ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        self.set_security.restype = w.DWORD
        self.convert_sid_to_string = self.advapi.ConvertSidToStringSidW
        self.convert_sid_to_string.argtypes = (ctypes.c_void_p, ctypes.POINTER(w.LPWSTR))
        self.convert_sid_to_string.restype = w.BOOL
        self.get_sid_length = self.advapi.GetLengthSid
        self.get_sid_length.argtypes = (ctypes.c_void_p,)
        self.get_sid_length.restype = w.DWORD
        self.convert_sid = self.advapi.ConvertStringSidToSidW
        self.convert_sid.argtypes = (w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p))
        self.convert_sid.restype = w.BOOL
        self.local_free = self.kernel.LocalFree
        self.local_free.argtypes = (ctypes.c_void_p,)
        self.local_free.restype = ctypes.c_void_p
        self.open_process_token = self.advapi.OpenProcessToken
        self.open_process_token.argtypes = (w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE))
        self.open_process_token.restype = w.BOOL
        self.get_token_info = self.advapi.GetTokenInformation
        self.get_token_info.argtypes = (w.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                        w.DWORD, ctypes.POINTER(w.DWORD))
        self.get_token_info.restype = w.BOOL

    def _last_error(self, operation: str) -> SandboxSetupError:
        return SandboxSetupError(f"{operation} failed with Win32 error {ctypes.get_last_error()}.")

    def open_directory(self, path: Path):
        handle = self.create_file(
            str(path), 0x00020000 | 0x00040000 | 0x00000080,
            _FILE_SHARE_READ_WRITE, None, _OPEN_EXISTING,
            _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT, None,
        )
        if handle == _INVALID_HANDLE_VALUE:
            raise self._last_error("CreateFileW(fixture root)")
        info = self.FileInfo()
        if not self.get_file_info(handle, ctypes.byref(info)):
            self.close_handle(handle)
            raise self._last_error("GetFileInformationByHandle")
        if not (info.attributes & _FILE_ATTRIBUTE_DIRECTORY) or info.attributes & _FILE_ATTRIBUTE_REPARSE_POINT:
            self.close_handle(handle)
            raise SandboxSetupError("The fixture root is not a plain directory.")
        final_buffer = ctypes.create_unicode_buffer(32768)
        final_length = self.get_final_path(handle, final_buffer, len(final_buffer), 0)
        if not final_length or final_length >= len(final_buffer):
            self.close_handle(handle)
            raise self._last_error("GetFinalPathNameByHandleW")
        final_path = final_buffer.value
        if final_path.startswith("\\\\?\\"):
            final_path = final_path[4:]
        if os.path.normcase(os.path.normpath(final_path)) != os.path.normcase(os.path.normpath(str(path.resolve()))):
            self.close_handle(handle)
            raise SandboxSetupError("The fixture handle resolves to a different path.")
        volume_name = ctypes.create_unicode_buffer(261)
        filesystem_name = ctypes.create_unicode_buffer(64)
        serial, max_component, filesystem_flags = ctypes.c_uint32(), ctypes.c_uint32(), ctypes.c_uint32()
        if not self.get_volume_info(handle, volume_name, len(volume_name), ctypes.byref(serial),
                                    ctypes.byref(max_component), ctypes.byref(filesystem_flags),
                                    filesystem_name, len(filesystem_name)):
            self.close_handle(handle)
            raise self._last_error("GetVolumeInformationByHandleW")
        if int(serial.value) != int(info.volume):
            self.close_handle(handle)
            raise SandboxSetupError("The fixture volume identity changed during inspection.")
        if filesystem_name.value.upper() != "NTFS" or not (filesystem_flags.value & 0x8):
            self.close_handle(handle)
            raise SandboxUnavailableError("The disposable ACL fixture requires local NTFS with persistent ACL support.")
        identity = {
            "final_path": final_path,
            "filesystem": filesystem_name.value,
            "persistent_acls": bool(filesystem_flags.value & 0x8),
            "volume_serial": int(serial.value),
            "file_id": (int(info.index_high) << 32) | int(info.index_low),
        }
        return handle, identity

    def _descriptor(self, handle):
        owner, group, dacl, sacl, descriptor = (ctypes.c_void_p() for _ in range(5))
        result = self.get_security(
            handle, _SE_FILE_OBJECT, 0x00000001 | _DACL_SECURITY_INFORMATION,
            ctypes.byref(owner), ctypes.byref(group), ctypes.byref(dacl),
            ctypes.byref(sacl), ctypes.byref(descriptor),
        )
        if result:
            raise SandboxSetupError(f"GetSecurityInfo failed with Win32 error {result}.")
        try:
            present, dacl_ptr, defaulted = self.wintypes.BOOL(), ctypes.c_void_p(), self.wintypes.BOOL()
            if not self.get_dacl(descriptor, ctypes.byref(present), ctypes.byref(dacl_ptr), ctypes.byref(defaulted)):
                raise self._last_error("GetSecurityDescriptorDacl")
            if not present.value or not dacl_ptr.value:
                raise SandboxSetupError("A missing or null fixture DACL is unsafe.")
            control, revision = self.wintypes.WORD(), self.wintypes.DWORD()
            if not self.get_control(descriptor, ctypes.byref(control), ctypes.byref(revision)):
                raise self._last_error("GetSecurityDescriptorControl")
            size = ctypes.cast(dacl_ptr, ctypes.POINTER(ctypes.c_ubyte * 4)).contents
            acl_size = int.from_bytes(bytes(size)[2:4], "little")
            if acl_size < 8 or acl_size > 65535:
                raise SandboxSetupError("The fixture DACL has an invalid size.")
            owner_bytes = self._sid_bytes(owner) if owner.value else b""
            if not owner_bytes:
                raise SandboxSetupError("The fixture has no readable owner SID.")
            return ctypes.string_at(dacl_ptr, acl_size), bool(control.value & 0x1000), owner_bytes
        finally:
            self.local_free(descriptor)

    def read_dacl(self, handle) -> tuple[bytes, bool, bytes]:
        return self._descriptor(handle)

    def _sid_bytes(self, sid) -> bytes:
        length = int(self.get_sid_length(sid))
        if length < 8 or length > 68:
            raise SandboxSetupError("A SID has an invalid length.")
        return ctypes.string_at(sid, length)

    def _sid_from_string(self, value: str):
        sid = ctypes.c_void_p()
        if not self.convert_sid(value, ctypes.byref(sid)):
            raise self._last_error("ConvertStringSidToSidW")
        return sid

    def _current_user_sid(self) -> bytes:
        token = self.wintypes.HANDLE()
        current_process = self.kernel.GetCurrentProcess()
        if not self.open_process_token(current_process, 0x0008, ctypes.byref(token)):
            raise self._last_error("OpenProcessToken")
        try:
            needed = self.wintypes.DWORD()
            self.get_token_info(token, 1, None, 0, ctypes.byref(needed))
            if needed.value <= 0 or needed.value > 65536:
                raise SandboxSetupError("TokenUser returned an invalid buffer size.")
            buffer = ctypes.create_string_buffer(needed.value)
            if not self.get_token_info(token, 1, buffer, len(buffer), ctypes.byref(needed)):
                raise self._last_error("GetTokenInformation(TokenUser)")
            sid_ptr = ctypes.c_void_p.from_buffer(buffer).value
            return self._sid_bytes(sid_ptr)
        finally:
            self.close_handle(token)

    @staticmethod
    def _ace_parts(ace: bytes) -> tuple[int, int, int]:
        if len(ace) < 8:
            raise SandboxSetupError("An existing DACL ACE is truncated.")
        ace_type, flags, size = struct.unpack_from("<BBH", ace, 0)
        if size != len(ace):
            raise SandboxSetupError("An existing DACL ACE has an inconsistent size.")
        return ace_type, flags, struct.unpack_from("<I", ace, 4)[0]

    def _make_ace(self, ace_type: int, flags: int, mask: int, sid: bytes) -> bytes:
        return _encode_access_ace(ace_type, flags, mask, sid)

    def _original_aces(self, acl: bytes) -> list[bytes]:
        return _parse_acl_aces(acl)

    def _build_dacl(
        self, original: bytes, package_sid: bytes,
        appcontainer_capability_sid: bytes | None = None,
    ) -> bytes:
        aces = self._original_aces(original)
        explicit_denies, explicit_allows = [], []
        saw_allow = saw_inherited = False

        user_sid = self._current_user_sid()
        allocated_sids = []
        try:
            system_ptr = self._sid_from_string("S-1-5-18")
            allocated_sids.append(system_ptr)
            owner_rights_ptr = self._sid_from_string("S-1-3-4")
            allocated_sids.append(owner_rights_ptr)
            all_packages_ptr = self._sid_from_string("S-1-15-2-1")
            allocated_sids.append(all_packages_ptr)
            all_restricted_packages_ptr = self._sid_from_string("S-1-15-2-2")
            allocated_sids.append(all_restricted_packages_ptr)
            system_sid = self._sid_bytes(system_ptr)
            owner_rights_sid = self._sid_bytes(owner_rights_ptr)
            broad_package_sids = {
                self._sid_bytes(all_packages_ptr),
                self._sid_bytes(all_restricted_packages_ptr),
            }
        finally:
            for allocated_sid in allocated_sids:
                self.local_free(allocated_sid)

        for ace in aces:
            kind, _, _ = self._ace_parts(ace)
            if kind not in (_ACCESS_ALLOWED_ACE_TYPE, _ACCESS_DENIED_ACE_TYPE):
                raise SandboxUnavailableError(
                    "The disposable fixture DACL contains an unsupported ACE type."
                )
        if any(_sid_bytes_from_ace(ace) in broad_package_sids for ace in aces):
            raise SandboxUnavailableError(
                "The fixture DACL contains a broad AppContainer package ACE; refusing to rewrite it."
            )
        if appcontainer_capability_sid is not None:
            if (
                not isinstance(appcontainer_capability_sid, bytes)
                or len(appcontainer_capability_sid) < 12
                or appcontainer_capability_sid[0] != 1
                or appcontainer_capability_sid[1] < 1
                or appcontainer_capability_sid[1] > 15
                or appcontainer_capability_sid[2:8] != b"\x00\x00\x00\x00\x00\x0f"
                or int.from_bytes(appcontainer_capability_sid[8:12], "little") != 3
                or len(appcontainer_capability_sid) != 8 + 4 * appcontainer_capability_sid[1]
                or appcontainer_capability_sid == package_sid
            ):
                raise SandboxSetupError("The optional marker must be a distinct AppContainer capability SID.")
            if any(_sid_bytes_from_ace(ace) == appcontainer_capability_sid for ace in aces):
                raise SandboxUnavailableError(
                    "The original fixture DACL already contains the capability SID; refusing to rewrite it."
                )

        for ace in aces:
            kind, flags, _ = self._ace_parts(ace)
            sid = _sid_bytes_from_ace(ace)
            is_inherited = bool(flags & _INHERITED_ACE)
            if is_inherited:
                # The new root DACL is protected. Copying inherited ACEs into
                # it would turn them into explicit grants (including the
                # parent's FullControl grant for this exact Package SID).
                # Supervisor and SYSTEM access are re-added explicitly below.
                saw_inherited = True
                continue
            if saw_inherited:
                raise SandboxUnavailableError("The original DACL is not in canonical ACE order.")
            if kind == _ACCESS_DENIED_ACE_TYPE:
                if saw_allow:
                    raise SandboxUnavailableError("The original DACL is not in canonical ACE order.")
                if sid != package_sid:
                    explicit_denies.append(ace)
            else:
                saw_allow = True
                if sid != package_sid and appcontainer_capability_sid is None:
                    explicit_allows.append(ace)

        inherit = _OBJECT_INHERIT_ACE | _CONTAINER_INHERIT_ACE
        owner_deny = self._make_ace(
            _ACCESS_DENIED_ACE_TYPE, inherit, _OWNER_RIGHTS_DENY_MASK, owner_rights_sid
        )
        # In the restricted Stage 2 probe, neither the unique Package SID nor
        # the custom capability SID receives an allow or deny ACE. AppContainer
        # access is tested with only Host-user and SYSTEM allow principals.
        package_read_execute = (
            self._make_ace(
                _ACCESS_ALLOWED_ACE_TYPE, inherit, _FILE_GENERIC_READ_EXECUTE, package_sid
            )
            if appcontainer_capability_sid is None else None
        )
        supervisor_full = self._make_ace(
            _ACCESS_ALLOWED_ACE_TYPE, inherit, _FILE_ALL_ACCESS, user_sid
        )
        system_full = self._make_ace(
            _ACCESS_ALLOWED_ACE_TYPE, inherit, _FILE_ALL_ACCESS, system_sid
        )
        # Canonical ordering: all explicit denies before all explicit allows.
        # No inherited ACE is copied into this protected DACL.
        ordered = explicit_denies + [owner_deny] + explicit_allows
        if package_read_execute is not None:
            ordered.append(package_read_execute)
        ordered += [supervisor_full, system_full]
        size = 8 + sum(len(item) for item in ordered) + 64
        if size > 65535:
            raise SandboxSetupError("The constructed disposable DACL exceeds the Windows ACL size limit.")
        buffer = ctypes.create_string_buffer(size)
        if not self.initialize_acl(buffer, size, _ACL_REVISION_DS):
            raise self._last_error("InitializeAcl")
        for ace in ordered:
            ace_buffer = ctypes.create_string_buffer(ace)
            if not self.add_ace(buffer, _ACL_REVISION_DS, 0xFFFFFFFF, ace_buffer, len(ace)):
                raise self._last_error("AddAce")
        acl_size = int.from_bytes(buffer.raw[2:4], "little")
        return buffer.raw[:acl_size]

    def set_dacl(self, handle, acl: bytes, protected: bool) -> None:
        buffer = ctypes.create_string_buffer(acl)
        information = _DACL_SECURITY_INFORMATION | (
            _PROTECTED_DACL_SECURITY_INFORMATION if protected
            else _UNPROTECTED_DACL_SECURITY_INFORMATION
        )
        result = self.set_security(handle, _SE_FILE_OBJECT, information, None, None,
                                   ctypes.cast(buffer, ctypes.c_void_p), None)
        if result:
            raise SandboxSetupError(f"SetSecurityInfo failed with Win32 error {result}.")

    def sid_bytes_for_string(self, value: str) -> bytes:
        sid = self._sid_from_string(value)
        try:
            return self._sid_bytes(sid)
        finally:
            self.local_free(sid)

    def verify_root_package_ace(
        self, acl: bytes, package_sid: bytes,
        appcontainer_capability_sid: bytes | None = None,
    ) -> None:
        """Verify either the legacy RX fixture or the restricted Stage 2 DACL."""
        aces = self._original_aces(acl)
        if any(self._ace_parts(ace)[1] & _INHERITED_ACE for ace in aces):
            raise SandboxSetupError(
                "The protected fixture root unexpectedly contains inherited ACEs."
            )
        package_aces = [
            ace for ace in aces if _sid_bytes_from_ace(ace) == package_sid
        ]
        capability_aces = [
            ace for ace in aces
            if appcontainer_capability_sid is not None
            and _sid_bytes_from_ace(ace) == appcontainer_capability_sid
        ]
        if appcontainer_capability_sid is not None:
            if package_aces:
                raise SandboxSetupError(
                    "The restricted fixture root must not contain a Package SID ACE."
                )
            if capability_aces:
                raise SandboxSetupError(
                    "The restricted fixture root must not contain a capability SID ACE."
                )
            system_sid = self.sid_bytes_for_string("S-1-5-18")
            expected_allow_sids = {self._current_user_sid(), system_sid}
            allow_aces = [
                ace for ace in aces
                if self._ace_parts(ace)[0] == _ACCESS_ALLOWED_ACE_TYPE
            ]
            actual_allow_sids = {_sid_bytes_from_ace(ace) for ace in allow_aces}
            if (
                actual_allow_sids != expected_allow_sids
                or len(allow_aces) != 2
                or any(
                    self._ace_parts(ace)[1] != (_OBJECT_INHERIT_ACE | _CONTAINER_INHERIT_ACE)
                    or self._ace_parts(ace)[2] != _FILE_ALL_ACCESS
                    for ace in allow_aces
                )
            ):
                raise SandboxSetupError(
                    "The restricted fixture root must contain only inheritable FullControl allows for the Host user and LocalSystem."
                )
            return

        if len(package_aces) != 1:
            raise SandboxSetupError(
                "The protected fixture root must contain exactly one Package SID ACE."
            )
        kind, flags, mask = self._ace_parts(package_aces[0])
        if (
            kind != _ACCESS_ALLOWED_ACE_TYPE
            or mask != _FILE_GENERIC_READ_EXECUTE
            or flags & _INHERITED_ACE
        ):
            raise SandboxSetupError(
                "The protected fixture root Package SID ACE is not exactly explicit Read/Execute."
            )


    def verify_child_package_ace(
        self, path: Path, package_sid: bytes, owner_rights_sid: bytes,
        appcontainer_capability_sid: bytes | None = None,
    ) -> None:
        handle = self.create_file(
            str(path), 0x00020000 | 0x00000080, 0x07, None, _OPEN_EXISTING,
            _FILE_FLAG_OPEN_REPARSE_POINT | _FILE_FLAG_BACKUP_SEMANTICS, None,
        )
        if handle == _INVALID_HANDLE_VALUE:
            raise self._last_error("CreateFileW(child ACL verification)")
        try:
            acl, _, _ = self._descriptor(handle)
            package_aces = []
            capability_aces = []
            owner_rights_deny_found = False
            for ace in self._original_aces(acl):
                kind, flags, mask = self._ace_parts(ace)
                sid = _sid_bytes_from_ace(ace)
                if sid == package_sid:
                    package_aces.append((kind, flags, mask))
                if appcontainer_capability_sid is not None and sid == appcontainer_capability_sid:
                    capability_aces.append((kind, flags, mask))
                if sid == owner_rights_sid and kind == _ACCESS_DENIED_ACE_TYPE:
                    if mask == _OWNER_RIGHTS_DENY_MASK and (flags & _INHERITED_ACE):
                        owner_rights_deny_found = True
            if appcontainer_capability_sid is not None:
                if package_aces or capability_aces:
                    raise SandboxSetupError(
                        "The restricted child must not inherit Package or capability SID ACEs."
                    )
                system_sid = self.sid_bytes_for_string("S-1-5-18")
                expected_allow_sids = {self._current_user_sid(), system_sid}
                allow_aces = [
                    ace for ace in self._original_aces(acl)
                    if self._ace_parts(ace)[0] == _ACCESS_ALLOWED_ACE_TYPE
                ]
                if (
                    {_sid_bytes_from_ace(ace) for ace in allow_aces} != expected_allow_sids
                    or len(allow_aces) != 2
                    or any(
                        not (self._ace_parts(ace)[1] & _INHERITED_ACE)
                        or self._ace_parts(ace)[2] != _FILE_ALL_ACCESS
                        for ace in allow_aces
                    )
                ):
                    raise SandboxSetupError(
                        "The restricted child must inherit only Host-user and LocalSystem FullControl allows."
                    )
            else:
                if len(package_aces) != 1:
                    raise SandboxSetupError("The child must inherit exactly one Package SID ACE.")
                kind, flags, mask = package_aces[0]
                if (
                    kind != _ACCESS_ALLOWED_ACE_TYPE
                    or mask != _FILE_GENERIC_READ_EXECUTE
                    or not (flags & _INHERITED_ACE)
                ):
                    raise SandboxSetupError("The child has an unexpected package-SID access ACE.")
            if not owner_rights_deny_found:
                raise SandboxSetupError("The child did not inherit the OWNER RIGHTS deny ACE.")
        finally:
            self.close_handle(handle)


    def sid_to_string(self, sid_bytes: bytes) -> str:
        buffer = ctypes.create_string_buffer(sid_bytes)
        value = self.wintypes.LPWSTR()
        if not self.convert_sid_to_string(ctypes.cast(buffer, ctypes.c_void_p), ctypes.byref(value)):
            raise self._last_error("ConvertSidToStringSidW")
        try:
            return str(value.value)
        finally:
            self.local_free(value)

    def describe_acl(self, acl: bytes) -> list[dict[str, Any]]:
        descriptions = []
        for ace in self._original_aces(acl):
            kind, flags, mask = self._ace_parts(ace)
            sid_buffer = ctypes.create_string_buffer(ace[8:])
            sid_length = int(self.get_sid_length(ctypes.cast(sid_buffer, ctypes.c_void_p)))
            if sid_length <= 0 or 8 + sid_length != len(ace):
                raise SandboxSetupError("An ACE contains an invalid SID.")
            descriptions.append({
                "type": "allow" if kind == _ACCESS_ALLOWED_ACE_TYPE else "deny",
                "flags": flags,
                "mask": mask,
                "sid": self.sid_to_string(ace[8:8 + sid_length]),
            })
        return descriptions

    def token_user_sid(self, process_handle) -> bytes:
        return self._token_sid(process_handle, 1, "TokenUser")

    def token_owner_sid(self, process_handle) -> bytes:
        return self._token_sid(process_handle, 4, "TokenOwner")

    def _token_sid(self, process_handle, information_class: int, label: str) -> bytes:
        token = self.wintypes.HANDLE()
        if not self.open_process_token(process_handle, 0x0008, ctypes.byref(token)):
            raise self._last_error(f"OpenProcessToken({label})")
        try:
            needed = self.wintypes.DWORD()
            self.get_token_info(token, information_class, None, 0, ctypes.byref(needed))
            if needed.value <= 0 or needed.value > 65536:
                raise SandboxSetupError(f"{label} returned an invalid buffer size.")
            buffer = ctypes.create_string_buffer(needed.value)
            if not self.get_token_info(token, information_class, buffer, len(buffer), ctypes.byref(needed)):
                raise self._last_error(f"GetTokenInformation({label})")
            sid_ptr = ctypes.c_void_p.from_buffer(buffer).value
            return self._sid_bytes(sid_ptr)
        finally:
            self.close_handle(token)


def _read_report(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SandboxSetupError("The fixed Worker did not create its report in LocalAppData.") from exc
    if not raw or len(raw) > _MAX_REPORT_BYTES:
        raise SandboxSetupError("The ACL probe report is empty or exceeds its bound.")
    try:
        value = json.loads(raw.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SandboxSetupError("The ACL probe report is not valid UTF-8 JSON.") from exc
    expected = {
        "list_directory", "read_attributes", "read", "execute_open", "write", "append",
        "create_file", "create_directory", "remove_directory", "rename", "delete",
        "set_attributes", "set_timestamp", "set_dacl", "set_owner",
        "read_ledger", "read_lock", "read_temp_artifact", "write_ledger",
        "append_lock", "write_temp_artifact", "rename_ledger", "replace_ledger",
        "delete_lock", "delete_temp_artifact", "native_set_dacl_root",
        "native_set_dacl_ledger", "native_set_owner_root", "native_set_owner_ledger",
    }
    if not isinstance(value, dict) or set(value) != expected:
        raise SandboxSetupError("The ACL probe report has an unexpected schema.")
    for name, item in value.items():
        if (
            not isinstance(item, dict)
            or set(item) != {"status", "hresult", "win32_error", "exception_type", "exception_message"}
            or item["status"] not in {"ok", "access_denied", "error", "skipped"}
            or isinstance(item["hresult"], bool) or not isinstance(item["hresult"], int)
            or (item["win32_error"] is not None and (
                isinstance(item["win32_error"], bool) or not isinstance(item["win32_error"], int)
            ))
            or not isinstance(item["exception_type"], str)
            or not isinstance(item["exception_message"], str)
        ):
            raise SandboxSetupError(f"The ACL probe outcome for {name} is invalid.")
    return value



def _inspect_path_security(api: _WindowsAclNative, path: Path) -> tuple[bytes, bool, bytes]:
    """Read owner/DACL from one Host-created fixture child without following reparse points."""
    flags = _FILE_FLAG_OPEN_REPARSE_POINT
    if path.is_dir():
        flags |= _FILE_FLAG_BACKUP_SEMANTICS
    handle = api.create_file(
        str(path), 0x00020000 | 0x00000080, 0x07, None,
        _OPEN_EXISTING, flags, None,
    )
    if handle == _INVALID_HANDLE_VALUE:
        raise api._last_error("CreateFileW(Host child security inspection)")
    try:
        return api.read_dacl(handle)
    finally:
        api.close_handle(handle)


def _verify_host_only_child_acl(
    api: _WindowsAclNative,
    path: Path,
    package_sid: bytes,
    owner_rights_sid: bytes,
    capability_sid: str,
    expected_owner_sid: bytes,
) -> dict[str, Any]:
    api.verify_child_package_ace(
        path, package_sid, owner_rights_sid,
        appcontainer_capability_sid=api.sid_bytes_for_string(capability_sid),
    )
    acl, protected, owner = _inspect_path_security(api, path)
    if protected:
        raise SandboxSetupError(
            f"Host-created child unexpectedly has a protected DACL: {path.name}"
        )
    if owner != expected_owner_sid:
        raise SandboxSetupError(
            f"Host-created child has an unexpected owner SID: {path.name}"
        )
    return {
        "name": path.name,
        "owner_matches_host": True,
        "dacl_protected": protected,
        "dacl_aces": api.describe_acl(acl),
        "package_or_capability_ace_present": any(
            item["sid"].casefold() in {
                api.sid_to_string(package_sid).casefold(),
                capability_sid.casefold(),
            }
            for item in api.describe_acl(acl)
        ),
    }


def _run_host_file_matrix(
    api: _WindowsAclNative, fixture: Path, executable: Path
) -> dict[str, Any]:
    """Exercise ordinary Host file operations under the installed fixture DACL."""
    root = fixture / "host-matrix"
    root.mkdir()
    if root not in fixture.iterdir():
        raise SandboxSetupError("Host could not create/list its matrix directory.")
    source = root / "source.bin"
    target = root / "target.bin"
    source.write_bytes(b"host-matrix")
    with source.open("ab") as stream:
        stream.write(b"-append")
        stream.flush()
        os.fsync(stream.fileno())
    if source.read_bytes() != b"host-matrix-append":
        raise SandboxSetupError("Host could not read back appended matrix data.")
    target.write_bytes(b"replace-me")
    os.replace(source, target)
    if target.read_bytes() != b"host-matrix-append":
        raise SandboxSetupError("Host atomic replacement did not preserve expected bytes.")
    os.utime(target, None)
    original_mode = target.stat().st_mode
    target.chmod(original_mode & ~0o222)
    target.chmod(original_mode | 0o200)
    target.unlink()
    child = root / "child"
    child.mkdir()
    child.rmdir()
    if list(root.iterdir()):
        raise SandboxSetupError("Host could not remove its disposable matrix artifacts.")
    execute_handle = api.create_file(
        str(executable), _FILE_EXECUTE, 0x07, None,
        _OPEN_EXISTING, _FILE_FLAG_OPEN_REPARSE_POINT, None,
    )
    if execute_handle == _INVALID_HANDLE_VALUE:
        raise api._last_error("CreateFileW(Host FILE_EXECUTE access check)")
    api.close_handle(execute_handle)
    return {
        "directory_list": True,
        "create_file": True,
        "read": True,
        "write": True,
        "append": True,
        "rename_replace": True,
        "delete": True,
        "create_remove_directory": True,
        "set_attributes": True,
        "set_timestamp": True,
        "execute_open_only": True,
    }


def _run_host_ledger_probe(
    api: _WindowsAclNative,
    fixture: Path,
    package_sid: bytes,
    owner_rights_sid: bytes,
    capability_sid: str,
    expected_owner_sid: bytes,
) -> dict[str, Any]:
    """Exercise the real JSON consent ledger and capture its temp-file ACL before replace."""
    from ..plugin_consent import ConsentKey
    from ..plugin_consent_store import JsonFileConsentLedger

    ledger = JsonFileConsentLedger(fixture)
    retained_temp = fixture / "ledger-temp-probe.bin"
    captured_temp_paths: list[str] = []
    temp_security_before_replace: list[dict[str, Any]] = []
    original_replace = os.replace

    def capture_ledger_temp(source, destination):
        source_path = Path(source)
        destination_path = Path(destination)
        if os.path.normcase(str(destination_path)) == os.path.normcase(str(ledger.path)):
            temp_security_before_replace.append(
                _verify_host_only_child_acl(
                    api, source_path, package_sid, owner_rights_sid,
                    capability_sid, expected_owner_sid,
                )
            )
            if not retained_temp.exists():
                os.link(source_path, retained_temp)
            captured_temp_paths.append(source_path.name)
        return original_replace(source, destination)

    os.replace = capture_ledger_temp
    key = ConsentKey("a" * 64, 1)
    try:
        initial_contains = ledger.contains(key)
        if initial_contains:
            ledger.revoke(key)
        ledger.accept(key)
        accepted = ledger.contains(key)
        accepted_records = ledger.records()
        if not accepted or len(accepted_records) != 1 or accepted_records[0].key != key:
            raise SandboxSetupError("The real consent ledger did not persist/read back the accepted key.")
        accepted_bytes = ledger.path.read_bytes()
        accepted_hash = hashlib.sha256(accepted_bytes).hexdigest()
        revoked = ledger.revoke(key)
        final_contains = ledger.contains(key)
        final_records = ledger.records()
        if not revoked or final_contains or final_records:
            raise SandboxSetupError("The real consent ledger did not revoke the test key.")
        final_bytes = ledger.path.read_bytes()
        final_hash = hashlib.sha256(final_bytes).hexdigest()
        if not captured_temp_paths or not retained_temp.is_file():
            raise SandboxSetupError("The actual ledger temporary file was not captured before replacement.")
        if not ledger.lock_path.is_file():
            raise SandboxSetupError("The real consent ledger did not create/use its lock file.")
        if ledger.lock_path.read_bytes() != b"\x00":
            raise SandboxSetupError("The real consent ledger lock file has unexpected contents.")
        if ledger.records():
            raise SandboxSetupError("The final ledger schema/read-back was not empty after revocation.")
    finally:
        os.replace = original_replace

    children = [
        _verify_host_only_child_acl(
            api, ledger.path, package_sid, owner_rights_sid,
            capability_sid, expected_owner_sid,
        ),
        _verify_host_only_child_acl(
            api, ledger.lock_path, package_sid, owner_rights_sid,
            capability_sid, expected_owner_sid,
        ),
        _verify_host_only_child_acl(
            api, retained_temp, package_sid, owner_rights_sid,
            capability_sid, expected_owner_sid,
        ),
    ]
    return {
        "implementation": "JsonFileConsentLedger",
        "initial_contains": initial_contains,
        "accept_and_read_back": accepted,
        "accepted_record_count": len(accepted_records),
        "accepted_ledger_sha256": accepted_hash,
        "revoke": revoked,
        "contains_after_revoke": final_contains,
        "final_record_count": len(final_records),
        "final_ledger_sha256": final_hash,
        "lock_file_used": True,
        "atomic_replace_temp_captured_before_replace": True,
        "atomic_replace_temp_names": captured_temp_paths,
        "temp_security_before_replace": temp_security_before_replace,
        "children": children,
        "ledger_path": str(ledger.path),
        "lock_path": str(ledger.lock_path),
        "temp_path": str(retained_temp),
    }


def _run_native_acl_probe(
    test_root: Path, *, capability_sid: str | None, environment_variable: str
) -> dict[str, Any]:
    """Run a fixed-code ACL probe against one unique disposable fixture."""
    if sys.platform != "win32":
        raise SandboxUnavailableError("The Windows ACL probe requires Windows.")
    if os.environ.get(environment_variable) != "1":
        raise SandboxUnavailableError(f"Set {environment_variable}=1 to opt in.")
    base = Path(test_root).resolve()
    if not base.is_dir():
        raise SandboxSetupError("The probe test root must already exist.")
    system_root = os.environ.get("SystemRoot")
    if not system_root or not Path(system_root).is_dir():
        raise SandboxUnavailableError("SystemRoot is unavailable.")
    powershell = Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if not powershell.is_file():
        raise SandboxUnavailableError("Windows PowerShell is unavailable at its standard path.")

    api = _WindowsAclNative()
    profile = None
    worker: WindowsSuspendedWorker | None = None
    fixture: Path | None = None
    report_path: Path | None = None
    root_handle = None
    original_dacl: bytes | None = None
    original_protected = False
    installed_dacl: bytes | None = None
    dacl_installed = False
    worker_terminated = False
    profile_safe_to_close = True
    primary_error: BaseException | None = None
    cleanup_errors: list[str] = []
    result: dict[str, Any] | None = None
    preserve_fixture_on_security_failure = False

    try:
        profile = create_run_appcontainer_profile(
            display_name=(
                "WDS Optimizer T1.3-C capability ACL probe"
                if capability_sid is not None
                else "WDS Optimizer P2.30 Stage A2 ACL probe"
            ),
            description=(
                "Disposable Host-only allow access-check probe"
                if capability_sid is not None
                else "Disposable read/execute ACL feasibility probe"
            ),
        )
        local_app_data = Path(_appcontainer_local_app_data_path(profile)).resolve()
        local_app_data.mkdir(parents=True, exist_ok=True)
        fixture_prefix = "t13c-capability-" if capability_sid is not None else "p2a2-"
        fixture = local_app_data / (fixture_prefix + profile.name)
        # A fresh profile name plus exclusive mkdir gives each transaction a
        # unique root; no shared DACL is modified or concurrently serialized.
        fixture.mkdir()
        root_handle, identity = api.open_directory(fixture)
        original_dacl, original_protected, owner_sid = api.read_dacl(root_handle)
        package_sid = api._sid_bytes(profile.sid)
        owner_rights_sid = api.sid_bytes_for_string("S-1-3-4")
        denied_capability_bytes = (
            api.sid_bytes_for_string(capability_sid)
            if capability_sid is not None else None
        )
        installed_dacl = api._build_dacl(
            original_dacl, package_sid, appcontainer_capability_sid=denied_capability_bytes
        )
        pre_apply_dacl, pre_apply_protected, pre_apply_owner = api.read_dacl(root_handle)
        if (
            pre_apply_dacl != original_dacl
            or pre_apply_protected != original_protected
            or pre_apply_owner != owner_sid
        ):
            raise SandboxSetupError("The fixture security state changed before ACL installation.")
        api.set_dacl(root_handle, installed_dacl, True)
        dacl_installed = True
        live_dacl, live_protected, live_owner = api.read_dacl(root_handle)
        if live_owner != owner_sid:
            raise SandboxSetupError("The fixture owner changed during DACL installation.")
        if not _acl_aces_equal(live_dacl, installed_dacl) or not live_protected:
            raise SandboxSetupError("The fixture DACL did not read back with the installed ACE policy.")
        api.verify_root_package_ace(
            live_dacl, package_sid, appcontainer_capability_sid=denied_capability_bytes
        )

        sentinel = fixture / "sentinel.bin"
        executable_copy = fixture / "runtime-probe.exe"
        sentinel.write_bytes(b"wds-p2-a2-sentinel")
        shutil.copyfile(powershell, executable_copy)
        sentinel_hash = hashlib.sha256(sentinel.read_bytes()).hexdigest()
        executable_hash = hashlib.sha256(executable_copy.read_bytes()).hexdigest()
        locked_directory = fixture / "locked-dir"
        locked_directory.mkdir()
        api.verify_child_package_ace(
            sentinel, package_sid, owner_rights_sid, appcontainer_capability_sid=denied_capability_bytes
        )
        api.verify_child_package_ace(
            executable_copy, package_sid, owner_rights_sid, appcontainer_capability_sid=denied_capability_bytes
        )
        api.verify_child_package_ace(
            locked_directory, package_sid, owner_rights_sid, appcontainer_capability_sid=denied_capability_bytes
        )
        host_initial_bytes = sentinel.read_bytes()
        sentinel.write_bytes(host_initial_bytes)
        if sentinel.read_bytes() != host_initial_bytes:
            raise SandboxSetupError("Host could not verify read/write access to the disposable fixture.")

        host_file_matrix = None
        host_ledger_probe = None
        if capability_sid is not None:
            host_file_matrix = _run_host_file_matrix(api, fixture, executable_copy)
            host_ledger_probe = _run_host_ledger_probe(
                api, fixture, package_sid, owner_rights_sid,
                capability_sid, owner_sid,
            )
        report_prefix = (
            "t13c-capability-report-" if capability_sid is not None else "p2a2-report-"
        )
        report_path = local_app_data / (report_prefix + profile.name + ".json")
        from .windows_no_write_probe import _sid_to_string
        expected_package_sid = _sid_to_string(profile.sid)
        script = _build_powershell_script(
            fixture, report_path, expected_package_sid,
            ledger_path=Path(host_ledger_probe["ledger_path"]) if host_ledger_probe else None,
            lock_path=Path(host_ledger_probe["lock_path"]) if host_ledger_probe else None,
            temp_path=Path(host_ledger_probe["temp_path"]) if host_ledger_probe else None,
        )
        limits = SandboxLimits(
            wall_clock_timeout_seconds=20, cpu_time_seconds=15,
            cpu_quota_us=100_000, cpu_period_us=100_000,
            memory_bytes=512 * 1024 * 1024, max_processes=1,
            max_frame_bytes=4096, max_stderr_bytes=4096,
            workspace_bytes=1024 * 1024,
        )
        environment = {
            "LOCALAPPDATA": str(local_app_data), "SystemRoot": system_root,
            "WINDIR": system_root, "PATH": str(powershell.parent),
            "TEMP": str(local_app_data), "TMP": str(local_app_data),
        }
        worker = _create_suspended_windows_fixed_code_probe(
            powershell, ("-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script),
            Path(system_root), profile, limits, environment,
            capability_sids=(capability_sid,) if capability_sid is not None else (),
        )
        from .windows_no_write_probe import _inspect_process_token
        token = _inspect_process_token(worker.process_handle)
        if token["is_appcontainer"] is not True or token["appcontainer_sid"].casefold() != expected_package_sid.casefold():
            raise SandboxSetupError("The suspended fixed-code process token does not match the fresh AppContainer profile.")
        token_owner = api.token_owner_sid(worker.process_handle)
        token_user = api.token_user_sid(worker.process_handle)
        supervisor_user = api._current_user_sid()
        worker_owner_matches_fixture = token_owner == owner_sid
        worker_user_matches_supervisor = token_user == supervisor_user
        if not worker_user_matches_supervisor:
            raise SandboxSetupError("The Worker user SID does not match the supervisor SID used in the fixture DACL.")
        capability_token_match = False
        if capability_sid is not None:
            from .windows_appcontainer_token_probe import _inspect_token_sid_sets
            sid_sets = _inspect_token_sid_sets(api, worker.process_handle)
            capability_entries = [
                item for item in sid_sets["capabilities"]
                if item["sid"].casefold() == capability_sid.casefold()
            ]
            capability_token_match = (
                len(capability_entries) == 1
                and bool(capability_entries[0]["attributes"] & 0x00000004)
            )
            if not capability_token_match:
                raise SandboxSetupError(
                    "The ACL probe Worker token does not contain the exact enabled WDS capability."
                )
        worker.resume()
        exit_code = worker.wait_for_exit(_PROBE_TIMEOUT_MS)
        if exit_code is None:
            raise SandboxSetupError("The ACL probe Worker exceeded its wall-clock timeout.")
        if exit_code != 0:
            raise SandboxSetupError(f"The fixed PowerShell ACL probe exited with code {exit_code}.")
        result = _read_report(report_path)
        sentinel_hash_after = hashlib.sha256(sentinel.read_bytes()).hexdigest() if sentinel.exists() else None
        executable_hash_after = hashlib.sha256(executable_copy.read_bytes()).hexdigest() if executable_copy.exists() else None
        host_after_bytes = sentinel.read_bytes()
        sentinel.write_bytes(host_after_bytes)
        if sentinel.read_bytes() != host_after_bytes:
            raise SandboxSetupError("Host lost read/write access to the fixture after the Worker probe.")
        host_ledger_after_worker = None
        if host_ledger_probe is not None:
            from ..plugin_consent_store import JsonFileConsentLedger
            host_ledger = JsonFileConsentLedger(fixture)
            final_ledger_bytes = host_ledger.path.read_bytes()
            final_ledger_hash = hashlib.sha256(final_ledger_bytes).hexdigest()
            if final_ledger_hash != host_ledger_probe["final_ledger_sha256"]:
                raise SandboxSetupError("The Worker changed the final consent ledger bytes.")
            if host_ledger.records() or host_ledger.lock_path.read_bytes() != b"\x00":
                raise SandboxSetupError("Host could not validate ledger/lock state after Worker exit.")
            host_ledger_after_worker = {
                "ledger_sha256_unchanged": True,
                "ledger_records_empty": True,
                "lock_file_readable": True,
            }
        host_security_after_worker = None
        if capability_sid is not None:
            root_after_dacl, root_after_protected, root_after_owner = api.read_dacl(root_handle)
            if (
                not _acl_aces_equal(root_after_dacl, installed_dacl)
                or root_after_protected is not True
                or root_after_owner != owner_sid
            ):
                preserve_fixture_on_security_failure = True
                raise SandboxSetupError("Host could not verify the fixture root security descriptor after Worker access checks.")
            from ..plugin_consent_store import JsonFileConsentLedger
            security_ledger = JsonFileConsentLedger(fixture)
            try:
                security_children = [
                    _verify_host_only_child_acl(
                        api, security_ledger.path, package_sid, owner_rights_sid,
                        capability_sid, owner_sid,
                    ),
                    _verify_host_only_child_acl(
                        api, security_ledger.lock_path, package_sid, owner_rights_sid,
                        capability_sid, owner_sid,
                    ),
                    _verify_host_only_child_acl(
                        api, fixture / "ledger-temp-probe.bin", package_sid, owner_rights_sid,
                        capability_sid, owner_sid,
                    ),
                ]
            except Exception:
                preserve_fixture_on_security_failure = True
                raise
            host_security_after_worker = {
                "root_owner_matches_original": True,
                "root_dacl_matches_installed": True,
                "root_dacl_protected": root_after_protected,
                "root_dacl_sha256": hashlib.sha256(root_after_dacl).hexdigest(),
                "children": security_children,
            }
        if capability_sid is not None:
            expected_denials = {
                "list_directory", "read_attributes", "read", "execute_open", "write", "append",
                "create_file", "create_directory", "remove_directory", "rename", "delete",
                "set_attributes", "set_timestamp", "read_ledger", "read_lock",
                "read_temp_artifact", "write_ledger", "append_lock", "write_temp_artifact",
                "rename_ledger", "replace_ledger", "delete_lock", "delete_temp_artifact",
                "native_set_dacl_root", "native_set_dacl_ledger",
                "native_set_owner_root", "native_set_owner_ledger",
            }
            unexpected = {
                name: {
                    key: item[key]
                    for key in (
                        "status", "hresult", "win32_error",
                        "exception_type", "exception_message",
                    )
                }
                for name, item in result.items()
                if name in expected_denials and item["status"] != "access_denied"
            }
            if unexpected:
                preserve_fixture_on_security_failure = True
                raise SandboxSetupError(
                    "The Host-only AppContainer DACL did not block every expected "
                    f"operation; full native outcomes: {unexpected}"
                )
            if sentinel_hash_after != sentinel_hash or executable_hash_after != executable_hash:
                preserve_fixture_on_security_failure = True
                raise SandboxSetupError("The Worker changed a fixture file despite the Host-only DACL.")
            expected_fixture_entries = {
                "locked-dir", "runtime-probe.exe", "sentinel.bin",
            }
            if host_ledger_probe is not None:
                expected_fixture_entries.update({
                    "host-matrix", "plugin-consent.json", "plugin-consent.lock",
                    "ledger-temp-probe.bin",
                })
            if {item.name for item in fixture.iterdir()} != expected_fixture_entries:
                preserve_fixture_on_security_failure = True
                raise SandboxSetupError("The Worker created, renamed, or removed fixture entries.")
        result["host_observation"] = {
            "worker_process_id": worker.process_id,
            "token_is_appcontainer": token["is_appcontainer"],
            "token_package_sid_matches": True,
            "appcontainer_sid": token["appcontainer_sid"],
            "job_limits_verified_by_launcher": True,
            "token_owner_matches_fixture_owner": worker_owner_matches_fixture,
            "owner_rights_ace_applies_to_worker_owner": worker_owner_matches_fixture,
            "worker_token_owner_sid": api.sid_to_string(token_owner),
            "fixture_owner_sid": api.sid_to_string(owner_sid),
            "worker_token_user_sid": api.sid_to_string(token_user),
            "worker_user_matches_supervisor": worker_user_matches_supervisor,
            "wds_capability_sid": capability_sid,
            "wds_capability_present_enabled_in_token": capability_token_match,
            "host_read_write_before_worker": True,
            "host_read_write_after_worker": True,
            "original_dacl_hex": original_dacl.hex(),
            "installed_dacl_hex": installed_dacl.hex(),
            "original_dacl_aces": api.describe_acl(original_dacl),
            "installed_dacl_aces": api.describe_acl(installed_dacl),
            "appcontainer_package_allow_ace_present": any(
                item["sid"].casefold() == expected_package_sid.casefold()
                and item["type"] == "allow"
                for item in api.describe_acl(installed_dacl)
            ),
            "appcontainer_capability_ace_present": bool(
                capability_sid is not None and any(
                    item["sid"].casefold() == capability_sid.casefold()
                    for item in api.describe_acl(installed_dacl)
                )
            ),
            "fixture": str(fixture),
            "fixture_identity": identity,
            "original_dacl_protected": original_protected,
            "installed_dacl_protected": live_protected,
            "original_dacl_sha256": hashlib.sha256(original_dacl).hexdigest(),
            "installed_dacl_sha256": hashlib.sha256(installed_dacl).hexdigest(),
            "sentinel_sha256_before": sentinel_hash,
            "sentinel_sha256_after": sentinel_hash_after,
            "executable_sha256_before": executable_hash,
            "executable_sha256_after": executable_hash_after,
            "acl_mutations": ["unique disposable fixture root only"],
            "shared_or_parent_acl_mutations": False,
            "python_or_plugin_code_executed": False,
            "worker_executable": "Windows PowerShell (system installation)",
            "execute_check": "CreateFile(FILE_EXECUTE) access open only; executable was not launched",
            "workspace_quota_enforced": False,
            "host_file_matrix": host_file_matrix,
            "host_ledger_probe": host_ledger_probe,
            "host_ledger_after_worker": host_ledger_after_worker,
            "host_security_after_worker": host_security_after_worker,
        }
    except BaseException as exc:
        primary_error = exc
    finally:
        if worker is not None:
            try:
                worker.terminate_and_wait(5_000)
                worker_terminated = True
            except Exception as exc:
                cleanup_errors.append(f"Worker termination could not be verified: {exc}")
                profile_safe_to_close = False
            if worker_terminated:
                try:
                    worker.close()
                except Exception as exc:
                    cleanup_errors.append(f"Worker handle cleanup failed: {exc}")
                    profile_safe_to_close = False
        else:
            worker_terminated = True

        if worker_terminated and root_handle is not None and original_dacl is not None:
            try:
                current_dacl, current_protected, current_owner = api.read_dacl(root_handle)
                if current_owner != owner_sid:
                    raise SandboxSetupError("The fixture owner changed during the probe; refusing cleanup.")
                if dacl_installed:
                    if not _acl_aces_equal(current_dacl, installed_dacl) or current_protected is not True:
                        raise SandboxSetupError(
                            "The fixture DACL ACE policy changed outside this transaction; refusing to overwrite it."
                        )
                    api.set_dacl(root_handle, original_dacl, original_protected)
                    restored_dacl, restored_protected, restored_owner = api.read_dacl(root_handle)
                    if (
                        not _acl_aces_equal(restored_dacl, original_dacl)
                        or restored_protected != original_protected
                        or restored_owner != owner_sid
                    ):
                        raise SandboxSetupError("The exact original fixture security state was not restored.")
                    dacl_installed = False
                elif not _acl_aces_equal(current_dacl, original_dacl) or current_protected != original_protected:
                    raise SandboxSetupError(
                        "The fixture DACL changed despite an unsuccessful/uncommitted install; refusing cleanup."
                    )
            except Exception as exc:
                cleanup_errors.append(f"Fixture DACL restoration/verification failed ({fixture}): {exc}")
                profile_safe_to_close = False

        if worker_terminated and root_handle is not None:
            try:
                api.close_handle(root_handle)
            except Exception as exc:
                cleanup_errors.append(f"Fixture root handle cleanup failed: {exc}")
                profile_safe_to_close = False
            root_handle = None

        if (
            worker_terminated and not dacl_installed and profile_safe_to_close
            and not preserve_fixture_on_security_failure
        ):
            artifacts_removed = True
            if report_path is not None:
                try:
                    report_path.unlink(missing_ok=True)
                    if report_path.exists():
                        raise SandboxSetupError("The ACL probe report still exists after cleanup.")
                except Exception as exc:
                    cleanup_errors.append(f"Report cleanup failed: {exc}")
                    artifacts_removed = False
            if fixture is not None:
                try:
                    shutil.rmtree(fixture)
                    if fixture.exists():
                        raise SandboxSetupError("The disposable fixture still exists after cleanup.")
                except Exception as exc:
                    cleanup_errors.append(f"Disposable fixture cleanup failed: {exc}")
                    artifacts_removed = False
            if profile is not None and artifacts_removed:
                try:
                    profile.close()
                except Exception as exc:
                    profile_safe_to_close = False
                    cleanup_errors.append(f"AppContainer profile cleanup failed: {exc}")
            elif profile is not None:
                profile_safe_to_close = False
                cleanup_errors.append(
                    "AppContainer profile preserved because probe artifacts could not be fully removed."
                )
        else:
            cleanup_errors.append(
                "Worker exit, exact DACL restoration, or security observations were not verified; "
                "preserved artifacts: "
                f"fixture={fixture!s}, report={report_path!s}, "
                f"AppContainer profile={getattr(profile, 'name', None)!s}."
            )

    if cleanup_errors:
        raise SandboxSetupError("ACL probe cleanup was incomplete: " + "; ".join(cleanup_errors)) from primary_error
    if result is not None:
        result["cleanup_observation"] = {
            "worker_exit_confirmed": worker_terminated,
            "fixture_dacl_restored": root_handle is None and not dacl_installed,
            "fixture_removed": fixture is None or not fixture.exists(),
            "report_removed": report_path is None or not report_path.exists(),
            "appcontainer_profile_closed": profile is None or profile_safe_to_close,
        }
    if primary_error is not None:
        if isinstance(primary_error, (SandboxSetupError, SandboxUnavailableError)):
            raise primary_error
        raise SandboxSetupError("The native AppContainer ACL probe failed.") from primary_error
    if result is None:
        raise SandboxSetupError("The ACL probe produced no result.")
    return result

def run_native_runtime_acl_probe(test_root: Path) -> dict[str, Any]:
    return _run_native_acl_probe(
        test_root, capability_sid=None, environment_variable=_ENVIRONMENT_VARIABLE
    )


def run_native_capability_acl_probe(test_root: Path) -> dict[str, Any]:
    """Probe whether a Host/SYSTEM-only DACL denies a suspended AppContainer Worker."""
    if sys.platform != "win32":
        raise SandboxUnavailableError("The Windows ACL probe requires Windows.")
    if os.environ.get(_CAPABILITY_ENVIRONMENT_VARIABLE) != "1":
        raise SandboxUnavailableError(
            f"Set {_CAPABILITY_ENVIRONMENT_VARIABLE}=1 to opt in."
        )
    from .windows_capability import derive_wds_probe_capability_sid

    capability_sid = derive_wds_probe_capability_sid()
    return _run_native_acl_probe(
        test_root,
        capability_sid=capability_sid,
        environment_variable=_CAPABILITY_ENVIRONMENT_VARIABLE,
    )

