import pytest

from wds_optimizer.desktop_sensitivity_job import (
    SENSITIVITY_JOB_STATE_VERSION,
    SensitivityJobLifecycle,
)


def test_job_lifecycle_starts_and_finishes():
    job = SensitivityJobLifecycle("batch-1", 4)

    assert job.snapshot() == {
        "state_version": SENSITIVITY_JOB_STATE_VERSION,
        "job_id": "batch-1",
        "status": "accepted",
        "points_done": 0,
        "total_points": 4,
        "cancel_requested": False,
        "error": "",
    }

    job.mark_running()
    assert job.status == "running"
    assert job.finish(4) == "completed"
    assert job.snapshot()["points_done"] == 4
    assert job.request_cancel() is False


def test_finish_can_resolve_a_late_cancel_after_all_points_completed():
    job = SensitivityJobLifecycle("batch-late-cancel", 2)
    job.mark_running()
    job.record_point_completed(1)
    job.record_point_completed(2)
    assert job.request_cancel() is True
    assert job.finish(2, cancelled=False) == "completed"
    assert job.snapshot()["cancel_requested"] is True


def test_running_job_cancel_is_cooperative_and_terminal_after_finish():
    job = SensitivityJobLifecycle("batch-2", 5)
    job.mark_running()

    assert job.request_cancel() is True
    assert job.status == "cancelling"
    assert job.snapshot()["cancel_requested"] is True
    assert job.request_cancel() is False

    assert job.finish(2) == "cancelled"
    snapshot = job.snapshot()
    assert snapshot["points_done"] == 2
    assert snapshot["status"] == "cancelled"
    assert snapshot["cancel_requested"] is True


def test_accepted_job_can_be_cancelled_before_worker_starts():
    job = SensitivityJobLifecycle("batch-3", 3)

    assert job.request_cancel() is True
    assert job.status == "cancelled"
    assert job.snapshot()["points_done"] == 0
    assert job.snapshot()["cancel_requested"] is True
    with pytest.raises(ValueError, match="Cannot start"):
        job.mark_running()


def test_job_progress_count_advances_monotonically():
    job = SensitivityJobLifecycle("batch-progress", 4)
    job.mark_running()
    job.record_point_completed(1)
    job.record_point_completed(2)
    assert job.snapshot()["points_done"] == 2
    with pytest.raises(ValueError, match="monotonically"):
        job.record_point_completed(2)
    with pytest.raises(ValueError, match="monotonically"):
        job.record_point_completed(1)


def test_job_failure_preserves_completed_point_count():
    job = SensitivityJobLifecycle("batch-4", 6)
    job.mark_running()
    job.fail("worker crashed", 3)

    snapshot = job.snapshot()
    assert snapshot["status"] == "failed"
    assert snapshot["points_done"] == 3
    assert snapshot["error"] == "worker crashed"
    with pytest.raises(ValueError, match="terminal"):
        job.fail("second failure", 3)


@pytest.mark.parametrize("points_done", [True, -1, 5, 1.5])
def test_finish_rejects_invalid_completed_point_count(points_done):
    job = SensitivityJobLifecycle("batch-5", 4)
    job.mark_running()
    with pytest.raises(ValueError, match="points_done"):
        job.finish(points_done)


@pytest.mark.parametrize("job_id,total_points", [
    ("", 1),
    ("bad\njob", 1),
    ("x" * 129, 1),
    ("valid", True),
    ("valid", 0),
    ("valid", 10_001),
])
def test_job_lifecycle_rejects_invalid_identity_or_point_count(job_id, total_points):
    with pytest.raises(ValueError):
        SensitivityJobLifecycle(job_id, total_points)


def test_job_lifecycle_rejects_illegal_transitions():
    job = SensitivityJobLifecycle("batch-6", 2)
    with pytest.raises(ValueError, match="Cannot finish"):
        job.finish(0)

    # A rejected transition must leave the accepted job usable.
    job.mark_running()
    with pytest.raises(ValueError, match="Cannot start"):
        job.mark_running()

    job.finish(1)
    with pytest.raises(ValueError, match="Cannot finish"):
        job.finish(2)
    with pytest.raises(ValueError, match="Cannot start"):
        job.mark_running()
