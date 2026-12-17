from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.service_security import (
    AuthenticatedOwner,
    NativeTokenSnapshot,
    ServiceSecurityError,
    SessionResourceLedger,
    SessionResourceLimits,
    authenticate_local_session,
    authorize_run,
    reject_replay,
)


def token(*, appcontainer=False, impersonation=2, token_type=2):
    return NativeTokenSnapshot(
        user_sid="S-1-5-21-100-200-300-1001",
        logon_sid="S-1-5-5-0-12345",
        authentication_id_high=0,
        authentication_id_low=123456,
        token_session_id=2,
        impersonation_level=impersonation,
        token_type=token_type,
        is_app_container=appcontainer,
    )


def test_local_session_owner_is_bound_to_complete_session_tuple():
    first = authenticate_local_session(token())
    same = authenticate_local_session(token())
    assert first == same
    assert first.owner_key.startswith("owner-v1:")


def test_different_logon_or_session_does_not_share_owner_key():
    first = authenticate_local_session(token())
    changed = NativeTokenSnapshot(
        user_sid="S-1-5-21-100-200-300-1001",
        logon_sid="S-1-5-5-0-12346",
        authentication_id_high=0,
        authentication_id_low=123456,
        token_session_id=2,
        impersonation_level=2,
        token_type=2,
        is_app_container=False,
    )
    assert first.owner_key != authenticate_local_session(changed).owner_key


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"appcontainer": True}, "AppContainer"),
        ({"impersonation": 1}, "impersonation level"),
        ({"token_type": 1}, "impersonation token"),
    ],
)
def test_rejected_native_token_states_fail_closed(changes, message):
    with pytest.raises(ServiceSecurityError, match=message):
        authenticate_local_session(token(**changes))


def test_run_authorization_requires_exact_owner():
    owner = authenticate_local_session(token())
    authorize_run(owner, owner, "GetRunStatus", ("GetRunStatus",))
    other = AuthenticatedOwner(owner_key="owner-v1:other")
    with pytest.raises(ServiceSecurityError, match="owner/session mismatch"):
        authorize_run(owner, other, "GetRunStatus", ("GetRunStatus",))


def test_replay_is_rejected_per_connection_request_registry():
    seen: set[str] = set()
    reject_replay(seen, "request-1")
    with pytest.raises(ServiceSecurityError, match="Replay"):
        reject_replay(seen, "request-1")


def test_resource_ledger_enforces_session_and_machine_limits():
    ledger = SessionResourceLedger(
        SessionResourceLimits(
            max_concurrent_runs=1,
            max_runs_per_session=1,
            max_machine_runs=2,
        )
    )
    ledger.admit("owner-a")
    with pytest.raises(ServiceSecurityError, match="Per-session"):
        ledger.admit("owner-a")
    ledger.release("owner-a")
    ledger.admit("owner-a")
    ledger.admit("owner-b")
    with pytest.raises(ServiceSecurityError, match="Machine-wide"):
        ledger.admit("owner-c")
