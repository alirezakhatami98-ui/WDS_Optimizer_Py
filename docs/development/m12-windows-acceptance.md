# M12 Windows acceptance

Run in PowerShell from the repository root. Every item is **pending** until run.

## 1. Environment and automated tests

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r requirements/dev.lock
python -m pip install --no-deps -e .
python -m pytest tests -q -rs
rustup toolchain install 1.94.0 --profile minimal
cd desktop/src-tauri
$env:WDS_TEST_PYTHON = (Resolve-Path ..\..\.venv\Scripts\python.exe).Path
cargo +1.94.0 test --locked -p wds-process -- --nocapture
cd ..
npm ci
npm run test:results
npm run test:sensitivity
npm run build
cd ..
```

Expected, predicted from the Linux run and your baseline: pytest 1394 passed,
1 skipped, 8 deselected; cargo 12 passed, including three `job::` tests.

## 2. Orphan processes

Define once:

```powershell
function Get-Wds {
  Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -match 'wds_optimizer\.desktop_adapter|--desktop-adapter|worker_main\.py' } |
    Select-Object ProcessId, ParentProcessId, Name, CommandLine
}
```

Create a slow plugin to keep a worker alive:

```powershell
@'
import time
ALGORITHM_META = {"api_version": 2, "short_id": "SLOW", "display_name": "Slow",
    "category": "Custom", "description": "M12 test", "references": ["-"],
    "params": [], "paper_faithful": False, "constraint_policy": "deb_prefers"}
def run(problem, config, *, evaluator, context):
    while True:
        context.raise_if_cancelled()
        time.sleep(0.2)
'@ | Set-Content -Encoding utf8 $env:USERPROFILE\slow_plugin.py
```

Start with `cd desktop; npm run tauri dev`. Register and approve the file in
Algorithm Manager and start a run with it. `Get-Wds` must list an adapter and a
worker. For each case, start again first, then check `Get-Wds` returns nothing
within about 15 s (or, for the adapter case, as stated):

| Case | Action | Expected |
|---|---|---|
| Normal close | Close the window during a run | Nothing left |
| Crash | `Stop-Process -Name wds-desktop -Force` | Nothing left |
| Adapter killed | `Stop-Process -Id <adapter id> -Force` | Worker gone; UI reports the adapter exited; restart works |
| Cancel | Press Cancel | Worker gone, adapter stays |
| Hung adapter | Suspend the adapter in Resource Monitor, then close | Nothing left after about 10 s |

Repeat "Normal close" and "Crash" with a packaged build (`npm run tauri build`,
then run the installed or `target\release` application). Remove the SLOW
registration in Algorithm Manager afterwards.

## 3. Behaviour

- Register a file that sets `ALGORITHM_META = dict(...)`: a consent prompt
  appears. Cancel registers nothing. Accepting registers it as untrusted.
- Register the slow plugin: no prompt.
- Release build with `$env:WDS_DESKTOP_PYTHON = "C:\Windows\System32\notepad.exe"`
  set before launch: the bundled runtime is still used.
- DevTools console in dev and packaged builds shows no CSP violations.
- Open an INP through the dialog; export over an existing file, confirm, and
  check the content. Repeat to a FAT/exFAT or network drive.
- Your existing plugins, approvals and History are still listed.
- Run one PSO, GA, DE and SADE optimization with a fixed seed on the baseline
  and on M12: results must be identical.
