import io
import json
import struct
from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.sandbox.config import (
    SandboxConfig,
    SandboxLimits,
)
from wds_optimizer.algorithm_api.sandbox.errors import SandboxProtocolError
from wds_optimizer.algorithm_api.sandbox.protocol import (
    PROTOCOL_VERSION,
    encode_frame,
    read_frame,
    write_frame,
)


def make_limits(**overrides):
    values = {
        "wall_clock_timeout_seconds": 30.0,
        "cpu_time_seconds": 20,
        "cpu_quota_us": 50000,
        "cpu_period_us": 100000,
        "memory_bytes": 512 * 1024 * 1024,
        "max_processes": 1,
        "max_frame_bytes": 1024 * 1024,
        "max_stderr_bytes": 64 * 1024,
        "workspace_bytes": 64 * 1024 * 1024,
    }
    values.update(overrides)
    return SandboxLimits(**values)


def test_limits_require_finite_positive_wall_clock_timeout():
    for value in (0, -1, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            make_limits(wall_clock_timeout_seconds=value)


def test_limits_reject_boolean_and_non_integer_resource_values():
    with pytest.raises(TypeError):
        make_limits(memory_bytes=True)
    with pytest.raises(TypeError):
        make_limits(max_processes=1.5)


def test_limits_normalize_wall_clock_timeout_to_float():
    limits = make_limits(wall_clock_timeout_seconds=12)
    assert limits.wall_clock_timeout_seconds == 12.0
    assert isinstance(limits.wall_clock_timeout_seconds, float)


def test_config_requires_limits_and_absolute_worker_path(tmp_path):
    with pytest.raises(TypeError):
        SandboxConfig(
            limits={}, worker_entrypoint=tmp_path / "worker.py",
            runtime_paths=(tmp_path,),
        )
    with pytest.raises(ValueError):
        SandboxConfig(
            limits=make_limits(),
            worker_entrypoint=Path("worker.py"),
            runtime_paths=(tmp_path,),
        )


def test_config_requires_non_empty_absolute_runtime_paths(tmp_path):
    worker = (tmp_path / "worker.py").resolve()
    with pytest.raises(ValueError, match="must not be empty"):
        SandboxConfig(
            limits=make_limits(),
            worker_entrypoint=worker,
            runtime_paths=(),
        )
    with pytest.raises(ValueError, match="must be absolute"):
        SandboxConfig(
            limits=make_limits(),
            worker_entrypoint=worker,
            runtime_paths=(Path("relative"),),
        )


def test_config_normalizes_paths(tmp_path):
    worker = (tmp_path / "worker.py").resolve()
    runtime = (tmp_path / "python").resolve()
    config = SandboxConfig(
        limits=make_limits(),
        worker_entrypoint=worker,
        runtime_paths=(runtime,),
        dependency_paths=(),
        workspace_root=tmp_path.resolve(),
    )
    assert config.worker_entrypoint == worker
    assert config.runtime_paths == (runtime,)
    assert config.workspace_root == tmp_path.resolve()


def test_encode_and_read_frame_round_trip():
    frame = encode_frame(
        "ready", {"pid": 123, "label": "worker"},
        max_frame_bytes=4096,
    )
    message = read_frame(io.BytesIO(frame), max_frame_bytes=4096)
    assert message == {
        "protocol_version": PROTOCOL_VERSION,
        "message_type": "ready",
        "payload": {"pid": 123, "label": "worker"},
    }


def test_frame_uses_four_byte_network_order_length_prefix():
    frame = encode_frame("ping", {}, max_frame_bytes=1024)
    (size,) = struct.unpack("!I", frame[:4])
    assert size == len(frame) - 4


def test_write_frame_writes_and_flushes():
    stream = io.BytesIO()
    write_frame(stream, "result", {"ok": True}, max_frame_bytes=1024)
    stream.seek(0)
    assert read_frame(stream, max_frame_bytes=1024)["payload"] == {"ok": True}


def test_frame_rejects_oversized_message_before_writing():
    with pytest.raises(SandboxProtocolError, match="exceeds limit"):
        encode_frame("data", {"value": "x" * 100}, max_frame_bytes=32)


@pytest.mark.parametrize("body", [
    b"",
    b"{",
    b"not-json",
    b"[]",
    b'{"protocol_version":1,"message_type":"x","payload":{},"extra":1}',
    b'{"protocol_version":2,"message_type":"x","payload":{}}',
    b'{"protocol_version":1,"message_type":"","payload":{}}',
    b'{"protocol_version":1,"message_type":"x","payload":[]}',
    b'{"protocol_version":1,"protocol_version":1,"message_type":"x","payload":{}}',
    b'{"protocol_version":1,"message_type":"x","payload":{"n":NaN}}',
    b'{"protocol_version":1,"message_type":"x","payload":{"n":1e999}}',
])
def test_read_frame_rejects_invalid_json_envelopes(body):
    frame = struct.pack("!I", len(body)) + body
    with pytest.raises(SandboxProtocolError):
        read_frame(io.BytesIO(frame), max_frame_bytes=4096)


@pytest.mark.parametrize("size", [0, 33, 2**32 - 1])
def test_read_frame_rejects_invalid_or_oversized_length(size):
    frame = struct.pack("!I", size)
    with pytest.raises(SandboxProtocolError):
        read_frame(io.BytesIO(frame), max_frame_bytes=32)


def test_read_frame_rejects_truncated_header():
    with pytest.raises(SandboxProtocolError, match="EOF"):
        read_frame(io.BytesIO(b"\x00\x00"), max_frame_bytes=32)


def test_read_frame_rejects_truncated_body():
    frame = struct.pack("!I", 10) + b"{}"
    with pytest.raises(SandboxProtocolError, match="EOF"):
        read_frame(io.BytesIO(frame), max_frame_bytes=32)


def test_encode_frame_rejects_non_finite_numbers():
    with pytest.raises(SandboxProtocolError):
        encode_frame("data", {"value": float("nan")}, max_frame_bytes=1024)


def test_encode_frame_rejects_non_mapping_payload():
    with pytest.raises(SandboxProtocolError):
        encode_frame("data", [], max_frame_bytes=1024)


def test_frame_limit_must_be_positive_integer():
    with pytest.raises(TypeError):
        encode_frame("data", {}, max_frame_bytes=True)
    with pytest.raises(ValueError):
        encode_frame("data", {}, max_frame_bytes=0)



@pytest.mark.parametrize(
    "field,value",
    [
        ("cpu_quota_us", 0),
        ("cpu_quota_us", -1),
        ("cpu_period_us", 0),
        ("cpu_period_us", -1),
        ("cpu_quota_us", True),
        ("cpu_period_us", 1.5),
    ],
)
def test_cpu_rate_limits_must_be_positive_integers(field, value):
    with pytest.raises((TypeError, ValueError)):
        make_limits(**{field: value})


def test_cpu_rate_limits_are_explicit_and_preserved():
    limits = make_limits(cpu_quota_us=25000, cpu_period_us=100000)
    assert limits.cpu_quota_us == 25000
    assert limits.cpu_period_us == 100000
