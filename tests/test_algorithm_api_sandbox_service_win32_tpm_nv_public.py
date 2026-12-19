from __future__ import annotations

import hashlib
import os
import sys
import pytest

from wds_optimizer.algorithm_api.sandbox.service_win32_tpm_nv_discovery import (
    TPM_ST_NO_SESSIONS, TpmCommandError, TpmWireError
)
from wds_optimizer.algorithm_api.sandbox.service_win32_tpm_nv_tbs import (
    WindowsTbsNvDiscoveryApi,
    discover_nv_handles_via_tbs,
)
from wds_optimizer.algorithm_api.sandbox.service_win32_tpm_nv_public import (
    MAX_NV_PUBLIC_RESPONSE_BYTES,
    TPM_CC_NV_READ_PUBLIC,
    build_nv_read_public_command,
    parse_nv_read_public_response,
    read_nv_public_via_tbs,
)


HANDLE = 0x01408001


def make_response(*, handle=HANDLE, name_alg=0x000B, attributes=0x2000200,
                  policy=b"", data_size=8, corrupt_name=False, rc=0):
    if rc:
        return (TPM_ST_NO_SESSIONS.to_bytes(2, "big")
                + (10).to_bytes(4, "big") + rc.to_bytes(4, "big"))
    public = (handle.to_bytes(4, "big") + name_alg.to_bytes(2, "big")
              + attributes.to_bytes(4, "big") + len(policy).to_bytes(2, "big")
              + policy + data_size.to_bytes(2, "big"))
    digest = hashlib.sha256(public).digest()
    name = name_alg.to_bytes(2, "big") + digest
    if corrupt_name:
        name = name[:-1] + bytes([name[-1] ^ 1])
    body = (len(public).to_bytes(2, "big") + public
            + len(name).to_bytes(2, "big") + name)
    size = 10 + len(body)
    return (TPM_ST_NO_SESSIONS.to_bytes(2, "big") + size.to_bytes(4, "big")
            + (0).to_bytes(4, "big") + body)


class FakeTbs:
    def __init__(self, response=None, submit_rc=0, close_rc=0, fail_submit=False,
                 fail_close=False):
        self.response = response if response is not None else make_response()
        self.submit_rc = submit_rc
        self.close_rc = close_rc
        self.fail_submit = fail_submit
        self.fail_close = fail_close
        self.calls = []

    def create_tpm20_context(self):
        self.calls.append("create")
        return 0, 77

    def submit_command(self, context, command, capacity):
        self.calls.append(("submit", context, command, capacity))
        if self.fail_submit:
            raise OSError("injected")
        return self.submit_rc, self.response, len(self.response)

    def close_context(self, context):
        self.calls.append(("close", context))
        if self.fail_close:
            raise OSError("injected")
        return self.close_rc


def test_command_is_exact_bounded_nv_read_public():
    command = build_nv_read_public_command(HANDLE)
    assert len(command) == 14
    assert int.from_bytes(command[2:6], "big") == 14
    assert int.from_bytes(command[6:10], "big") == TPM_CC_NV_READ_PUBLIC
    assert int.from_bytes(command[10:14], "big") == HANDLE


@pytest.mark.parametrize("handle", [0, 0x02880001, -1, True, 0x1_01408001])
def test_builder_rejects_non_nv_or_invalid_handle(handle):
    with pytest.raises(TpmWireError):
        build_nv_read_public_command(handle)


def test_parser_validates_public_area_and_name():
    result = parse_nv_read_public_response(make_response(), expected_nv_index=HANDLE)
    assert result.nv_index == HANDLE
    assert result.name_alg == 0x000B
    assert result.attributes == 0x2000200
    assert result.data_size == 8
    assert len(result.name) == 34


