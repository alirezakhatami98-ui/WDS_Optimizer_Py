"""Bounded, read-only TPM2_NV_ReadPublic wire helpers and TBS adapter.

This module reads only public NV metadata. It never reads NV contents or
changes TPM state.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from .service_win32_tpm_nv_discovery import (
    TPM_HT_NV_INDEX,
    TPM_RC_SUCCESS,
    TPM_ST_NO_SESSIONS,
    TpmCommandError,
    TpmWireError,
)

TPM_CC_NV_READ_PUBLIC = 0x00000169
TPM_NV_READ_PUBLIC_COMMAND_SIZE = 14
MAX_NV_PUBLIC_RESPONSE_BYTES = 1024
MAX_NV_AUTH_POLICY_BYTES = 64
_NAME_HASHES = {
    0x0004: ("sha1", 20),
    0x000B: ("sha256", 32),
    0x000C: ("sha384", 48),
    0x000D: ("sha512", 64),
    0x0012: ("sm3", 32),
}


@dataclass(frozen=True, slots=True)
class NvPublicArea:
    nv_index: int
    name_alg: int
    attributes: int
    auth_policy: bytes
    data_size: int
    name: bytes


@dataclass(frozen=True, slots=True)
class TbsNvPublicResult:
    status: str
    public_area: NvPublicArea | None
    tbs_submit_result: int | None
    response_size: int | None
    context_create_result: int | None
    context_close_result: int | None
    reason: str


def _u32(value: object, field: str) -> int:
    if type(value) is not int or not 0 <= value <= 0xFFFFFFFF:
        raise TpmWireError(f"{field} must be an unsigned 32-bit integer.")
    return value


def build_nv_read_public_command(nv_index: int) -> bytes:
    """Build one TPM2_NV_ReadPublic command for one exact NV-index handle."""
    nv_index = _u32(nv_index, "nv_index")
    if nv_index & 0xFF000000 != TPM_HT_NV_INDEX:
        raise TpmWireError("nv_index is not a TPM NV-index handle.")
    command = (
        TPM_ST_NO_SESSIONS.to_bytes(2, "big")
        + TPM_NV_READ_PUBLIC_COMMAND_SIZE.to_bytes(4, "big")
        + TPM_CC_NV_READ_PUBLIC.to_bytes(4, "big")
        + nv_index.to_bytes(4, "big")
    )
    if len(command) != TPM_NV_READ_PUBLIC_COMMAND_SIZE:
        raise AssertionError("internal NV_ReadPublic command size mismatch")
    return command


def parse_nv_read_public_response(
    response: bytes, *, expected_nv_index: int
) -> NvPublicArea:
    """Parse and cryptographically verify a single NV_ReadPublic response."""
    expected_nv_index = _u32(expected_nv_index, "expected_nv_index")
    if expected_nv_index & 0xFF000000 != TPM_HT_NV_INDEX:
        raise TpmWireError("expected_nv_index is not a TPM NV-index handle.")
    if not isinstance(response, bytes):
        raise TpmWireError("response must be immutable bytes.")
    if len(response) < 10:
        raise TpmWireError("response is shorter than the TPM header.")
    tag = int.from_bytes(response[0:2], "big")
    size = int.from_bytes(response[2:6], "big")
    rc = int.from_bytes(response[6:10], "big")
    if size != len(response):
        raise TpmWireError("responseSize does not match supplied bytes.")
    if tag != TPM_ST_NO_SESSIONS:
        raise TpmWireError("unexpected TPM response tag.")
    if rc != TPM_RC_SUCCESS:
        if len(response) != 10:
            raise TpmWireError("TPM error response has trailing bytes.")
        raise TpmCommandError(rc)

    pos = 10
    if len(response) < pos + 2:
        raise TpmWireError("missing TPM2B_NV_PUBLIC size.")
    public_size = int.from_bytes(response[pos:pos + 2], "big")
    pos += 2
    if public_size < 14 or public_size > 14 + MAX_NV_AUTH_POLICY_BYTES:
        raise TpmWireError("NV public area size is outside the accepted bound.")
    public_end = pos + public_size
    if public_end + 2 > len(response):
        raise TpmWireError("truncated NV public area or Name.")
    public = response[pos:public_end]
    p = 0
    nv_index = int.from_bytes(public[p:p + 4], "big"); p += 4
    name_alg = int.from_bytes(public[p:p + 2], "big"); p += 2
    attributes = int.from_bytes(public[p:p + 4], "big"); p += 4
    policy_size = int.from_bytes(public[p:p + 2], "big"); p += 2
    if policy_size > MAX_NV_AUTH_POLICY_BYTES or p + policy_size + 2 != len(public):
        raise TpmWireError("authPolicy length does not match NV public area.")
    auth_policy = public[p:p + policy_size]; p += policy_size
    data_size = int.from_bytes(public[p:p + 2], "big")
    if nv_index != expected_nv_index:
        raise TpmWireError("returned NV public area belongs to another handle.")
    if name_alg not in _NAME_HASHES:
        raise TpmWireError("unsupported NV Name hash algorithm.")
    hash_name, digest_size = _NAME_HASHES[name_alg]
    if len(auth_policy) not in (0, digest_size):
        raise TpmWireError("authPolicy length is invalid for nameAlg.")
    pos = public_end
    name_size = int.from_bytes(response[pos:pos + 2], "big")
    pos += 2
    if name_size != 2 + digest_size or pos + name_size != len(response):
        raise TpmWireError("TPM2B_NAME length is invalid or has trailing bytes.")
    name = response[pos:]
    expected_name = name_alg.to_bytes(2, "big") + hashlib.new(hash_name, public).digest()
    if name != expected_name:
        raise TpmWireError("NV Name does not match the returned public area.")
    return NvPublicArea(
        nv_index=nv_index,
        name_alg=name_alg,
        attributes=attributes,
        auth_policy=auth_policy,
        data_size=data_size,
        name=name,
    )


def read_nv_public_via_tbs(api, nv_index: int) -> TbsNvPublicResult:
    """Read one NV public area with one TBS context and no retry."""
    try:
        command = build_nv_read_public_command(nv_index)
    except TpmWireError:
        return TbsNvPublicResult(
            "UNAVAILABLE", None, None, None, None, None, "invalid_nv_handle"
        )
    try:
        create_rc, context = api.create_tpm20_context()
        if type(create_rc) is not int or not 0 <= create_rc <= 0xFFFFFFFF:
            raise ValueError("invalid context-create result")
        if type(context) is not int or context < 0:
            raise ValueError("invalid context handle")
    except Exception:
        return TbsNvPublicResult(
            "UNAVAILABLE", None, None, None, None, None, "context_create_call_failed"
        )
    if create_rc != 0:
        return TbsNvPublicResult(
            "UNAVAILABLE", None, None, None, create_rc, None, "context_create_rejected"
        )
    if context == 0:
        return TbsNvPublicResult(
            "UNAVAILABLE", None, None, None, create_rc, None, "context_handle_missing"
        )

    submit_rc = response_size = None
    public_area = None
    reason = "tbs_submit_call_failed"
    try:
        submit_rc, data, response_size = api.submit_command(
            context, command, MAX_NV_PUBLIC_RESPONSE_BYTES
        )
        if type(submit_rc) is not int or not 0 <= submit_rc <= 0xFFFFFFFF:
            raise ValueError("invalid TBS submit result")
        if type(response_size) is not int or not 0 <= response_size <= 0xFFFFFFFF:
            raise ValueError("invalid response size")
        if submit_rc != 0:
            reason = "tbs_submit_rejected"
        elif response_size > MAX_NV_PUBLIC_RESPONSE_BYTES:
            reason = "response_exceeds_fixed_buffer"
        elif not isinstance(data, bytes) or len(data) != response_size:
            reason = "response_buffer_length_mismatch"
        else:
            try:
                public_area = parse_nv_read_public_response(
                    data, expected_nv_index=nv_index
                )
            except TpmCommandError:
                reason = "tpm_command_rejected"
            except TpmWireError:
                reason = "malformed_tpm_response"
            else:
                reason = "read_only_nv_public_query_succeeded"
    except Exception:
        reason = "tbs_submit_call_failed"

    try:
        close_rc = api.close_context(context)
        if type(close_rc) is not int or not 0 <= close_rc <= 0xFFFFFFFF:
            raise ValueError("invalid context-close result")
    except Exception:
        return TbsNvPublicResult(
            "UNAVAILABLE", None, submit_rc, response_size,
            create_rc, None, "context_close_call_failed"
        )
    if close_rc != 0:
        return TbsNvPublicResult(
            "UNAVAILABLE", None, submit_rc, response_size,
            create_rc, close_rc, "context_close_rejected"
        )
    if public_area is None:
        return TbsNvPublicResult(
            "UNAVAILABLE", None, submit_rc, response_size,
            create_rc, close_rc, reason
        )
    return TbsNvPublicResult(
        "TPM_NV_PUBLIC_READ", public_area, submit_rc, response_size,
        create_rc, close_rc, reason
    )


__all__ = [
    "MAX_NV_PUBLIC_RESPONSE_BYTES",
    "NvPublicArea",
    "TPM_CC_NV_READ_PUBLIC",
    "TbsNvPublicResult",
    "build_nv_read_public_command",
    "parse_nv_read_public_response",
    "read_nv_public_via_tbs",
]
