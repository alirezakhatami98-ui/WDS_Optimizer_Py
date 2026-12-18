from __future__ import annotations

import sqlite3
import threading
import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox import service_state_store as state_store_module
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    ConcurrentStateChange,
    IdempotencyConflict,
    NativeObservation,
    RecoveryDecision,
    ResourceOperationKind,
    ResourceOperationPhase,
    RunState,
    SQLiteServiceStateStore,
    ServiceStateStoreError,
    ServiceStateStoreSchemaError,
    TransitionReason,
    plan_restart_recovery,
)


CONNECTION_ID = "2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01"
IDEMPOTENCY_KEY = "7b5c6d8e-0f21-4a32-9b43-5c6d7e8f9012"
NOW = "2026-12-14T19:00:00Z"


def create_request(
    *, digest="a" * 64, key=IDEMPOTENCY_KEY, sequence=1,
    connection_id=CONNECTION_ID,
):
    return {
        "protocol_version": 1,
        "connection_id": connection_id,
        "sequence": sequence,
        "request_id": str(uuid.uuid4()),
        "operation": "CreateRun",
        "run_id": None,
        "payload": {
            "requested_profile": "standard-v1",
            "plugin_snapshot_sha256": digest,
            "idempotency_key": key,
        },
    }


def make_store(tmp_path, name="service-state.sqlite3"):
    return SQLiteServiceStateStore(tmp_path / name)


def reserve(store, *, request=None, owner="host-install-01"):
    return store.reserve_create_run(request or create_request(), owner, now_utc=NOW)


def test_create_reservation_and_idempotency_survive_store_reopen(tmp_path):
    store = make_store(tmp_path)
    created, first = reserve(store)
    assert created is True
    assert first.state is RunState.REQUESTED
    assert first.state_version == 0
    assert first.expires_at_utc is None
    assert first.recovery_required is True

    reopened = SQLiteServiceStateStore(store.database_path)
    created_again, second = reserve(
        reopened,
        request=create_request(
            sequence=1,
            connection_id="6c7d8e9f-1021-4a32-8b43-5c6d7e8f9012",
        ),
    )
    assert created_again is False
    assert second.run_id == first.run_id
    assert second.state is RunState.REQUESTED


def test_same_idempotency_key_with_changed_payload_is_rejected(tmp_path):
    store = make_store(tmp_path)
    reserve(store)
    with pytest.raises(IdempotencyConflict):
        reserve(store, request=create_request(digest="b" * 64, sequence=2))


def test_idempotency_key_is_bound_to_the_owner_reference(tmp_path):
    store = make_store(tmp_path)
    reserve(store, owner="host-install-01")
    with pytest.raises(IdempotencyConflict):
        reserve(store, owner="host-install-02")


def test_concurrent_same_key_reservation_creates_exactly_one_run(tmp_path):
    first_store = make_store(tmp_path)
    second_store = SQLiteServiceStateStore(first_store.database_path)
    barrier = threading.Barrier(2)
    results = []
    failures = []

    def worker(store):
        try:
            barrier.wait(timeout=5)
            results.append(reserve(store))
        except Exception as exc:  # captured for assertion in the main thread
            failures.append(exc)

    threads = [
        threading.Thread(target=worker, args=(first_store,)),
        threading.Thread(target=worker, args=(second_store,)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not failures
    assert all(not thread.is_alive() for thread in threads)
    assert len(results) == 2
    assert sum(created for created, _ in results) == 1
    assert len({record.run_id for _, record in results}) == 1


@pytest.mark.parametrize("reject_table", ["idempotency", "transition_journal"])
def test_run_reservation_rolls_back_all_rows_when_any_insert_fails(
    tmp_path, reject_table,
):
    store = make_store(tmp_path)
    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute(f"""
            CREATE TRIGGER reject_reservation_insert
            BEFORE INSERT ON {reject_table}
            BEGIN
                SELECT RAISE(ABORT, 'injected transaction failure');
            END
        """)
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(ServiceStateStoreError):
        reserve(store)

    connection = sqlite3.connect(store.database_path)
    try:
        assert connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM idempotency").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM transition_journal").fetchone()[0] == 0
    finally:
        connection.close()


def test_reservation_retry_recovers_when_response_is_lost_after_commit(
    tmp_path, monkeypatch,
):
    store = make_store(tmp_path)
    original_exit = state_store_module._Transaction.__exit__
    failure = {"armed": True}

    class LostResponseAfterCommit(RuntimeError):
        pass

    def commit_then_lose_response(transaction, exc_type, exc, traceback):
        result = original_exit(transaction, exc_type, exc, traceback)
        if exc_type is None and failure["armed"]:
            failure["armed"] = False
            raise LostResponseAfterCommit("simulated response loss after durable commit")
        return result

    monkeypatch.setattr(
        state_store_module._Transaction, "__exit__", commit_then_lose_response,
    )

    with pytest.raises(LostResponseAfterCommit, match="response loss"):
        reserve(store)

    reopened = SQLiteServiceStateStore(store.database_path)
    created_again, recovered = reserve(
        reopened,
        request=create_request(
            sequence=1,
            connection_id="6c7d8e9f-1021-4a32-8b43-5c6d7e8f9012",
        ),
    )

    assert created_again is False
    assert recovered.state is RunState.REQUESTED
    assert recovered.state_version == 0
    assert recovered.expires_at_utc is None
    assert recovered.recovery_required is True
    assert reopened.get_run(recovered.run_id) == recovered

    connection = sqlite3.connect(reopened.database_path)
    try:
        assert connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM idempotency").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM transition_journal").fetchone()[0] == 1
    finally:
        connection.close()


