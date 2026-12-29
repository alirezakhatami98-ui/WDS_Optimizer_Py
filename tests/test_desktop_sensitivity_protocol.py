import pytest

from wds_optimizer.desktop_sensitivity import (
    SENSITIVITY_CONTRACT_VERSION,
    build_sensitivity_catalogue_payload,
    validate_sensitivity_plan_payload,
)


def valid_payload(**overrides):
    catalogue = build_sensitivity_catalogue_payload()
    payload = {
        "contract_version": SENSITIVITY_CONTRACT_VERSION,
        "catalogue_revision": catalogue["catalogue_revision"],
        "selected_algorithms": ["GA"],
        "n_runs": 2,
        "experiment_seed": 42,
        "rows": [{
            "row_id": "row-ns",
            "parameter": "NS",
            "algorithm": "GA",
            "values": [10, 20],
            "enabled": True,
        }],
    }
    payload.update(overrides)
    return payload


def test_sensitivity_catalogue_is_dynamic_and_versioned():
    result = build_sensitivity_catalogue_payload()

    assert result["contract_version"] == 1
    assert len(result["catalogue_revision"]) == 64
    assert {item["id"] for item in result["algorithms"]} >= {"GA", "PSO", "DE", "SADE"}
    parameters = {item["key"]: item for item in result["parameters"]}
    assert parameters["NS"]["kind"] == "int"
    assert parameters["GA.ga_pc"]["algorithm"] == "GA"
    assert parameters["NS"]["default_values"]


def test_sensitivity_plan_preflight_returns_point_and_run_estimates():
    result = validate_sensitivity_plan_payload(valid_payload())

    assert result["validated"] is True
    assert result["enabled_row_count"] == 1
    assert result["total_points"] == 2
    assert result["estimated_optimizer_runs"] == 4


def test_sensitivity_plan_rejects_stale_catalogue_revision():
    with pytest.raises(ValueError, match="catalogue has changed"):
        validate_sensitivity_plan_payload(valid_payload(catalogue_revision="0" * 64))


def test_sensitivity_plan_rejects_duplicate_parameter_rows():
    payload = valid_payload(rows=[
        {"row_id": "first", "parameter": "NS", "algorithm": "GA", "values": [10], "enabled": True},
        {"row_id": "second", "parameter": "NS", "algorithm": "GA", "values": [20], "enabled": True},
    ])
    with pytest.raises(ValueError, match="appears more than once"):
        validate_sensitivity_plan_payload(payload)


@pytest.mark.parametrize("value", [True, 10.0, "10"])
def test_integer_parameter_rejects_coerced_or_boolean_values(value):
    payload = valid_payload(rows=[{
        "row_id": "row-ns", "parameter": "NS", "algorithm": "GA",
        "values": [value], "enabled": True,
    }])
    with pytest.raises(ValueError, match="integer"):
        validate_sensitivity_plan_payload(payload)


def test_numeric_parameter_rejects_out_of_range_value():
    payload = valid_payload(rows=[{
        "row_id": "row-ns", "parameter": "NS", "algorithm": "GA",
        "values": [1000], "enabled": True,
    }])
    with pytest.raises(ValueError, match="exceeds maximum"):
        validate_sensitivity_plan_payload(payload)


def test_plan_rejects_parameter_owner_mismatch():
    payload = valid_payload(rows=[{
        "row_id": "row-ga", "parameter": "GA.ga_pc", "algorithm": "PSO",
        "values": [0.8], "enabled": True,
    }], selected_algorithms=["GA", "PSO"])
    with pytest.raises(ValueError, match="belongs to"):
        validate_sensitivity_plan_payload(payload)


def test_plan_rejects_row_algorithm_not_selected():
    payload = valid_payload(rows=[{
        "row_id": "row-ns", "parameter": "NS", "algorithm": "PSO",
        "values": [10], "enabled": True,
    }])
    with pytest.raises(ValueError, match="not selected"):
        validate_sensitivity_plan_payload(payload)


def test_plan_rejects_duplicate_row_ids():
    payload = valid_payload(rows=[
        {"row_id": "same", "parameter": "NS", "algorithm": "GA", "values": [10], "enabled": True},
        {"row_id": "same", "parameter": "MaxGen", "algorithm": "GA", "values": [20], "enabled": True},
    ])
    with pytest.raises(ValueError, match="Duplicate sensitivity row_id"):
        validate_sensitivity_plan_payload(payload)


def test_plan_rejects_all_disabled_rows():
    payload = valid_payload(rows=[{
        "row_id": "row-ns", "parameter": "NS", "algorithm": "GA",
        "values": [10], "enabled": False,
    }])
    with pytest.raises(ValueError, match="no enabled rows"):
        validate_sensitivity_plan_payload(payload)


def test_plan_rejects_unsupported_contract_version():
    with pytest.raises(ValueError, match="Unsupported sensitivity contract version"):
        validate_sensitivity_plan_payload(valid_payload(contract_version=2))


def test_plan_rejects_invalid_run_count_and_seed():
    with pytest.raises(ValueError, match="n_runs"):
        validate_sensitivity_plan_payload(valid_payload(n_runs=True))
    with pytest.raises(ValueError, match="experiment_seed"):
        validate_sensitivity_plan_payload(valid_payload(experiment_seed=-1))


def test_choice_parameter_requires_declared_choice():
    payload = valid_payload(rows=[{
        "row_id": "row-ga-selection", "parameter": "GA.ga_sel",
        "algorithm": "GA", "values": ["not-a-selection"], "enabled": True,
    }])
    with pytest.raises(ValueError, match="declared choice"):
        validate_sensitivity_plan_payload(payload)


def test_disabled_rows_do_not_contribute_to_estimates():
    payload = valid_payload(rows=[
        {"row_id": "enabled", "parameter": "NS", "algorithm": "GA", "values": [10, 20], "enabled": True},
        {"row_id": "disabled", "parameter": "MaxGen", "algorithm": "GA", "values": [50, 100], "enabled": False},
    ])
    result = validate_sensitivity_plan_payload(payload)
    assert result["enabled_row_count"] == 1
    assert result["total_points"] == 2
    assert result["estimated_optimizer_runs"] == 4


def test_n_runs_parameter_is_accounted_for_in_run_estimate():
    payload = valid_payload(rows=[{
        "row_id": "row-runs", "parameter": "n_runs", "algorithm": "GA",
        "values": [1, 3, 5], "enabled": True,
    }])
    result = validate_sensitivity_plan_payload(payload)
    assert result["total_points"] == 3
    assert result["estimated_optimizer_runs"] == 9
