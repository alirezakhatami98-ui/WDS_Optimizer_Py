from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.service_win32_tpm_trial_wire import (
    PROVISIONER_INCREMENT_TEST_KEY,
    SERVICE_READ_TEST_KEY,
    TPM_CC_LOAD_EXTERNAL,
    TPM_CC_START_AUTH_SESSION,
    TPM_RH_NULL,
    TPM_SE_TRIAL,
    TPM_ST_NO_SESSIONS,
    TpmTrialCommandError,
    TpmTrialWireError,
    build_load_external_command,
    build_start_auth_session_command,
    parse_load_external_response,
    parse_start_auth_session_response,
    validate_trial_public_key_fixture,
)


def _response(body: bytes, *, tag: int = TPM_ST_NO_SESSIONS, rc: int = 0) -> bytes:
    return (
        tag.to_bytes(2, "big")
        + (10 + len(body)).to_bytes(4, "big")
        + rc.to_bytes(4, "big")
        + body
    )


@pytest.mark.parametrize(
    ("fixture", "expected_name"),
    [
        (
            SERVICE_READ_TEST_KEY,
            "000b2ea8d9398261d1792b63563a61f359f6ae8436863b891941fecb6ac094689223",
        ),
        (
            PROVISIONER_INCREMENT_TEST_KEY,
            "000b1c9d798733a42801f6559834adeefac793e782e3dd1643111d3342bdc0854bfa",
        ),
    ],
)
def test_fixed_public_area_fixtures_have_exact_names_and_valid_points(
    fixture, expected_name
):
    assert len(fixture.public_area) == 88
    assert validate_trial_public_key_fixture(fixture).hex() == expected_name


def test_fixed_public_area_fixtures_are_distinct():
    assert SERVICE_READ_TEST_KEY.public_area != PROVISIONER_INCREMENT_TEST_KEY.public_area
    assert SERVICE_READ_TEST_KEY.expected_name != PROVISIONER_INCREMENT_TEST_KEY.expected_name


def test_start_auth_session_command_has_exact_fixed_wire_profile():
    nonce = bytes(range(32))
    command = build_start_auth_session_command(nonce)
    assert len(command) == 59
    assert command[:2] == TPM_ST_NO_SESSIONS.to_bytes(2, "big")
    assert int.from_bytes(command[2:6], "big") == len(command)
    assert int.from_bytes(command[6:10], "big") == TPM_CC_START_AUTH_SESSION
    assert command[10:18] == TPM_RH_NULL.to_bytes(4, "big") * 2
    assert command[18:20] == b"\x00\x20"
    assert command[20:52] == nonce
    assert command[52:54] == b"\x00\x00"
    assert command[54] == TPM_SE_TRIAL
    assert command[55:57] == b"\x00\x10"
    assert command[57:59] == b"\x00\x0b"


@pytest.mark.parametrize("nonce", [None, "x", b"", bytes(31), bytes(33)])
def test_start_auth_session_rejects_non_profile_nonce(nonce):
    with pytest.raises(TpmTrialWireError):
        build_start_auth_session_command(nonce)


def test_parse_start_auth_session_response_accepts_exact_session_and_nonce():
    handle = 0x02000042
    nonce = bytes(range(32))
    parsed = parse_start_auth_session_response(
        _response(handle.to_bytes(4, "big") + b"\x00\x20" + nonce)
    )
    assert parsed.handle == handle
    assert parsed.nonce_tpm == nonce


@pytest.mark.parametrize(
    "body",
    [
        b"\x01\x00\x00\x42\x00\x20" + bytes(32),
        b"\x80\x00\x00\x42\x00\x1f" + bytes(31),
        b"\x02\x00\x00\x42\x00\x20" + bytes(32) + b"extra",
        b"\x02\x00\x00\x42",
    ],
)
def test_parse_start_auth_session_rejects_bad_handle_nonce_or_trailing_data(body):
    with pytest.raises(TpmTrialWireError):
        parse_start_auth_session_response(_response(body))


def test_load_external_command_has_empty_private_area_and_exact_public_fixture():
    command = build_load_external_command(SERVICE_READ_TEST_KEY)
    assert len(command) == 106
    assert command[:2] == TPM_ST_NO_SESSIONS.to_bytes(2, "big")
    assert int.from_bytes(command[2:6], "big") == len(command)
    assert int.from_bytes(command[6:10], "big") == TPM_CC_LOAD_EXTERNAL
    assert command[10:12] == b"\x00\x00"
    assert int.from_bytes(command[12:14], "big") == 88
    assert command[14:102] == SERVICE_READ_TEST_KEY.public_area
    assert command[102:106] == TPM_RH_NULL.to_bytes(4, "big")


