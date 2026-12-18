"""Tests for process-lifetime native resource quarantine."""
from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_lifecycle import (
    quarantine_endpoint, quarantined_resources_snapshot,
)


def test_quarantine_retains_exact_objects_and_marks_endpoint_unusable():
    class Endpoint:
        pass
    endpoint = Endpoint()
    buffer = bytearray(b"still-owned")
    before = len(quarantined_resources_snapshot())
    record = quarantine_endpoint(endpoint, "pending overlapped operation", buffer, object())
    assert endpoint._quarantined is True
    assert endpoint._quarantine_reason == "pending overlapped operation"
    assert endpoint._quarantine_resources[0] is buffer
    assert record.resources[0] is endpoint
    assert record.resources[1] is buffer
    assert len(quarantined_resources_snapshot()) == before + 1



def test_quarantine_registry_blocks_frozen_slotted_endpoint_reuse():
    from dataclasses import dataclass
    from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_lifecycle import endpoint_is_quarantined

    @dataclass(frozen=True, slots=True)
    class Endpoint:
        marker: int = 1

    endpoint = Endpoint()
    quarantine_endpoint(endpoint, "immutable endpoint quarantine", object())
    assert endpoint_is_quarantined(endpoint)
