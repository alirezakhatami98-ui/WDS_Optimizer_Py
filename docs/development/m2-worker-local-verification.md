# M2 — Local Verification Record

**Status:** Awaiting user-side Windows execution.

Run from the repository root in the active virtual environment.

## 1. Fetch and integrity-check the pinned CPython distribution

~~~powershell
New-Item -ItemType Directory -Force .\build\deps | Out-Null
Invoke-WebRequest -Uri "https://www.python.org/ftp/python/3.13.17/python-3.13.17-embeddable-amd64.zip" -OutFile .\build\deps\python-3.13.17-embeddable-amd64.zip
Get-FileHash .\build\deps\python-3.13.17-embeddable-amd64.zip -Algorithm SHA256
~~~

Expected SHA-256:

0BA1EE4BFCBDC3A559D27E2E9CE76D04A7839947A23F46375872C755C0D463B8

Do not continue if the hash differs.

## 2. Obtain the NumPy wheel

Use the official NumPy 2.2.6 CPython 3.13 Windows x64 wheel:

numpy-2.2.6-cp313-cp313-win_amd64.whl

The bundle builder verifies the wheel against its pinned SHA-256. Do not substitute another version or ABI.

## 3. Prepare the Worker bundle

~~~powershell
python tools/prepare_worker_bundle.py --embeddable-python-zip .\build\deps\python-3.13.17-embeddable-amd64.zip --numpy-wheel .\build\deps\numpy-2.2.6-cp313-cp313-win_amd64.whl --destination .\build\worker-bundle
~~~

Expected final line:

WDS_WORKER_BUNDLE_READY path=...

## 4. Static and unit regression

~~~powershell
python -m py_compile src/wds_optimizer/algorithm_api/sandbox/worker_bundle.py tools/prepare_worker_bundle.py tests/test_algorithm_api_worker_bundle.py tests/test_prepare_worker_bundle.py tests/test_algorithm_api_worker_native_launch.py

python -m pytest -q tests/test_algorithm_api_worker_bundle.py tests/test_prepare_worker_bundle.py tests/test_algorithm_api_worker_bootstrap.py tests/test_algorithm_api_worker_import_boundary.py tests/test_algorithm_api_worker_runtime_builder.py tests/test_algorithm_api_worker_runtime_manifest.py tests/test_algorithm_api_sandbox_windows_process.py tests/test_algorithm_api_sandbox_windows_appcontainer.py tests/test_algorithm_api_sandbox_windows_pipes.py tests/test_algorithm_api_sandbox_supervisor.py tests/test_algorithm_api_sandbox_run_coordinator.py tests/test_algorithm_api_worker_native_launch.py
~~~

The native probe is skipped unless explicitly enabled as shown below.

## 5. Native suspended-launch probe

~~~powershell
$env:WDS_WORKER_BUNDLE_ROOT = (Resolve-Path .\build\worker-bundle).Path
$env:WDS_RUN_WINDOWS_WORKER_LAUNCH_PROBE = "1"
python -m pytest -q tests/test_algorithm_api_worker_native_launch.py
Remove-Item Env:WDS_RUN_WINDOWS_WORKER_LAUNCH_PROBE
Remove-Item Env:WDS_WORKER_BUNDLE_ROOT
~~~

The probe creates a real AppContainer process, verifies that it is still suspended, and closes it without calling resume(). It does not use synthetic authorization or execute the bootstrap/plugin. If process creation is denied because the AppContainer cannot read the bundled interpreter or runtime, preserve the exact error; that is evidence for the M3 ACL design, not a reason to weaken the identity or bypass the gate. If cleanup cannot confirm process exit, the test deliberately does not delete the AppContainer profile.

## 6. Report

Send the complete output of:
- the archive hash;
- bundle preparation;
- py_compile;
- focused pytest;
- native probe;
- Git status and commit checks.

Do not mark M2 complete based only on unit tests or bundle preparation. Native launch evidence is still required.