def test_reservation_retry_recovers_when_commit_reports_error_after_commit(
    tmp_path, monkeypatch,
):
    store = make_store(tmp_path)
    original_connect = store._connect
    failure = {"armed": True}

    class CommitErrorAfterDurableCommit:
        """Connection proxy that injects an error after the real commit returns."""

        def __init__(self, connection):
            self._connection = connection

        def commit(self):
            self._connection.commit()
            if failure["armed"]:
                failure["armed"] = False
                raise sqlite3.OperationalError(
                    "injected COMMIT error after underlying commit returned"
                )

        def rollback(self):
            return self._connection.rollback()

        def close(self):
            return self._connection.close()

        def __getattr__(self, name):
            return getattr(self._connection, name)

    monkeypatch.setattr(
        store, "_connect",
        lambda: CommitErrorAfterDurableCommit(original_connect()),
    )

    with pytest.raises(ServiceStateStoreError, match="Atomic state-store transaction failed"):
        reserve(store)

    reopened = SQLiteServiceStateStore(store.database_path)
    created_again, recovered = reserve(
        reopened,
        request=create_request(
            sequence=1,
            connection_id="6c7d8e9f-1021-4a32-8b43-5c6d7e8f9012",
        ),
    )

    assert created_again is False
    assert recovered.state is RunState.REQUESTED
    assert recovered.state_version == 0
    assert recovered.expires_at_utc is None
    assert recovered.recovery_required is True
    assert reopened.get_run(recovered.run_id) == recovered

    connection = sqlite3.connect(reopened.database_path)
    try:
        assert connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM idempotency").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM transition_journal").fetchone()[0] == 1
    finally:
        connection.close()


def test_state_transition_uses_compare_and_swap_and_journals_atomically(tmp_path):
    store = make_store(tmp_path)
    _, run = reserve(store)
    provisioning = store.transition_run(
        run.run_id,
        expected_state=RunState.REQUESTED,
        expected_version=0,
        target_state=RunState.PROVISIONING,
        reason=TransitionReason.PROVISIONING_STARTED,
        now_utc=NOW,
    )
    assert provisioning.state is RunState.PROVISIONING
    assert provisioning.state_version == 1

    with pytest.raises(ConcurrentStateChange):
        store.transition_run(
            run.run_id,
            expected_state=RunState.REQUESTED,
            expected_version=0,
            target_state=RunState.PROVISIONING,
            reason=TransitionReason.PROVISIONING_STARTED,
            now_utc=NOW,
        )

    history = store.transition_history(run.run_id)
    assert len(history) == 2
    assert history[-1]["from_state"] == "REQUESTED"
    assert history[-1]["to_state"] == "PROVISIONING"
    assert history[-1]["from_version"] == 0
    assert history[-1]["to_version"] == 1


