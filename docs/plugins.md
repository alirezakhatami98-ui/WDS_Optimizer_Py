# Plugins

Add your own optimization algorithms to WDS Optimizer without
modifying the source code.

## Quick start

1. Copy `plugins/sample_plugin.py` (in the source repo) to your
   plugins directory:

   ```
   Windows:  %USERPROFILE%\.wds_optimizer\plugins\
   Linux:    ~/.wds_optimizer/plugins/
   macOS:    ~/.wds_optimizer/plugins/
   ```

   Override the location with `WDS_OPTIMIZER_PLUGINS_DIR=/some/path`.

2. Edit the file: change `ALGORITHM_META` and implement `run()`.

3. Approve it.  A plugin file only runs after you approve that exact
   file (see *Sandbox and approval* below).  The easiest way is to let
   the CLI copy and approve it in one step:

   ```
   wds-optimize plugins load my_plugin.py
   ```

   If you copied the file by hand, it is listed as *Awaiting approval*
   until you run `wds-optimize plugins trust my_plugin.py` (or press
   *Approve* in the GUI).

4. Verify it loaded:

   ```
   wds-optimize plugins list
   ```

5. Run it:

   ```
   wds-optimize run --inp net.inp --d D.txt --cost Cost.txt \
       --algo MyRandomSearch --pmin 30 --output out.json
   ```

In the GUI (v0.5.1), the algorithm appears in the "Algorithms to
run" dropdown with a `[P]` marker.

## Writing a plugin

A plugin is a single `.py` file with two exports:

```python
ALGORITHM_META = { ... }
def run(problem, config, *, progress_callback=None,
        cancel_callback=None, meta=None): ...
```

### ALGORITHM_META

Required keys:

| Key | Type | Description |
|-----|------|-------------|
| `short_id` | str | Unique id (used in `--algo`, GUI, API) |
| `display_name` | str | Human-readable name |
| `category` | str | Free-form category |
| `paper_faithful` | bool | True if this reproduces a paper |
| `description` | str | One-sentence summary |
| `references` | list[str] | Citations (`["-"]` if none) |
| `params` | list[dict] | Parameters shown in the GUI |
| `constraint_policy` | str | Must be a key of `CONSTRAINT_POLICIES` |
| `api_version` | int | Must be `1` |

Each param is a dict with:

| Key | Type | Description |
|-----|------|-------------|
| `key` | str | Session-state key (e.g. `"my_iters"`) |
| `name` | str | Short name |
| `display_name` | str | Label shown in the GUI |
| `type` | str | `float` / `int` / `choice` / `bool` |
| `default` | same as type | Default value |
| `description` | str | Help text |
| `maps_to` | `None` | **Required** for plugins |
| `min`/`max`/`step` | number | For `float`/`int` |
| `choices` | list | For `choice` |

**Plugins must use `maps_to: None`.**  Values are stored in
`config.extra[short_id]` and read inside `run()`:

```python
my_iters = config.extra.get("MyAlgo", {}).get("my_iters", 100)
```

### run()

```python
def run(problem, config, *, progress_callback=None,
        cancel_callback=None, meta=None):
    ...
    return score, full_position_m, convergence, feasible
```

| Argument | Meaning |
|----------|---------|
| `problem` | Dict (see `optimization/problem.py`) |
| `config` | `AlgorithmConfig` |
| `progress_callback` | Called at intervals with a dict |
| `cancel_callback` | Return True to stop gracefully |
| `meta` | Fill with NFE counters if desired |

Returns:

- `score` (float) — best objective value
- `full_position_m` (ndarray) — full diameter vector in metres
- `convergence` (ndarray) — best cost per generation
- `feasible` (bool)

The return contract is identical to the built-in algorithms.  Copy
from `de.py` for a working template.

## Helpers available inside run()

```python
from wds_optimizer.optimization.evaluate import evaluate_population
from wds_optimizer.optimization.policies import get_policy
from wds_optimizer.optimization.constraints import check_constraints
```

These are the same primitives the built-in algorithms use.

## Error handling

If a plugin fails to load, the app **does not crash**.  Failures are
reported:

```
wds-optimize plugins list
```

prints loaded, failed, and skipped plugins with error messages.

Common failure reasons:

| Error | Fix |
|-------|-----|
| Missing `ALGORITHM_META` | Add the dict |
| Missing `run` | Add the function |
| `api_version` mismatch | Set to `1` |
| `short_id` collision | Rename it |
| `run()` signature wrong | Accept `(problem, config)` plus optional kwargs |
| `maps_to` not None | Change to `None` |

## Reloading

CLI: each invocation runs discovery automatically.

GUI (v0.5.1): "Reload plugins" button in the sidebar.

## GUI

