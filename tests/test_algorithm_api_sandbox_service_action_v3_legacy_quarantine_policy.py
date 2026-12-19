import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_policy import (
    LegacyQuarantinePolicyError,
    POLICY_VERSION,
    QUARANTINE_REASON_UNSEQUENCED_V2_HISTORY,
    build_legacy_quarantine_obligations,
    legacy_kind_resource_mapping,
    validate_policy_v1_registry,
)
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    ResourceOperationKind,
    ResourceOperationPhase,
    resource_type_value_for_kind,
)


PHASES = tuple(ResourceOperationPhase)
EXPECTED = {
    "WORKER_PROCESS": {
        "HISTORICAL_INTERPRETATION": False,
        "RESOURCE_IDENTITY": True,
        "CURRENT_RESOURCE_STATE": True,
        "CLEANUP_OR_ABSENCE": True,
    },
    "JOB_OBJECT": {
        "HISTORICAL_INTERPRETATION": False,
        "RESOURCE_IDENTITY": True,
        "CURRENT_RESOURCE_STATE": True,
        "CLEANUP_OR_ABSENCE": True,
    },
    "IPC_ENDPOINT": {
        "HISTORICAL_INTERPRETATION": False,
        "RESOURCE_IDENTITY": True,
        "CURRENT_RESOURCE_STATE": True,
        "CLEANUP_OR_ABSENCE": True,
    },
    "APPCONTAINER_PROFILE": {
        "HISTORICAL_INTERPRETATION": False,
        "RESOURCE_IDENTITY": True,
        "CURRENT_RESOURCE_STATE": True,
        "CLEANUP_OR_ABSENCE": True,
    },
    "WORKSPACE": {
        "HISTORICAL_INTERPRETATION": False,
        "RESOURCE_IDENTITY": True,
        "CURRENT_RESOURCE_STATE": True,
        "CLEANUP_OR_ABSENCE": True,
    },
    "STORAGE_POLICY": {
        "HISTORICAL_INTERPRETATION": False,
        "RESOURCE_IDENTITY": True,
        "POLICY_EFFECTIVENESS": True,
    },
    "SERVICE_IDENTITY": {
        "HISTORICAL_INTERPRETATION": False,
        "RESOURCE_IDENTITY": True,
        "AUTHORIZATION_EFFECTIVENESS": True,
    },
}


def _build(kind, phase=ResourceOperationPhase.INTENT_RECORDED, **overrides):
    resource_type = resource_type_value_for_kind(kind)
    arguments = {
        "operation_id": "operation-001",
        "run_id": "run-001",
        "operation_kind": kind,
        "resource_type": resource_type,
        "resource_key": "legacy:opaque/resource-key",
        "quarantine_reason_code": QUARANTINE_REASON_UNSEQUENCED_V2_HISTORY,
        "legacy_phase": phase,
    }
    arguments.update(overrides)
    return build_legacy_quarantine_obligations(**arguments)


def test_policy_v1_covers_every_registered_legacy_kind_exactly_once():
    mapping = legacy_kind_resource_mapping()
    assert set(mapping) == {kind.value for kind in ResourceOperationKind}
    assert dict(mapping) == {
        kind.value: resource_type_value_for_kind(kind)
        for kind in ResourceOperationKind
    }
    validate_policy_v1_registry()


@pytest.mark.parametrize(
    "kind",
    tuple(ResourceOperationKind),
    ids=lambda item: item.value,
)
@pytest.mark.parametrize("phase", PHASES, ids=lambda item: item.value)
def test_all_72_kind_phase_combinations_materialize_phase_independent_policy(kind, phase):
    obligations = _build(kind, phase)
    resource_type = resource_type_value_for_kind(kind)
    expected = EXPECTED[resource_type]
    assert {item.obligation_kind: item.blocks_lifecycle for item in obligations} == expected
    assert all(item.policy_version == POLICY_VERSION for item in obligations)
    assert all(item.resource_type == resource_type for item in obligations)
    assert all(item.operation_id == "operation-001" for item in obligations)
    assert all(item.run_id == "run-001" for item in obligations)


@pytest.mark.parametrize("kind", tuple(ResourceOperationKind), ids=lambda item: item.value)
def test_phase_does_not_change_deterministic_obligation_identity(kind):
    first = _build(kind, ResourceOperationPhase.INTENT_RECORDED)
    for phase in PHASES:
        assert _build(kind, phase) == first


def test_resource_key_is_preserved_exactly_and_participates_in_identity():
    exact_key = "  Opaque/Legacy-Key  "
    first = _build(
        ResourceOperationKind.CREATE_WORKSPACE,
        resource_key=exact_key,
    )
    second = _build(
        ResourceOperationKind.CREATE_WORKSPACE,
        resource_key=exact_key + "x",
    )
    assert all(item.resource_key == exact_key for item in first)
    assert {item.obligation_id for item in first}.isdisjoint(
        {item.obligation_id for item in second}
    )


def test_deterministic_ids_are_stable_and_distinct_per_obligation():
    first = _build(ResourceOperationKind.CREATE_WORKER)
    second = _build(ResourceOperationKind.CREATE_WORKER)
    assert first == second
    assert len({item.obligation_id for item in first}) == len(first)
    assert all(len(item.obligation_id) == 36 for item in first)


@pytest.mark.parametrize(
    "arguments",
    [
        {"resource_type": "APPCONTAINER_SID"},
        {"resource_type": "UNKNOWN_RESOURCE"},
        {"quarantine_reason_code": "UNKNOWN_REASON"},
        {"operation_kind": "UNKNOWN_KIND"},
        {"resource_type": "IPC_ENDPOINT"},
        {"legacy_phase": "UNKNOWN_PHASE"},
        {"operation_id": ""},
        {"run_id": "run with spaces"},
        {"resource_key": ""},
        {"resource_key": "bad\x00key"},
        {"resource_key": "x" * 1025},
    ],
)
def test_policy_rejects_unsupported_or_malformed_archive_bindings(arguments):
    with pytest.raises(LegacyQuarantinePolicyError):
        _build(ResourceOperationKind.CREATE_WORKSPACE, **arguments)


def test_storage_policy_and_service_identity_have_distinct_non_v3_obligations():
    storage = _build(ResourceOperationKind.APPLY_STORAGE_POLICY)
    identity = _build(ResourceOperationKind.RELEASE_IDENTITY)
    assert "POLICY_EFFECTIVENESS" in {item.obligation_kind for item in storage}
    assert "AUTHORIZATION_EFFECTIVENESS" in {item.obligation_kind for item in identity}
    assert "CLEANUP_OR_ABSENCE" not in {item.obligation_kind for item in storage}
    assert "CLEANUP_OR_ABSENCE" not in {item.obligation_kind for item in identity}


def test_only_historical_interpretation_is_non_gating():
    for kind in ResourceOperationKind:
        obligations = _build(kind)
        assert [
            item.obligation_kind for item in obligations if not item.blocks_lifecycle
        ] == ["HISTORICAL_INTERPRETATION"]
