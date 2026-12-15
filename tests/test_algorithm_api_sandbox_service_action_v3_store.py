import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_persistence import ActionIntentRequest
from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind,
    ActionPhase,
    ResourceEndpoint,
    ResourceType,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_schema import SQLiteActionSchemaV3
from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import (
    ActionV3IdempotencyConflict,
    ActionV3PrerequisiteError,
    ActionV3ResourceError,
    ActionV3StoreError,
    ActionV3PhaseConflict,
    ActionV3InvalidPhaseTransition,
    SQLiteActionV3Store,
)


def endpoint(key="workspace-1", kind=ResourceType.WORKSPACE, run="run-1"):
    return ResourceEndpoint(run, key, kind)


def request(operation="op-1", key="workspace-1", kind=ActionKind.CREATE_WORKSPACE,
            primary_type=ResourceType.WORKSPACE, related=(), prerequisites=(), run="run-1"):
    return ActionIntentRequest(
        operation_id=operation,
        run_id=run,
        kind=kind,
        primary=endpoint(key, primary_type, run),
        related=related,
        correlation_id=f"corr-{operation}",
        prerequisite_operation_ids=prerequisites,
    )


def make_store(tmp_path, name="actions.sqlite3"):
    path = tmp_path / name
    SQLiteActionSchemaV3(path)
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "INSERT INTO runs(run_id, state, recovery_required) VALUES ('run-1', 'PROVISIONING', 1)"
        )
        connection.commit()
    finally:
        connection.close()
    return SQLiteActionV3Store(path), path


def set_phase(path, operation_id, phase):
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "UPDATE action_attempts SET phase=? WHERE operation_id=?",
            (phase.value, operation_id),
        )
        connection.commit()
    finally:
        connection.close()


def test_create_intent_persists_snapshot_endpoint_counter_and_initial_event(tmp_path):
    store, path = make_store(tmp_path)
    result = store.create_intent(request())

    assert result.operation_id == "op-1"
    assert result.phase is ActionPhase.INTENT_RECORDED
    assert result.phase_version == 0
    assert result.journal_order == 1
    assert result.endpoints[0].role == "PRIMARY"
    assert result.endpoints[0].sequence == 1
    assert not result.replayed

    connection = sqlite3.connect(path)
    try:
        assert connection.execute(
            "SELECT last_sequence FROM resource_sequence_counters WHERE resource_key='workspace-1'"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT from_phase, to_phase, phase_version FROM action_attempt_transitions"
        ).fetchone() == (None, "INTENT_RECORDED", 0)
    finally:
        connection.close()


def test_exact_operation_replay_returns_original_persisted_intent_without_sequence_allocation(tmp_path):
    store, path = make_store(tmp_path)
    first = store.create_intent(request())
    replay = store.create_intent(request())

    assert replay.replayed
    assert replay.semantic_digest == first.semantic_digest
    assert replay.journal_order == first.journal_order
    assert replay.endpoints == first.endpoints
    connection = sqlite3.connect(path)
    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM action_attempts"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT last_sequence FROM resource_sequence_counters"
        ).fetchone()[0] == 1
    finally:
        connection.close()


def test_reusing_operation_id_with_changed_semantics_conflicts_before_allocating(tmp_path):
    store, path = make_store(tmp_path)
    store.create_intent(request())
    with pytest.raises(ActionV3IdempotencyConflict):
        store.create_intent(request(key="different-workspace"))
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("SELECT COUNT(*) FROM action_attempts").fetchone()[0] == 1
        assert connection.execute("SELECT last_sequence FROM resource_sequence_counters").fetchone()[0] == 1
    finally:
        connection.close()


def test_new_action_on_existing_incarnation_consumes_next_sequence(tmp_path):
    store, path = make_store(tmp_path)
    store.create_intent(request())
    set_phase(path, "op-1", ActionPhase.CONFIRMED)
    # A non-Create action is permitted to target the reserved incarnation.
    result = store.create_intent(request(
        operation="op-2", kind=ActionKind.RELEASE_WORKSPACE,
        prerequisites=("op-1",)
    ))
    assert result.endpoints[0].sequence == 2


def test_non_create_action_cannot_invent_resource_incarnation(tmp_path):
    store, _ = make_store(tmp_path)
    with pytest.raises(ActionV3PrerequisiteError, match="registry prerequisite"):
        store.create_intent(request(kind=ActionKind.RELEASE_WORKSPACE))


