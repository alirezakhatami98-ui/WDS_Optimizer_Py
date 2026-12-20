# M1 — Algorithm Discovery and Execution-Route Inventory

**Date:** 2026-12-20  
**Branch:** `work/p2-windows-sandbox`  
**Baseline commit audited:** `cacfac8dbbeb687cd721309cc23b36f8dd0b40dc`  
**Scope authority:** `desktop-worker-minimum-scope-rebaseline-2026-12-20.md`  
**Status:** Repository-level inventory and characterization tests prepared. M1 exit criteria are **not met**: the legacy Host-side plugin execution route remains active.

## 1. Executive finding

Two materially different plugin/algorithm paths coexist:

1. **Legacy plugin path:** the desktop application and CLI discover user plugin files, import them with `importlib` in the current application process, register their `run` callables in the global legacy algorithm registry, and invoke those callables from the legacy experiment runner. GUI background execution uses a Python thread, not a separate OS process. This is a real Host-side arbitrary-code execution route.
2. **API v2 / Worker foundation:** static metadata parsing, a metadata-only API v2 registry, a callable-based API v2 runner, curated Worker runtime, bootstrap validation, IPC/RPC and coordinator/lifecycle components exist. However, the Worker bootstrap does not dispatch user plugins, the runtime manifest sets `plugin_execution_enabled` to false, and no production application module composes `SandboxRunCoordinator`.

The Worker infrastructure therefore does **not** currently redirect the existing desktop or CLI plugin workflow into the Worker. Legacy plugin module code and algorithm callables can execute in the Host process.

This is a repository source audit. It does not claim that Windows ACL/AppContainer behavior or packaged process isolation has been validated on the user's machine.

## 2. Legacy discovery, import and registration

| Step | Location | Observed behavior | Security classification |
|---|---|---|---|
| Plugin directory | `src/wds_optimizer/plugins.py:76-91` | Uses `WDS_OPTIMIZER_PLUGINS_DIR` or `~/.wds_optimizer/plugins/`. | Host-side source discovery. |
| Module import | `plugins.py:114-132` | Calls `spec.loader.exec_module(module)`. Module-level plugin code runs during import. | **Host code execution.** |
| Validation/registration | `plugins.py:186-293` | Imports first, then reads `ALGORITHM_META`, checks `run`, validates metadata/signature, and registers the callable. | Validation occurs after top-level code has run. |
| Directory discovery | `plugins.py:295-344` | Enumerates top-level `*.py` files and calls `load_plugin_from_file`. | Host-side discovery/import. |
| UI startup/reload/upload | `app/streamlit_app.py:802-892` | Discovers, reloads and loads uploaded plugins through the legacy loader. | Host process. |
| CLI startup/plugin management | `cli.py:633-694, 1079-1087` | CLI startup discovers plugins; plugin-load copies and loads a plugin. | CLI process, before optimization. |

The loader's own module documentation warns that plugins have full system access and are not sandboxed. The implementation confirms it: `exec_module` runs before metadata/signature validation. Invalid metadata does not make import safe.

## 3. Legacy algorithm invocation

The observed call chain is:

```text
GUI startup / upload / reload ─┐
                              ├─> plugins.discover_plugins()
CLI startup / plugins load ───┘        |
                                       v
                              load_plugin_from_file()
                                       |
                                       v
                              _import_module_from_path()
                                       |
                                       v
                              spec.loader.exec_module()
                                       |
                                       v
                              ALGORITHM_REGISTRY[short_id]["run"]
                                       |
                                       v
                              experiments.runner.run_experiment()
                                       |
                                       v
                              algo_fn(problem, config, ...)
```

Evidence:

- `src/wds_optimizer/plugins.py:114-132, 186-293, 295-344`
- `src/wds_optimizer/algorithms/registry.py:100-145`
- `src/wds_optimizer/experiments/runner.py:71-86, 194-198`

The experiment runner retrieves `ALGORITHM_REGISTRY[algo]["run"]` and invokes it directly. It does not create a process or route the call through IPC.

### Callers of the legacy experiment runner

| Entry point | Location | Route |
|---|---|---|
| Public programmatic API | `src/wds_optimizer/api.py:685-740` | `run_optimization` calls `run_experiment`. |
| Streamlit experiment UI | `src/wds_optimizer/app/streamlit_app.py:2683` | A `BackgroundJob` target calls `run_experiment`. |
| Single-parameter sensitivity | `src/wds_optimizer/sensitivity/runner.py:151-198` | Calls `run_experiment` for each value. |
| Batch sensitivity | `src/wds_optimizer/sensitivity/batch.py:326-396` | Calls `run_experiment` for each enabled row/value. |
| CLI run | `src/wds_optimizer/cli.py:376` and `api.py:685-740` | CLI calls `run_optimization`, reaching the same runner. |
| CLI sensitivity | `src/wds_optimizer/cli.py` sensitivity command | Uses the sensitivity batch runner, which reaches `run_experiment`. |

