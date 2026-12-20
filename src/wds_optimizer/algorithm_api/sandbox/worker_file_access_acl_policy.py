"""Pure, least-privilege ACE plan for Worker runtime and workspace roots.

This module does not open files, mutate ACLs, or authorize AppContainer access.
It produces a small, reviewed plan consumed later by the native handle-bound
ACL owner. Protected paths deliberately receive no allow ACE.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .errors import SandboxSetupError


# File/directory-specific rights. No GENERIC_* or MAXIMUM_ALLOWED masks.
FILE_READ_DATA = 0x00000001
FILE_WRITE_DATA = 0x00000002
FILE_APPEND_DATA = 0x00000004
FILE_READ_EA = 0x00000008
FILE_WRITE_EA = 0x00000010
FILE_EXECUTE = 0x00000020
FILE_DELETE_CHILD = 0x00000040
FILE_READ_ATTRIBUTES = 0x00000080
FILE_WRITE_ATTRIBUTES = 0x00000100
DELETE = 0x00010000
READ_CONTROL = 0x00020000
WRITE_DAC = 0x00040000
WRITE_OWNER = 0x00080000
SYNCHRONIZE = 0x00100000

# Directory aliases share their bit values with file rights.
FILE_LIST_DIRECTORY = FILE_READ_DATA
FILE_ADD_FILE = FILE_WRITE_DATA
FILE_ADD_SUBDIRECTORY = FILE_APPEND_DATA
FILE_TRAVERSE = FILE_EXECUTE

OBJECT_INHERIT_ACE = 0x01
CONTAINER_INHERIT_ACE = 0x02
INHERIT_ONLY_ACE = 0x08
_ALLOWED_ACE_FLAGS = OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE | INHERIT_ONLY_ACE

# AppContainer package SIDs use authority 15 and the package-RID prefix 2.
# Require canonical decimal components; reject aliases such as leading zeroes.
_SID_RE = re.compile(r"^S-1-15-2-(?:0|[1-9][0-9]*)(?:-(?:0|[1-9][0-9]*)){0,14}$")
_MAX_SID_TEXT_LENGTH = 184


@dataclass(frozen=True, slots=True)
class WorkerFileAclAcePlan:
    """One exact access-allowed ACE, scoped to a root or descendants."""

    trustee_sid: str
    access_mask: int
    ace_flags: int
    scope: str


def _validate_appcontainer_sid(value: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) > _MAX_SID_TEXT_LENGTH
        or not _SID_RE.fullmatch(value)
    ):
        raise SandboxSetupError(
            "ACL trustee must be a canonical AppContainer package SID."
        )
    components = value.split("-")
    if len(components) < 5 or int(components[3]) != 2:
        raise SandboxSetupError(
            "ACL trustee must identify an AppContainer package SID."
        )
    if any(int(part) > 0xFFFFFFFF for part in components[3:]):
        raise SandboxSetupError(
            "AppContainer SID contains an out-of-range subauthority value."
        )
    return value


def _ace(sid: str, mask: int, flags: int, scope: str) -> WorkerFileAclAcePlan:
    if type(mask) is not int or mask <= 0 or mask > 0xFFFFFFFF:
        raise ValueError("access mask must be a non-zero unsigned 32-bit integer.")
    if type(flags) is not int or flags & ~_ALLOWED_ACE_FLAGS:
        raise ValueError("ACE flags contain unsupported inheritance bits.")
    if scope not in {"root", "descendant_files", "descendant_directories"}:
        raise ValueError("unsupported ACE scope.")
    return WorkerFileAclAcePlan(sid, mask, flags, scope)


_RUNTIME_ROOT_MASK = (
    FILE_LIST_DIRECTORY | FILE_TRAVERSE | FILE_READ_ATTRIBUTES
    | READ_CONTROL | SYNCHRONIZE
)
_RUNTIME_FILE_MASK = (
    FILE_READ_DATA | FILE_EXECUTE | FILE_READ_ATTRIBUTES
    | READ_CONTROL | SYNCHRONIZE
)
_RUNTIME_DIRECTORY_MASK = (
    FILE_LIST_DIRECTORY | FILE_TRAVERSE | FILE_READ_ATTRIBUTES
    | READ_CONTROL | SYNCHRONIZE
)
_WORKSPACE_ROOT_MASK = (
    FILE_LIST_DIRECTORY | FILE_TRAVERSE | FILE_ADD_FILE
    | FILE_ADD_SUBDIRECTORY | FILE_DELETE_CHILD | FILE_READ_ATTRIBUTES
    | READ_CONTROL | SYNCHRONIZE
)
_WORKSPACE_FILE_MASK = (
    FILE_READ_DATA | FILE_WRITE_DATA | FILE_APPEND_DATA
    | FILE_READ_ATTRIBUTES | DELETE | READ_CONTROL | SYNCHRONIZE
)
_WORKSPACE_DIRECTORY_MASK = (
    FILE_LIST_DIRECTORY | FILE_TRAVERSE | FILE_ADD_FILE
    | FILE_ADD_SUBDIRECTORY | FILE_DELETE_CHILD | FILE_READ_ATTRIBUTES
    | DELETE | READ_CONTROL | SYNCHRONIZE
)


def build_worker_file_acl_ace_plan(
    role: str, appcontainer_sid: str
) -> tuple[WorkerFileAclAcePlan, WorkerFileAclAcePlan, WorkerFileAclAcePlan]:
    """Build root, file-descendant, and directory-descendant ACEs.

    Only runtime and workspace roots are grantable. Protected paths intentionally
    have no allow-plan. File and directory inheritance are separate so workspace
    files do not receive FILE_EXECUTE and runtime files do not receive write
    rights. Descendant ACEs are inherit-only on the root.
    """
    if role not in {"runtime", "workspace"}:
        raise ValueError("role must be runtime or workspace.")
    sid = _validate_appcontainer_sid(appcontainer_sid)

    if role == "runtime":
        root_mask = _RUNTIME_ROOT_MASK
        file_mask = _RUNTIME_FILE_MASK
        directory_mask = _RUNTIME_DIRECTORY_MASK
    else:
        root_mask = _WORKSPACE_ROOT_MASK
        file_mask = _WORKSPACE_FILE_MASK
        directory_mask = _WORKSPACE_DIRECTORY_MASK

    return (
        _ace(sid, root_mask, 0, "root"),
        _ace(
            sid, file_mask,
            OBJECT_INHERIT_ACE | INHERIT_ONLY_ACE,
            "descendant_files",
        ),
        _ace(
            sid, directory_mask,
            CONTAINER_INHERIT_ACE | INHERIT_ONLY_ACE,
            "descendant_directories",
        ),
    )
