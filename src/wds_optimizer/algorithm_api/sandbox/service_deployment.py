"""Fail-closed deployment/readiness policy for a future protected Service.

This does not install or inspect a Windows Service. It records which
deployment prerequisites were positively established and rejects production
Service activation unless all mandatory gates are available.
"""
from __future__ import annotations

from dataclasses import dataclass


class DeploymentReadinessError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ProtectedServiceDeploymentFacts:
    production_mode: bool
    protected_service_identity_established: bool
    protected_service_sid_established: bool
    executable_integrity_established: bool
    dependency_integrity_established: bool
    private_state_acl_established: bool
    private_journal_acl_established: bool
    native_evidence_provider_authenticated: bool
    hard_storage_enforcement_established: bool


def require_production_deployment(
    facts: ProtectedServiceDeploymentFacts,
) -> None:
    if not facts.production_mode:
        raise DeploymentReadinessError(
            "Production activation is disabled outside production mode."
        )
    failed = [
        name
        for name, value in (
            ("protected_service_identity_established",
             facts.protected_service_identity_established),
            ("protected_service_sid_established",
             facts.protected_service_sid_established),
            ("executable_integrity_established",
             facts.executable_integrity_established),
            ("dependency_integrity_established",
             facts.dependency_integrity_established),
            ("private_state_acl_established",
             facts.private_state_acl_established),
            ("private_journal_acl_established",
             facts.private_journal_acl_established),
            ("native_evidence_provider_authenticated",
             facts.native_evidence_provider_authenticated),
            ("hard_storage_enforcement_established",
             facts.hard_storage_enforcement_established),
        )
        if not value
    ]
    if failed:
        raise DeploymentReadinessError(
            "Protected production deployment prerequisites unavailable: "
            + ", ".join(failed)
        )
