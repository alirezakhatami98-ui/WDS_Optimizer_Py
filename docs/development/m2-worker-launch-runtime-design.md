# M2 — Minimal Packaged Worker Launch and Runtime

**Date:** 2026-12-20  
**Branch:** work/p2-windows-sandbox  
**Baseline:** 300bf3b532bf863db06700d069445842c2683b36  
**Scope authority:** desktop-worker-minimum-scope-rebaseline-2026-12-20.md  
**Status:** Implementation prepared; local Windows verification pending.

## 1. Decision

The existing PyInstaller application is an onedir Host executable. WDS_Optimizer.spec did not package an independent python.exe. Using sys.executable as the Worker interpreter would therefore be unsafe: in the packaged application it can point back to the Host executable.

M2 uses a separately bundled, official CPython 3.13.17 Windows x64 embeddable distribution:

- URL: https://www.python.org/ftp/python/3.13.17/python-3.13.17-embeddable-amd64.zip
- SHA-256: 0ba1ee4bfcbdc3a559d27e2e9ce76d04a7839947a23f46375872c755c0d463b8
- Provenance: Python.org Windows release manifest, entry pythonembed-3.13-64.

The existing curated Worker runtime builder supports the CPython 3.13 ABI and hash-pinned NumPy 2.2.6 CPython 3.13 wheel. The bundle has two sibling directories:

~~~text
worker-bundle/
  worker-python/
    python.exe
    python313.dll
    python3.dll
    python313.zip
    python313._pth
    ...
  worker-runtime/
    worker_bootstrap.py
    worker-runtime-manifest.json
    wds_optimizer/
    numpy/
    numpy.libs/
~~~

The embeddable interpreter's ._pth file is accepted only when its active import paths are exactly python313.zip and .; site activation and arbitrary path injection remain disabled.

## 2. Implementation

### 2.1 Reproducible bundle preparation

tools/prepare_worker_bundle.py:
- requires the official embeddable archive and existing hash-pinned NumPy 2.2.6 CPython 3.13 wheel as explicit local inputs;
- verifies the CPython archive SHA-256 before extraction;
- rejects traversal, absolute/drive paths, backslashes, symlinks, special files, encrypted members, duplicate/case-colliding names, oversized archives and excessive member counts;
- enforces both declared and actual expanded-size bounds while extracting;
- extracts into a fresh staging directory and publishes by atomic rename;
- builds the curated API v2 runtime with python_version=(3, 13);
- performs an isolated python.exe -I -S version/architecture smoke check;
- refuses to overwrite an existing destination.

The script does not download dependencies or execute plugin code.

### 2.2 Fixed bundle resolver and suspended launch

worker_bundle.py validates the fixed bundle layout, required interpreter files, runtime manifest policy, and isolated ._pth import-path policy without executing any bundle file.

create_suspended_packaged_worker(...) constructs the trusted SandboxConfig and delegates to the existing Windows process backend. It supplies only the fixed Worker bootstrap and --self-check. It returns a Worker whose primary thread is still suspended. It has no plugin-source argument, no resume call, no permissive gate, and no in-process fallback.

The existing native process backend remains responsible for:
- AppContainer process creation in suspended state;
- explicit environment construction (no inherited Host environment);
- exact inherited HANDLE allowlist when IPC is supplied by a later integration;
- Job Object configuration and read-back before returning the Worker;
- recovery ownership if setup or cleanup cannot prove process exit.

### 2.3 PyInstaller packaging

WDS_Optimizer.spec now includes worker-python and worker-runtime from build/worker-bundle as onedir data directories. It fails clearly if the prepared bundle is missing or either directory is not a normal directory. The Worker is not the Host executable and is not launched through sys.executable.

### 2.4 Test coverage

New tests cover:
- bundle directory/file layout;
- manifest policy and CPython/NumPy ABI mismatch;
- refusal of additional CPython import paths;
- fixed bootstrap argument construction;
- traversal, link/special-file, duplicate-path and hash rejection during archive preparation;
- bounded extraction and isolated ._pth policy.

Existing Windows process tests continue to cover the native API adapter, suspended state, Job Object ordering, one-shot authorization, process-exit confirmation and handle cleanup.

## 3. Build inputs

Obtain the CPython archive from the official URL above and the NumPy 2.2.6 CPython 3.13 Windows x64 wheel:

numpy-2.2.6-cp313-cp313-win_amd64.whl

Then run:

~~~powershell
python tools/prepare_worker_bundle.py --embeddable-python-zip .\build\deps\python-3.13.17-embeddable-amd64.zip --numpy-wheel .\build\deps\numpy-2.2.6-cp313-cp313-win_amd64.whl --destination .\build\worker-bundle
~~~

The bundle is a build artifact, not a Git-tracked binary dependency. The PyInstaller spec refuses to silently omit it.

## 4. Security and lifecycle boundary

M2 creates a real suspended Worker process. It does not authorize resume.

The Worker cannot be resumed until M3 supplies a production verifier that proves, for the exact run:
- the packaged Worker runtime is readable by the AppContainer identity;
- protected WDS Host installation files are not readable by that identity;
- only the designated workspace is writable;
- required ACLs are applied and read back before process activation;
- no unapproved inherited handles or ambient environment are exposed.

The synthetic _issue_resume_authorization helper remains a test-only seam. It is not used by the bundle launcher or product composition.

A native M2 launch probe may create the suspended process and close/terminate it without resuming. Successful creation proves only process creation and Job assignment; it does not prove M3 file isolation or that the Worker bootstrap has run.

## 5. Explicit non-goals

- No arbitrary plugin import, dispatch, or execution.
- No production SecurityGate or resume authorization.
- No AppContainer ACL changes or claim of protected-file denial.
- No Host Evaluator integration or algorithm result translation (M4).
- No TPM, Trust Registry, Windows Service, cloud sandbox, or P3 migration dependency.
- No in-process fallback.

## 6. M2 exit criteria

M2 is ready for local verification when:
- the pinned CPython embeddable archive and NumPy wheel build a complete bundle;
- the bundle resolver accepts only the expected runtime policy;
- a real Windows launch creates the expected AppContainer process suspended, assigns and verifies its Job Object, and closes it only after process exit is confirmed;
- no Worker activation or user plugin dispatch occurs.

Current disposition: source, tests, and PyInstaller bundle inclusion are committed for local verification. The native Windows launch and packaged PyInstaller build remain unverified until executed on the user's machine. M3 remains a mandatory independent gate before Worker resume.
