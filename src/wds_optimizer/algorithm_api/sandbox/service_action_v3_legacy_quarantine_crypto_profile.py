"""Pure encoding helpers for the frozen Windows CNG evidence signature profile.

This module does not verify signatures, establish provider trust, or authorize
evidence. It validates the profile's wire representation and prepares inputs
for a separately reviewed Windows CNG adapter.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
import struct

SIGNATURE_PROFILE_ID = "WDS-ECDSA-P256-SHA256-CNG-P1363-LOW-S-V1"
SIGNATURE_DOMAIN_SEPARATOR = b"WDS-LEGACY-QUARANTINE-EVIDENCE-V1\\x00"
MAX_CANONICAL_ENVELOPE_BYTES = 65_536
P256_COORDINATE_BYTES = 32
P256_SIGNATURE_BYTES = 64

# NIST P-256 / secp256r1 domain parameters.
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_HALF_N = _N // 2

# BCRYPT_ECDSA_PUBLIC_P256_MAGIC, followed by cbKey=32, X, and Y.
_BCRYPT_ECDSA_PUBLIC_P256_MAGIC = 0x31534345
_BASE64URL_86 = re.compile(r"^[A-Za-z0-9_-]{86}$")


class SignatureProfileError(ValueError):
    """Malformed or non-canonical input for the frozen signature profile."""


def build_signing_message(canonical_envelope: bytes) -> bytes:
    """Return domain || uint64_be(length) || exact canonical envelope bytes."""
    if not isinstance(canonical_envelope, bytes):
        raise SignatureProfileError("canonical_envelope must be bytes.")
    if not canonical_envelope or len(canonical_envelope) > MAX_CANONICAL_ENVELOPE_BYTES:
        raise SignatureProfileError("canonical_envelope length is outside the profile bound.")
    return (
        SIGNATURE_DOMAIN_SEPARATOR
        + len(canonical_envelope).to_bytes(8, "big", signed=False)
        + canonical_envelope
    )


def signing_digest(canonical_envelope: bytes) -> bytes:
    """SHA-256 digest supplied to BCryptVerifySignature."""
    return hashlib.sha256(build_signing_message(canonical_envelope)).digest()


def validate_p1363_signature(signature: bytes) -> tuple[int, int]:
    """Validate fixed-width big-endian r||s and the canonical low-S rule."""
    if not isinstance(signature, bytes) or len(signature) != P256_SIGNATURE_BYTES:
        raise SignatureProfileError("P-256 P1363 signature must be exactly 64 bytes.")
    r = int.from_bytes(signature[:P256_COORDINATE_BYTES], "big")
    s = int.from_bytes(signature[P256_COORDINATE_BYTES:], "big")
    if not 1 <= r < _N:
        raise SignatureProfileError("ECDSA r scalar is outside the P-256 subgroup range.")
    if not 1 <= s <= _HALF_N:
        raise SignatureProfileError("ECDSA s scalar is outside the canonical low-S range.")
    return r, s


def decode_signature_base64url(value: str) -> bytes:
    """Decode canonical unpadded Base64url and enforce P1363/low-S constraints."""
    if not isinstance(value, str) or not _BASE64URL_86.fullmatch(value):
        raise SignatureProfileError("Signature must be 86-character unpadded Base64url.")
    try:
        decoded = base64.urlsafe_b64decode(value + "==")
    except (ValueError, binascii.Error) as exc:
        raise SignatureProfileError("Signature Base64url encoding is invalid.") from exc
    if len(decoded) != P256_SIGNATURE_BYTES:
        raise SignatureProfileError("Decoded signature must be exactly 64 bytes.")
    canonical = base64.urlsafe_b64encode(decoded).decode("ascii").rstrip("=")
    if canonical != value:
        raise SignatureProfileError("Signature Base64url encoding is not canonical.")
    validate_p1363_signature(decoded)
    return decoded


def _is_p256_point(x: int, y: int) -> bool:
    if not (0 <= x < _P and 0 <= y < _P):
        return False
    # P-256 has a = -3; this check rejects off-curve points before CNG import.
    return (y * y - (x * x * x - 3 * x + _B)) % _P == 0


def sec1_uncompressed_to_cng_public_blob(public_key: bytes) -> bytes:
    """Convert validated SEC1 04||X||Y to a CNG BCRYPT_ECCPUBLIC_BLOB.

    CNG still performs its own public-key import validation. No private-key
    encoding or signing operation is supported here.
    """
    if not isinstance(public_key, bytes) or len(public_key) != 1 + 2 * P256_COORDINATE_BYTES:
        raise SignatureProfileError("SEC1 P-256 public key must be exactly 65 bytes.")
    if public_key[0] != 0x04:
        raise SignatureProfileError("Only uncompressed SEC1 public keys are supported.")
    x = int.from_bytes(public_key[1:33], "big")
    y = int.from_bytes(public_key[33:65], "big")
    if not _is_p256_point(x, y):
        raise SignatureProfileError("SEC1 public key is not a valid P-256 curve point.")
    header = struct.pack("<II", _BCRYPT_ECDSA_PUBLIC_P256_MAGIC, P256_COORDINATE_BYTES)
    return header + public_key[1:]


def public_key_thumbprint(public_key: bytes) -> str:
    """Return lowercase SHA-256 thumbprint of the exact SEC1 uncompressed key."""
    sec1_uncompressed_to_cng_public_blob(public_key)
    return hashlib.sha256(public_key).hexdigest()


__all__ = [
    "MAX_CANONICAL_ENVELOPE_BYTES",
    "P256_SIGNATURE_BYTES",
    "SIGNATURE_DOMAIN_SEPARATOR",
    "SIGNATURE_PROFILE_ID",
    "SignatureProfileError",
    "build_signing_message",
    "decode_signature_base64url",
    "public_key_thumbprint",
    "sec1_uncompressed_to_cng_public_blob",
    "signing_digest",
    "validate_p1363_signature",
]
