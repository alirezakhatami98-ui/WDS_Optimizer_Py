from __future__ import annotations

from wds_optimizer.algorithm_api.sandbox.security_evidence import (
    SecurityEvidenceLevel,
    native_claim,
)


def test_only_native_or_deployment_levels_may_support_native_claim():
    for level in (
        SecurityEvidenceLevel.DESIGN_ONLY,
        SecurityEvidenceLevel.PYTHON_UNIT_TESTED,
        SecurityEvidenceLevel.MOCKED_NATIVE_INTERFACE,
    ):
        assert not native_claim(level)
    for level in (
        SecurityEvidenceLevel.NON_PRIVILEGED_NATIVE_VERIFIED,
        SecurityEvidenceLevel.PRIVILEGED_NATIVE_VERIFIED,
        SecurityEvidenceLevel.PRODUCTION_DEPLOYMENT_VERIFIED,
    ):
        assert native_claim(level)
