# M1 — Algorithm Discovery and Execution-Route Inventory

**Date:** 2026-12-20  
**Branch:** `work/p2-windows-sandbox`  
**Audit baseline:** `178dc55c7cfedcfd5533e4742096a27c2fbfa197`  
**Scope authority:** `desktop-worker-minimum-scope-rebaseline-2026-12-20.md`  
**Status:** Legacy Host-side plugin execution route retired from the supported GUI/CLI plugin workflow. Focused regression tests are added; local Windows execution remains pending.

## 1. Executive result

The initial audit identified a critical legacy path: `plugins.py` imported user plugin modules in the Host process, registered their callables in the global legacy algorithm registry, and `experiments.runner.run_experiment` invoked those callables directly. GUI, CLI, public API and sensitivity entry points reached that runner. A background thread did not provide process isolation.

The M1 remediation now makes the plugin subsystem fail closed:

- `plugins.py` no longer imports `importlib`, creates module specs, calls `exec_module`, reads plugin source, enumerates plugin directories or registers user callables.
- `discover_plugins` returns a disabled report without touching the plugin directory.
- `load_plugin_from_file` returns `skipped` without opening or importing the supplied path.
- The Streamlit plugin panel reports that user plugins are unavailable and does not expose the legacy upload/reload flow.
- The CLI plugin-load command rejects the request before copying the source file. The CLI plugin-list command reports the disabled status.
- Built-in algorithms GA, PSO, DE and SADE remain registered and continue to use the existing trusted algorithm runner.
- Existing user plugin source files are preserved; no files are deleted.
- Worker plugin dispatch remains disabled. No in-process fallback is introduced.

This is a repository-level software-route change. It does **not** prove the M3 Windows protected-file access boundary.

## 2. Route inventory

### 2.1 Legacy route found and retired

| Step | Previous behavior | M1 disposition |
|---|---|---|
| Directory discovery | `plugins.discover_plugins` enumerated `*.py` in the configured plugin directory. | Disabled; it does not enumerate the directory. |
| Module import | `_import_module_from_path` used `importlib.util.spec_from_file_location` and `exec_module`. | Import helper and imports removed. |
| Metadata validation | Loader inspected `ALGORITHM_META` after importing the module. | No source is read; the legacy loader returns `skipped`. |
| Registry insertion | Plugin `run` callable was inserted into `ALGORITHM_REGISTRY`. | No plugin registration occurs. |
| Algorithm invocation | `experiments.runner.run_experiment` called the registry callable in the caller's process. | Runner remains for built-in algorithms; plugin subsystem can no longer insert user callables. |
| GUI plugin workflow | Startup/reload/upload called discovery/loader. | Panel reports plugins unavailable and returns before legacy management controls. |
| CLI plugin workflow | CLI startup discovered plugins; `plugins load` copied and imported source. | Discovery is fail-closed; load rejects before copy/import. |

### 2.2 Trusted built-in execution routes retained

The existing trusted execution paths remain:

| Entry point | Source | Behavior |
|---|---|---|
| Public API | `src/wds_optimizer/api.py` | `run_optimization` calls the legacy experiment runner for registered built-ins. |
| Streamlit experiment UI | `src/wds_optimizer/app/streamlit_app.py` | Runs the built-in experiment target through `BackgroundJob`. |
| Single-parameter sensitivity | `src/wds_optimizer/sensitivity/runner.py` | Calls the experiment runner for selected registered algorithms. |
| Batch sensitivity | `src/wds_optimizer/sensitivity/batch.py` | Calls the experiment runner for enabled rows. |
| CLI run | `src/wds_optimizer/cli.py` | Calls `run_optimization`; plugin IDs are no longer added to algorithm choices. |

The Streamlit `BackgroundJob` uses `threading.Thread`. This remains acceptable for trusted built-in algorithms; it is not treated as an isolation boundary for untrusted code.

### 2.3 API v2 and Worker path

| Component | Current state | M1 conclusion |
|---|---|---|
| Static metadata parser | AST + `ast.literal_eval`; does not execute plugin source. | Safe metadata-only helper, not an execution route. |
| Plugin source snapshot | Bounded source read and SHA-256 identity; explicitly does not establish an OS sandbox or DACL. | Not a security boundary. |
| API v2 registry | Metadata-only. | Does not load or execute user algorithms. |
| API v2 runner | Invokes an injected callable in its caller's process. | Must be called from Worker after dispatch is implemented; not a process boundary itself. |
| Curated Worker runtime | Explicit allowlist; excludes legacy `plugins.py` and arbitrary user plugin files. | Useful Worker foundation. |
| Worker manifest/bootstrap | `plugin_execution_enabled=False`; default dispatch reports unavailable. | User code remains disabled. |
| `SandboxRunCoordinator` | Requires injected `SecurityGate`; no production composition site outside its defining module was found. | Not connected to product dispatch. |

