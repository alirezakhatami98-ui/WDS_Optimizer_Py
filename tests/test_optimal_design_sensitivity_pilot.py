import importlib.util
from pathlib import Path

from wds_optimizer.experiments.optimal_design_sensitivity.schema import RunStage


PILOT_PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "run_optimal_design_sensitivity_pilot.py"
)
SPEC = importlib.util.spec_from_file_location("pilot_runner", PILOT_PATH)
pilot = importlib.util.module_from_spec(SPEC)
assert SPEC is not None and SPEC.loader is not None
SPEC.loader.exec_module(pilot)


def test_pilot_declares_full_matched_seed_matrix_and_stage_budget():
    seeds = tuple(range(100, 110))
    keys = pilot._expected_keys("pilot_test", seeds)

    assert len(keys) == 280
    assert len(set(keys)) == 280
    assert sum("/" + RunStage.BASELINE_OPTIMIZATION.value + "/" in key for key in keys) == 20
    assert sum("/" + RunStage.FIXED_DESIGN.value + "/" in key for key in keys) == 140
    assert sum("/" + RunStage.REOPTIMIZATION.value + "/" in key for key in keys) == 120


def test_pilot_freezes_network_specific_sade_budgets():
    config = pilot._configuration()

    assert config["network_configuration"]["hanoi"]["population_size"] == 200
    assert config["network_configuration"]["hanoi"]["max_generations"] == 500
    assert config["network_configuration"]["twoloop"]["population_size"] == 100
    assert config["network_configuration"]["twoloop"]["max_generations"] == 300
    assert config["pilot_seed_count"] == 10
    assert config["total_seed_schedule_count"] == 30
    assert config["backend"] == "fast_epanet_strict"
    assert config["restart_enabled"] is False
    assert config["parallel_enabled"] is False