def test_forbidden_transition_and_unregistered_failure_code_are_rejected(tmp_path):
    store = make_store(tmp_path)
    _, run = reserve(store)
    with pytest.raises(ServiceStateStoreError, match="Forbidden"):
        store.transition_run(
            run.run_id,
            expected_state=RunState.REQUESTED,
            expected_version=0,
            target_state=RunState.RUNNING,
            reason=TransitionReason.START_CONFIRMED,
        )
    with pytest.raises(ServiceStateStoreError, match="registered failure"):
        store.transition_run(
            run.run_id,
            expected_state=RunState.REQUESTED,
            expected_version=0,
            target_state=RunState.FAILED,
            reason=TransitionReason.FAILURE_RECORDED,
            failure_code="ARBITRARY_FAILURE",
        )


def test_failed_transition_requires_registered_code_and_retains_recovery_flag(tmp_path):
    store = make_store(tmp_path)
    _, run = reserve(store)
    failed = store.transition_run(
        run.run_id,
        expected_state=RunState.REQUESTED,
        expected_version=0,
        target_state=RunState.FAILED,
        reason=TransitionReason.FAILURE_RECORDED,
        failure_code="PROVISIONING_FAILED",
        now_utc=NOW,
    )
    assert failed.state is RunState.FAILED
    assert failed.failure_code == "PROVISIONING_FAILED"
    assert failed.recovery_required is True


def test_resource_operation_intent_survives_reopen_as_recovery_candidate(tmp_path):
    store = make_store(tmp_path)
    _, run = reserve(store)
    operation = store.begin_resource_operation(
        run.run_id, ResourceOperationKind.CREATE_WORKSPACE,
        "workspace-opaque-01", now_utc=NOW,
    )

    reopened = SQLiteServiceStateStore(store.database_path)
    operations = reopened.list_resource_operations(run.run_id)
    assert len(operations) == 1
    assert operations[0].operation_id == operation.operation_id
    assert operations[0].phase is ResourceOperationPhase.INTENT_RECORDED
    assert [item.run_id for item in reopened.list_recovery_candidates()] == [run.run_id]



@pytest.mark.parametrize("correlation_id", ["", 0, False, "contains space"])
def test_explicit_invalid_correlation_id_is_rejected_not_replaced(tmp_path, correlation_id):
    store = make_store(tmp_path)
    _, run = reserve(store)

    with pytest.raises(ServiceStateStoreError, match="correlation_id"):
        store.begin_resource_operation(
            run.run_id, ResourceOperationKind.CREATE_WORKSPACE,
            "workspace-correlation-invalid", now_utc=NOW,
            correlation_id=correlation_id,
        )


def test_omitted_correlation_id_is_generated_and_persisted(tmp_path):
    store = make_store(tmp_path)
    _, run = reserve(store)

    operation = store.begin_resource_operation(
        run.run_id, ResourceOperationKind.CREATE_WORKSPACE,
        "workspace-correlation-generated", now_utc=NOW,
    )

    assert operation.correlation_id
    assert store.list_resource_operations(run.run_id)[0].correlation_id == operation.correlation_id


def test_resource_operation_phase_guard_rejects_skipped_confirmation(tmp_path):
    store = make_store(tmp_path)
    _, run = reserve(store)
    operation = store.begin_resource_operation(
        run.run_id, ResourceOperationKind.CREATE_PROFILE,
        "profile-opaque-01", now_utc=NOW,
    )
    with pytest.raises(ServiceStateStoreError, match="Forbidden"):
        store.advance_resource_operation(
            operation.operation_id,
            expected_phase=ResourceOperationPhase.INTENT_RECORDED,
            target_phase=ResourceOperationPhase.CONFIRMED,
            now_utc=NOW,
        )