def test_create_retry_requires_prior_no_effect_confirmation(tmp_path):
    store, _ = make_store(tmp_path)
    store.create_intent(request())
    with pytest.raises(ActionV3ResourceError, match="NO_EFFECT_CONFIRMED"):
        store.create_intent(request(operation="op-2"))


def test_create_retry_after_no_effect_uses_next_sequence_and_new_operation_id(tmp_path):
    store, path = make_store(tmp_path)
    store.create_intent(request())
    set_phase(path, "op-1", ActionPhase.NO_EFFECT_CONFIRMED)
    result = store.create_intent(request(operation="op-2"))
    assert result.endpoints[0].sequence == 2
    assert result.operation_id == "op-2"


def test_related_worker_job_endpoints_allocate_atomically_in_registry_order(tmp_path):
    store, path = make_store(tmp_path)
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            """INSERT INTO action_attempts
               (operation_id, run_id, kind, phase, phase_version, correlation_id,
                semantic_digest, semantic_payload, created_at_utc, updated_at_utc)
               VALUES ('seed-worker', 'run-1', 'CREATE_WORKER', 'CONFIRMED',
                       0, 'seed-corr', ?, '{}', 't', 't')""",
            ("a" * 64,),
        )
        connection.execute(
            """INSERT INTO resource_incarnations
               (resource_key, run_id, resource_type, created_by_operation_id, created_at_utc)
               VALUES ('worker-1', 'run-1', 'WORKER_PROCESS', 'seed-worker', 't')"""
        )
        connection.execute(
            """INSERT INTO resource_sequence_counters(run_id, resource_key, last_sequence)
               VALUES ('run-1', 'worker-1', 1)"""
        )
        connection.execute(
            """INSERT INTO action_attempt_endpoints
               (operation_id, endpoint_role, endpoint_ordinal, run_id, resource_key,
                resource_type, resource_sequence)
               VALUES ('seed-worker', 'PRIMARY', 0, 'run-1', 'worker-1', 'WORKER_PROCESS', 1)"""
        )
        connection.execute(
            """INSERT INTO action_attempts
               (operation_id, run_id, kind, phase, phase_version, correlation_id,
                semantic_digest, semantic_payload, created_at_utc, updated_at_utc)
               VALUES ('seed-job', 'run-1', 'CONFIGURE_JOB_LIMITS', 'CONFIRMED',
                       0, 'seed-corr-2', ?, '{}', 't', 't')""",
            ("b" * 64,),
        )
        connection.execute(
            """INSERT INTO resource_incarnations
               (resource_key, run_id, resource_type, created_by_operation_id, created_at_utc)
               VALUES ('job-1', 'run-1', 'JOB_OBJECT', 'seed-job', 't')"""
        )
        connection.execute(
            """INSERT INTO resource_sequence_counters(run_id, resource_key, last_sequence)
               VALUES ('run-1', 'job-1', 1)"""
        )
        connection.execute(
            """INSERT INTO action_attempt_endpoints
               (operation_id, endpoint_role, endpoint_ordinal, run_id, resource_key,
                resource_type, resource_sequence)
               VALUES ('seed-job', 'PRIMARY', 0, 'run-1', 'job-1', 'JOB_OBJECT', 1)"""
        )
        connection.commit()
    finally:
        connection.close()

    result = store.create_intent(request(
        operation="assign-1",
        key="worker-1",
        kind=ActionKind.ASSIGN_WORKER_TO_JOB,
        primary_type=ResourceType.WORKER_PROCESS,
        related=(endpoint("job-1", ResourceType.JOB_OBJECT),),
        prerequisites=("seed-worker", "seed-job"),
    ))
    assert [(item.role, item.endpoint.resource_key, item.sequence) for item in result.endpoints] == [
        ("PRIMARY", "worker-1", 2),
        ("RELATED", "job-1", 2),
    ]


