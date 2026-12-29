"""Regression tests for Host-authoritative sandbox progress and cost history."""

import numpy as np

from wds_optimizer.plugin_sandbox.host import _Tracker, _progress_snapshot


def _deb_like_policy(cost, violation, best_cost, best_violation):
    return (
        violation < best_violation
        or (violation == best_violation and cost < best_cost)
    )


def test_tracker_history_and_progress_follow_constraint_policy():
    tracker = _Tracker(_deb_like_policy)

    tracker.update(
        np.array([[0, 1]]),
        np.array([100.0, 90.0]),
        np.array([5.0, 4.0]),
    )
    tracker.update(
        np.array([[2]]),
        np.array([120.0]),
        np.array([3.0]),
    )

    # Policy-ranked final candidate minimizes violation, even at higher cost.
    assert tracker.best_cost == 120.0
    assert tracker.best_viol == 3.0
    # Convergence follows the same policy: lower violation outranks
    # a cheaper candidate, so the recorded cost can legitimately increase.
    assert tracker.history == [90.0, 120.0]
    assert np.array_equal(tracker.convergence(4)[:2], [90.0, 120.0])

    snapshot = _progress_snapshot(
        {"BestCost": 90.0, "Feasible": True, "Evaluations": -1},
        tracker,
    )
    assert snapshot["BestCost"] == 120.0
    assert snapshot["Feasible"] is False
    assert snapshot["Evaluations"] == 3


def test_progress_snapshot_replaces_plugin_claims_with_host_state():
    tracker = _Tracker(_deb_like_policy)
    tracker.update(
        np.array([[0]]),
        np.array([42.5]),
        np.array([1.25]),
    )

    snapshot = _progress_snapshot(
        {
            "Generation": 7,
            "BestCost": 999999.0,
            "Feasible": True,
            "Evaluations": -1,
        },
        tracker,
    )

    assert snapshot["Generation"] == 7
    assert snapshot["BestCost"] == 42.5
    assert snapshot["Feasible"] is False
    assert snapshot["Evaluations"] == 1
