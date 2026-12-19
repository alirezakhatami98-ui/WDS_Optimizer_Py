from __future__ import annotations

import base64
import hashlib
import struct

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_crypto_profile import (
    MAX_CANONICAL_ENVELOPE_BYTES,
    P256_SIGNATURE_BYTES,
    SIGNATURE_DOMAIN_SEPARATOR,
    SIGNATURE_PROFILE_ID,
    SignatureProfileError,
    build_signing_message,
    decode_signature_base64url,
    public_key_thumbprint,
    sec1_uncompressed_to_cng_public_blob,
    signing_digest,
    validate_p1363_signature,
)

P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
P256_HALF_N = P256_N // 2
P256_G_X = bytes.fromhex("6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296")
P256_G_Y = bytes.fromhex("4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5")
P256_G = b"\\x04" + P256_G_X + P256_G_Y


def _sig(r: int, s: int) -> bytes:
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def test_profile_identifier_and_domain_separated_signing_message_known_answer():
    assert SIGNATURE_PROFILE_ID == "WDS-ECDSA-P256-SHA256-CNG-P1363-LOW-S-V1"
    envelope = b'{"a":1}'
    expected = (
        bytes.fromhex("5744532d4c45474143592d51554152414e54494e452d45564944454e43452d563100")
        + bytes.fromhex("0000000000000007")
        + envelope
    )
    assert SIGNATURE_DOMAIN_SEPARATOR.endswith(b"\\x00")
    assert build_signing_message(envelope) == expected
    assert signing_digest(envelope).hex() == "50eefc206a6145d910831e4b30dc154c2b3dd919cd2fe4deec2cd0c3fd9bac16"


def test_signing_message_rejects_non_bytes_empty_and_oversized_input():
    with pytest.raises(SignatureProfileError):
        build_signing_message("not bytes")
    with pytest.raises(SignatureProfileError):
        build_signing_message(b"")
    with pytest.raises(SignatureProfileError):
        build_signing_message(b"x" * (MAX_CANONICAL_ENVELOPE_BYTES + 1))


def test_p1363_low_s_signature_boundaries():
    assert validate_p1363_signature(_sig(1, 1)) == (1, 1)
    assert validate_p1363_signature(_sig(P256_N - 1, P256_HALF_N)) == (P256_N - 1, P256_HALF_N)
    for invalid in (
        _sig(0, 1), _sig(P256_N, 1), _sig(1, 0), _sig(1, P256_HALF_N + 1),
    ):
        with pytest.raises(SignatureProfileError):
            validate_p1363_signature(invalid)
    with pytest.raises(SignatureProfileError):
        validate_p1363_signature(b"\\x01" * (P256_SIGNATURE_BYTES - 1))


def test_base64url_signature_is_canonical_unpadded_and_low_s():
    raw = _sig(1, 1)
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    assert len(encoded) == 86
    assert decode_signature_base64url(encoded) == raw
    for invalid in (
        encoded + "=", encoded[:-1], "!" + encoded[1:],
        base64.urlsafe_b64encode(_sig(1, P256_HALF_N + 1)).decode("ascii").rstrip("="),
    ):
        with pytest.raises(SignatureProfileError):
            decode_signature_base64url(invalid)


def test_sec1_generator_point_converts_to_expected_cng_blob():
    blob = sec1_uncompressed_to_cng_public_blob(P256_G)
    assert blob[:8] == struct.pack("<II", 0x31534345, 32)
    assert blob[8:] == P256_G_X + P256_G_Y
    assert public_key_thumbprint(P256_G) == hashlib.sha256(P256_G).hexdigest()


@pytest.mark.parametrize("bad_key", [
    b"", b"\\x02" + P256_G_X, b"\\x04" + b"\\x00" * 64,
    b"\\x04" + (b"\\xff" * 32) + P256_G_Y,
    b"\\x04" + P256_G_X + bytes([P256_G_Y[0] ^ 1]) + P256_G_Y[1:],
])
def test_sec1_public_key_rejects_bad_length_prefix_or_curve_point(bad_key):
    with pytest.raises(SignatureProfileError):
        sec1_uncompressed_to_cng_public_blob(bad_key)


def test_profile_does_not_claim_to_verify_signature_or_trust_provider():
    # This slice only validates encodings and prepares CNG inputs.
    raw = _sig(1, 1)
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    assert decode_signature_base64url(encoded) == raw
