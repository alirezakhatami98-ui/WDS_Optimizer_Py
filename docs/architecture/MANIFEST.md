# M12 patch manifest

Baseline: `f08a1ab47e166d426b2ef38a4929df306cfecc4a`
(`feature/tauri-python-m11.7-integration-stabilization`)

## Apply

Use a branch under `feature/`, `fix/` or `ci/`, or the workflows will not run on push.

```powershell
git switch -c feature/m12-hardening f08a1ab47e166d426b2ef38a4929df306cfecc4a
git am --3way (Get-ChildItem ..\M12-patches\*.patch | Sort-Object Name).FullName
git diff --check f08a1ab4 HEAD
```

`git am` creates new commit SHAs. The ones below are those inside the patch files.

## Patches and Linux results

Each row is `python -m pytest -q` on a clean clone with the patches applied up to that point.

| # | SHA | Subject | passed / skipped / deselected |
|---|---|---|---|
| 1 | `52f172c2` | ci(desktop): add Windows desktop CI and declare the verified Rust MSRV | 1350 / 5 / 8 |
| 2 | `5f07a439` | fix(security)!: remove the in-process plugin execution path | 1351 / 5 / 8 |
| 3 | `60e1d894` | feat(lifecycle): contain the adapter in a Job Object and fail closed | 1357 / 5 / 8 |
| 4 | `ada527ba` | fix(security): verify API v2 convergence, bound transport, gate inspection | 1388 / 5 / 8 |
| 5 | `4bc6f567` | harden(permissions): narrow release-build and worker privileges | 1390 / 5 / 8 |
| 6 | `5dac18cf` | build(deps): hashed Python locks, advisory audits and CycloneDX SBOM | 1390 / 5 / 8 |
| 7 | `aa523fb8` | docs(perf): add a reproducible baseline and record M12 findings | 1390 / 5 / 8 |
| 8 | `c6044b99` | docs(m12): record hardening design, findings and Windows acceptance | 1390 / 5 / 8 |

## Files changed

**Patch 1**

    A	.github/workflows/desktop.yml
    M	desktop/README.md
    M	desktop/src-tauri/Cargo.toml

**Patch 2**

    M	docs/architecture/desktop-algorithm-manager-m10.md
    M	docs/development/algorithm-api-v2-contract.md
    M	docs/development/p3-api-v2-plugin-execution.md
    M	docs/development/plugin-sandbox-spec.md
    M	src/wds_optimizer/desktop_adapter.py
    M	src/wds_optimizer/plugin_sandbox/__init__.py
    M	src/wds_optimizer/plugin_sandbox/host.py
    M	src/wds_optimizer/plugins.py
    M	tests/conftest.py
    M	tests/test_desktop_adapter_protocol.py
    M	tests/test_gui_plugins.py
    M	tests/test_plugin_sandbox.py
    M	tests/test_plugins.py

**Patch 3**

    M	.github/workflows/desktop.yml
    M	desktop/src-tauri/Cargo.lock
    M	desktop/src-tauri/Cargo.toml
    M	desktop/src-tauri/src/lib.rs
    A	desktop/src-tauri/wds-process/Cargo.toml
    A	desktop/src-tauri/wds-process/src/cmdline.rs
    A	desktop/src-tauri/wds-process/src/fallback.rs
    A	desktop/src-tauri/wds-process/src/lib.rs
    A	desktop/src-tauri/wds-process/src/lifecycle.rs
    A	desktop/src-tauri/wds-process/src/tests.rs
    A	desktop/src-tauri/wds-process/src/windows.rs
    M	src/wds_optimizer/desktop_adapter.py
    M	src/wds_optimizer/plugin_sandbox/__init__.py
    M	src/wds_optimizer/plugin_sandbox/api_v2.py
    M	src/wds_optimizer/plugin_sandbox/host.py
    A	src/wds_optimizer/plugin_sandbox/workdirs.py
    M	src/wds_optimizer/plugin_sandbox/worker_main.py
    M	tests/test_plugin_sandbox.py
    A	tests/test_plugin_workdirs.py