### 2.4 Supported execution-route conclusion

- User plugin source through the supported GUI/CLI plugin subsystem: **disabled without reading or importing the source**.
- Built-in algorithms: **remain executable through the trusted legacy runner**.
- API v2 runner: **implemented but has no production call site**.
- Worker bootstrap: **self-check/RPC probe entry points only; user-plugin dispatch unavailable**.
- Coordinator: **exists but is not production-wired**.
- No in-process fallback is available through the plugin subsystem.

The M1 tests scan the production source tree for coordinator composition and API v2 runner call sites so that future wiring changes require an inventory update.

## 3. Host-only modules and import boundary

The Host application imports WNTR, hydraulic simulation, optimization, Streamlit/GUI, application API and the built-in algorithm registry. The Worker bootstrap's forbidden prefixes include `wds_optimizer.api`, `wds_optimizer.hydraulics`, `wntr`, `streamlit` and `plotly`.

The import-boundary tests establish module-loading constraints in a fresh interpreter. They do not prove filesystem denial, token restrictions, absence of unintended native handles, or successful production launch under an enforced Windows identity.

## 4. Protected installation-file access audit

Existing components remain limited building blocks:

| Component | Actual scope |
|---|---|
| `windows_appcontainer.py` | Creates/owns a per-run AppContainer profile/SID; does not configure ACLs or create a process. |
| `windows_process.py` | Creates a suspended AppContainer process; caller must establish separate ACL/quota gates before resume. |
| `windows_resource_factory.py` | Requires an injected workspace factory; does not provision directories or enforce ACL/quota/storage isolation. |
| `windows_acl.py` | Read-only path/DACL feasibility inspection; does not grant access or prove isolation. |
| `windows_acl_probe.py` | Test-only DACL probe against a disposable AppContainer LocalAppData directory, not the packaged WDS installation. |
| `service_win32_protected_file_api.py` | Reads an already-open bounded file handle; does not open paths or change ACLs. |
| `service_win32_protected_path_walk.py` | Handle-relative traversal contract for a fixed protected registry path, not WDS installation-file isolation. |

M3 still needs to identify exact protected packaged-installation paths, define the Worker-readable runtime/input and writable workspace, apply ACLs before resume, and test effective allow/deny from inside the actual Worker identity. No claim of protected-file isolation is made by M1.

## 5. Changed files

Production changes:

- `src/wds_optimizer/plugins.py` — removed in-process module import/validation/registration; fail-closed compatibility facade.
- `src/wds_optimizer/app/streamlit_app.py` — plugin panel reports temporary unavailability and does not expose legacy loading controls.
- `src/wds_optimizer/cli.py` — plugin load rejects before copying; list reports disabled status.

Tests:

- `tests/test_plugins.py` — replaced legacy successful-load expectations with no-read/no-import/no-execution tests.
- `tests/test_gui_plugins.py` — verifies GUI discovery does not register or execute user plugin files.
- `tests/test_algorithm_api_m1_execution_route_inventory.py` — verifies the fail-closed loader, trusted built-in runner call sites, lack of production coordinator wiring and lack of API v2 runner call sites.

Documentation:

- `docs/plugins.md` — documents temporary unavailability and the future security gates.
- `docs/development/m1-execution-route-inventory.md` — this inventory and M1 disposition.

No Worker dispatch, AppContainer policy, protected-file ACL, IPC protocol or runtime manifest behavior was enabled or changed.

## 6. Focused validation

Run in PowerShell:

```powershell
python -m py_compile src/wds_optimizer/plugins.py src/wds_optimizer/app/streamlit_app.py src/wds_optimizer/cli.py tests/test_plugins.py tests/test_gui_plugins.py tests/test_algorithm_api_m1_execution_route_inventory.py

python -m pytest -q tests/test_algorithm_api_m1_execution_route_inventory.py tests/test_plugins.py tests/test_gui_plugins.py tests/test_algorithm_api_plugin_metadata.py tests/test_algorithm_api_worker_import_boundary.py tests/test_algorithm_api_worker_bootstrap.py tests/test_algorithm_api_worker_runtime_builder.py tests/test_algorithm_api_worker_runtime_manifest.py tests/test_algorithm_api_sandbox_run_coordinator.py tests/test_algorithm_api_runner.py tests/test_runner.py
```

The tests are committed but have not been executed in the user's Windows environment. No local pass result is claimed.

## 7. M1 exit decision

**Implementation disposition:** the supported legacy user-plugin import/execute routes have been disabled; trusted built-in algorithm execution remains intact.

**M1 repository criteria:** implementation and regression coverage are prepared. Final closure is pending the user's focused Windows test run and any resulting corrections.

**M3 remains open:** protected installation-file access must still be established and proven from inside the actual Worker. Worker plugin execution must remain disabled until M3 and the subsequent Worker dispatch/integration gates are satisfied.