def test_prerequisite_must_exist_be_confirmed_and_belong_to_same_run(tmp_path):
    store, path = make_store(tmp_path)
    store.create_intent(request())
    with pytest.raises(ActionV3PrerequisiteError, match="CONFIRMED"):
        store.create_intent(request(
            operation="op-2", kind=ActionKind.RELEASE_WORKSPACE,
            prerequisites=("op-1",),
        ))
    set_phase(path, "op-1", ActionPhase.CONFIRMED)
    result = store.create_intent(request(
        operation="op-2", kind=ActionKind.RELEASE_WORKSPACE,
        prerequisites=("op-1",),
    ))
    assert result.prerequisite_operation_ids == ("op-1",)


def test_missing_or_cross_run_prerequisite_is_rejected(tmp_path):
    store, path = make_store(tmp_path)
    with pytest.raises(ActionV3PrerequisiteError, match="does not exist"):
        store.create_intent(request(prerequisites=("missing",)))
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "INSERT INTO runs(run_id, state, recovery_required) VALUES ('run-2', 'PROVISIONING', 1)"
        )
        connection.execute(
            """INSERT INTO action_attempts
               (operation_id, run_id, kind, phase, phase_version, correlation_id,
                semantic_digest, semantic_payload, created_at_utc, updated_at_utc)
               VALUES ('foreign-op', 'run-2', 'CREATE_WORKSPACE', 'CONFIRMED',
                       0, 'foreign-corr', ?, '{}', 't', 't')""",
            ("c" * 64,),
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(ActionV3PrerequisiteError, match="same Run"):
        store.create_intent(request(prerequisites=("foreign-op",)))


def test_unresolved_legacy_quarantine_blocks_new_intents(tmp_path):
    store, path = make_store(tmp_path)
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            """INSERT INTO legacy_resource_operations_v2
               (operation_id, run_id, kind, resource_key, resource_type, correlation_id,
                phase, attempt_count, created_at_utc, updated_at_utc, result_code)
               VALUES ('legacy-op', 'run-1', 'CREATE_WORKSPACE', 'old-workspace',
                       'WORKSPACE', 'legacy-corr', 'CONFIRMED', 1, 't', 't', NULL)"""
        )
        connection.execute(
            """INSERT INTO legacy_operation_quarantine
               (operation_id, run_id, reason_code, disposition, created_at_utc)
               VALUES ('legacy-op', 'run-1', 'UNSEQUENCED_V2_HISTORY', 'UNRESOLVED', 't')"""
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(ActionV3StoreError, match="quarantine"):
        store.create_intent(request())


def test_terminal_run_rejects_new_intent(tmp_path):
    store, path = make_store(tmp_path)
    connection = sqlite3.connect(path)
    try:
        connection.execute("UPDATE runs SET state='RELEASED' WHERE run_id='run-1'")
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(ActionV3StoreError, match="terminal"):
        store.create_intent(request())


def test_failed_multi_endpoint_insert_rolls_back_all_sequences_and_intent(tmp_path):
    store, path = make_store(tmp_path)
    # Seed two existing resource incarnations.
    connection = sqlite3.connect(path)
    try:
        for op, key, kind in (
            ("seed-worker", "worker-1", "WORKER_PROCESS"),
            ("seed-job", "job-1", "JOB_OBJECT"),
        ):
            connection.execute(
                """INSERT INTO action_attempts
                   (operation_id, run_id, kind, phase, phase_version, correlation_id,
                    semantic_digest, semantic_payload, created_at_utc, updated_at_utc)
                   VALUES (?, 'run-1', ?, 'CONFIRMED', 0, ?, ?, '{}', 't', 't')""",
                (op, "CREATE_WORKER" if kind == "WORKER_PROCESS" else "CONFIGURE_JOB_LIMITS",
                 f"corr-{op}", "d" * 64 if kind == "WORKER_PROCESS" else "e" * 64),
            )
            connection.execute(
                """INSERT INTO resource_incarnations
                   (resource_key, run_id, resource_type, created_by_operation_id, created_at_utc)
                   VALUES (?, 'run-1', ?, ?, 't')""",
                (key, kind, op),
            )
            connection.execute(
                "INSERT INTO resource_sequence_counters VALUES ('run-1', ?, 1)", (key,)
            )
            connection.execute(
                """INSERT INTO action_attempt_endpoints
                   VALUES (?, 'PRIMARY', 0, 'run-1', ?, ?, 1)""",
                (op, key, kind),
            )
        # Force the second endpoint insertion for the next operation to fail.
        connection.execute(
            """CREATE TRIGGER reject_job_endpoint BEFORE INSERT ON action_attempt_endpoints
               WHEN NEW.operation_id='assign-fail' AND NEW.resource_key='job-1'
               BEGIN SELECT RAISE(ABORT, 'injected endpoint failure'); END"""
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(ActionV3StoreError, match="transaction"):
        store.create_intent(request(
            operation="assign-fail", key="worker-1",
            kind=ActionKind.ASSIGN_WORKER_TO_JOB,
            primary_type=ResourceType.WORKER_PROCESS,
            related=(endpoint("job-1", ResourceType.JOB_OBJECT),),
            prerequisites=("seed-worker", "seed-job"),
        ))
    connection = sqlite3.connect(path)
    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM action_attempts WHERE operation_id='assign-fail'"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT last_sequence FROM resource_sequence_counters WHERE resource_key='worker-1'"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT last_sequence FROM resource_sequence_counters WHERE resource_key='job-1'"
        ).fetchone()[0] == 1
    finally:
        connection.close()


def test_two_store_instances_serialize_sequence_allocation(tmp_path):
    store_a, path = make_store(tmp_path)
    store_a.create_intent(request(key="workspace-shared"))
    set_phase(path, "op-1", ActionPhase.CONFIRMED)
    store_b = SQLiteActionV3Store(path)

    def write(index):
        store = store_a if index % 2 == 0 else store_b
        return store.create_intent(request(
            operation=f"op-{index + 2}",
            key="workspace-shared",
            kind=ActionKind.RELEASE_WORKSPACE,
            prerequisites=("op-1",),
        )).endpoints[0].sequence

    with ThreadPoolExecutor(max_workers=8) as pool:
        sequences = list(pool.map(write, range(16)))
    assert sorted(sequences) == list(range(2, 18))


def test_store_refuses_non_v3_database(tmp_path):
    path = tmp_path / "not-v3.sqlite3"
    sqlite3.connect(path).close()
    with pytest.raises(Exception, match="version 3"):
        SQLiteActionV3Store(path)


def test_create_worker_requires_confirmed_actions_on_exact_dependency_resources(tmp_path):
    store, path = make_store(tmp_path)
    seeded = (
        ("create-ws", ActionKind.CREATE_WORKSPACE, "workspace", ResourceType.WORKSPACE, True),
        ("acl-ws", ActionKind.CONFIGURE_WORKSPACE_ACL, "workspace", ResourceType.WORKSPACE, False),
        ("create-profile", ActionKind.CREATE_PROFILE, "profile", ResourceType.APPCONTAINER_PROFILE, True),
        ("create-ipc", ActionKind.CREATE_IPC, "ipc", ResourceType.IPC_ENDPOINT, True),
        ("create-job", ActionKind.CREATE_JOB_OBJECT, "job", ResourceType.JOB_OBJECT, True),
        ("configure-job", ActionKind.CONFIGURE_JOB_LIMITS, "job", ResourceType.JOB_OBJECT, False),
    )
    connection = sqlite3.connect(path)
    try:
        last_sequence = {}
        for operation_id, action_kind, key, resource_type, is_create in seeded:
            connection.execute(
                """INSERT INTO action_attempts
                   (operation_id, run_id, kind, phase, phase_version, correlation_id,
                    semantic_digest, semantic_payload, created_at_utc, updated_at_utc)
                   VALUES (?, 'run-1', ?, 'CONFIRMED', 0, ?, ?, '{}', 't', 't')""",
                (operation_id, action_kind.value, f"corr-{operation_id}", "f" * 64),
            )
            if is_create:
                connection.execute(
                    """INSERT INTO resource_incarnations
                       (resource_key, run_id, resource_type, created_by_operation_id, created_at_utc)
                       VALUES (?, 'run-1', ?, ?, 't')""",
                    (key, resource_type.value, operation_id),
                )
            sequence = last_sequence.get(key, 0) + 1
            last_sequence[key] = sequence
            if sequence == 1:
                connection.execute(
                    """INSERT INTO resource_sequence_counters
                       (run_id, resource_key, last_sequence) VALUES ('run-1', ?, ?)""",
                    (key, sequence),
                )
            else:
                connection.execute(
                    """UPDATE resource_sequence_counters SET last_sequence=?
                       WHERE run_id='run-1' AND resource_key=?""",
                    (sequence, key),
                )
            connection.execute(
                """INSERT INTO action_attempt_endpoints
                   (operation_id, endpoint_role, endpoint_ordinal, run_id,
                    resource_key, resource_type, resource_sequence)
                   VALUES (?, 'PRIMARY', 0, 'run-1', ?, ?, ?)""",
                (operation_id, key, resource_type.value, sequence),
            )
        connection.commit()
    finally:
        connection.close()

    dependencies = (
        endpoint("workspace", ResourceType.WORKSPACE),
        endpoint("profile", ResourceType.APPCONTAINER_PROFILE),
        endpoint("ipc", ResourceType.IPC_ENDPOINT),
        endpoint("job", ResourceType.JOB_OBJECT),
    )
    prerequisites = tuple(item[0] for item in seeded)
    worker_request = ActionIntentRequest(
        operation_id="worker-create",
        run_id="run-1",
        kind=ActionKind.CREATE_WORKER,
        primary=endpoint("worker-new", ResourceType.WORKER_PROCESS),
        correlation_id="corr-worker-create",
        prerequisite_operation_ids=prerequisites,
        dependency_endpoints=dependencies,
    )
    result = store.create_intent(worker_request)
    assert result.endpoints[0].endpoint.resource_key == "worker-new"

    wrong_dependencies = (
        endpoint("workspace-other", ResourceType.WORKSPACE),
        *dependencies[1:],
    )
    wrong_request = ActionIntentRequest(
        operation_id="worker-create-wrong-dependency",
        run_id="run-1",
        kind=ActionKind.CREATE_WORKER,
        primary=endpoint("worker-other", ResourceType.WORKER_PROCESS),
        correlation_id="corr-worker-other",
        prerequisite_operation_ids=prerequisites,
        dependency_endpoints=wrong_dependencies,
    )
    with pytest.raises(ActionV3PrerequisiteError, match="CREATE_WORKSPACE"):
        store.create_intent(wrong_request)



def test_phase_transition_uses_cas_and_appends_event_atomically(tmp_path):
    store, path = make_store(tmp_path)
    store.create_intent(request())

    applied = store.transition_phase(
        "op-1",
        expected_phase=ActionPhase.INTENT_RECORDED,
        expected_version=0,
        target_phase=ActionPhase.APPLIED_UNCONFIRMED,
        result_code="native_call_started",
    )
    assert applied.phase is ActionPhase.APPLIED_UNCONFIRMED
    assert applied.phase_version == 1
    assert not applied.replayed

    connection = sqlite3.connect(path)
    try:
        assert connection.execute(
            """SELECT from_phase, to_phase, phase_version, result_code
               FROM action_attempt_transitions
               WHERE operation_id='op-1' ORDER BY phase_version"""
        ).fetchall() == [
            (None, "INTENT_RECORDED", 0, None),
            ("INTENT_RECORDED", "APPLIED_UNCONFIRMED", 1, "native_call_started"),
        ]
        assert connection.execute(
            "SELECT phase, phase_version, result_code FROM action_attempts WHERE operation_id='op-1'"
        ).fetchone() == ("APPLIED_UNCONFIRMED", 1, "native_call_started")
    finally:
        connection.close()


def test_exact_phase_transition_retry_is_idempotent_but_changed_retry_conflicts(tmp_path):
    store, path = make_store(tmp_path)
    store.create_intent(request())
    first = store.transition_phase(
        "op-1",
        expected_phase=ActionPhase.INTENT_RECORDED,
        expected_version=0,
        target_phase=ActionPhase.NO_EFFECT_CONFIRMED,
        result_code="not_created",
    )
    replay = store.transition_phase(
        "op-1",
        expected_phase=ActionPhase.INTENT_RECORDED,
        expected_version=0,
        target_phase=ActionPhase.NO_EFFECT_CONFIRMED,
        result_code="not_created",
    )
    assert replay.replayed
    assert replay.phase_version == first.phase_version == 1

    with pytest.raises(ActionV3PhaseConflict, match="different transition"):
        store.transition_phase(
            "op-1",
            expected_phase=ActionPhase.INTENT_RECORDED,
            expected_version=0,
            target_phase=ActionPhase.AMBIGUOUS,
            result_code="unknown",
        )
    connection = sqlite3.connect(path)
    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM action_attempt_transitions WHERE operation_id='op-1'"
        ).fetchone()[0] == 2
    finally:
        connection.close()