def test_parser_accepts_empty_policy_and_sha384():
    handle = HANDLE
    public = (handle.to_bytes(4, "big") + (0x000C).to_bytes(2, "big")
              + (0).to_bytes(4, "big") + (0).to_bytes(2, "big")
              + (4).to_bytes(2, "big"))
    name = (0x000C).to_bytes(2, "big") + hashlib.sha384(public).digest()
    body = len(public).to_bytes(2, "big") + public + len(name).to_bytes(2, "big") + name
    response = (TPM_ST_NO_SESSIONS.to_bytes(2, "big")
                + (10 + len(body)).to_bytes(4, "big") + bytes(4) + body)
    assert parse_nv_read_public_response(response, expected_nv_index=handle).data_size == 4


def test_parser_rejects_wrong_handle():
    with pytest.raises(TpmWireError, match="another handle"):
        parse_nv_read_public_response(make_response(handle=HANDLE + 1), expected_nv_index=HANDLE)


def test_parser_rejects_corrupt_name():
    with pytest.raises(TpmWireError, match="Name"):
        parse_nv_read_public_response(make_response(corrupt_name=True), expected_nv_index=HANDLE)


def test_parser_rejects_trailing_bytes():
    response = make_response() + b"\x00"
    with pytest.raises(TpmWireError):
        parse_nv_read_public_response(response, expected_nv_index=HANDLE)


def test_parser_distinguishes_tpm_error():
    with pytest.raises(TpmCommandError):
        parse_nv_read_public_response(make_response(rc=0x18B), expected_nv_index=HANDLE)


def test_adapter_success_closes_context_and_uses_fixed_bound():
    api = FakeTbs()
    result = read_nv_public_via_tbs(api, HANDLE)
    assert result.status == "TPM_NV_PUBLIC_READ"
    assert result.public_area is not None
    assert result.context_close_result == 0
    assert api.calls[1][2] == build_nv_read_public_command(HANDLE)
    assert api.calls[1][3] == MAX_NV_PUBLIC_RESPONSE_BYTES
    assert api.calls[-1] == ("close", 77)


def test_adapter_discards_result_when_close_fails():
    api = FakeTbs(close_rc=0x80284004)
    result = read_nv_public_via_tbs(api, HANDLE)
    assert result.status == "UNAVAILABLE"
    assert result.public_area is None
    assert result.reason == "context_close_rejected"


def test_adapter_closes_after_submit_exception():
    api = FakeTbs(fail_submit=True)
    result = read_nv_public_via_tbs(api, HANDLE)
    assert result.reason == "tbs_submit_call_failed"
    assert api.calls[-1] == ("close", 77)


def test_adapter_rejects_invalid_handle_without_tbs_calls():
    api = FakeTbs()
    result = read_nv_public_via_tbs(api, 0x02880001)
    assert result.reason == "invalid_nv_handle"
    assert api.calls == []


def test_adapter_does_not_retry_failed_submission():
    api = FakeTbs(submit_rc=0x80284006)
    result = read_nv_public_via_tbs(api, HANDLE)
    assert result.reason == "tbs_submit_rejected"
    assert sum(isinstance(call, tuple) and call[0] == "submit" for call in api.calls) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.skipif(
    os.environ.get("WDS_RUN_WINDOWS_TBS_NV_PUBLIC") != "1",
    reason="explicit opt-in",
)
def test_native_read_only_nv_public_probe():
    """Discover handles and inspect exactly one public area; never write NV."""
    api = WindowsTbsNvDiscoveryApi()
    discovery = discover_nv_handles_via_tbs(api)
    print(f"NV discovery: {discovery!r}")
    assert discovery.status == "TPM_NV_HANDLES_DISCOVERED"
    assert discovery.discovery is not None
    assert discovery.discovery.complete, "bounded discovery was incomplete"
    assert discovery.discovery.handles

    successful_reads = 0
    for handle in discovery.discovery.handles:
        result = read_nv_public_via_tbs(api, handle)
        print(f"NV_ReadPublic handle=0x{handle:08X}: {result!r}")
        assert result.status in {"TPM_NV_PUBLIC_READ", "UNAVAILABLE"}
        if result.status == "TPM_NV_PUBLIC_READ":
            assert result.public_area is not None
            assert result.public_area.nv_index == handle
            assert result.context_close_result == 0
            successful_reads += 1
        else:
            assert result.public_area is None
    assert successful_reads >= 1, "no discovered NV public area could be inspected"
