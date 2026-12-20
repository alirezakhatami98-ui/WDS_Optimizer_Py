# M2 — Minimal Packaged Worker Launch and Runtime

**Date:** 2026-12-20  
**Branch:** work/p2-windows-sandbox  
**Scope authority:** desktop-worker-minimum-scope-rebaseline-2026-12-20.md  
**Status:** Runtime bundle and native suspended-launch probe verified by user; actual PyInstaller onedir package build remains pending.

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
- requires the official embeddable archive and existing hash-pinned NumPy 2.2.6 CPython 3.13 Windows x64 wheel as explicit local inputs;
- verifies the CPython archive SHA-256 before extraction;
- rejects traversal, absolute/drive paths, backslashes, symlinks, special files, encrypted members, duplicate/case-colliding names, oversized archives and excessive member counts;
- enforces both declared and actual expanded-size bounds while extracting;
- extracts into a fresh staging directory and publishes by non-replacing directory rename;
- builds the curated API v2 runtime with python_version=(3, 13);
- performs an isolated python.exe -I -S version/architecture smoke check;
- refuses to overwrite an existing destination.

The script does not download dependencies or execute plugin code.

### 2.2 Fixed bundle resolver and suspended launch

worker_bundle.py validates the fixed bundle layout, required interpreter files, runtime manifest policy, and isolated ._pth import-path policy without executing any bundle file.

create_suspended_packaged_worker(...) constructs the trusted SandboxConfig and delegates to the existing Windows process backend. It supplies only the fixed Worker bootstrap and --self-check. It returns a Worker whose primary thread is still suspended. It has no plugin-source argument, does not issue resume authorization, and does not call resume(). A separate trusted verifier must authorize activation. No permissive gate or in-process fallback is added.

### 2.3 PyInstaller packaging

WDS_Optimizer.spec includes worker-python and worker-runtime from build/worker-bundle as onedir data directories. It fails clearly if the prepared bundle is missing or either directory is not a normal directory. The Worker is not the Host executable and is not launched through sys.executable.

### 2.4 Test coverage

Tests cover bundle layout and policy, fixed bootstrap arguments, archive path and link rejection, hash validation, bounded extraction, isolated ._pth policy, runtime-builder publication, and the opt-in native suspended-launch test.

## 3. Build inputs

Obtain the CPython archive from the official URL above and the NumPy 2.2.6 CPython 3.13 Windows x64 wheel:

numpy-2.2.6-cp313-cp313-win_amd64.whl

Then run:

~~~powershell
python tools/prepare_worker_bundle.py --embeddable-python-zip .\build\deps\python-3.13.17-embeddable-amd64.zip --numpy-wheel .\build\deps\numpy-2.2.6-cp313-cp313-win_amd64.whl --destination .\build\worker-bundle
~~~

The bundle is a build artifact, not a Git-tracked binary dependency. The PyInstaller spec refuses to silently omit it.

## 4. Security and lifecycle boundary

M2 creates a real suspended Worker process. It does not authorize resume. M3 must first prove runtime readability, protected Host-file denial, workspace-only write access, effective ACL read-back, token identity, and restricted handles/environment for the exact AppContainer identity.

The synthetic _issue_resume_authorization helper remains a test-only seam. It is not used by the bundle launcher or product composition. The native M2 launch probe does not use synthetic authorization and does not execute the bootstrap/plugin.

## 5. Explicit non-goals

- No arbitrary plugin import, dispatch, or execution.
- No production SecurityGate or resume authorization.
- No AppContainer ACL changes or claim of protected-file denial.
- No Host Evaluator integration or algorithm result translation (M4).
- No TPM, Trust Registry, Windows Service, cloud sandbox, or P3 migration dependency.
- No in-process fallback.

## 6. M2 exit criteria and current evidence

M2 requires the pinned runtime bundle to build, the resolver to accept only the expected policy, and a real Windows launch to create the AppContainer process suspended, verify Job Object assignment, and close it only after exit is confirmed. The actual PyInstaller onedir package must also include the independent Worker runtime and remain the final packaging check.

User-reported evidence on 2026-12-20:
- CPython archive SHA-256 matched the pinned value.
- The NumPy cp313 wheel was obtained and the Worker bundle preparation completed.
- The three required bundle paths (Worker interpreter, bootstrap, and runtime manifest) were confirmed present.
- Focused regression including runtime builder, bundle resolver, bundle preparation, and native-launch test: **35 passed, 1 skipped in 2.21s**.
- Earlier opt-in native Windows launch probe: **1 passed in 1.05s**. The probe created the AppContainer Worker process, verified it remained suspended, and closed it without activation.

**Still pending:** actual PyInstaller onedir package build and inspection of the resulting output. Therefore M2 is not yet marked complete. M3 remains a mandatory independent gate before any product Worker resume or user-plugin execution.