def test_load_external_command_accepts_the_second_fixed_fixture():
    assert build_load_external_command(PROVISIONER_INCREMENT_TEST_KEY)[14:102] == (
        PROVISIONER_INCREMENT_TEST_KEY.public_area
    )


def test_load_external_rejects_fixture_outside_allowlist():
    from dataclasses import replace

    altered = replace(
        SERVICE_READ_TEST_KEY,
        public_area=SERVICE_READ_TEST_KEY.public_area[:-1] + b"\x01",
    )
    with pytest.raises(TpmTrialWireError):
        build_load_external_command(altered)


@pytest.mark.parametrize(
    ("fixture", "handle"),
    [
        (SERVICE_READ_TEST_KEY, 0x80000001),
        (PROVISIONER_INCREMENT_TEST_KEY, 0x80000002),
    ],
)
def test_parse_load_external_response_requires_exact_fixture_name(fixture, handle):
    body = handle.to_bytes(4, "big") + b"\x00\x22" + fixture.expected_name
    parsed = parse_load_external_response(
        _response(body), expected_fixture=fixture
    )
    assert parsed.handle == handle
    assert parsed.name == fixture.expected_name


def test_parse_load_external_rejects_wrong_name():
    body = (
        (0x80000001).to_bytes(4, "big")
        + b"\x00\x22"
        + bytes(34)
    )
    with pytest.raises(TpmTrialWireError, match="Name"):
        parse_load_external_response(
            _response(body), expected_fixture=SERVICE_READ_TEST_KEY
        )


@pytest.mark.parametrize(
    "body",
    [
        b"\x02\x00\x00\x01\x00\x22" + SERVICE_READ_TEST_KEY.expected_name,
        b"\x80\x00\x00\x01\x00\x21" + SERVICE_READ_TEST_KEY.expected_name[:-1],
        b"\x80\x00\x00\x01\x00\x22" + SERVICE_READ_TEST_KEY.expected_name + b"x",
    ],
)
def test_parse_load_external_rejects_bad_handle_size_or_trailing_data(body):
    with pytest.raises(TpmTrialWireError):
        parse_load_external_response(
            _response(body), expected_fixture=SERVICE_READ_TEST_KEY
        )


def test_response_parser_rejects_header_size_tag_and_tpm_error():
    valid = _response((0x02000001).to_bytes(4, "big") + b"\x00\x20" + bytes(32))
    with pytest.raises(TpmTrialWireError):
        parse_start_auth_session_response(valid[:-1])
    with pytest.raises(TpmTrialWireError):
        parse_start_auth_session_response(
            _response(valid[10:], tag=0x8002)
        )
    with pytest.raises(TpmTrialCommandError) as exc:
        parse_start_auth_session_response(_response(b"", rc=0x00000101))
    assert exc.value.response_code == 0x00000101


from wds_optimizer.algorithm_api.sandbox.service_win32_tpm_trial_wire import (
    TPM_CC_POLICY_COMMAND_CODE, TPM_CC_POLICY_GET_DIGEST, TPM_CC_POLICY_OR,
    TPM_CC_POLICY_SIGNED, TPM_CC_FLUSH_CONTEXT, TPM_TRIAL_SIGNATURE,
    build_flush_context_command, build_policy_command_code_command,
    build_policy_get_digest_command, build_policy_or_command,
    build_policy_signed_command_for_handle, parse_flush_context_response,
    parse_policy_command_code_response, parse_policy_get_digest_response,
    parse_policy_or_response, parse_policy_signed_response,
)


def test_policy_command_code_exact_profile_and_allowlist():
    cmd = build_policy_command_code_command(0x02000042, 0x0000014E)
    assert int.from_bytes(cmd[6:10], "big") == TPM_CC_POLICY_COMMAND_CODE
    assert cmd[10:14] == (0x02000042).to_bytes(4, "big")
    assert cmd[14:] == bytes.fromhex("0000014e")
    assert build_policy_command_code_command(0x02000042, 0x00000134)
    for invalid in (0, 0x176, 0x189, None):
        with pytest.raises(TpmTrialWireError):
            build_policy_command_code_command(0x02000042, invalid)
    with pytest.raises(TpmTrialWireError):
        build_policy_command_code_command(0x80000001, 0x14E)