Once a plugin is in the plugins directory (or installed via
`wds-optimize plugins load`), it appears in the GUI's "Algorithms to
run" dropdown with a `[P]` prefix:

    [P] My Random Search

Select it like any built-in algorithm.  Its parameters appear in an
expander below, alongside a "View source code" section so you can
inspect exactly what the plugin does.

The sidebar's "🔌 Plugins" expander (inside section 3) provides:

- **🔄 Reload** — re-scan the plugins directory without restarting
  the app.
- **📂 Open folder** — opens the plugins directory in your file
  manager.
- **Load plugin from file** — pick a `.py` file from disk; *Install &
  approve* copies it into the plugins directory, approves that exact
  file and loads it.
- **List** of loaded, failed, skipped plugins, and files **awaiting
  approval** (with an *Approve* button each; they have not been run).

On first use, a security warning appears; you must acknowledge it
before managing plugins.

**Sweep limitation (v0.5.1):** the Parameter Sweep dropdown lists
only built-in algorithm parameters.  Sweeping plugin parameters is
planned for v0.6.

## Security

**Plugins are Python code with the permissions of your Windows
account.**  They can read files, make network requests, and consume
CPU/memory.  Only install plugins from sources you trust.

### Sandbox and approval (on by default)

Plugins are checked and run in a separate, limited process.  This is on
by default; set `WDS_PLUGIN_SANDBOX=0` to go back to the old behaviour
(plugin imported and run inside the app).  In PowerShell (this terminal
only; `set` does not work there, use `$env:`):

```
$env:WDS_PLUGIN_SANDBOX = "0"
```

**Approval.**  A plugin file is neither imported nor run until you
approve *that exact file* (its SHA-256 hash is remembered in
`plugin_consent.json` next to the plugins).  Editing the file asks
again.

- CLI: `wds-optimize plugins load my_plugin.py` copies the file and asks
  for approval (`--yes` in scripts).  A file you copied by hand shows up
  under *Awaiting approval* in `wds-optimize plugins list`; approve it
  with `wds-optimize plugins trust my_plugin.py`.
- GUI: *Install & approve uploaded plugin*, or the *Approve* button next
  to a file under *Awaiting approval*.

**Loading.**  The file is imported only inside the worker process (to
read `ALGORITHM_META`), never in the app.  The result is cached per file
hash in `plugin_inspect_cache.json`, so starting the app does not spawn
a process per plugin.

**While a plugin runs:**

- It **cannot report results**.  It only proposes candidate designs; the
  app evaluates every candidate itself, tracks the best design, builds
  the convergence curve and re-evaluates the design the plugin returns.
  The `score` and `convergence` your plugin returns are ignored (a
  warning is stored in `meta["extra"]["sandbox"]` if the score
  disagrees with the app's own evaluation).
- A crash, exception or infinite loop cannot take the app down.  A
  wall-clock timeout (default 30 min, `WDS_SANDBOX_TIMEOUT_S`) and an
  evaluation budget (default `5 x NS x (MaxGen + 1)`,
  `WDS_SANDBOX_MAX_EVALS`) stop runaway plugins, and *Stop* works even
  if the plugin ignores `cancel_callback`.
- It does not see the WNTR network (`problem["wn"]` does not exist) and
  cannot import the app's internals.
- **Windows resource limits:** memory per process is capped (default
  2 GB, `WDS_SANDBOX_MEMORY_MB`), the plugin cannot start new processes,
  and the whole process tree is killed on timeout, on Stop, or if the
  app closes or crashes.  If the limits cannot be applied the run
  continues with a warning (`process_limits` is `job_object` or `none`).
- **Soft guard:** writing or deleting files outside the run's private
  work folder, starting processes, using the network and loading native
  libraries are refused with a `PermissionError` that says why.
  Reading files is allowed.

What changes for plugin authors:

- `evaluate_population(Pop, problem, cache)` still works (it asks the
  app to evaluate); the `cache` argument is ignored, and it cannot be
  called while the file is being imported.
- Only these imports from the app are available:
  `wds_optimizer.optimization.evaluate`, `...optimization.policies`
  and `...algorithms.config`.  `check_constraints` is not available
  (it needs hydraulic results; `evaluate_population` already returns
  the violation).
- `print()` output goes to a log, not to the console.
- To save data, write inside the current working directory (a private
  temporary folder that is deleted after the run), or return it in
  `meta["extra"]`.

What it does **not** give you: it is a guardrail, not a security
boundary.  An approved plugin still runs with your account's
permissions, and a determined plugin can get around an audit hook (for
example with native code).  The real protection is approving only
plugins you trust.

## Sharing a plugin

Send the `.py` file.  The recipient copies it to their plugins
directory.  No packaging or versioning needed (v0.5).

## Roadmap

- v0.6: package plugins (folder with multiple files), sandbox
- v1.0: plugin versioning, marketplace