def test_earlier_exact_transition_retry_remains_idempotent_after_later_transition(tmp_path):
    store, _ = make_store(tmp_path)
    store.create_intent(request())
    store.transition_phase(
        "op-1",
        expected_phase=ActionPhase.INTENT_RECORDED,
        expected_version=0,
        target_phase=ActionPhase.APPLIED_UNCONFIRMED,
        result_code="started",
    )
    latest = store.transition_phase(
        "op-1",
        expected_phase=ActionPhase.APPLIED_UNCONFIRMED,
        expected_version=1,
        target_phase=ActionPhase.CONFIRMED,
        result_code="verified",
    )
    replay = store.transition_phase(
        "op-1",
        expected_phase=ActionPhase.INTENT_RECORDED,
        expected_version=0,
        target_phase=ActionPhase.APPLIED_UNCONFIRMED,
        result_code="started",
    )
    assert replay.replayed
    assert replay.phase is ActionPhase.CONFIRMED
    assert replay.phase_version == latest.phase_version == 2


def test_phase_transition_rejects_stale_version_and_illegal_edges(tmp_path):
    store, _ = make_store(tmp_path)
    store.create_intent(request())
    with pytest.raises(ActionV3InvalidPhaseTransition, match="not allowed"):
        store.transition_phase(
            "op-1",
            expected_phase=ActionPhase.INTENT_RECORDED,
            expected_version=0,
            target_phase=ActionPhase.CONFIRMED,
        )
    store.transition_phase(
        "op-1",
        expected_phase=ActionPhase.INTENT_RECORDED,
        expected_version=0,
        target_phase=ActionPhase.AMBIGUOUS,
    )
    with pytest.raises(ActionV3PhaseConflict, match="does not match"):
        store.transition_phase(
            "op-1",
            expected_phase=ActionPhase.INTENT_RECORDED,
            expected_version=0,
            target_phase=ActionPhase.APPLIED_UNCONFIRMED,
        )