def test_resource_operation_requires_intent_then_confirmation_then_release(tmp_path):
    store = make_store(tmp_path)
    _, run = reserve(store)
    operation = store.begin_resource_operation(
        run.run_id, ResourceOperationKind.CREATE_WORKSPACE,
        "workspace-opaque-02", now_utc=NOW,
    )
    applied = store.advance_resource_operation(
        operation.operation_id,
        expected_phase=ResourceOperationPhase.INTENT_RECORDED,
        target_phase=ResourceOperationPhase.APPLIED_UNCONFIRMED,
        now_utc=NOW,
    )
    confirmed = store.advance_resource_operation(
        operation.operation_id,
        expected_phase=ResourceOperationPhase.APPLIED_UNCONFIRMED,
        target_phase=ResourceOperationPhase.CONFIRMED,
        now_utc=NOW,
    )
    release_intent = store.advance_resource_operation(
        operation.operation_id,
        expected_phase=ResourceOperationPhase.CONFIRMED,
        target_phase=ResourceOperationPhase.RELEASE_INTENT_RECORDED,
        now_utc=NOW,
    )
    released = store.advance_resource_operation(
        operation.operation_id,
        expected_phase=ResourceOperationPhase.RELEASE_INTENT_RECORDED,
        target_phase=ResourceOperationPhase.RELEASED_CONFIRMED,
        now_utc=NOW,
    )
    assert applied.attempt_count == 2
    assert confirmed.phase is ResourceOperationPhase.CONFIRMED
    assert release_intent.phase is ResourceOperationPhase.RELEASE_INTENT_RECORDED
    assert released.phase is ResourceOperationPhase.RELEASED_CONFIRMED


def test_run_cannot_be_marked_released_while_resource_journal_is_pending(tmp_path):
    store = make_store(tmp_path)
    _, run = reserve(store)
    operation = store.begin_resource_operation(
        run.run_id, ResourceOperationKind.CREATE_WORKSPACE,
        "workspace-opaque-03", now_utc=NOW,
    )
    store.transition_run(
        run.run_id, expected_state=RunState.REQUESTED, expected_version=0,
        target_state=RunState.PROVISIONING,
        reason=TransitionReason.PROVISIONING_STARTED, now_utc=NOW,
    )
    store.transition_run(
        run.run_id, expected_state=RunState.PROVISIONING, expected_version=1,
        target_state=RunState.FAILED,
        reason=TransitionReason.FAILURE_RECORDED,
        failure_code="PROVISIONING_FAILED", now_utc=NOW,
    )
    with pytest.raises(ServiceStateStoreError, match="resource operations"):
        store.mark_failed_cleanup_complete(run.run_id, now_utc=NOW)
    assert store.get_run(run.run_id).state is RunState.FAILED
    assert operation.phase is ResourceOperationPhase.INTENT_RECORDED


def test_released_run_is_not_recovery_candidate_after_all_resources_confirmed(tmp_path):
    store = make_store(tmp_path)
    _, run = reserve(store)
    operation = store.begin_resource_operation(
        run.run_id, ResourceOperationKind.CREATE_IPC,
        "ipc-opaque-01", now_utc=NOW,
    )
    for expected, target in (
        (ResourceOperationPhase.INTENT_RECORDED, ResourceOperationPhase.APPLIED_UNCONFIRMED),
        (ResourceOperationPhase.APPLIED_UNCONFIRMED, ResourceOperationPhase.CONFIRMED),
        (ResourceOperationPhase.CONFIRMED, ResourceOperationPhase.RELEASE_INTENT_RECORDED),
        (ResourceOperationPhase.RELEASE_INTENT_RECORDED, ResourceOperationPhase.RELEASED_CONFIRMED),
    ):
        store.advance_resource_operation(
            operation.operation_id, expected_phase=expected,
            target_phase=target, now_utc=NOW,
        )
    store.transition_run(
        run.run_id, expected_state=RunState.REQUESTED, expected_version=0,
        target_state=RunState.PROVISIONING,
        reason=TransitionReason.PROVISIONING_STARTED, now_utc=NOW,
    )
    store.transition_run(
        run.run_id, expected_state=RunState.PROVISIONING, expected_version=1,
        target_state=RunState.FAILED,
        reason=TransitionReason.FAILURE_RECORDED,
        failure_code="PROVISIONING_FAILED", now_utc=NOW,
    )
    failed_cleanup = store.mark_failed_cleanup_complete(run.run_id, now_utc=NOW)
    assert failed_cleanup.state is RunState.FAILED
    assert failed_cleanup.recovery_required is False
    assert store.list_recovery_candidates() == ()