def test_policy_signed_exact_trial_wire_profile_and_separate_refs():
    nonce = bytes(range(32))
    cmd = build_policy_signed_command_for_handle(SERVICE_READ_TEST_KEY, 0x80000001, 0x02000042, nonce)
    assert int.from_bytes(cmd[6:10], "big") == TPM_CC_POLICY_SIGNED
    assert cmd[10:14] == (0x80000001).to_bytes(4, "big")
    assert cmd[14:18] == (0x02000042).to_bytes(4, "big")
    assert cmd[18:20] == b"\x00\x20" and cmd[20:52] == nonce
    assert cmd[52:54] == b"\x00\x00"
    ref = b"WDS/TrustRegistry/NVRead/v1"
    assert cmd[54:56] == len(ref).to_bytes(2, "big")
    assert cmd[56:56+len(ref)] == ref
    offset = 56 + len(ref)
    assert cmd[offset:offset+4] == bytes(4)
    assert cmd[offset+4:] == TPM_TRIAL_SIGNATURE
    other = build_policy_signed_command_for_handle(PROVISIONER_INCREMENT_TEST_KEY, 0x80000002, 0x02000042, nonce)
    assert b"WDS/TrustRegistry/NVIncrement/v1" in other
    for bad in (None, b"", bytes(31), bytes(33)):
        with pytest.raises(TpmTrialWireError):
            build_policy_signed_command_for_handle(SERVICE_READ_TEST_KEY, 0x80000001, 0x02000042, bad)
    with pytest.raises(TpmTrialWireError):
        build_policy_signed_command_for_handle(SERVICE_READ_TEST_KEY, 0x02000042, 0x02000043, nonce)


def test_policy_signed_response_is_empty_timeout_without_ticket():
    parse_policy_signed_response(_response(b"\x00\x00"))
    for body in (b"", b"\x00\x00extra"):
        with pytest.raises(TpmTrialWireError):
            parse_policy_signed_response(_response(body))


def test_policy_get_digest_exact_request_and_response():
    cmd = build_policy_get_digest_command(0x02000042)
    assert int.from_bytes(cmd[6:10], "big") == TPM_CC_POLICY_GET_DIGEST
    assert cmd[10:14] == (0x02000042).to_bytes(4, "big")
    expected = bytes(range(32))
    assert parse_policy_get_digest_response(_response(b"\x00\x20" + expected)) == expected
    for body in (b"", b"\x00\x1f" + bytes(31), b"\x00\x21" + bytes(33), b"\x00\x20" + bytes(32) + b"x"):
        with pytest.raises(TpmTrialWireError):
            parse_policy_get_digest_response(_response(body))


def test_policy_or_exact_order_and_validation():
    read, increment = bytes(range(32)), bytes(reversed(range(32)))
    cmd = build_policy_or_command(0x02000042, read, increment)
    assert int.from_bytes(cmd[6:10], "big") == TPM_CC_POLICY_OR
    assert cmd[10:14] == (0x02000042).to_bytes(4, "big")
    assert cmd[14:18] == bytes.fromhex("00000002")
    assert cmd[18:20] == b"\x00\x20" and cmd[20:52] == read
    assert cmd[52:54] == b"\x00\x20" and cmd[54:86] == increment
    with pytest.raises(TpmTrialWireError):
        build_policy_or_command(0x02000042, read, b"short")
    with pytest.raises(TpmTrialWireError):
        build_policy_or_command(0x02000042, read, read)
    with pytest.raises(TpmTrialWireError):
        build_policy_or_command(0x80000001, read, increment)


def test_flush_context_fixed_handle_allowlist():
    session = build_flush_context_command(0x02000042)
    obj = build_flush_context_command(0x80000001)
    assert int.from_bytes(session[6:10], "big") == TPM_CC_FLUSH_CONTEXT
    assert session[10:14] == (0x02000042).to_bytes(4, "big")
    assert obj[10:14] == (0x80000001).to_bytes(4, "big")
    with pytest.raises(TpmTrialWireError):
        build_flush_context_command(0x40000007)


def test_empty_policy_command_responses_reject_trailing_data():
    parse_policy_command_code_response(_response(b""))
    parse_policy_or_response(_response(b""))
    parse_flush_context_response(_response(b""))
    for parser in (parse_policy_command_code_response, parse_policy_or_response, parse_flush_context_response):
        with pytest.raises(TpmTrialWireError):
            parser(_response(b"x"))
