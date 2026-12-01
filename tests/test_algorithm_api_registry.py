import copy

import pytest

from wds_optimizer.algorithm_api import registry as registry_module
from wds_optimizer.algorithm_api.registry import (
    AlgorithmNotFoundError,
    AlgorithmRegistry,
    AlgorithmRegistryError,
    DuplicateAlgorithmError,
)


@pytest.fixture
def valid_metadata():
    return {
        "api_version": 2,
        "short_id": "MY_ALGORITHM",
        "display_name": "My Algorithm",
        "category": "Population-based",
        "paper_faithful": False,
        "description": "An example optimization algorithm.",
        "references": ["Example reference"],
        "params": [
            {
                "key": "strategy",
                "name": "strategy",
                "display_name": "Strategy",
                "type": "choice",
                "default": "global",
                "choices": ["global", "local"],
                "description": "Search strategy.",
            }
        ],
        "constraint_policy": "deb_prefers",
        "tags": ["example", "test"],
    }


def test_register_stores_validated_metadata(valid_metadata):
    registry = AlgorithmRegistry()

    result = registry.register(valid_metadata)

    assert result is None
    assert registry.contains("MY_ALGORITHM")
    assert registry.get("MY_ALGORITHM") == valid_metadata


@pytest.mark.parametrize("field,value", [
    ("api_version", 3),
    ("short_id", "invalid-id"),
    ("constraint_policy", "unknown"),
])
def test_register_propagates_metadata_validation_errors(
    valid_metadata, field, value
):
    registry = AlgorithmRegistry()
    valid_metadata[field] = value

    with pytest.raises(ValueError):
        registry.register(valid_metadata)


def test_register_propagates_original_validator_exception(monkeypatch):
    registry = AlgorithmRegistry()
    expected = ValueError("validator failure")

    def fail(_metadata):
        raise expected

    monkeypatch.setattr(
        registry_module, "validate_algorithm_metadata", fail
    )

    with pytest.raises(ValueError) as caught:
        registry.register({})

    assert caught.value is expected


def test_register_rejects_duplicate_short_id(valid_metadata):
    registry = AlgorithmRegistry()
    registry.register(valid_metadata)

    with pytest.raises(DuplicateAlgorithmError):
        registry.register(copy.deepcopy(valid_metadata))


def test_duplicate_exception_inherits_registry_error():
    assert issubclass(DuplicateAlgorithmError, AlgorithmRegistryError)


def test_not_found_exception_inherits_registry_error():
    assert issubclass(AlgorithmNotFoundError, AlgorithmRegistryError)


def test_registry_instances_have_independent_state(valid_metadata):
    first = AlgorithmRegistry()
    second = AlgorithmRegistry()

    first.register(valid_metadata)

    assert first.contains("MY_ALGORITHM")
    assert not second.contains("MY_ALGORITHM")

    second.register(valid_metadata)
    assert second.get("MY_ALGORITHM") == first.get("MY_ALGORITHM")


def test_register_isolates_input_including_nested_mutable_values(
    valid_metadata,
):
    registry = AlgorithmRegistry()
    registry.register(valid_metadata)

    valid_metadata["references"].append("Changed reference")
    valid_metadata["params"][0]["choices"].append("changed")
    valid_metadata["tags"].append("changed")

    stored = registry.get("MY_ALGORITHM")
    assert stored["references"] == ["Example reference"]
    assert stored["params"][0]["choices"] == ["global", "local"]
    assert stored["tags"] == ["example", "test"]


def test_get_returns_metadata_for_registered_identifier(valid_metadata):
    registry = AlgorithmRegistry()
    registry.register(valid_metadata)

    assert registry.get("MY_ALGORITHM")["display_name"] == "My Algorithm"


def test_get_unknown_identifier_raises_not_found():
    with pytest.raises(AlgorithmNotFoundError):
        AlgorithmRegistry().get("MISSING")


def test_get_returns_deep_copy(valid_metadata):
    registry = AlgorithmRegistry()
    registry.register(valid_metadata)

    returned = registry.get("MY_ALGORITHM")
    returned["params"][0]["choices"].append("mutated")
    returned["references"].append("mutated")

    fresh = registry.get("MY_ALGORITHM")
    assert fresh["params"][0]["choices"] == ["global", "local"]
    assert fresh["references"] == ["Example reference"]


def test_contains_reports_presence(valid_metadata):
    registry = AlgorithmRegistry()
    assert not registry.contains("MY_ALGORITHM")

    registry.register(valid_metadata)
    assert registry.contains("MY_ALGORITHM")
    assert not registry.contains("OTHER")


def test_list_is_empty_initially():
    assert AlgorithmRegistry().list() == []


def test_list_preserves_registration_order(valid_metadata):
    registry = AlgorithmRegistry()
    first = copy.deepcopy(valid_metadata)
    second = copy.deepcopy(valid_metadata)
    third = copy.deepcopy(valid_metadata)
    first["short_id"] = "FIRST"
    second["short_id"] = "SECOND"
    third["short_id"] = "THIRD"

    registry.register(first)
    registry.register(second)
    registry.register(third)

    assert [item["short_id"] for item in registry.list()] == [
        "FIRST", "SECOND", "THIRD"
    ]


def test_list_returns_deep_copies(valid_metadata):
    registry = AlgorithmRegistry()
    registry.register(valid_metadata)

    listed = registry.list()
    listed[0]["params"][0]["choices"].append("mutated")
    listed[0]["tags"].append("mutated")

    fresh = registry.get("MY_ALGORITHM")
    assert fresh["params"][0]["choices"] == ["global", "local"]
    assert fresh["tags"] == ["example", "test"]


def test_unregister_existing_identifier_returns_true(valid_metadata):
    registry = AlgorithmRegistry()
    registry.register(valid_metadata)

    assert registry.unregister("MY_ALGORITHM") is True
    assert not registry.contains("MY_ALGORITHM")


def test_unregister_unknown_identifier_returns_false():
    assert AlgorithmRegistry().unregister("MISSING") is False


def test_unregister_then_reregister_places_entry_at_end(valid_metadata):
    registry = AlgorithmRegistry()
    first = copy.deepcopy(valid_metadata)
    second = copy.deepcopy(valid_metadata)
    first["short_id"] = "FIRST"
    second["short_id"] = "SECOND"

    registry.register(first)
    registry.register(second)
    assert registry.unregister("FIRST") is True
    registry.register(first)

    assert [item["short_id"] for item in registry.list()] == [
        "SECOND", "FIRST"
    ]


@pytest.mark.parametrize("method", ["get", "contains", "unregister"])
@pytest.mark.parametrize("short_id", [None, 1, True, [], {}])
def test_identifier_methods_reject_non_string_values(method, short_id):
    registry = AlgorithmRegistry()

    with pytest.raises(TypeError, match="short_id must be a string"):
        getattr(registry, method)(short_id)


def test_unregister_does_not_change_other_entries(valid_metadata):
    registry = AlgorithmRegistry()
    first = copy.deepcopy(valid_metadata)
    second = copy.deepcopy(valid_metadata)
    first["short_id"] = "FIRST"
    second["short_id"] = "SECOND"
    registry.register(first)
    registry.register(second)

    assert registry.unregister("FIRST") is True
    assert [item["short_id"] for item in registry.list()] == ["SECOND"]