def test_transition_event_ledger_rejects_update_and_delete(tmp_path):
    store, path = make_store(tmp_path)
    store.create_intent(request())
    connection = sqlite3.connect(path)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE action_attempt_transitions SET result_code='tampered' WHERE operation_id='op-1'"
            )
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "DELETE FROM action_attempt_transitions WHERE operation_id='op-1'"
            )
        connection.rollback()
    finally:
        connection.close()


def test_failed_transition_event_insert_rolls_back_snapshot_update(tmp_path):
    store, path = make_store(tmp_path)
    store.create_intent(request())
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            """CREATE TRIGGER reject_phase_event BEFORE INSERT ON action_attempt_transitions
               WHEN NEW.operation_id='op-1' AND NEW.phase_version=1
               BEGIN SELECT RAISE(ABORT, 'injected transition event failure'); END"""
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(ActionV3StoreError, match="phase transition"):
        store.transition_phase(
            "op-1",
            expected_phase=ActionPhase.INTENT_RECORDED,
            expected_version=0,
            target_phase=ActionPhase.APPLIED_UNCONFIRMED,
            result_code="attempted",
        )
    connection = sqlite3.connect(path)
    try:
        assert connection.execute(
            "SELECT phase, phase_version FROM action_attempts WHERE operation_id='op-1'"
        ).fetchone() == ("INTENT_RECORDED", 0)
        assert connection.execute(
            "SELECT COUNT(*) FROM action_attempt_transitions WHERE operation_id='op-1'"
        ).fetchone()[0] == 1
    finally:
        connection.close()


def test_phase_transition_requires_bounded_result_code_and_existing_operation(tmp_path):
    store, _ = make_store(tmp_path)
    store.create_intent(request())
    with pytest.raises(ValueError, match="result_code"):
        store.transition_phase(
            "op-1",
            expected_phase=ActionPhase.INTENT_RECORDED,
            expected_version=0,
            target_phase=ActionPhase.AMBIGUOUS,
            result_code="contains whitespace",
        )
    with pytest.raises(ActionV3StoreError, match="does not identify"):
        store.transition_phase(
            "missing-op",
            expected_phase=ActionPhase.INTENT_RECORDED,
            expected_version=0,
            target_phase=ActionPhase.AMBIGUOUS,
        )
