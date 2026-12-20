"""Pure TPM 2.0 trial-session wire codecs for fixed public test fixtures.

This module performs no TBS, Windows, TPM, key-store, or filesystem operations.
It builds/parses only the first two transient commands in the documented trial
profile: StartAuthSession and LoadExternal. No generic raw-command interface is
provided, and no NV command is implemented here.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

TPM_ST_NO_SESSIONS = 0x8001
TPM_RH_NULL = 0x40000007
TPM_ALG_NULL = 0x0010
TPM_ALG_SHA256 = 0x000B
TPM_ALG_ECC = 0x0023
TPM_ALG_ECDSA = 0x0018
TPM_ECC_NIST_P256 = 0x0003
TPM_SE_TRIAL = 0x03
TPM_CC_START_AUTH_SESSION = 0x00000176
TPM_CC_LOAD_EXTERNAL = 0x00000167

TPM_HT_HMAC_SESSION = 0x02
TPM_HT_TRANSIENT = 0x80
TPM_NONCE_SIZE = 32
TPM_SHA256_NAME_SIZE = 34
TPM_P256_COORDINATE_SIZE = 32
TPM_PUBLIC_AREA_SIZE = 88
MAX_TPM_TRIAL_RESPONSE_BYTES = 512

_P256_P = int(
    "FFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF", 16
)
_P256_B = int(
    "5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B", 16
)


class TpmTrialWireError(ValueError):
    """Raised when a fixed trial-profile input or TPM response is malformed."""


class TpmTrialCommandError(TpmTrialWireError):
    """Raised when a TPM command returns a nonzero TPM response code."""

    def __init__(self, response_code: int) -> None:
        self.response_code = response_code
        super().__init__(f"TPM command returned response code 0x{response_code:08x}.")


@dataclass(frozen=True, slots=True)
class TrialPublicKeyFixture:
    label: str
    public_area: bytes
    expected_name: bytes


@dataclass(frozen=True, slots=True)
class StartedTrialSession:
    handle: int
    nonce_tpm: bytes


@dataclass(frozen=True, slots=True)
class LoadedTrialPublicKey:
    handle: int
    name: bytes


SERVICE_READ_TEST_KEY = TrialPublicKeyFixture(
    label="service-read",
    public_area=bytes.fromhex(
        "0023000b00040000000000100018000b000300100020"
        "f58ff419cf26acdcc210bda4522acf1d6b5994e81bc0a94ec9ebe8a0ddfad9ae"
        "0020d47a2c488cc43a324ba5fc531012f7a7739a8bc226b99d23216ee3dd162a74de"
    ),
    expected_name=bytes.fromhex(
        "000b2ea8d9398261d1792b63563a61f359f6ae8436863b891941fecb6ac094689223"
    ),
)

PROVISIONER_INCREMENT_TEST_KEY = TrialPublicKeyFixture(
    label="provisioner-increment",
    public_area=bytes.fromhex(
        "0023000b00040000000000100018000b000300100020"
        "e28664823eda98ed12ac097943ed295a9e74b63b5deebdce7debfb2b0f45249b"
        "0020f9f1522cd04cc361c157eb8370d3f148e71e2e860d2524765a4d0b68bbaba4f2"
    ),
    expected_name=bytes.fromhex(
        "000b1c9d798733a42801f6559834adeefac793e782e3dd1643111d3342bdc0854bfa"
    ),
)


def _u32(value: object, field: str) -> int:
    if type(value) is not int or not 0 <= value <= 0xFFFFFFFF:
        raise TpmTrialWireError(f"{field} must be an unsigned 32-bit integer.")
    return value


def _u16(value: int) -> bytes:
    return value.to_bytes(2, "big")


def _u32_bytes(value: int) -> bytes:
    return value.to_bytes(4, "big")


def _command(command_code: int, handles: tuple[int, ...], parameters: bytes) -> bytes:
    command_code = _u32(command_code, "command_code")
    if not isinstance(parameters, bytes):
        raise TpmTrialWireError("parameters must be immutable bytes.")
    for handle in handles:
        _u32(handle, "handle")
    body = b"".join(_u32_bytes(handle) for handle in handles) + parameters
    size = 10 + len(body)
    if size > 0xFFFFFFFF:
        raise TpmTrialWireError("command exceeds the TPM wire-size limit.")
    return (
        _u16(TPM_ST_NO_SESSIONS)
        + _u32_bytes(size)
        + _u32_bytes(command_code)
        + body
    )


def _parse_success_response(response: bytes, *, minimum_size: int = 10) -> bytes:
    if not isinstance(response, bytes):
        raise TpmTrialWireError("response must be immutable bytes.")
    # TPM error responses contain only the 10-byte header. Inspect the header
    # and TPM response code before enforcing the success-body minimum.
    if len(response) < 10 or len(response) > MAX_TPM_TRIAL_RESPONSE_BYTES:
        raise TpmTrialWireError("response length is outside the fixed bound.")
    tag = int.from_bytes(response[0:2], "big")
    size = int.from_bytes(response[2:6], "big")
    response_code = int.from_bytes(response[6:10], "big")
    if size != len(response):
        raise TpmTrialWireError("responseSize does not match supplied bytes.")
    if tag != TPM_ST_NO_SESSIONS:
        raise TpmTrialWireError("unexpected TPM response tag.")
    if response_code != 0:
        if len(response) != 10:
            raise TpmTrialWireError("TPM error response contains trailing bytes.")
        raise TpmTrialCommandError(response_code)
    if len(response) < minimum_size:
        raise TpmTrialWireError("successful TPM response is shorter than its fixed profile.")
    return response[10:]


def _read_2b(data: bytes, offset: int, *, expected_size: int, field: str) -> tuple[bytes, int]:
    if offset + 2 > len(data):
        raise TpmTrialWireError(f"{field} is missing its size prefix.")
    size = int.from_bytes(data[offset:offset + 2], "big")
    start = offset + 2
    end = start + size
    if size != expected_size or end > len(data):
        raise TpmTrialWireError(f"{field} has an unexpected or truncated size.")
    return data[start:end], end


def validate_trial_public_key_fixture(fixture: TrialPublicKeyFixture) -> bytes:
    """Validate exact TPMT_PUBLIC profile, P-256 point, and software Name."""
    if fixture not in (SERVICE_READ_TEST_KEY, PROVISIONER_INCREMENT_TEST_KEY):
        raise TpmTrialWireError("public key fixture is outside the fixed allowlist.")
    public = fixture.public_area
    if not isinstance(public, bytes) or len(public) != TPM_PUBLIC_AREA_SIZE:
        raise TpmTrialWireError("TPMT_PUBLIC must be exactly 88 immutable bytes.")

    # Fixed TPMT_PUBLIC profile: ECC, SHA-256, sign-only, empty authPolicy,
    # NULL symmetric, ECDSA/SHA-256, NIST P-256, NULL KDF, 32-byte X and Y.
    expected_prefix = bytes.fromhex("0023000b00040000000000100018000b00030010")
    if public[:20] != expected_prefix:
        raise TpmTrialWireError("TPMT_PUBLIC fields differ from the frozen fixture profile.")
    if public[20:22] != b"\x00\x20" or public[54:56] != b"\x00\x20":
        raise TpmTrialWireError("P-256 coordinate size is not exactly 32 bytes.")

    x = int.from_bytes(public[22:54], "big")
    y = int.from_bytes(public[56:88], "big")
    if not (0 < x < _P256_P and 0 < y < _P256_P):
        raise TpmTrialWireError("P-256 coordinate is outside the field.")
    rhs = (pow(x, 3, _P256_P) - 3 * x + _P256_B) % _P256_P
    if pow(y, 2, _P256_P) != rhs:
        raise TpmTrialWireError("fixed public point is not on NIST P-256.")
    if y & 1:
        raise TpmTrialWireError("fixed public point does not use the required even Y root.")

    name = _u16(TPM_ALG_SHA256) + hashlib.sha256(public).digest()
    if name != fixture.expected_name or len(name) != TPM_SHA256_NAME_SIZE:
        raise TpmTrialWireError("software-computed TPM Name differs from the fixture.")
    return name


def build_start_auth_session_command(nonce_caller: bytes) -> bytes:
    """Build the one fixed TPM_SE_TRIAL StartAuthSession command."""
    if not isinstance(nonce_caller, bytes) or len(nonce_caller) != TPM_NONCE_SIZE:
        raise TpmTrialWireError("nonce_caller must be exactly 32 immutable bytes.")
    parameters = (
        _u16(len(nonce_caller)) + nonce_caller
        + _u16(0)  # empty encryptedSalt because tpmKey is TPM_RH_NULL
        + bytes((TPM_SE_TRIAL,))
        + _u16(TPM_ALG_NULL)  # TPMT_SYM_DEF: NULL
        + _u16(TPM_ALG_SHA256)
    )
    command = _command(
        TPM_CC_START_AUTH_SESSION,
        (TPM_RH_NULL, TPM_RH_NULL),
        parameters,
    )
    if len(command) != 59:
        raise AssertionError("internal StartAuthSession command-size mismatch.")
    return command


def parse_start_auth_session_response(response: bytes) -> StartedTrialSession:
    """Parse the transient trial-session handle and its 32-byte TPM nonce."""
    body = _parse_success_response(response, minimum_size=10 + 4 + 2)
    if len(body) < 6:
        raise TpmTrialWireError("StartAuthSession response is truncated.")
    handle = int.from_bytes(body[:4], "big")
    if handle >> 24 != TPM_HT_HMAC_SESSION:
        raise TpmTrialWireError("returned handle is not an HMAC/policy session handle.")
    nonce_tpm, end = _read_2b(
        body, 4, expected_size=TPM_NONCE_SIZE, field="nonceTPM"
    )
    if end != len(body):
        raise TpmTrialWireError("StartAuthSession response has trailing bytes.")
    return StartedTrialSession(handle=handle, nonce_tpm=nonce_tpm)


def build_load_external_command(fixture: TrialPublicKeyFixture) -> bytes:
    """Build LoadExternal for one of the two fixed public-only test keys."""
    validate_trial_public_key_fixture(fixture)
    public = fixture.public_area
    parameters = (
        _u16(0)  # empty TPM2B_SENSITIVE: no private material
        + _u16(len(public)) + public
        + _u32_bytes(TPM_RH_NULL)
    )
    command = _command(TPM_CC_LOAD_EXTERNAL, (), parameters)
    if len(command) != 106:
        raise AssertionError("internal LoadExternal command-size mismatch.")
    return command


def parse_load_external_response(
    response: bytes, *, expected_fixture: TrialPublicKeyFixture
) -> LoadedTrialPublicKey:
    """Parse transient object handle and require exact software Name agreement."""
    expected_name = validate_trial_public_key_fixture(expected_fixture)
    body = _parse_success_response(response, minimum_size=10 + 4 + 2)
    if len(body) < 6:
        raise TpmTrialWireError("LoadExternal response is truncated.")
    handle = int.from_bytes(body[:4], "big")
    if handle >> 24 != TPM_HT_TRANSIENT:
        raise TpmTrialWireError("returned handle is not a transient object handle.")
    name, end = _read_2b(
        body, 4, expected_size=TPM_SHA256_NAME_SIZE, field="TPM2B_NAME"
    )
    if end != len(body):
        raise TpmTrialWireError("LoadExternal response has trailing bytes.")
    if name != expected_name:
        raise TpmTrialWireError("TPM-returned Name differs from the fixed fixture Name.")
    return LoadedTrialPublicKey(handle=handle, name=name)


__all__ = [
    "LoadedTrialPublicKey",
    "PROVISIONER_INCREMENT_TEST_KEY",
    "SERVICE_READ_TEST_KEY",
    "StartedTrialSession",
    "TPM_ALG_ECC",
    "TPM_ALG_ECDSA",
    "TPM_ALG_NULL",
    "TPM_ALG_SHA256",
    "TPM_CC_LOAD_EXTERNAL",
    "TPM_CC_START_AUTH_SESSION",
    "TPM_ECC_NIST_P256",
    "TPM_NONCE_SIZE",
    "TPM_PUBLIC_AREA_SIZE",
    "TPM_RH_NULL",
    "TPM_SE_TRIAL",
    "TPM_ST_NO_SESSIONS",
    "TpmTrialCommandError",
    "TpmTrialWireError",
    "TrialPublicKeyFixture",
    "build_load_external_command",
    "build_start_auth_session_command",
    "parse_load_external_response",
    "parse_start_auth_session_response",
    "validate_trial_public_key_fixture",
]