@pytest.mark.parametrize(
    "observation,expected",
    [
        (NativeObservation.OWNED_ACTIVE, RecoveryDecision.PRESERVE_ACTIVE),
        (NativeObservation.OWNED_INACTIVE, RecoveryDecision.PRESERVE_FOR_CLEANUP),
        (NativeObservation.ABSENT_CONFIRMED, RecoveryDecision.REQUIRES_RECONCILIATION),
        (NativeObservation.AMBIGUOUS, RecoveryDecision.QUARANTINE),
        (NativeObservation.STORE_CONFLICT, RecoveryDecision.QUARANTINE),
    ],
)
def test_restart_recovery_never_authorizes_release(observation, expected):
    plan = plan_restart_recovery(
        RunState.RUNNING,
        [("workspace-opaque-04", ResourceOperationPhase.CONFIRMED)],
        {"workspace-opaque-04": observation},
    )
    assert plan.decision is expected
    assert plan.reasons


def test_restart_recovery_quarantines_missing_observation(tmp_path):
    plan = plan_restart_recovery(
        RunState.PROVISIONING,
        [("workspace-opaque-05", ResourceOperationPhase.INTENT_RECORDED)],
        {},
    )
    assert plan.decision is RecoveryDecision.QUARANTINE


def test_restart_recovery_reports_no_pending_journal_work_only_for_released_run():
    plan = plan_restart_recovery(
        RunState.RELEASED,
        [("workspace-opaque-06", ResourceOperationPhase.RELEASED_CONFIRMED)],
        {},
    )
    assert plan.decision is RecoveryDecision.NO_PENDING_JOURNAL_WORK


def test_nonterminal_run_without_resource_evidence_is_quarantined():
    plan = plan_restart_recovery(RunState.RUNNING, [], {})
    assert plan.decision is RecoveryDecision.QUARANTINE


def test_unknown_database_schema_is_rejected_without_reinitializing(tmp_path):
    path = tmp_path / "future.sqlite3"
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA user_version = 999")
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(ServiceStateStoreSchemaError):
        SQLiteServiceStateStore(path)
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 999
    finally:
        connection.close()


def test_v2_store_rejects_full_service_v3_database_without_schema_mutation(tmp_path):
    path = tmp_path / "full-service-v3.sqlite3"
    SQLiteProductionActionSchemaV3(path)

    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
        connection.execute(
            """INSERT INTO store_metadata
               (singleton_id, service_instance_id, created_at_utc)
               VALUES (1, 'service-v3-rejection-test', '2026-12-19T00:00:00Z')"""
        )
        connection.commit()
        before_schema = connection.execute(
            """SELECT type, name, tbl_name, sql FROM sqlite_master
               ORDER BY type, name"""
        ).fetchall()
        before_metadata = connection.execute(
            "SELECT * FROM store_metadata ORDER BY singleton_id"
        ).fetchall()
    finally:
        connection.close()

    with pytest.raises(
        ServiceStateStoreSchemaError,
        match="Unsupported Service state database schema",
    ):
        SQLiteServiceStateStore(path)

    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
        assert connection.execute(
            """SELECT type, name, tbl_name, sql FROM sqlite_master
               ORDER BY type, name"""
        ).fetchall() == before_schema
        assert connection.execute(
            "SELECT * FROM store_metadata ORDER BY singleton_id"
        ).fetchall() == before_metadata
    finally:
        connection.close()


def test_corrupt_database_is_not_replaced_with_an_empty_store(tmp_path):
    path = tmp_path / "corrupt.sqlite3"
    path.write_bytes(b"not a sqlite database")
    with pytest.raises(ServiceStateStoreError):
        SQLiteServiceStateStore(path)
    assert path.read_bytes() == b"not a sqlite database"


def test_database_parent_must_already_exist_and_memory_database_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="parent directory"):
        SQLiteServiceStateStore(tmp_path / "missing" / "state.sqlite3")
    with pytest.raises(ValueError, match="file-backed"):
        SQLiteServiceStateStore(":memory:")


def test_invalid_owner_and_resource_keys_are_rejected(tmp_path):
    store = make_store(tmp_path)
    with pytest.raises(ServiceStateStoreError):
        reserve(store, owner="C:/Users/host")
    _, run = reserve(store, request=create_request(key=str(uuid.uuid4()), sequence=2))
    with pytest.raises(ServiceStateStoreError):
        store.begin_resource_operation(
            run.run_id, ResourceOperationKind.CREATE_WORKSPACE,
            "../outside", now_utc=NOW,
        )