The Streamlit `BackgroundJob` uses `threading.Thread` (`src/wds_optimizer/app/jobs.py:1-20, 50-70`). A thread shares the Host interpreter, address space, imported modules and process identity; it is not a process boundary.

## 4. API v2 path and Worker activation

| Component | Location | Established behavior | Not established |
|---|---|---|---|
| Static metadata parser | `algorithm_api/plugin_metadata.py:95-150` | AST + `ast.literal_eval`; does not import/execute plugin module. | Does not run algorithm or create OS boundary. |
| Source snapshot | `algorithm_api/plugin_snapshot.py` | Bounded source read, UTF-8 decode and SHA-256 identity. Its module documentation says it does not execute plugin code or establish a sandbox. | Snapshot inherits parent DACL; it does not certify ACL security. |
| API v2 registry | `algorithm_api/registry.py` | Stores validated metadata only. | Does not load or execute algorithms. |
| API v2 runner | `algorithm_api/runner.py` | Invokes the callable passed to `run_algorithm` using an injected Evaluator protocol. | Not a process boundary; it executes in its caller's process. |
| Import-boundary tests | `tests/test_algorithm_api_worker_import_boundary.py` | Importing the API v2 runner in a fresh interpreter does not load Host/GUI modules. | Does not prove production Worker launch or plugin dispatch. |

### Curated runtime and bootstrap

- `worker_runtime_builder.py:20-35, 249-321` defines an explicit source allowlist containing API v2 models/context/metadata/runner and IPC/RPC components. It does not copy the legacy `plugins.py` loader or arbitrary user plugin files.
- `worker_runtime_builder.py:391` writes `"plugin_execution_enabled": False` into the manifest.
- `worker_bootstrap.py:212-250, 729-774` validates that flag and supports fixed self-check/RPC probe entry points only. Unsupported execution arguments are rejected; the default path reports that runtime dispatch is not implemented and plugin execution is unavailable.
- `tests/test_algorithm_api_worker_bootstrap.py` verifies isolated startup, rejection of unsupported execution arguments and unavailable default dispatch.

### Coordinator and production wiring

`algorithm_api/sandbox/run_coordinator.py:5, 68-70, 120-145, 198-245` defines an injected orchestration boundary. A `SecurityGate` is mandatory; a missing/failing gate cannot authorize Worker resume.

A source-tree scan found no production import, construction or call site for `SandboxRunCoordinator` outside its defining module. The coordinator is a tested/injected foundation, not a connected product execution route. The new M1 test guards this finding against unnoticed source-tree drift.

**Route conclusion:**
- Legacy GUI/API/CLI plugin execution: **Host process, active**.
- API v2 callable runner: **implemented, no production call site found**.
- Worker bootstrap: **self-check/RPC probes only; user-plugin dispatch unavailable**.
- Coordinator: **exists, requires SecurityGate, not production-wired**.
- The legacy route is not a Worker fallback; it is the existing independent public execution path and must be handled explicitly.

## 5. Host-only modules and import boundary

The legacy Host/application side imports WNTR, hydraulic simulation, optimization, Streamlit/GUI, application API and legacy algorithm registry modules. In particular:

- `src/wds_optimizer/api.py` imports WNTR, hydraulic simulation, problem construction and the legacy algorithm registry.
- `src/wds_optimizer/app/streamlit_app.py` imports Streamlit, WNTR, legacy registry, application API and plugin management.
- `src/wds_optimizer/cli.py` imports the legacy registry, public API and plugin loader.

The Worker bootstrap's forbidden prefixes include `wds_optimizer.api`, `wds_optimizer.hydraulics`, `wntr`, `streamlit` and `plotly`. This is consistent with the intended separation, but import checks do not prove filesystem denial, token restrictions, absence of unintended native handles or successful production launch under an enforced Windows identity.

## 6. Protected installation-file access

### Existing building blocks

