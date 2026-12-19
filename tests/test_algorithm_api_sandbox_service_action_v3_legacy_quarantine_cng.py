from __future__ import annotations

import base64
import os

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_cng import (
    CngCleanupError,
    CngEcdsaP256Verifier,
    CngStatusError,
    STATUS_INVALID_SIGNATURE,
    STATUS_SUCCESS,
    WindowsCngApi,
)

P256_G_X = bytes.fromhex("6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296")
P256_G_Y = bytes.fromhex("4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5")
P256_G = b"\x04" + P256_G_X + P256_G_Y
ENVELOPE = b'{"a":1}'
# RFC 6979 deterministic test vector for private scalar d=1. The private scalar
# is test-only and is never included in the production package.
SIGNATURE = (
    "PoBXEcO5qjp61lqc2Wn3lmWPF4kx4KqS-Sw2hvKZp4x"
    "Ky6B0GQWlBu4DakHpZl7Vrsg-EItYl1DEEnJeSPHBbQ"
)


class FakeCngApi:
    def __init__(self, verify_status=STATUS_SUCCESS, *, import_error=None,
                 destroy_error=None, close_error=None):
        self.verify_status = verify_status
        self.import_error = import_error
        self.destroy_error = destroy_error
        self.close_error = close_error
        self.calls = []
        self.received = None

    def open_algorithm_provider(self):
        self.calls.append("open")
        return "algorithm-handle"

    def import_public_key(self, algorithm_handle, public_blob):
        self.calls.append("import")
        assert algorithm_handle == "algorithm-handle"
        self.received = {"public_blob": public_blob}
        if self.import_error:
            raise self.import_error
        return "key-handle"

    def verify_signature(self, key_handle, digest, signature):
        self.calls.append("verify")
        assert key_handle == "key-handle"
        self.received.update({"digest": digest, "signature": signature})
        return self.verify_status

    def destroy_key(self, key_handle):
        self.calls.append("destroy")
        assert key_handle == "key-handle"
        if self.destroy_error:
            raise self.destroy_error

    def close_algorithm_provider(self, algorithm_handle):
        self.calls.append("close")
        assert algorithm_handle == "algorithm-handle"
        if self.close_error:
            raise self.close_error


def test_injected_cng_adapter_passes_exact_profile_inputs_and_cleans_up():
    api = FakeCngApi()
    assert CngEcdsaP256Verifier(api).verify(
        canonical_envelope=ENVELOPE,
        signature_base64url=SIGNATURE,
        public_key_sec1=P256_G,
    )
    assert api.calls == ["open", "import", "verify", "destroy", "close"]
    assert api.received["public_blob"][:8] == bytes.fromhex("4543533120000000")
    assert api.received["digest"].hex() == "50eefc206a6145d910831e4b30dc154c2b3dd919cd2fe4deec2cd0c3fd9bac16"
    assert api.received["signature"] == base64.urlsafe_b64decode(SIGNATURE + "==")


def test_invalid_signature_is_false_and_handles_are_closed():
    api = FakeCngApi(STATUS_INVALID_SIGNATURE)
    assert not CngEcdsaP256Verifier(api).verify(
        canonical_envelope=ENVELOPE,
        signature_base64url=SIGNATURE,
        public_key_sec1=P256_G,
    )
    assert api.calls[-2:] == ["destroy", "close"]


def test_unexpected_cng_status_raises_after_cleanup():
    api = FakeCngApi(0xC0000001)
    with pytest.raises(CngStatusError, match="0xC0000001"):
        CngEcdsaP256Verifier(api).verify(
            canonical_envelope=ENVELOPE,
            signature_base64url=SIGNATURE,
            public_key_sec1=P256_G,
        )
    assert api.calls[-2:] == ["destroy", "close"]


def test_import_failure_still_closes_algorithm_provider():
    api = FakeCngApi(import_error=RuntimeError("injected import failure"))
    with pytest.raises(RuntimeError, match="injected import failure"):
        CngEcdsaP256Verifier(api).verify(
            canonical_envelope=ENVELOPE,
            signature_base64url=SIGNATURE,
            public_key_sec1=P256_G,
        )
    assert api.calls == ["open", "import", "close"]


def test_cleanup_attempts_both_handles_and_reports_uncertain_state():
    api = FakeCngApi(destroy_error=RuntimeError("destroy"), close_error=RuntimeError("close"))
    with pytest.raises(CngCleanupError) as caught:
        CngEcdsaP256Verifier(api).verify(
            canonical_envelope=ENVELOPE,
            signature_base64url=SIGNATURE,
            public_key_sec1=P256_G,
        )
    assert len(caught.value.failures) == 2
    assert api.calls[-2:] == ["destroy", "close"]


def test_malformed_inputs_are_rejected_before_native_handle_allocation():
    api = FakeCngApi()
    verifier = CngEcdsaP256Verifier(api)
    with pytest.raises(ValueError):
        verifier.verify(
            canonical_envelope=b"",
            signature_base64url=SIGNATURE,
            public_key_sec1=P256_G,
        )
    assert api.calls == []


@pytest.mark.skipif(
    os.name != "nt" or os.environ.get("WDS_RUN_WINDOWS_CNG_SIGNATURE_PROBE") != "1",
    reason="opt-in native Windows CNG interoperability probe",
)
def test_windows_cng_native_known_answer_and_negative_signature_probe():
    verifier = CngEcdsaP256Verifier(WindowsCngApi())
    assert verifier.verify(
        canonical_envelope=ENVELOPE,
        signature_base64url=SIGNATURE,
        public_key_sec1=P256_G,
    )
    assert not verifier.verify(
        canonical_envelope=b'{"a":2}',
        signature_base64url=SIGNATURE,
        public_key_sec1=P256_G,
    )
