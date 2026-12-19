"""Pure reference calculator for the proposed WDS TPM NV counter policy.

This module performs no TPM, TBS, Windows, key-store, or filesystem operations.
It computes only the SHA-256 policy digests for the fixed read/increment policy.
The result is a reference candidate and must be compared with a TPM trial
session before it is used to provision any NV index.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

TPM_ALG_SHA256 = 0x000B

TPM_CC_NV_INCREMENT = 0x00000134
TPM_CC_NV_READ = 0x0000014E
TPM_CC_POLICY_SIGNED = 0x00000160
TPM_CC_POLICY_COMMAND_CODE = 0x0000016C
TPM_CC_POLICY_OR = 0x00000171

TPM_SHA256_NAME_SIZE = 2 + 32
TPM_SHA256_DIGEST_SIZE = 32
TPM_SHA256_NONCE_MIN_SIZE = 16
TPM_SHA256_NONCE_MAX_SIZE = 32
TPM_POLICY_SIGNED_MAX_EXPIRATION_SECONDS = 3600
TPM_POLICY_OR_MIN_DIGESTS = 2
TPM_POLICY_OR_MAX_DIGESTS = 8

SERVICE_READ_POLICY_REF = b"WDS/TrustRegistry/NVRead/v1"
PROVISIONER_INCREMENT_POLICY_REF = b"WDS/TrustRegistry/NVIncrement/v1"

_ZERO_DIGEST = bytes(TPM_SHA256_DIGEST_SIZE)


class TpmPolicyDigestError(ValueError):
    """Raised when policy inputs are outside the fixed WDS reference profile."""


@dataclass(frozen=True, slots=True)
class NvCounterAuthorizationPolicy:
    """Computed branch and final policy digests for a dedicated NV counter."""

    name_alg: int
    service_read_branch_digest: bytes
    provisioner_increment_branch_digest: bytes
    auth_policy: bytes


def _u32(value: object, field: str) -> int:
    if type(value) is not int or not 0 <= value <= 0xFFFFFFFF:
        raise TpmPolicyDigestError(f"{field} must be an unsigned 32-bit integer.")
    return value


def _sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def _validate_key_name(name: object, field: str) -> bytes:
    if not isinstance(name, bytes):
        raise TpmPolicyDigestError(f"{field} must be immutable bytes.")
    if len(name) != TPM_SHA256_NAME_SIZE:
        raise TpmPolicyDigestError(f"{field} must be a SHA-256 TPM Name.")
    if name[:2] != TPM_ALG_SHA256.to_bytes(2, "big"):
        raise TpmPolicyDigestError(f"{field} has an unexpected Name algorithm.")
    return name


def _policy_command_code_digest(command_code: int) -> bytes:
    command_code = _u32(command_code, "command_code")
    if command_code not in (TPM_CC_NV_READ, TPM_CC_NV_INCREMENT):
        raise TpmPolicyDigestError("command_code is outside the fixed NV policy.")
    return _sha256(
        _ZERO_DIGEST
        + TPM_CC_POLICY_COMMAND_CODE.to_bytes(4, "big")
        + command_code.to_bytes(4, "big")
    )


def _policy_signed_update_digest(
    prior_digest: bytes, *, key_name: bytes, policy_ref: bytes
) -> bytes:
    if not isinstance(prior_digest, bytes) or len(prior_digest) != TPM_SHA256_DIGEST_SIZE:
        raise TpmPolicyDigestError("prior_digest must be a 32-byte SHA-256 digest.")
    key_name = _validate_key_name(key_name, "key_name")
    if not isinstance(policy_ref, bytes) or not 1 <= len(policy_ref) <= 32:
        raise TpmPolicyDigestError("policy_ref must contain 1..32 immutable bytes.")

    # TPM2_PolicySigned PolicyUpdate:
    # H(H(oldDigest || TPM_CC_PolicySigned || authObject.Name) || policyRef)
    first = _sha256(
        prior_digest + TPM_CC_POLICY_SIGNED.to_bytes(4, "big") + key_name
    )
    return _sha256(first + policy_ref)


def policy_or_digest(digests: tuple[bytes, ...] | list[bytes]) -> bytes:
    """Compute TPM2_PolicyOR for 2..8 ordered SHA-256 branch digests."""
    if not isinstance(digests, (tuple, list)):
        raise TpmPolicyDigestError("digests must be a tuple or list.")
    if not TPM_POLICY_OR_MIN_DIGESTS <= len(digests) <= TPM_POLICY_OR_MAX_DIGESTS:
        raise TpmPolicyDigestError("PolicyOR requires 2..8 branch digests.")
    if any(not isinstance(item, bytes) or len(item) != TPM_SHA256_DIGEST_SIZE
           for item in digests):
        raise TpmPolicyDigestError("every PolicyOR branch must be 32 immutable bytes.")
    if len(set(digests)) != len(digests):
        raise TpmPolicyDigestError("duplicate PolicyOR branches are not accepted.")

    # TPM2_PolicyOR resets the digest to zero and extends PolicyOR + ordered list.
    return _sha256(
        _ZERO_DIGEST
        + TPM_CC_POLICY_OR.to_bytes(4, "big")
        + b"".join(digests)
    )



def _validate_nv_index_name(name: object, field: str) -> bytes:
    return _validate_key_name(name, field)


def compute_nv_increment_cphash(nv_index_name: bytes) -> bytes:
    """Compute cpHashA for NV_Increment authorized by the NV index itself."""
    name = _validate_nv_index_name(nv_index_name, "nv_index_name")
    return _sha256(
        TPM_CC_NV_INCREMENT.to_bytes(4, "big") + name + name
    )


def compute_nv_read_cphash(
    nv_index_name: bytes, *, size: int, offset: int
) -> bytes:
    """Compute cpHashA for NV_Read using the index as authHandle and nvIndex."""
    name = _validate_nv_index_name(nv_index_name, "nv_index_name")
    if type(size) is not int or not 1 <= size <= 0xFFFF:
        raise TpmPolicyDigestError("size must be an unsigned non-zero 16-bit integer.")
    if type(offset) is not int or not 0 <= offset <= 0xFFFF:
        raise TpmPolicyDigestError("offset must be an unsigned 16-bit integer.")
    if offset + size > 0xFFFF:
        raise TpmPolicyDigestError("NV_Read offset plus size exceeds the 16-bit range.")
    parameters = size.to_bytes(2, "big") + offset.to_bytes(2, "big")
    return _sha256(
        TPM_CC_NV_READ.to_bytes(4, "big") + name + name + parameters
    )


def compute_policy_signed_authorization_digest(
    *,
    nonce_tpm: bytes,
    expiration_seconds: int,
    cp_hash_a: bytes,
    policy_ref: bytes,
) -> bytes:
    """Compute the signed aHash for the bounded WDS PolicySigned profile.

    TPM2B size prefixes are deliberately omitted from nonceTPM, cpHashA,
    and policyRef. This computes the digest to be signed; it does not sign it.
    """
    if not isinstance(nonce_tpm, bytes) or not (
        TPM_SHA256_NONCE_MIN_SIZE <= len(nonce_tpm) <= TPM_SHA256_NONCE_MAX_SIZE
    ):
        raise TpmPolicyDigestError("nonce_tpm must contain 16..32 immutable bytes.")
    if type(expiration_seconds) is not int or not (
        1 <= expiration_seconds <= TPM_POLICY_SIGNED_MAX_EXPIRATION_SECONDS
    ):
        raise TpmPolicyDigestError(
            "expiration_seconds must be in the bounded range 1..3600."
        )
    if not isinstance(cp_hash_a, bytes) or len(cp_hash_a) != TPM_SHA256_DIGEST_SIZE:
        raise TpmPolicyDigestError("cp_hash_a must be a 32-byte SHA-256 digest.")
    if not isinstance(policy_ref, bytes) or not 1 <= len(policy_ref) <= 32:
        raise TpmPolicyDigestError("policy_ref must contain 1..32 immutable bytes.")
    return _sha256(
        nonce_tpm
        + expiration_seconds.to_bytes(4, "big", signed=True)
        + cp_hash_a
        + policy_ref
    )


def build_nv_counter_authorization_policy(
    service_read_key_name: bytes,
    provisioner_increment_key_name: bytes,
) -> NvCounterAuthorizationPolicy:
    """Build the fixed two-branch candidate policy; never contacts a TPM."""
    read_name = _validate_key_name(service_read_key_name, "service_read_key_name")
    increment_name = _validate_key_name(
        provisioner_increment_key_name, "provisioner_increment_key_name"
    )
    if read_name == increment_name:
        raise TpmPolicyDigestError("read and increment key Names must be distinct.")

    read_branch = _policy_signed_update_digest(
        _policy_command_code_digest(TPM_CC_NV_READ),
        key_name=read_name,
        policy_ref=SERVICE_READ_POLICY_REF,
    )
    increment_branch = _policy_signed_update_digest(
        _policy_command_code_digest(TPM_CC_NV_INCREMENT),
        key_name=increment_name,
        policy_ref=PROVISIONER_INCREMENT_POLICY_REF,
    )
    auth_policy = policy_or_digest((read_branch, increment_branch))
    return NvCounterAuthorizationPolicy(
        name_alg=TPM_ALG_SHA256,
        service_read_branch_digest=read_branch,
        provisioner_increment_branch_digest=increment_branch,
        auth_policy=auth_policy,
    )


__all__ = [
    "NvCounterAuthorizationPolicy",
    "PROVISIONER_INCREMENT_POLICY_REF",
    "SERVICE_READ_POLICY_REF",
    "TPM_ALG_SHA256",
    "TPM_CC_NV_INCREMENT",
    "TPM_CC_NV_READ",
    "TPM_CC_POLICY_COMMAND_CODE",
    "TPM_CC_POLICY_OR",
    "TPM_CC_POLICY_SIGNED",
    "TpmPolicyDigestError",
    "build_nv_counter_authorization_policy",
    "compute_nv_increment_cphash",
    "compute_nv_read_cphash",
    "compute_policy_signed_authorization_digest",
    "policy_or_digest",
]
