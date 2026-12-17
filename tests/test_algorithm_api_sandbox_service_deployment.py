from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.service_deployment import (
    DeploymentReadinessError,
    ProtectedServiceDeploymentFacts,
    require_production_deployment,
)


def facts(**changes) -> ProtectedServiceDeploymentFacts:
    values = dict(
        production_mode=True,
        protected_service_identity_established=True,
        protected_service_sid_established=True,
        executable_integrity_established=True,
        dependency_integrity_established=True,
        private_state_acl_established=True,
        private_journal_acl_established=True,
        native_evidence_provider_authenticated=True,
        hard_storage_enforcement_established=True,
    )
    values.update(changes)
    return ProtectedServiceDeploymentFacts(**values)


def test_protected_production_deployment_accepts_complete_facts():
    require_production_deployment(facts())


@pytest.mark.parametrize(
    ("changes", "missing"),
    [
        ({"production_mode": False}, "outside production mode"),
        ({"protected_service_sid_established": False}, "protected_service_sid_established"),
        ({"hard_storage_enforcement_established": False}, "hard_storage_enforcement_established"),
    ],
)
def test_protected_production_deployment_fails_closed(changes, missing):
    with pytest.raises(DeploymentReadinessError, match=missing):
        require_production_deployment(facts(**changes))