def test_failed_cleanup_completion_prevents_new_resource_operations(tmp_path):
    store = make_store(tmp_path)
    _, run = reserve(store)
    failed = store.transition_run(
        run.run_id, expected_state=RunState.REQUESTED, expected_version=0,
        target_state=RunState.FAILED,
        reason=TransitionReason.FAILURE_RECORDED,
        failure_code="PROVISIONING_FAILED", now_utc=NOW,
    )
    assert failed.recovery_required is True
    completed = store.mark_failed_cleanup_complete(run.run_id, now_utc=NOW)
    assert completed.recovery_required is False
    with pytest.raises(ServiceStateStoreError, match="already complete"):
        store.begin_resource_operation(
            run.run_id, ResourceOperationKind.CREATE_WORKSPACE,
            "workspace-after-cleanup", now_utc=NOW,
        )


def test_released_transition_requires_all_resource_operations_confirmed(tmp_path):
    store = make_store(tmp_path)
    _, run = reserve(store)
    store.begin_resource_operation(
        run.run_id, ResourceOperationKind.CREATE_IPC,
        "ipc-unreleased", now_utc=NOW,
    )
    store.transition_run(
        run.run_id, expected_state=RunState.REQUESTED, expected_version=0,
        target_state=RunState.PROVISIONING,
        reason=TransitionReason.PROVISIONING_STARTED, now_utc=NOW,
    )
    store.transition_run(
        run.run_id, expected_state=RunState.PROVISIONING, expected_version=1,
        target_state=RunState.PREPARED,
        reason=TransitionReason.PROVISIONING_CONFIRMED, now_utc=NOW,
    )
    store.transition_run(
        run.run_id, expected_state=RunState.PREPARED, expected_version=2,
        target_state=RunState.TERMINATING,
        reason=TransitionReason.CANCEL_REQUESTED, now_utc=NOW,
    )
    store.transition_run(
        run.run_id, expected_state=RunState.TERMINATING, expected_version=3,
        target_state=RunState.CLEANUP_PENDING,
        reason=TransitionReason.TERMINATION_CONFIRMED, now_utc=NOW,
    )
    with pytest.raises(ServiceStateStoreError, match="resource operations"):
        store.transition_run(
            run.run_id, expected_state=RunState.CLEANUP_PENDING, expected_version=4,
            target_state=RunState.RELEASED,
            reason=TransitionReason.CLEANUP_CONFIRMED, now_utc=NOW,
        )



def test_reopen_rejects_broken_transition_journal_version_chain(tmp_path):
    store = make_store(tmp_path)
    _, run = reserve(store)
    store.transition_run(
        run.run_id, expected_state=RunState.REQUESTED, expected_version=0,
        target_state=RunState.PROVISIONING,
        reason=TransitionReason.PROVISIONING_STARTED, now_utc=NOW,
    )

    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute(
            "UPDATE transition_journal SET to_version=7 WHERE run_id=? AND to_version=1",
            (run.run_id,),
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(ServiceStateStoreSchemaError, match="nonsequential version"):
        SQLiteServiceStateStore(store.database_path)


def test_reopen_rejects_run_record_that_disagrees_with_final_transition(tmp_path):
    store = make_store(tmp_path)
    _, run = reserve(store)
    store.transition_run(
        run.run_id, expected_state=RunState.REQUESTED, expected_version=0,
        target_state=RunState.PROVISIONING,
        reason=TransitionReason.PROVISIONING_STARTED, now_utc=NOW,
    )

    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute(
            "UPDATE runs SET state_version=9 WHERE run_id=?", (run.run_id,)
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(ServiceStateStoreSchemaError, match="final transition-journal entry"):
        SQLiteServiceStateStore(store.database_path)


def test_reopen_rejects_unregistered_resource_operation_phase(tmp_path):
    store = make_store(tmp_path)
    _, run = reserve(store)
    operation = store.begin_resource_operation(
        run.run_id, ResourceOperationKind.CREATE_WORKSPACE,
        "workspace-audit-01", now_utc=NOW,
    )

    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute(
            "UPDATE resource_operations SET phase='UNREGISTERED' WHERE operation_id=?",
            (operation.operation_id,),
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(ServiceStateStoreSchemaError, match="Resource-operation journal"):
        SQLiteServiceStateStore(store.database_path)
