"""Fail-closed entry point for the trusted API v2 Worker bootstrap.

This module deliberately imports only the Python standard library. It does
not import the application package, load plugin source, or add paths to
sys.path. The packaged layout places this file beside the curated
wds_optimizer package; the source-tree layout is supported for development
self-checks only.
"""

from __future__ import annotations

import sys
from pathlib import Path
from collections.abc import Sequence


MINIMUM_PYTHON = (3, 11)
MAXIMUM_PYTHON_EXCLUSIVE = (3, 14)

EXIT_INVALID_ARGUMENTS = 64
EXIT_UNAVAILABLE = 78

_FORBIDDEN_MODULE_PREFIXES = (
    "wds_optimizer.api",
    "wds_optimizer.hydraulics",
    "wntr",
    "streamlit",
    "plotly",
)


class WorkerBootstrapError(RuntimeError):
    """Raised when trusted Worker startup prerequisites are not satisfied."""


def _module_is_loaded(prefix: str) -> bool:
    return any(
        name == prefix or name.startswith(prefix + ".")
        for name in sys.modules
    )


def _locate_worker_package_root() -> Path:
    """Locate either a packaged curated runtime or the development source."""
    bootstrap_dir = Path(__file__).resolve().parent
    packaged_root = bootstrap_dir / "wds_optimizer"
    if (
        (packaged_root / "__init__.py").is_file()
        and (packaged_root / "algorithm_api" / "runner.py").is_file()
    ):
        return bootstrap_dir

    # Development-only fallback. The runtime builder copies this bootstrap
    # beside a curated package, so production startup should take the branch
    # above and never expose the complete Host source tree.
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
    """Validate interpreter isolation and locate the Worker package root.

    The returned path is informational and is deliberately not inserted into
    sys.path. Runtime path activation will be implemented as a separate,
    explicit step after the packaged runtime has been verified.
    """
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
            "Unsupported Worker Python version "
            f"{version[0]}.{version[1]}; expected >=3.11 and <3.14."
        )

    executable = Path(sys.executable)
    if not executable.is_absolute() or not executable.is_file():
        raise WorkerBootstrapError(
            "Worker interpreter path must identify an existing absolute file."
        )

    loaded = [
        prefix
        for prefix in _FORBIDDEN_MODULE_PREFIXES
        if _module_is_loaded(prefix)
    ]
    if loaded:
        raise WorkerBootstrapError(
            "Host-only or GUI modules were loaded before Worker bootstrap: "
            + ", ".join(loaded)
        )

    return _locate_worker_package_root()


def main(argv: Sequence[str] | None = None) -> int:
    """Run the bootstrap self-check; never dispatch plugin code in A1."""
    arguments = list(sys.argv[1:] if argv is None else argv)

    try:
        validate_bootstrap_environment()
    except WorkerBootstrapError as exc:
        print(f"WDS_WORKER_BOOTSTRAP_ERROR: {exc}", file=sys.stderr)
        return EXIT_UNAVAILABLE

    if arguments == ["--self-check"]:
        return 0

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
