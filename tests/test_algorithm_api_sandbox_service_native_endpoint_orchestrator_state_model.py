"""Pure state-transition tests; no coordinator or native API fixtures."""
import pytest

from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_orchestrator_model import (
    NativeEndpointOrchestratorError,
    NativeEndpointOrchestratorState as State,
    NativeEndpointOrchestratorStateModel,
)


def test_valid_lifecycle_transitions():
    model = NativeEndpointOrchestratorStateModel()
    assert model.state is State.NEW
    model.begin_prepare()
    assert model.state is State.PREPARING
    model.mark_prepared()
    assert model.state is State.PREPARED
    model.begin_connect()
    assert model.state is State.CONNECTING
    model.mark_peer_verified()
    assert model.state is State.PEER_VERIFIED
    model.begin_retirement()
    assert model.state is State.RETIRING
    model.mark_closed()
    assert model.state is State.CLOSED


@pytest.mark.parametrize("cleanup_state,expected", [
    ("safe", State.CLOSED),
    ("quarantined", State.QUARANTINED),
    (None, State.QUARANTINED),
    ("unknown", State.QUARANTINED),
])
def test_launch_failure_is_terminal_and_fails_closed(cleanup_state, expected):
    model = NativeEndpointOrchestratorStateModel()
    model.begin_prepare()
    model.record_launch_failure(cleanup_state)
    assert model.state is expected
    with pytest.raises(NativeEndpointOrchestratorError):
        model.begin_prepare()


@pytest.mark.parametrize("operation,args", [
    ("mark_prepared", ()),
    ("record_launch_failure", ("safe",)),
    ("begin_connect", ()),
    ("mark_peer_verified", ()),
    ("begin_retirement", ()),
    ("mark_closed", ()),
    ("mark_quarantined", ()),
])
def test_transitions_reject_invalid_initial_state(operation, args):
    model = NativeEndpointOrchestratorStateModel()
    with pytest.raises(NativeEndpointOrchestratorError):
        getattr(model, operation)(*args)


def test_terminal_states_reject_every_transition():
    for terminal in (State.CLOSED, State.QUARANTINED):
        model = NativeEndpointOrchestratorStateModel()
        model.begin_prepare()
        model.record_launch_failure("safe" if terminal is State.CLOSED else "uncertain")
        for operation, args in (
            ("begin_prepare", ()),
            ("mark_prepared", ()),
            ("record_launch_failure", ("safe",)),
            ("begin_connect", ()),
            ("mark_peer_verified", ()),
            ("begin_retirement", ()),
            ("mark_closed", ()),
            ("mark_quarantined", ()),
        ):
            with pytest.raises(NativeEndpointOrchestratorError):
                getattr(model, operation)(*args)


def test_quarantine_is_allowed_from_each_live_state():
    paths = [
        (State.PREPARING, lambda m: m.begin_prepare()),
        (State.PREPARED, lambda m: (m.begin_prepare(), m.mark_prepared())),
        (State.CONNECTING, lambda m: (m.begin_prepare(), m.mark_prepared(), m.begin_connect())),
        (State.PEER_VERIFIED, lambda m: (m.begin_prepare(), m.mark_prepared(), m.begin_connect(), m.mark_peer_verified())),
        (State.RETIRING, lambda m: (m.begin_prepare(), m.mark_prepared(), m.begin_retirement())),
    ]
    for expected, setup in paths:
        model = NativeEndpointOrchestratorStateModel()
        setup(model)
        model.mark_quarantined()
        assert model.state is State.QUARANTINED
