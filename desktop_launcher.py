"""Frozen entry point for the WDS Tauri desktop Python sidecar.

The same executable hosts both the JSON-lines desktop adapter and the
isolated plugin worker. Keep this dispatch compatible with
plugin_sandbox.host._default_command().
"""
from __future__ import annotations

import runpy
import sys
from pathlib import Path


def main() -> int:
    args = sys.argv[1:]

    if args and args[0] == "--desktop-adapter":
        if len(args) != 1:
            raise SystemExit("--desktop-adapter does not accept extra arguments")
        runpy.run_module("wds_optimizer.desktop_adapter", run_name="__main__")
        return 0

    if args and args[0] == "--plugin-worker":
        if len(args) != 2:
            raise SystemExit("--plugin-worker requires exactly one worker script path")
        worker_script = Path(args[1]).resolve()
        if not worker_script.is_file():
            raise SystemExit(f"Plugin worker entry point was not bundled: {worker_script}")
        sys.argv = [str(worker_script)]
        runpy.run_path(str(worker_script), run_name="__main__")
        return 0

    raise SystemExit(
        "Usage: wds-python-runtime.exe --desktop-adapter\n"
        "   or: wds-python-runtime.exe --plugin-worker <worker-script>"
    )


if __name__ == "__main__":
    raise SystemExit(main())
