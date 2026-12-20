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
python -m py_compile src/wds_optimizer/algorithm_api/sandbox/worker_bundle.py tools/prepare_worker_bundle.py tests/test_algorithm_api_worker_bundle.py tests/test_prepare_worker_bundle.py

python -m pytest -q tests/test_algorithm_api_worker_bundle.py tests/test_prepare_worker_bundle.py tests/test_algorithm_api_worker_bootstrap.py tests/test_algorithm_api_worker_import_boundary.py tests/test_algorithm_api_worker_runtime_builder.py tests/test_algorithm_api_worker_runtime_manifest.py tests/test_algorithm_api_sandbox_windows_process.py tests/test_algorithm_api_sandbox_windows_appcontainer.py tests/test_algorithm_api_sandbox_windows_pipes.py tests/test_algorithm_api_sandbox_supervisor.py tests/test_algorithm_api_sandbox_run_coordinator.py
~~~

## 5. Native suspended-launch probe

The native AppContainer launch probe must create the process suspended and close it without calling resume(). It must not use the synthetic test authorization helper to activate a production Worker. The probe will be run only after the bundle build and focused regression are clean; it is not yet included in the default test command.

## 6. Report

Send the complete output of:
- the archive hash;
- bundle preparation;
- py_compile;
- focused pytest;
- Git status and commit checks.

Do not mark M2 complete based only on unit tests or bundle preparation. Native launch evidence is still required.
