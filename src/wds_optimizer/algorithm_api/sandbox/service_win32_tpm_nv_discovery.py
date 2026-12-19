"""Strict, read-only TPM2_GetCapability NV-handle wire-format helpers.

This module only builds/parses TPM command buffers. It performs no I/O and
never reads NV contents or changes TPM state.
"""
from __future__ import annotations

from dataclasses import dataclass

TPM_ST_NO_SESSIONS = 0x8001
TPM_CC_GET_CAPABILITY = 0x0000017A
TPM_CAP_HANDLES = 0x00000001
TPM_HT_NV_INDEX = 0x01000000
TPM_RC_SUCCESS = 0
MAX_NV_HANDLES_PER_RESPONSE = 64
TPM_HEADER_SIZE = 10
TPM_GET_CAPABILITY_COMMAND_SIZE = 22


class TpmWireError(ValueError):
    """Malformed or unexpected TPM wire-format data."""


class TpmCommandError(RuntimeError):
    """The TPM returned a non-success response code."""

    def __init__(self, response_code: int):
        self.response_code = response_code
        super().__init__(f"TPM command failed with response code 0x{response_code:08X}.")


@dataclass(frozen=True, slots=True)
class NvHandleDiscovery:
    handles: tuple[int, ...]
    more_data: bool

    @property
    def complete(self) -> bool:
        return not self.more_data


def _u32(value: object, field: str) -> int:
    if type(value) is not int or not 0 <= value <= 0xFFFFFFFF:
        raise TpmWireError(f"{field} must be an unsigned 32-bit integer.")
    return value


def build_get_capability_nv_handles_command(
    *, property_count: int = MAX_NV_HANDLES_PER_RESPONSE,
    first_handle: int = TPM_HT_NV_INDEX,
) -> bytes:
    """Build one bounded TPM2_GetCapability request for public NV handles."""
    property_count = _u32(property_count, "property_count")
    first_handle = _u32(first_handle, "first_handle")
    if not 1 <= property_count <= MAX_NV_HANDLES_PER_RESPONSE:
        raise TpmWireError("property_count is outside the bounded request range.")
    if first_handle & 0xFF000000 != TPM_HT_NV_INDEX:
        raise TpmWireError("first_handle is not in the NV-index handle range.")
    body = (
        TPM_ST_NO_SESSIONS.to_bytes(2, "big")
        + TPM_GET_CAPABILITY_COMMAND_SIZE.to_bytes(4, "big")
        + TPM_CC_GET_CAPABILITY.to_bytes(4, "big")
        + TPM_CAP_HANDLES.to_bytes(4, "big")
        + first_handle.to_bytes(4, "big")
        + property_count.to_bytes(4, "big")
    )
    if len(body) != TPM_GET_CAPABILITY_COMMAND_SIZE:
        raise AssertionError("internal TPM command size mismatch")
    return body


def parse_get_capability_nv_handles_response(
    response: bytes,
    *,
    max_handles: int = MAX_NV_HANDLES_PER_RESPONSE,
) -> NvHandleDiscovery:
    """Parse a single no-session GetCapability response; reject ambiguity."""
    if not isinstance(response, bytes):
        raise TpmWireError("response must be immutable bytes.")
    max_handles = _u32(max_handles, "max_handles")
    if not 1 <= max_handles <= MAX_NV_HANDLES_PER_RESPONSE:
        raise TpmWireError("max_handles is outside the bounded parser range.")
    if len(response) < TPM_HEADER_SIZE:
        raise TpmWireError("response is shorter than the TPM response header.")
    tag = int.from_bytes(response[0:2], "big")
    size = int.from_bytes(response[2:6], "big")
    rc = int.from_bytes(response[6:10], "big")
    if size != len(response):
        raise TpmWireError("responseSize does not match the supplied buffer.")
    if tag != TPM_ST_NO_SESSIONS:
        raise TpmWireError("unexpected TPM response tag.")
    if rc != TPM_RC_SUCCESS:
        if size != TPM_HEADER_SIZE:
            raise TpmWireError("TPM error response contains unexpected trailing data.")
        raise TpmCommandError(rc)
    if len(response) < TPM_HEADER_SIZE + 9:
        raise TpmWireError("successful response is missing capability data.")
    more_data = response[10]
    if more_data not in (0, 1):
        raise TpmWireError("moreData is not a TPMI_YES_NO value.")
    capability = int.from_bytes(response[11:15], "big")
    count = int.from_bytes(response[15:19], "big")
    if capability != TPM_CAP_HANDLES:
        raise TpmWireError("response capability does not match TPM_CAP_HANDLES.")
    if count > max_handles:
        raise TpmWireError("TPM returned more handles than the requested bound.")
    expected_size = TPM_HEADER_SIZE + 9 + count * 4
    if len(response) != expected_size:
        raise TpmWireError("handle list length does not match its count.")
    handles = tuple(
        int.from_bytes(response[offset:offset + 4], "big")
        for offset in range(19, expected_size, 4)
    )
    if any((handle & 0xFF000000) != TPM_HT_NV_INDEX for handle in handles):
        raise TpmWireError("TPM returned a handle outside the NV-index range.")
    if tuple(sorted(set(handles))) != handles:
        raise TpmWireError("NV handles are duplicated or not strictly increasing.")
    if more_data and count == 0:
        raise TpmWireError("moreData is set but the response contains no handles.")
    return NvHandleDiscovery(handles=handles, more_data=bool(more_data))


__all__ = [
    "MAX_NV_HANDLES_PER_RESPONSE", "NvHandleDiscovery", "TPM_CAP_HANDLES",
    "TPM_CC_GET_CAPABILITY", "TPM_HT_NV_INDEX", "TPM_RC_SUCCESS",
    "TPM_ST_NO_SESSIONS", "TpmCommandError", "TpmWireError",
    "build_get_capability_nv_handles_command",
    "parse_get_capability_nv_handles_response",
]
