"""Fail-closed entry point for the trusted API v2 Worker bootstrap.

The runtime self-check verifies the complete curated package manifest before
adding its root to sys.path or loading NumPy/native DLLs. It never dispatches
user plugin code.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath
import stat
import struct
import sys
from collections.abc import Sequence

# The runtime inventory is immutable after build; imports must not create
# unmanifested __pycache__ files inside the verified package tree.
sys.dont_write_bytecode = True


MINIMUM_PYTHON = (3, 11)
MAXIMUM_PYTHON_EXCLUSIVE = (3, 14)
_NUMPY_VERSION = "2.2.6"
_NUMPY_WHEEL_HASHES = {
    (3, 11): "e8213002e427c69c45a52bbd94163084025f533a55a59d6f9c5b820774ef3303",
    (3, 12): "c1f9540be57940698ed329904db803cf7a402f3fc200bfe599334c9bd84a40b2",
    (3, 13): "b0544343a702fa80c95ad5d3d608ea3599dd54d4632df855e4c8d24eb6ecfa1c",
}
_MANIFEST_NAME = "worker-runtime-manifest.json"
_MAX_MANIFEST_BYTES = 4 * 1024 * 1024
_MAX_MANIFEST_FILES = 10_000
_MAX_RUNTIME_BYTES = 256 * 1024 * 1024

EXIT_INVALID_ARGUMENTS = 64
EXIT_UNAVAILABLE = 78

_FORBIDDEN_MODULE_PREFIXES = (
    "wds_optimizer.api",
    "wds_optimizer.hydraulics",
    "wntr",
    "streamlit",
    "plotly",
)

_REQUIRED_RUNTIME_FILES = {
    "worker_bootstrap.py",
    "wds_optimizer/__init__.py",
    "wds_optimizer/algorithm_api/__init__.py",
    "wds_optimizer/algorithm_api/context.py",
    "wds_optimizer/algorithm_api/models.py",
    "wds_optimizer/algorithm_api/metadata.py",
    "wds_optimizer/algorithm_api/runner.py",
    "wds_optimizer/algorithm_api/sandbox/__init__.py",
    "wds_optimizer/algorithm_api/sandbox/errors.py",
    "wds_optimizer/algorithm_api/sandbox/protocol.py",
    "wds_optimizer/algorithm_api/sandbox/ipc.py",
}
_REQUIRED_NUMPY_FILES = {
    "numpy/__init__.py",
    f"numpy-{_NUMPY_VERSION}.dist-info/metadata",
    f"numpy-{_NUMPY_VERSION}.dist-info/record",
}


class WorkerBootstrapError(RuntimeError):
    """Raised when trusted Worker startup prerequisites are not satisfied."""


_DLL_DIRECTORY_HANDLES: list[object] = []


def _module_is_loaded(prefix: str) -> bool:
    return any(
        name == prefix or name.startswith(prefix + ".")
        for name in sys.modules
    )


def _reject_duplicate_json_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise WorkerBootstrapError(
                f"Runtime manifest contains duplicate JSON key: {key!r}."
            )
        result[key] = value
    return result


def _reject_json_constant(value: str):
    raise WorkerBootstrapError(
        f"Runtime manifest contains unsupported JSON constant: {value}."
    )


def _is_reparse_point(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError as exc:
        raise WorkerBootstrapError(
            f"Cannot inspect runtime path: {path.name!r}."
        ) from exc
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attributes & reparse_flag)


def _require_plain_directory(path: Path, *, root: Path) -> None:
    if _is_reparse_point(path) or not path.is_dir():
        raise WorkerBootstrapError(
            f"Runtime directory is missing or is a reparse point: "
            f"{path.relative_to(root)}."
        )


def _safe_manifest_path(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise WorkerBootstrapError("Manifest file path must be a non-empty string.")
    if (
        "\\" in value
        or value.startswith("/")
        or ":" in value
        or "\x00" in value
    ):
        raise WorkerBootstrapError("Manifest contains an unsafe file path.")
    path = PurePosixPath(value)
    if path.is_absolute() or any(
        part in ("", ".", "..") for part in path.parts
    ):
        raise WorkerBootstrapError("Manifest contains an unsafe file path.")
    normalized = path.as_posix()
    if normalized != value:
        raise WorkerBootstrapError("Manifest file path is not normalized.")
    return normalized


def _verify_runtime_file(root: Path, relative: str, entry: dict) -> int:
    parts = PurePosixPath(relative).parts
    target = root
    for part in parts:
        target = target / part
        if _is_reparse_point(target):
            raise WorkerBootstrapError(
                f"Runtime path contains a symlink/reparse point: {relative!r}."
            )
    if not target.is_file():
        raise WorkerBootstrapError(
            f"Manifest-listed runtime file is missing: {relative!r}."
        )
    info = target.stat()
    if not stat.S_ISREG(info.st_mode):
        raise WorkerBootstrapError(
            f"Manifest-listed runtime path is not a regular file: {relative!r}."
        )
    expected_size = entry["size"]
    if info.st_size != expected_size:
        raise WorkerBootstrapError(
            f"Runtime file size mismatch: {relative!r}."
        )
    digest = hashlib.sha256()
    try:
        with target.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise WorkerBootstrapError(
            f"Cannot read manifest-listed runtime file: {relative!r}."
        ) from exc
    if digest.hexdigest() != entry["sha256"]:
        raise WorkerBootstrapError(
            f"Runtime file SHA-256 mismatch: {relative!r}."
        )
    return info.st_size


def _verify_exact_runtime_inventory(root: Path, expected: set[str]) -> None:
    """Reject unmanifested files and reparse points anywhere in the runtime."""
    actual: set[str] = set()
    for current, directory_names, file_names in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        for name in list(directory_names):
            directory = current_path / name
            if _is_reparse_point(directory) or not directory.is_dir():
                raise WorkerBootstrapError(
                    "Runtime contains a symlink, reparse point, or invalid directory."
                )
        for name in file_names:
            file_path = current_path / name
            if _is_reparse_point(file_path) or not file_path.is_file():
                raise WorkerBootstrapError(
                    "Runtime contains a symlink, reparse point, or non-regular file."
                )
            relative = file_path.relative_to(root).as_posix()
            if relative == _MANIFEST_NAME:
                continue
            actual.add(relative.casefold())
    if actual != expected:
        missing = sorted(expected - actual)
        unlisted = sorted(actual - expected)
        raise WorkerBootstrapError(
            "Runtime file inventory differs from its manifest "
            f"(missing={missing[:5]!r}, unlisted={unlisted[:5]!r})."
        )


def verify_runtime_manifest(runtime_root: str | os.PathLike[str]) -> dict:
    """Validate manifest schema, runtime identity, paths, sizes and hashes."""
    supplied_root = Path(runtime_root).absolute()
    if not supplied_root.exists() or _is_reparse_point(supplied_root):
        raise WorkerBootstrapError("Runtime root must be a plain directory.")
    root = supplied_root.resolve(strict=True)
    if not root.is_dir():
        raise WorkerBootstrapError("Runtime root must be a plain directory.")

    manifest_path = root / _MANIFEST_NAME
    if _is_reparse_point(manifest_path) or not manifest_path.is_file():
        raise WorkerBootstrapError("Runtime manifest is missing or unsafe.")
    if manifest_path.stat().st_size > _MAX_MANIFEST_BYTES:
        raise WorkerBootstrapError("Runtime manifest exceeds the size limit.")

    try:
        raw = manifest_path.read_bytes()
        manifest = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_reject_duplicate_json_keys,
            parse_constant=_reject_json_constant,
        )
    except WorkerBootstrapError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WorkerBootstrapError("Runtime manifest is not valid UTF-8 JSON.") from exc

    if not isinstance(manifest, dict) or set(manifest) != {
        "format", "format_version", "api_version", "python",
        "numpy", "plugin_execution_enabled", "files",
    }:
        raise WorkerBootstrapError("Runtime manifest has an invalid top-level schema.")
    if (
        manifest["format"] != "wds-worker-runtime-manifest"
        or type(manifest["format_version"]) is not int
        or manifest["format_version"] != 1
        or type(manifest["api_version"]) is not int
        or manifest["api_version"] != 2
        or manifest["plugin_execution_enabled"] is not False
    ):
        raise WorkerBootstrapError("Runtime manifest identity or policy is invalid.")

    python_info = manifest["python"]
    if not isinstance(python_info, dict) or set(python_info) != {
        "minimum", "maximum_exclusive", "target", "implementation", "platform",
    }:
        raise WorkerBootstrapError("Runtime Python metadata has an invalid schema.")
    expected_target = f"{sys.version_info.major}.{sys.version_info.minor}"
    if (
        python_info["minimum"] != "3.11"
        or python_info["maximum_exclusive"] != "3.14"
        or python_info["target"] != expected_target
        or python_info["implementation"] != "CPython"
        or python_info["platform"] != "win_amd64"
        or sys.implementation.name != "cpython"
        or sys.platform != "win32"
        or struct.calcsize("P") != 8
    ):
        raise WorkerBootstrapError(
            "Runtime manifest does not match this CPython Windows x64 interpreter."
        )

    numpy_info = manifest["numpy"]
    if not isinstance(numpy_info, dict) or set(numpy_info) != {
        "required", "bundled", "version", "wheel", "wheel_sha256",
    }:
        raise WorkerBootstrapError("Runtime NumPy metadata has an invalid schema.")
    if (
        numpy_info["required"] is not True
        or numpy_info["bundled"] is not True
        or numpy_info["version"] != _NUMPY_VERSION
        or not isinstance(numpy_info["wheel"], str)
        or numpy_info["wheel"] != (
            f"numpy-{_NUMPY_VERSION}-cp{sys.version_info.major}{sys.version_info.minor}"
            f"-cp{sys.version_info.major}{sys.version_info.minor}-win_amd64.whl"
        )
        or numpy_info["wheel_sha256"] != _NUMPY_WHEEL_HASHES.get(
            (sys.version_info.major, sys.version_info.minor)
        )
    ):
        raise WorkerBootstrapError("Runtime does not contain the pinned NumPy package.")

    entries = manifest["files"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= _MAX_MANIFEST_FILES:
        raise WorkerBootstrapError("Runtime manifest file list is invalid.")

    seen: set[str] = set()
    total_size = 0
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {
            "path", "size", "sha256", "origin",
        }:
            raise WorkerBootstrapError("Runtime file entry has an invalid schema.")
        relative = _safe_manifest_path(entry["path"])
        key = relative.casefold()
        if key in seen:
            raise WorkerBootstrapError("Runtime manifest has duplicate/case-colliding paths.")
        seen.add(key)
        if (
            type(entry["size"]) is not int
            or entry["size"] < 0
            or not isinstance(entry["sha256"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
            or not isinstance(entry["origin"], str)
        ):
            raise WorkerBootstrapError(f"Runtime file metadata is invalid: {relative!r}.")
        total_size += entry["size"]
        if total_size > _MAX_RUNTIME_BYTES:
            raise WorkerBootstrapError("Runtime files exceed the aggregate size limit.")
        _verify_runtime_file(root, relative, entry)

    if not _REQUIRED_RUNTIME_FILES.issubset(seen):
        raise WorkerBootstrapError("Runtime manifest omits required Worker package files.")
    if not {path.casefold() for path in _REQUIRED_NUMPY_FILES}.issubset(seen):
        raise WorkerBootstrapError("Runtime manifest omits required NumPy package metadata.")
    if not any(path.startswith("numpy.libs/") for path in seen):
        raise WorkerBootstrapError("Runtime manifest omits NumPy native libraries.")
    if _MANIFEST_NAME.casefold() in seen:
        raise WorkerBootstrapError("Runtime manifest must not list itself as a payload file.")

    _verify_exact_runtime_inventory(root, seen)

    _require_plain_directory(root / "numpy", root=root)
    _require_plain_directory(root / "numpy.libs", root=root)
    return manifest


def _locate_worker_package_root() -> Path:
    """Locate a packaged runtime or the development source for basic checks."""
    bootstrap_dir = Path(__file__).resolve().parent
    packaged_root = bootstrap_dir / "wds_optimizer"
    if (
        (packaged_root / "__init__.py").is_file()
        and (packaged_root / "algorithm_api" / "runner.py").is_file()
    ):
        return bootstrap_dir

    source_root = Path(__file__).resolve().parents[3]
    source_package = source_root / "wds_optimizer"
    if (
        (source_package / "__init__.py").is_file()
        and (source_package / "algorithm_api" / "runner.py").is_file()
    ):
        return source_root

    raise WorkerBootstrapError(
        "Curated Worker package layout is incomplete; expected "
        "wds_optimizer/algorithm_api/runner.py beside the bootstrap."
    )


def validate_bootstrap_environment() -> Path:
    """Validate interpreter isolation and locate the Worker package root."""
    flags = sys.flags
    required_flags = (
        ("isolated", getattr(flags, "isolated", 0)),
        ("ignore_environment", getattr(flags, "ignore_environment", 0)),
        ("no_user_site", getattr(flags, "no_user_site", 0)),
        ("no_site", getattr(flags, "no_site", 0)),
        ("safe_path", getattr(flags, "safe_path", False)),
    )
    missing = [name for name, enabled in required_flags if not enabled]
    if missing:
        raise WorkerBootstrapError(
            "Interpreter must be started with isolated, no-site flags; "
            f"missing: {', '.join(missing)}."
        )
    version = sys.version_info[:2]
    if not (MINIMUM_PYTHON <= version < MAXIMUM_PYTHON_EXCLUSIVE):
        raise WorkerBootstrapError(
            f"Unsupported Worker Python version {version[0]}.{version[1]}."
        )
    executable = Path(sys.executable)
    if not executable.is_absolute() or not executable.is_file():
        raise WorkerBootstrapError(
            "Worker interpreter path must identify an existing absolute file."
        )
    loaded = [
        prefix for prefix in _FORBIDDEN_MODULE_PREFIXES
        if _module_is_loaded(prefix)
    ]
    if loaded:
        raise WorkerBootstrapError(
            "Host-only or GUI modules were loaded before Worker bootstrap: "
            + ", ".join(loaded)
        )
    return _locate_worker_package_root()


def activate_verified_runtime(runtime_root: str | os.PathLike[str]) -> None:
    """Verify all packaged bytes, then activate only the curated import root."""
    supplied_root = Path(runtime_root).absolute()
    if not supplied_root.exists() or _is_reparse_point(supplied_root):
        raise WorkerBootstrapError("Runtime root must be a plain directory.")
    root = supplied_root.resolve(strict=True)
    verify_runtime_manifest(root)

    if _module_is_loaded("numpy") or _module_is_loaded("wds_optimizer"):
        raise WorkerBootstrapError(
            "NumPy or WDS modules were imported before runtime verification."
        )

    numpy_libs = root / "numpy.libs"
    _require_plain_directory(numpy_libs, root=root)
    if not hasattr(os, "add_dll_directory"):
        raise WorkerBootstrapError("This interpreter lacks Windows DLL directory controls.")
    try:
        _DLL_DIRECTORY_HANDLES.append(os.add_dll_directory(str(numpy_libs)))
    except OSError as exc:
        raise WorkerBootstrapError("Cannot activate the curated NumPy DLL directory.") from exc

    sys.path.insert(0, str(root))
    try:
        import numpy
        import wds_optimizer.algorithm_api.runner as worker_runner
    except Exception as exc:
        sys.path.pop(0)
        _DLL_DIRECTORY_HANDLES.clear()
        raise WorkerBootstrapError(
            "Curated NumPy/Worker imports failed after manifest verification."
        ) from exc

    numpy_file = Path(numpy.__file__).resolve()
    runner_file = Path(worker_runner.__file__).resolve()
    if (
        not numpy_file.is_relative_to(root)
        or not runner_file.is_relative_to(root)
        or numpy.__version__ != _NUMPY_VERSION
    ):
        raise WorkerBootstrapError(
            "NumPy or Worker runner resolved outside the verified runtime."
        )
    loaded = [
        prefix for prefix in _FORBIDDEN_MODULE_PREFIXES
        if _module_is_loaded(prefix)
    ]
    if loaded:
        raise WorkerBootstrapError(
            "Host-only or GUI modules loaded during Worker runtime activation: "
            + ", ".join(loaded)
        )


def _run_ipc_self_check(package_root: Path, arguments: list[str]) -> int:
    """Validate inherited endpoints and complete the fixed hello/ready handshake."""
    if len(arguments) != 4 or arguments[0] != "--ipc-self-check":
        raise WorkerBootstrapError("IPC self-check arguments are malformed.")

    if (package_root / _MANIFEST_NAME).is_file():
        verify_runtime_manifest(package_root)
    sys.path.insert(0, str(package_root))
    try:
        from wds_optimizer.algorithm_api.sandbox.ipc import (
            open_inherited_worker_pipes,
            parse_inherited_handle,
            worker_handshake,
        )
        from wds_optimizer.algorithm_api.sandbox.protocol import normalize_run_id

        read_handle = parse_inherited_handle(arguments[1])
        write_handle = parse_inherited_handle(arguments[2])
        run_id = normalize_run_id(arguments[3])
        endpoints = open_inherited_worker_pipes(read_handle, write_handle)
        try:
            worker_handshake(endpoints, run_id=run_id)
        finally:
            endpoints.close()
    except Exception as exc:
        raise WorkerBootstrapError("Inherited Worker IPC handshake failed.") from exc
    return 0


def _run_protocol_self_check(package_root: Path, arguments: list[str]) -> int:
    """Exercise the closed A2.2 control exchange without importing source code."""
    if len(arguments) != 4 or arguments[0] != "--protocol-self-check":
        raise WorkerBootstrapError("Protocol self-check arguments are malformed.")

    if (package_root / _MANIFEST_NAME).is_file():
        verify_runtime_manifest(package_root)
    sys.path.insert(0, str(package_root))
    try:
        from wds_optimizer.algorithm_api.sandbox.ipc import (
            open_inherited_worker_pipes,
            parse_inherited_handle,
            worker_handshake,
        )
        from wds_optimizer.algorithm_api.sandbox.protocol import ProtocolSession, normalize_run_id

        read_handle = parse_inherited_handle(arguments[1])
        write_handle = parse_inherited_handle(arguments[2])
        run_id = normalize_run_id(arguments[3])
        endpoints = open_inherited_worker_pipes(read_handle, write_handle)
        try:
            handshake_ids = worker_handshake(endpoints, run_id=run_id)
            session = ProtocolSession(run_id, handshake_message_ids=handshake_ids)
            initialize = session.read_message(endpoints.reader, "host_to_worker")
            session.write_message(
                endpoints.writer, "worker_to_host", "initialized",
                {"api_version": 2},
                correlation_id=initialize["message_id"],
            )
            snapshot = session.read_message(endpoints.reader, "host_to_worker")
            metadata_hash = hashlib.sha256(
                json.dumps(
                    snapshot["payload"]["metadata"],
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            session.write_message(
                endpoints.writer, "worker_to_host", "source_verified",
                {
                    "source_sha256": snapshot["payload"]["source_sha256"],
                    "metadata_sha256": metadata_hash,
                },
                correlation_id=snapshot["message_id"],
            )
            session.read_message(endpoints.reader, "host_to_worker")
            # This test-only mode validates the fixed execute authorization
            # envelope, then exits without importing or invoking the snapshot.
        finally:
            endpoints.close()
    except Exception as exc:
        raise WorkerBootstrapError("Worker A2.2 protocol self-check failed.") from exc
    return 0



def _run_rpc_self_check(package_root: Path, arguments: list[str]) -> int:
    """Exercise the real Worker Remote Evaluator over inherited Windows pipes.

    This fixed test mode imports no source snapshot and dispatches no algorithm.
    The Host supplies a repository-owned fake Evaluator in the integration test.
    """
    if len(arguments) != 4 or arguments[0] != "--rpc-self-check":
        raise WorkerBootstrapError("RPC self-check arguments are malformed.")

    activate_verified_runtime(package_root)
    try:
        from wds_optimizer.algorithm_api.sandbox.evaluator_rpc_dto import (
            evaluation_to_payload, problem_from_payload, config_from_payload,
        )
        from wds_optimizer.algorithm_api.sandbox.remote_evaluator import WorkerRemoteEvaluator
        from wds_optimizer.algorithm_api.sandbox.ipc import (
            open_inherited_worker_pipes, parse_inherited_handle, worker_handshake,
        )
        from wds_optimizer.algorithm_api.sandbox.protocol import ProtocolSession, normalize_run_id

        read_handle = parse_inherited_handle(arguments[1])
        write_handle = parse_inherited_handle(arguments[2])
        run_id = normalize_run_id(arguments[3])
        endpoints = open_inherited_worker_pipes(read_handle, write_handle)
        try:
            handshake_ids = worker_handshake(endpoints, run_id=run_id)
            session = ProtocolSession(run_id, handshake_message_ids=handshake_ids)
            initialize = session.read_message(endpoints.reader, "host_to_worker")
            payload = initialize["payload"]
            if payload["api_version"] != 2:
                raise WorkerBootstrapError("RPC self-check requires API version 2.")
            problem = problem_from_payload(payload["problem"])
            config_from_payload(payload["config"])
            session.write_message(
                endpoints.writer, "worker_to_host", "initialized",
                {"api_version": 2}, correlation_id=initialize["message_id"],
            )

            snapshot = session.read_message(endpoints.reader, "host_to_worker")
            metadata_hash = hashlib.sha256(
                json.dumps(
                    snapshot["payload"]["metadata"], ensure_ascii=False,
                    sort_keys=True, separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            session.write_message(
                endpoints.writer, "worker_to_host", "source_verified",
                {
                    "source_sha256": snapshot["payload"]["source_sha256"],
                    "metadata_sha256": metadata_hash,
                }, correlation_id=snapshot["message_id"],
            )
            session.read_message(endpoints.reader, "host_to_worker")

            remote = WorkerRemoteEvaluator(
                problem, session, reader=endpoints.reader, writer=endpoints.writer,
                timeout_seconds=10.0,
            )
            try:
                population = [
                    [index for index in range(2)]
                    for _ in range(problem.n_variable_pipes)
                ]
                population_results = remote.evaluate_population(population)
                best_candidate = [1] * problem.n_variable_pipes
                best_evaluation = remote.evaluate(
                    best_candidate, return_hydraulics=True,
                )
                result_payload = {
                    "best_candidate": best_candidate,
                    "best_evaluation": evaluation_to_payload(best_evaluation),
                    "convergence": {
                        "best_cost": [float(population_results[0].cost), float(best_evaluation.cost)],
                        "best_violation": [float(population_results[0].violation), float(best_evaluation.violation)],
                        "best_feasible": [bool(population_results[0].feasible), bool(best_evaluation.feasible)],
                    },
                    "diagnostics": {"algorithm_specific": {
                        "rpc_self_check": True,
                        "population_costs": [float(item.cost) for item in population_results],
                        "host_nfe": remote.nfe,
                        "host_n_sim": remote.n_sim,
                    }},
                }
                session.write_message(
                    endpoints.writer, "worker_to_host", "complete",
                    {"result": result_payload},
                )
            finally:
                remote.close()
        finally:
            endpoints.close()
    except Exception as exc:
        # Preserve a concise diagnostic for the parent process. The bootstrap
        # deliberately avoids a traceback, but a generic message makes startup
        # failures (including inherited-handle and protocol errors) opaque.
        raise WorkerBootstrapError(
            f"Worker RPC self-check failed: {type(exc).__name__}: {exc}"
        ) from exc
    return 0




def _run_rpc_cancel_self_check(package_root: Path, arguments: list[str]) -> int:
    """Exercise cooperative cancellation through the real Worker RPC reader."""
    if len(arguments) != 4 or arguments[0] != "--rpc-cancel-self-check":
        raise WorkerBootstrapError("RPC cancellation self-check arguments are malformed.")

    try:
        activate_verified_runtime(package_root)
        from wds_optimizer.algorithm_api.context import OptimizationCancelled
        from wds_optimizer.algorithm_api.sandbox.evaluator_rpc_dto import (
            problem_from_payload, config_from_payload,
        )
        from wds_optimizer.algorithm_api.sandbox.remote_evaluator import WorkerRemoteEvaluator
        from wds_optimizer.algorithm_api.sandbox.ipc import (
            open_inherited_worker_pipes, parse_inherited_handle, worker_handshake,
        )
        from wds_optimizer.algorithm_api.sandbox.protocol import ProtocolSession, normalize_run_id

        read_handle = parse_inherited_handle(arguments[1])
        write_handle = parse_inherited_handle(arguments[2])
        run_id = normalize_run_id(arguments[3])
        endpoints = open_inherited_worker_pipes(read_handle, write_handle)
        try:
            handshake_ids = worker_handshake(endpoints, run_id=run_id)
            session = ProtocolSession(run_id, handshake_message_ids=handshake_ids)
            initialize = session.read_message(endpoints.reader, "host_to_worker")
            payload = initialize["payload"]
            if payload["api_version"] != 2:
                raise WorkerBootstrapError("RPC cancellation self-check requires API version 2.")
            problem = problem_from_payload(payload["problem"])
            config_from_payload(payload["config"])
            session.write_message(
                endpoints.writer, "worker_to_host", "initialized",
                {"api_version": 2}, correlation_id=initialize["message_id"],
            )

            snapshot = session.read_message(endpoints.reader, "host_to_worker")
            metadata_hash = hashlib.sha256(
                json.dumps(
                    snapshot["payload"]["metadata"], ensure_ascii=False,
                    sort_keys=True, separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            session.write_message(
                endpoints.writer, "worker_to_host", "source_verified",
                {
                    "source_sha256": snapshot["payload"]["source_sha256"],
                    "metadata_sha256": metadata_hash,
                }, correlation_id=snapshot["message_id"],
            )
            session.read_message(endpoints.reader, "host_to_worker")

            remote = WorkerRemoteEvaluator(
                problem, session, reader=endpoints.reader, writer=endpoints.writer,
                timeout_seconds=10.0,
            )
            try:
                try:
                    remote.evaluate_population([
                        [index for index in range(2)]
                        for _ in range(problem.n_variable_pipes)
                    ])
                except OptimizationCancelled:
                    if not remote.is_cancelled():
                        raise WorkerBootstrapError(
                            "RPC returned cancellation without the async cancel signal."
                        )
                    session.write_message(
                        endpoints.writer, "worker_to_host", "cancelled",
                        {"partial_result": None},
                    )
                else:
                    raise WorkerBootstrapError(
                        "Host did not cancel the outstanding Worker evaluation."
                    )
            finally:
                remote.close()
        finally:
            endpoints.close()
    except Exception as exc:
        raise WorkerBootstrapError(
            f"Worker RPC cancellation self-check failed: {type(exc).__name__}: {exc}"
        ) from exc
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run fixed bootstrap checks only; user plugin dispatch remains unavailable."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        package_root = validate_bootstrap_environment()
        if arguments == ["--self-check"]:
            return 0
        if arguments == ["--runtime-self-check"]:
            if package_root != Path(__file__).resolve().parent:
                raise WorkerBootstrapError(
                    "Runtime self-check requires the packaged runtime layout."
                )
            activate_verified_runtime(package_root)
            print(
                "WDS_WORKER_RUNTIME_OK "
                f"python={sys.version_info.major}.{sys.version_info.minor} "
                f"numpy={_NUMPY_VERSION}"
            )
            return 0
        if arguments and arguments[0] == "--ipc-self-check":
            return _run_ipc_self_check(package_root, arguments)
        if arguments and arguments[0] == "--protocol-self-check":
            return _run_protocol_self_check(package_root, arguments)
        if arguments and arguments[0] == "--rpc-self-check":
            return _run_rpc_self_check(package_root, arguments)
        if arguments and arguments[0] == "--rpc-cancel-self-check":
            return _run_rpc_cancel_self_check(package_root, arguments)
    except WorkerBootstrapError as exc:
        print(f"WDS_WORKER_BOOTSTRAP_ERROR: {exc}", file=sys.stderr)
        return EXIT_UNAVAILABLE

    if arguments:
        print(
            "WDS_WORKER_BOOTSTRAP_ERROR: unsupported bootstrap arguments.",
            file=sys.stderr,
        )
        return EXIT_INVALID_ARGUMENTS
    print(
        "WDS_WORKER_BOOTSTRAP_ERROR: Worker runtime dispatch is not "
        "implemented; plugin execution is unavailable.",
        file=sys.stderr,
    )
    return EXIT_UNAVAILABLE


if __name__ == "__main__":
    raise SystemExit(main())
