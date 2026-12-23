"""Tests for the Constraint Handling Manager GUI policy examples."""

from __future__ import annotations

from unittest.mock import patch

import pytest

with patch("streamlit.set_page_config"):
    from wds_optimizer.app import streamlit_app
    from wds_optimizer.app.streamlit_app import (
        _persist_constraint_policy_selection, _policy_example_prefers,
    )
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



def test_constraint_policy_dialog_persists_to_durable_session_state(monkeypatch):
    class SessionState(dict):
        pass

    state = SessionState(
        constraint_policy_input="fixed_penalty_prefers",
        constraint_policy_dialog_widget="simple_cost_only_prefers",
    )
    monkeypatch.setattr("streamlit.session_state", state)

    _persist_constraint_policy_selection()

    assert state["constraint_policy_input"] == "simple_cost_only_prefers"


def test_constraint_policy_dialog_uses_separate_ephemeral_widget_key():
    from pathlib import Path

    source = Path(streamlit_app.__file__).read_text(encoding="utf-8")
    start = source.index('@st.dialog("Constraint Handling"')
    end = source.index('@st.dialog("Sensitivity Analysis"', start)
    dialog_source = source[start:end]

    assert 'key="constraint_policy_dialog_widget"' in dialog_source
    assert "on_change=_persist_constraint_policy_selection" in dialog_source
    assert 'key="constraint_policy_input"' not in dialog_source
