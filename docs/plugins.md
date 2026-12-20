# User-supplied algorithm plugins

**Current status: temporarily unavailable.** The application does not currently execute user-supplied plugin code.

## Why plugin execution is disabled

The previous plugin loader imported Python files directly into the WDS Host process. That gave plugin module code the Host process's access and privileges. A Python background thread did not provide process isolation.

The new Worker infrastructure is not yet connected to production plugin dispatch, and its runtime manifest deliberately sets `plugin_execution_enabled` to `False`. Until the Worker dispatch and protected-file access boundary are implemented and verified, the old in-process loader must not remain as an alternative execution route.

## Current behavior

- Built-in algorithms GA, PSO, DE and SADE remain available.
- Existing files in `~/.wds_optimizer/plugins/` (or `WDS_OPTIMIZER_PLUGINS_DIR`) are preserved.
- The application does not enumerate, read, import or execute those plugin files.
- The GUI reports that user plugins are unavailable.
- `wds-optimize plugins list` reports the disabled status.
- `wds-optimize plugins load` rejects the request before copying or importing the source.
- Setting `WDS_OPTIMIZER_DISABLE_PLUGINS` cannot enable plugin execution; it only provides an additional user-level disable switch.

Do not use an older application build to run untrusted plugin files as a workaround. Keep existing plugin source files if they are needed for later migration, but do not assume they are executable by the current release.

## Future supported execution path

Plugin execution will return only after all of the following are integrated and verified:

1. The selected source is snapshotted and identified by a cryptographic digest.
2. A fresh Worker process is launched before user-controlled code is imported.
3. The Worker receives only the curated public algorithm API and serialized inputs.
4. Protected WDS installation files are inaccessible to the Worker under the supported Windows threat model.
5. The Host remains authoritative for hydraulic evaluation and validates all Worker messages/results.
6. Failure, timeout and cancellation paths fail closed without an in-process fallback.

The old API v1 plugin loader and its `run(problem, config, ...)` callable contract are retained only as historical compatibility context. They are not a supported execution interface while Worker dispatch is unavailable. The supported Worker plugin contract will be documented after the API v2 dispatch integration is designed and tested.

## Security boundary

A separate process alone does not prevent reading files that the same Windows user can access. Plugin execution must not be re-enabled based solely on process creation, AppContainer profile creation, an ACL inspection helper, or a passing import-boundary test. Effective file access must be verified from inside the actual Worker identity against the packaged installation and approved workspace.
