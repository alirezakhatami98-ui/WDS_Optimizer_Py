"""Evidence-level classification; it does not manufacture native proof."""
from __future__ import annotations

from enum import Enum


class SecurityEvidenceLevel(str, Enum):
    DESIGN_ONLY = "design-only"
    PYTHON_UNIT_TESTED = "python-unit-tested"
    MOCKED_NATIVE_INTERFACE = "mocked-native-interface"
    NON_PRIVILEGED_NATIVE_VERIFIED = "non-privileged-native-verified"
    PRIVILEGED_NATIVE_VERIFIED = "privileged-native-verified"
    PRODUCTION_DEPLOYMENT_VERIFIED = "production-deployment-verified"


def native_claim(level: SecurityEvidenceLevel) -> bool:
    return level in {
        SecurityEvidenceLevel.NON_PRIVILEGED_NATIVE_VERIFIED,
        SecurityEvidenceLevel.PRIVILEGED_NATIVE_VERIFIED,
        SecurityEvidenceLevel.PRODUCTION_DEPLOYMENT_VERIFIED,
    }
