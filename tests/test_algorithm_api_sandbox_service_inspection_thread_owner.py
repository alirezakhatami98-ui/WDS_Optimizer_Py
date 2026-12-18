from __future__ import annotations

import threading

import pytest

from wds_optimizer.algorithm_api.sandbox.service_inspection_thread_owner import (
    DedicatedInspectionThreadOwner,
    InspectionThreadOwnerError,
    InspectionThreadOwnerState,
    InspectionThreadOwnerTimeout,
)


def test_inspection_callback_runs_only_on_owner_created_thread():
    caller_thread_id = threading.get_ident()
    observed = []

    def inspect(handle, owner_thread_id):
        observed.append((handle, threading.get_ident(), owner_thread_id))
        return f"inspected:{handle}"

    owner = DedicatedInspectionThreadOwner(inspect)
    try:
        assert owner.inspect("pipe-A") == "inspected:pipe-A"
        assert owner.inspect("pipe-B") == "inspected:pipe-B"
        assert owner.owner_thread_id != caller_thread_id
        assert {actual for _, actual, _ in observed} == {owner.owner_thread_id}
        assert all(actual == declared for _, actual, declared in observed)
    finally:
        assert owner.shutdown()


def test_callback_failure_permanently_quarantines_owner():
    owner = DedicatedInspectionThreadOwner(
        lambda _handle, _thread_id: (_ for _ in ()).throw(RuntimeError("secret"))
    )
    with pytest.raises(InspectionThreadOwnerError, match="callback failed"):
        owner.inspect(object())

    assert owner.state is InspectionThreadOwnerState.QUARANTINED
    with pytest.raises(InspectionThreadOwnerError, match="terminal"):
        owner.inspect(object())
    assert owner.shutdown()


def test_timeout_quarantines_without_claiming_blocked_thread_was_killed():
    entered = threading.Event()
    release = threading.Event()

    def blocked_inspection(_handle, _thread_id):
        entered.set()
        release.wait()
        return "late-result"

    owner = DedicatedInspectionThreadOwner(blocked_inspection)
    try:
        with pytest.raises(InspectionThreadOwnerTimeout, match="deadline"):
            owner.inspect(object(), timeout=0.05)
        assert entered.is_set()
        assert owner.state is InspectionThreadOwnerState.QUARANTINED
        assert owner.thread_alive
        assert not owner.thread_exited
        with pytest.raises(InspectionThreadOwnerError, match="terminal"):
            owner.inspect(object())
    finally:
        release.set()
    assert owner._exited.wait(1.0)
    assert owner.thread_exited
    assert not owner.thread_alive


def test_shutdown_acknowledges_actual_thread_exit():
    owner = DedicatedInspectionThreadOwner(
        lambda _handle, _thread_id: "ok"
    )
    assert owner.shutdown(timeout=1.0)
    assert owner.state is InspectionThreadOwnerState.STOPPED
    assert owner.thread_exited
    assert not owner.thread_alive


def test_owner_rejects_reentrant_submission_from_its_callback():
    observed = []
    holder = {}

    def inspect(_handle, _thread_id):
        with pytest.raises(InspectionThreadOwnerError, match="Reentrant"):
            holder["owner"].inspect(object())
        observed.append(True)
        return "ok"

    owner = DedicatedInspectionThreadOwner(inspect)
    holder["owner"] = owner
    try:
        assert owner.inspect(object()) == "ok"
        assert observed == [True]
    finally:
        assert owner.shutdown()
