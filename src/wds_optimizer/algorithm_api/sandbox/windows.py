"""Read-only Windows sandbox host diagnostics.

These checks report API availability only. They do not prove that an
AppContainer, Job Object, filesystem policy, network restriction, or resource
limit can be established for a particular worker. A later active preflight
must create and exercise those controls before any untrusted code runs.
"""

from __future__ import annotations

import ctypes
import os
import platform
import sys
from dataclasses import dataclass


_REQUIRED_APIS = {
    "kernel32": (
        "CreateJobObjectW",
        "SetInformationJobObject",
        "QueryInformationJobObject",
        "AssignProcessToJobObject",
        "TerminateJobObject",
        "TerminateProcess",
        "CloseHandle",
        "CreateProcessW",
        "ResumeThread",
        "CreateFileW",
        "GetFileInformationByHandle",
        "GetFinalPathNameByHandleW",
        "GetVolumeInformationByHandleW",
        "LocalFree",
        "CreateMutexW",
        "WaitForSingleObject",
        "ReleaseMutex",
        "InitializeProcThreadAttributeList",
        "UpdateProcThreadAttribute",
        "DeleteProcThreadAttributeList",
    ),
    "userenv": (
        "CreateAppContainerProfile",
        "DeriveAppContainerSidFromAppContainerName",
        "DeleteAppContainerProfile",
    ),
    "advapi32": (
        "ConvertSidToStringSidW",
        "ConvertStringSidToSidW",
        "SetEntriesInAclW",
        "SetSecurityInfo",
        "FreeSid",
        "GetSecurityInfo",
        "GetSecurityDescriptorDacl",
        "GetSecurityDescriptorControl",
        "GetAclInformation",
    ),
}


@dataclass(frozen=True)
class WindowsHostCapabilities:
    """Observed Windows facts; never a declaration that the host is secure."""

    is_windows: bool
    version: str | None
    build: int | None
    architecture: str | None
    api_libraries_available: bool
    available_apis: tuple[str, ...]
    missing_apis: tuple[str, ...]
    issues: tuple[str, ...]

    @property
    def has_required_apis(self) -> bool:
        return not self.missing_apis


def _load_library(name: str):
    if sys.platform != "win32":
        return None
    try:
        return ctypes.WinDLL(name, use_last_error=True)
    except (OSError, AttributeError):
        return None


def inspect_windows_host() -> WindowsHostCapabilities:
    """Inspect OS/API prerequisites without changing host configuration.

    API presence is a necessary but insufficient condition. In particular,
    this diagnostic does not test AppContainer ACL behavior, network isolation,
    Job Object enforcement, process-creation policy, or disk quotas.
    """
    if sys.platform != "win32":
        return WindowsHostCapabilities(
            is_windows=False,
            version=None,
            build=None,
            architecture=None,
            api_libraries_available=False,
            available_apis=(),
            missing_apis=tuple(
                f"{library}.{api}"
                for library, names in _REQUIRED_APIS.items()
                for api in names
            ),
            issues=("Windows sandbox backend requires a Windows host.",),
        )

    available: list[str] = []
    missing: list[str] = []
    libraries_available = True
    for library_name, api_names in _REQUIRED_APIS.items():
        library = _load_library(library_name)
        if library is None:
            libraries_available = False
        for api_name in api_names:
            qualified = f"{library_name}.{api_name}"
            if library is not None and hasattr(library, api_name):
                available.append(qualified)
            else:
                missing.append(qualified)

    version = platform.version()
    build = None
    try:
        build = int(version.split(".")[-1])
    except (ValueError, IndexError):
        pass

    issues: list[str] = []
    if missing:
        issues.append("One or more required Windows APIs are unavailable.")
    if build is None:
        issues.append("Windows build number could not be determined.")
    return WindowsHostCapabilities(
        is_windows=True,
        version=version,
        build=build,
        architecture=platform.machine(),
        api_libraries_available=libraries_available,
        available_apis=tuple(sorted(available)),
        missing_apis=tuple(sorted(missing)),
        issues=tuple(issues),
    )
