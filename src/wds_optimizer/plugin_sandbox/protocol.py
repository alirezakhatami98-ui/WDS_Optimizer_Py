"""Wire format between the host and the plugin worker.

Deliberately self-contained (stdlib + numpy only) because the worker
loads this file *by path*, without importing the ``wds_optimizer``
package.

Frame layout (all integers big-endian)::

    u32 N                      total payload length
    payload (N bytes):
        u32 H                  header length
        H bytes                UTF-8 JSON object, must contain "t"
        N - 4 - H bytes        raw binary blob (may be empty)

SECURITY: nothing here ever uses pickle.  Data coming from the worker
is untrusted; the host only parses JSON and fixed-layout numpy buffers
whose sizes it checks first.
"""
from __future__ import annotations

import json
import struct
from typing import BinaryIO, Optional

import numpy as np

_U32 = struct.Struct(">I")
MAX_HEADER_BYTES = 1024 * 1024


class ProtocolError(Exception):
    """The peer sent something that violates the wire format."""


def _json_default(obj):
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, (set, tuple)):
        return list(obj)
    return str(obj)


def dumps_header(header: dict) -> bytes:
    return json.dumps(header, default=_json_default).encode("utf-8")


def _read_exact(stream: BinaryIO, n: int) -> Optional[bytes]:
    """Read exactly ``n`` bytes; ``None`` on clean EOF at a boundary."""
    chunks = []
    remaining = n
    while remaining:
        chunk = stream.read(remaining)
        if not chunk:
            if remaining == n:
                return None
            raise ProtocolError("stream closed in the middle of a frame")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def write_frame(stream: BinaryIO, header: dict, blob: bytes = b"",
                *, max_bytes: int) -> None:
    head = dumps_header(header)
    payload_len = 4 + len(head) + len(blob)
    if payload_len > max_bytes:
        raise ProtocolError(
            f"frame of {payload_len} bytes exceeds the limit of "
            f"{max_bytes} bytes"
        )
    stream.write(_U32.pack(payload_len))
    stream.write(_U32.pack(len(head)))
    stream.write(head)
    if blob:
        stream.write(blob)
    stream.flush()


def read_frame(stream: BinaryIO, *, max_bytes: int):
    """Return ``(header, blob)`` or ``None`` on clean EOF.

    The length prefix is validated *before* any large read.
    """
    raw = _read_exact(stream, 4)
    if raw is None:
        return None
    (n,) = _U32.unpack(raw)
    if n < 4:
        raise ProtocolError("frame too short")
    if n > max_bytes:
        raise ProtocolError(
            f"frame of {n} bytes exceeds the limit of {max_bytes} bytes"
        )
    payload = _read_exact(stream, n)
    if payload is None:
        raise ProtocolError("stream closed before the frame payload")
    (h,) = _U32.unpack(payload[:4])
    if h > MAX_HEADER_BYTES or 4 + h > n:
        raise ProtocolError("invalid header length")
    try:
        header = json.loads(payload[4:4 + h].decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ProtocolError(f"header is not valid JSON: {exc}") from None
    if not isinstance(header, dict) or not isinstance(header.get("t"), str):
        raise ProtocolError("header must be an object with a string 't'")
    return header, payload[4 + h:]


# ---- fixed-layout array helpers ------------------------------------

def encode_index_matrix(arr) -> bytes:
    """int32, little-endian, C order."""
    return np.ascontiguousarray(arr, dtype="<i4").tobytes()


def decode_index_matrix(blob: bytes, nvar: int, ns: int) -> np.ndarray:
    if len(blob) != 4 * nvar * ns:
        raise ProtocolError(
            f"candidate blob has {len(blob)} bytes, expected "
            f"{4 * nvar * ns}"
        )
    return np.frombuffer(blob, dtype="<i4").reshape(nvar, ns).astype(np.int64)


def encode_float_vector(arr) -> bytes:
    return np.ascontiguousarray(arr, dtype="<f8").tobytes()


def decode_float_vector(blob: bytes, n: int) -> np.ndarray:
    if len(blob) != 8 * n:
        raise ProtocolError(
            f"vector blob has {len(blob)} bytes, expected {8 * n}"
        )
    return np.frombuffer(blob, dtype="<f8").astype(float)


def encode_results(cost, viol, feas) -> bytes:
    return (encode_float_vector(cost) + encode_float_vector(viol)
            + np.ascontiguousarray(feas, dtype=np.uint8).tobytes())


def decode_results(blob: bytes, ns: int):
    if len(blob) != 17 * ns:
        raise ProtocolError(
            f"result blob has {len(blob)} bytes, expected {17 * ns}"
        )
    cost = decode_float_vector(blob[:8 * ns], ns)
    viol = decode_float_vector(blob[8 * ns:16 * ns], ns)
    feas = np.frombuffer(blob[16 * ns:], dtype=np.uint8).astype(bool)
    return cost, viol, feas
