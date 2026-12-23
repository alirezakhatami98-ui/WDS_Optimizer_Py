"""Tests for the Constraint Handling Manager GUI policy examples."""

from __future__ import annotations

from unittest.mock import patch

import pytest

with patch("streamlit.set_page_config"):
    from wds_optimizer.app.streamlit_app import _policy_example_prefers
from wds_optimizer.optimization.policies import CONSTRAINT_POLICIES


def test_gui_exposes_exactly_the_three_builtin_policies():
    assert set(CONSTRAINT_POLICIES) == {
        "deb_prefers",
        "fixed_penalty_prefers",
        "simple_cost_only_prefers",
    }


@pytest.mark.parametrize(
    ("policy", "expected_first"),
    [
        ("deb_prefers", True),
        ("fixed_penalty_prefers", True),
        ("simple_cost_only_prefers", False),
    ],
)
def test_feasible_design_comparison_uses_host_policy(policy, expected_first):
    # A costs more but is feasible; B is cheaper but has a nonzero violation.
    assert _policy_example_prefers(
        policy,
        cost_a=1200.0,
        violation_a=0.0,
        cost_b=900.0,
        violation_b=0.25,
    ) is expected_first


@pytest.mark.parametrize(
    ("policy", "expected_first"),
    [
        ("deb_prefers", False),              # lower violation wins
        ("fixed_penalty_prefers", True),     # lower penalized cost wins
        ("simple_cost_only_prefers", True),  # lower raw cost wins
    ],
)
def test_two_infeasible_design_comparison_uses_host_policy(
    policy, expected_first,
):
    assert _policy_example_prefers(
        policy,
        cost_a=700.0,
        violation_a=0.40,
        cost_b=950.0,
        violation_b=0.10,
    ) is expected_first


def test_example_helper_rejects_unknown_policy():
    with pytest.raises(ValueError, match="Unsupported constraint policy"):
        _policy_example_prefers(
            "unknown",
            cost_a=1.0,
            violation_a=0.0,
            cost_b=2.0,
            violation_b=0.1,
        )
