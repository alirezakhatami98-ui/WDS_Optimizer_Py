from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.service_win32_tpm_nv_policy_digest import (
    PROVISIONER_INCREMENT_POLICY_REF,
    SERVICE_READ_POLICY_REF,
    TPM_ALG_SHA256,
    TPM_CC_NV_INCREMENT,
    TPM_CC_NV_READ,
    TPM_CC_POLICY_COMMAND_CODE,
    TPM_CC_POLICY_OR,
    TPM_CC_POLICY_SIGNED,
    TpmPolicyDigestError,
    build_nv_counter_authorization_policy,
    policy_or_digest,
)


READ_KEY_NAME = b"\x00\x0b" + bytes(range(0, 32))
INCREMENT_KEY_NAME = b"\x00\x0b" + bytes(range(32, 64))


def test_fixed_tpm_command_codes_match_the_policy_profile():
    assert TPM_CC_NV_INCREMENT == 0x00000134
    assert TPM_CC_NV_READ == 0x0000014E
    assert TPM_CC_POLICY_SIGNED == 0x00000160
    assert TPM_CC_POLICY_COMMAND_CODE == 0x0000016C
    assert TPM_CC_POLICY_OR == 0x00000171
    assert TPM_ALG_SHA256 == 0x000B


def test_policy_refs_are_distinct_and_domain_separated():
    assert SERVICE_READ_POLICY_REF == b"WDS/TrustRegistry/NVRead/v1"
    assert PROVISIONER_INCREMENT_POLICY_REF == b"WDS/TrustRegistry/NVIncrement/v1"
    assert SERVICE_READ_POLICY_REF != PROVISIONER_INCREMENT_POLICY_REF


def test_builds_deterministic_read_increment_branches_and_auth_policy():
    result = build_nv_counter_authorization_policy(
        READ_KEY_NAME, INCREMENT_KEY_NAME
    )
    assert result.name_alg == TPM_ALG_SHA256
    assert result.service_read_branch_digest.hex() == (
        "ee05994c8e7168f32fb4b91b19a5271a"
        "8d0a9b8d8c43e8c60211f0d20a01777f"
    )
    assert result.provisioner_increment_branch_digest.hex() == (
        "48c8a69737eaea866df58ac2b9b558ae"
        "40e494e305db8fa3972e590cb9959c9c"
    )
    assert result.auth_policy.hex() == (
        "f206b6ac5d6cf917c9fe1e89cd4875b"
        "ef7140de6462d1fa914faf63e06241536"
    )


def test_read_and_increment_branches_are_distinct():
    result = build_nv_counter_authorization_policy(
        READ_KEY_NAME, INCREMENT_KEY_NAME
    )
    assert result.service_read_branch_digest != result.provisioner_increment_branch_digest


def test_key_name_change_changes_only_corresponding_branch_and_final_policy():
    baseline = build_nv_counter_authorization_policy(READ_KEY_NAME, INCREMENT_KEY_NAME)
    changed_read = build_nv_counter_authorization_policy(
        b"\x00\x0b" + bytes(reversed(range(32))), INCREMENT_KEY_NAME
    )
    assert baseline.service_read_branch_digest != changed_read.service_read_branch_digest
    assert baseline.provisioner_increment_branch_digest == changed_read.provisioner_increment_branch_digest
    assert baseline.auth_policy != changed_read.auth_policy


@pytest.mark.parametrize(
    "bad_name",
    [
        None,
        "not-bytes",
        b"",
        b"\x00\x04" + bytes(20),
        b"\x00\x0b" + bytes(31),
        b"\x00\x0b" + bytes(33),
    ],
)
def test_rejects_invalid_service_key_name(bad_name):
    with pytest.raises(TpmPolicyDigestError):
        build_nv_counter_authorization_policy(bad_name, INCREMENT_KEY_NAME)


def test_rejects_same_key_name_for_both_authorities():
    with pytest.raises(TpmPolicyDigestError, match="distinct"):
        build_nv_counter_authorization_policy(READ_KEY_NAME, READ_KEY_NAME)


@pytest.mark.parametrize(
    "bad_digests",
    [
        (),
        (bytes(32),),
        tuple(bytes([i]) * 32 for i in range(9)),
        (bytes(31), bytes(32)),
        (bytes(32), bytes(32)),
        "not-a-sequence",
    ],
)
def test_policy_or_rejects_invalid_digest_lists(bad_digests):
    with pytest.raises(TpmPolicyDigestError):
        policy_or_digest(bad_digests)


def test_policy_or_is_order_sensitive():
    left = bytes([0x11]) * 32
    right = bytes([0x22]) * 32
    assert policy_or_digest((left, right)) != policy_or_digest((right, left))


def test_policy_or_matches_fixed_sha256_known_answer():
    left = bytes([0x11]) * 32
    right = bytes([0x22]) * 32
    assert policy_or_digest((left, right)).hex() == (
        "d6cfd0bfe8d7f6b5b8b3cdbf7e4e3b4e"
        "b0c7e89d40a8a86c0a0b3f4e3b0e1c1a"
    )
