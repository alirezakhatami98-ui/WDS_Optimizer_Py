from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.service_win32_tpm_nv_discovery import (
    MAX_NV_HANDLES_PER_RESPONSE, NvHandleDiscovery, TPM_CAP_HANDLES,
    TPM_CC_GET_CAPABILITY, TPM_HT_NV_INDEX, TPM_ST_NO_SESSIONS,
    TpmCommandError, TpmWireError, build_get_capability_nv_handles_command,
    parse_get_capability_nv_handles_response,
)


def _response(handles=(), *, more_data=False, capability=TPM_CAP_HANDLES,
              tag=TPM_ST_NO_SESSIONS, rc=0, declared_count=None):
    if rc:
        body = b""
    else:
        count = len(handles) if declared_count is None else declared_count
        body = bytes([int(more_data)]) + capability.to_bytes(4, "big")
        body += count.to_bytes(4, "big")
        body += b"".join(h.to_bytes(4, "big") for h in handles)
    size = 10 + len(body)
    return tag.to_bytes(2, "big") + size.to_bytes(4, "big") + rc.to_bytes(4, "big") + body


def test_builds_exact_bounded_nv_get_capability_command():
    command = build_get_capability_nv_handles_command()
    assert len(command) == 22
    assert int.from_bytes(command[0:2], "big") == TPM_ST_NO_SESSIONS
    assert int.from_bytes(command[2:6], "big") == 22
    assert int.from_bytes(command[6:10], "big") == TPM_CC_GET_CAPABILITY
    assert int.from_bytes(command[10:14], "big") == TPM_CAP_HANDLES
    assert int.from_bytes(command[14:18], "big") == TPM_HT_NV_INDEX
    assert int.from_bytes(command[18:22], "big") == MAX_NV_HANDLES_PER_RESPONSE


@pytest.mark.parametrize("kwargs", [
    {"property_count": 0}, {"property_count": 65}, {"property_count": True},
    {"first_handle": 0}, {"first_handle": 0x02000000},
])
def test_rejects_invalid_request_bounds(kwargs):
    with pytest.raises(TpmWireError):
        build_get_capability_nv_handles_command(**kwargs)


def test_parses_empty_nv_handle_list():
    assert parse_get_capability_nv_handles_response(_response()) == NvHandleDiscovery((), False)


def test_parses_sorted_nv_handles_and_marks_complete():
    handles = (0x01000001, 0x01000007, 0x01FFFFFF)
    result = parse_get_capability_nv_handles_response(_response(handles))
    assert result.handles == handles
    assert result.complete is True


def test_more_data_is_explicitly_incomplete():
    result = parse_get_capability_nv_handles_response(_response((0x01000001,), more_data=True))
    assert result.handles == (0x01000001,)
    assert result.complete is False


@pytest.mark.parametrize("response", [
    b"", b"123456789", _response(tag=0x8002), _response(capability=0x00000006),
    _response((0x02000001,)), _response((0x01000002, 0x01000001)),
    _response((0x01000001, 0x01000001)), _response((0x01000001,), declared_count=2),
    _response((0x01000001,))[:-1], _response((0x01000001,)) + b"\x00",
    _response((0x01000001,), more_data=2), _response((), more_data=True),
])
def test_rejects_malformed_or_ambiguous_responses(response):
    with pytest.raises(TpmWireError):
        parse_get_capability_nv_handles_response(response)


def test_rejects_tpm_error_response_separately_from_wire_error():
    with pytest.raises(TpmCommandError) as caught:
        parse_get_capability_nv_handles_response(_response(rc=0x00000101))
    assert caught.value.response_code == 0x00000101


def test_tpm_error_response_must_not_contain_trailing_data():
    response = bytearray(_response(rc=0x00000101))
    response.extend(b"\x00")
    response[2:6] = len(response).to_bytes(4, "big")
    with pytest.raises(TpmWireError):
        parse_get_capability_nv_handles_response(bytes(response))


def test_parser_bound_is_validated():
    with pytest.raises(TpmWireError):
        parse_get_capability_nv_handles_response(_response(), max_handles=0)