| Component | Evidence | Actual scope |
|---|---|---|
| AppContainer profile | `sandbox/windows_appcontainer.py:1-4, 172-180` | Creates/owns a per-run profile/SID; does not create process, configure ACLs or claim sandboxing. |
| Suspended process | `sandbox/windows_process.py:1-5, 969-1000` | Creates a suspended AppContainer process; caller must establish separate ACL/quota gates before resume. |
| Resource factory | `sandbox/windows_resource_factory.py:40-58, 75-105` | Requires injected workspace factory; does not provision directories or enforce ACL/quota/storage isolation. |
| ACL inspector | `sandbox/windows_acl.py:1-4` | Read-only path/DACL feasibility inspection; does not grant access or prove isolation. |
| Native ACL probe | `sandbox/windows_acl_probe.py:1-30` | Test-only DACL change on one disposable directory beneath a fresh AppContainer LocalAppData; not a packaged-installation denial test. |
| Protected-file handle reader | `sandbox/service_win32_protected_file_api.py:1-4, 80-125` | Reads an already-open bounded file handle; does not open paths, change ACLs or establish Worker policy. |
| Protected-path traversal | `sandbox/service_win32_protected_path_walk.py:1-8, 236-321` | Handle-relative contract for a fixed protected registry path, not WDS installation-file isolation. |

### Missing proof

The audited code does not establish a production-connected policy that:

1. Identifies exact packaged WDS Host installation directories to protect.
2. Grants Worker read/execute only to curated runtime and required inputs.
3. Denies Worker reads of protected Host code/private application files.
4. Restricts writes to a run-specific workspace and all other Worker-writable locations.
5. Applies and verifies ACLs before process resume.
6. Tests effective allow/deny from inside the actual Worker identity against representative installed files.
7. Records supported Windows build, package layout, token, ACL and actual outcomes.

The AppContainer profile, process launcher, ACL inspector and disposable ACL probe are separate building blocks. Their existence must not be combined into a claim that protected installation-file access is already denied.

No authoritative protected-installation path allowlist or production workspace ACL provider was identified in the audited composition. Exact paths must be defined from the real packaging/install layout during M3, not guessed here.

## 7. Existing and new tests

Relevant existing tests:

- `tests/test_plugins.py` — legacy loader/discovery compatibility; not sandbox evidence.
- `tests/test_algorithm_api_plugin_metadata.py` — AST/literal parsing and non-execution of dynamic metadata expressions.
- `tests/test_algorithm_api_worker_import_boundary.py` — API v2 runner import isolation.
- `tests/test_algorithm_api_worker_bootstrap.py` — bootstrap validation and disabled plugin dispatch.
- `tests/test_algorithm_api_worker_runtime_builder.py` and `tests/test_algorithm_api_worker_runtime_manifest.py` — curated runtime and manifest.
- `tests/test_algorithm_api_sandbox_run_coordinator.py` — injected coordinator/SecurityGate ordering with test doubles, not production wiring.
- Windows ACL/AppContainer tests and opt-in probes — component evidence only, not packaged protected-installation denial.

New `tests/test_algorithm_api_m1_execution_route_inventory.py`:
1. Uses a harmless temporary marker to demonstrate module-level plugin code executes in the current Host/test process before metadata validation.
2. Tracks legacy import → registry callable → experiment-runner chain.
3. Tracks API, GUI, CLI and sensitivity call sites to the legacy runner.
4. Confirms the coordinator has no production composition site outside its defining module.
5. Confirms the API v2 runner has no product call site.

The first test intentionally characterizes unsafe current behavior. It must be replaced with a denial/Worker-boundary assertion when the legacy route is retired. A passing characterization test is not a security pass.

## 8. M1 focused validation

Run in PowerShell:

```powershell
python -m py_compile tests/test_algorithm_api_m1_execution_route_inventory.py

python -m pytest -q tests/test_algorithm_api_m1_execution_route_inventory.py tests/test_plugins.py tests/test_algorithm_api_plugin_metadata.py tests/test_algorithm_api_worker_import_boundary.py tests/test_algorithm_api_worker_bootstrap.py tests/test_algorithm_api_worker_runtime_builder.py tests/test_algorithm_api_worker_runtime_manifest.py tests/test_algorithm_api_sandbox_run_coordinator.py
```

These tests do not substitute for native Windows access tests. Actual effective-access validation belongs to M3 after protected installation paths and workspace policy are defined.

**Execution status:** tests are added but have not been executed in the user's Windows environment. No local test result is claimed.

## 9. M1 exit decision

**Deliverables:** repository-level route inventory and focused characterization tests prepared.

**M1 exit criteria: NOT MET.**

The required claim that production plugin code is not imported/executed in the Host is false in the current repository. The active legacy path is explicitly identified and covered by characterization tests.

The next implementation decision is not to activate the Worker. First, legacy plugin loading and dispatch must be retired, disabled or replaced behind a deliberate compatibility cutover, accounting for GUI/API/CLI/sensitivity behavior. Built-in algorithm execution must be preserved while ensuring that no user-supplied plugin callable can reach the legacy Host runner.

No production source, runtime policy or execution behavior is changed in this M1 audit package. Do not start M2 by enabling arbitrary user code until the M1 cutover decision and M3 protected-file access policy are resolved.
