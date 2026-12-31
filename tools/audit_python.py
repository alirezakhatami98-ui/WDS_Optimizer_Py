#!/usr/bin/env python3
"""Run pip-audit on the locks, honouring unexpired exceptions only."""
import datetime
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ignored = []
    lines = (ROOT / "requirements/audit-exceptions.txt").read_text(encoding="utf-8")
    for line in lines.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        advisory, expires, _reason = line.split(maxsplit=2)
        if datetime.date.fromisoformat(expires) < datetime.date.today():
            print(f"Exception for {advisory} expired on {expires}.", file=sys.stderr)
            return 1
        ignored += ["--ignore-vuln", advisory]
    status = 0
    for lock in ("desktop.lock", "dev.lock"):
        command = [sys.executable, "-m", "pip_audit", "-r",
                   str(ROOT / "requirements" / lock),
                   "--require-hashes", "--disable-pip", *ignored]
        status |= subprocess.run(command, check=False).returncode
    return status


if __name__ == "__main__":
    raise SystemExit(main())