**Patch 4**

    M	desktop/src/components/AlgorithmManagerPanel.tsx
    M	src/wds_optimizer/app/streamlit_app.py
    M	src/wds_optimizer/cli.py
    M	src/wds_optimizer/desktop_adapter.py
    M	src/wds_optimizer/plugin_sandbox/api_v2.py
    M	src/wds_optimizer/plugin_sandbox/host.py
    A	src/wds_optimizer/plugin_sandbox/host_record.py
    M	src/wds_optimizer/plugin_sandbox/protocol.py
    A	src/wds_optimizer/plugin_sandbox/static_inspect.py
    M	src/wds_optimizer/plugins.py
    A	tests/test_builtins_pass_host_verification.py
    M	tests/test_desktop_adapter_protocol.py
    A	tests/test_plugin_api_v2_integrity.py
    A	tests/test_plugin_inspection_consent.py
    M	tests/test_plugin_registration.py

**Patch 5**

    M	desktop/src-tauri/src/lib.rs
    M	desktop/src-tauri/tauri.conf.json
    M	src/wds_optimizer/plugin_sandbox/guard.py
    M	src/wds_optimizer/plugin_sandbox/host.py
    M	tests/test_plugin_sandbox.py

**Patch 6**

    A	.github/workflows/dependencies.yml
    M	.github/workflows/desktop.yml
    M	.github/workflows/test.yml
    A	docs/dependencies.md
    A	docs/sbom/wds-desktop.cdx.json
    A	requirements/audit-exceptions.txt
    A	requirements/desktop.lock
    A	requirements/dev.lock
    A	tools/audit_python.py
    A	tools/sbom.py

**Patch 7**

    A	docs/performance-m12.md
    A	tools/perf_baseline.py

**Patch 8**

    M	CHANGELOG.md
    A	docs/architecture/desktop-hardening-m12.md
    M	docs/architecture/desktop-python-ipc-v1.md
    M	docs/development/algorithm-api-v2-contract.md
    M	docs/development/continuous-integration.md
    A	docs/development/m12-windows-acceptance.md
    M	docs/development/plugin-sandbox-spec.md
    A	docs/security/m12-audit.md
    M	src/wds_optimizer/plugin_sandbox/consent.py

## Final-tree checks (Linux, Python 3.12.3, Rust 1.94.0)

| Check | Result |
|---|---|
| `python -m pytest -q` | 1390 passed, 5 skipped, 8 deselected |
| `npm run build` | passed |
| `npm run test:results`, `test:sensitivity` | 24 and 4 passed |
| `npm audit --package-lock-only` | 0 vulnerabilities |
| `python tools/audit_python.py` (at patch 6) | none, 1 accepted exception |
| `cargo fmt --all --check` | passed |
| `cargo test --locked -p wds-process` | 9 passed |
| `cargo check --all-targets`, Linux and `x86_64-pc-windows-gnu` | passed |
| ASCII guard from `lint.yml` | passed |
| Seeded PSO, GA, DE, SADE on `demo`, baseline vs M12 | identical except ID, timestamp, execution time |
| `pytest -m slow` (8 tests) | **not run** |
| Anything on Windows | **not run** |
| New GitHub workflows | **never executed** |

The Linux app build used a stub `icon.png` and a placeholder runtime folder.
Wine was tried for the Windows tests and crashed on startup in this container.

## Your 1354/1 and my 1350/5

Both runs collect the same 1355 tests; platform markers differ.
Command: `python -m pytest`. Mine: Python 3.12.3, Linux 6.18. Your environment
details were not supplied.

Skipped on Linux (they run on Windows), in `tests/test_plugin_sandbox.py`:
`test_win_struct_sizes`, `test_win_real_job_is_applied`,
`test_win_child_processes_are_blocked`, `test_win_memory_cap_is_enforced`,
`test_win_timeout_kills_the_whole_process_tree`.

Skipped on Windows by its marker: `test_no_job_object_off_windows`.

## CI on the baseline

`test.yml` (pytest on Ubuntu and Windows, CLI smoke) and `lint.yml` (ASCII guard)
are the existing coverage; neither builds Rust or the frontend. You report both
passed. I could not confirm it: the GitHub API rate-limited my requests.

## Existing tests that changed

- `tests/conftest.py` switched the sandbox off for the whole suite. It now only
  isolates the user data folder, and plugin tests approve explicitly.
- Tests for the removed opt-out were replaced by tests that it cannot be used.
- "Job assignment failure degrades with a warning" now asserts it fails closed.
- Two registration tests faked inspection through a mock that static reading
  bypasses; their source files now express the same cases.
- Mock signatures accept the new `allow_execution` argument.

## Pending Windows validation

`docs/development/m12-windows-acceptance.md` (in patch 8).
