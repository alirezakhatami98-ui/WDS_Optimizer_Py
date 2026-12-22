# Custom Algorithms

WDS Optimizer supports user-authored Python optimization algorithms through
the Algorithm Manager. A custom algorithm is registered from an explicitly
selected source file; it is not installed into the WDS Optimizer source tree.

## Registering a source file

1. Open **Manage** beside the algorithm selector.
2. In **Custom algorithms**, choose **Browse for .py file**.
3. Select a Python file from any location on the computer.
4. Choose **Inspect and register source**.
5. Review the displayed metadata and source path.
6. Choose **Approve and enable this exact revision** only after reviewing
   and trusting the code.

The selected source file remains at its original path. WDS Optimizer does
not copy, move, rewrite, or delete it. The original absolute path and a
metadata/hash snapshot are stored in the per-user registry:

- Windows: `%USERPROFILE%\.wds_optimizer\plugin_registry.json`
- Linux/macOS: `~/.wds_optimizer/plugin_registry.json`

The registry is separate from the in-memory algorithm registry and the
hash-based execution-consent store.

**The previous plugin-folder workflow is disabled.** Files placed in
`~/.wds_optimizer/plugins/` are ignored. The environment variable
`WDS_OPTIMIZER_PLUGINS_DIR` is no longer used. There is no automatic folder
scan, copy-to-folder installation, or folder-based trust lookup. Existing
files in that folder may still be selected manually by their original path.
Old folder-local trust/cache files are not migrated; re-register and approve
the exact current source revision through the new workflow.

## Inspection and execution approval are separate

Selecting **Inspect and register source** starts the restricted Worker to
import the module and read `ALGORITHM_META` and the `run()` signature.
Python module-level statements execute during import, so inspection itself
must be treated as running untrusted Python code. The Worker applies the
existing sandbox guardrails, but these are not an absolute OS security
boundary. The algorithm's `run()` entrypoint is not called during inspection.

Inspection and registration do **not** approve algorithm execution.
Execution requires a separate explicit approval tied to the exact SHA-256
of the source bytes. Editing the file changes its hash and does not inherit
the previous approval. A source file that changes after registration cannot
be enabled under its old registration; remove the registration and register
the current revision again. A future Refresh workflow is covered by G3.

Removing a custom algorithm from the manager removes only its WDS Optimizer
registration. It never deletes or changes the source file.

## Command-line workflow

The CLI uses the same original-path registry. It does not scan a plugin
folder or copy files.

Register and inspect:

```powershell
wds-optimize plugins load "C:\Users\you\Documents\my_algorithm.py"
```

List registered algorithms and their status:

```powershell
wds-optimize plugins list
```

Approve the exact registered source revision:

```powershell
wds-optimize plugins trust "C:\Users\you\Documents\my_algorithm.py"
```

For non-interactive approval, add `--yes` to the `trust` command only.
Remove a registration without deleting its source file:

```powershell
wds-optimize plugins remove "C:\\Users\\you\\Documents\\my_algorithm.py"
```

Only registered, hash-approved algorithms are restored into the runtime
and included in the CLI algorithm choices.

## Writing a plugin

New plugins should use API v2. Download the API v2 template from the
Algorithm Manager and edit it in an external Python IDE. The template uses
the public `AlgorithmResult`, `ConvergenceHistory`, `Evaluator`, and
`AlgorithmContext` contract.

The metadata must declare:

| Field | Meaning |
|---|---|
| `short_id` | Unique algorithm identifier |
| `display_name` | Human-readable name |
| `category` | Algorithm category |
| `paper_faithful` | Whether the implementation reproduces a paper |
| `description` | Short algorithm description |
| `references` | References or `["-"]` |
| `constraint_policy` | Supported comparison policy |
| `api_version` | `2` for new plugins |
| `params` | Parameters exposed to the optimizer |

The API v2 entrypoint is:

```python
def run(problem, config, *, evaluator, context) -> AlgorithmResult:
    ...
```

- `problem` is immutable public optimization data; it does not expose a
  WNTR model or private Host runtime.
- `config` contains the seed, population size, maximum generations, and
  declared scalar parameters.
- `evaluator` evaluates candidate designs and compares evaluations using
  the active constraint policy. The Host performs the real hydraulic work.
- `context` provides the seeded random generator, progress reporting, and
  cancellation checks.

Candidates are integer diameter indices with shape
`[NVariablePipes]` for one candidate and
`[NVariablePipes, NPopulation]` for a population.

API v1 remains supported for compatibility with existing user algorithms.
It uses the legacy entrypoint:

```python
def run(problem, config, *, progress_callback=None,
        cancel_callback=None, meta=None):
    ...
```

## Source export

The Algorithm Manager can export:

- The exact installed source of each built-in algorithm.
- The exact original bytes of a registered custom algorithm.
- The API v2 starter template.

Built-in algorithms are immutable and cannot be removed or overwritten.

## Sandbox and limitations

Plugin sandboxing is enabled by default. A plugin executes in a separate
Worker process and cannot make its own scores or feasibility authoritative.
The Host owns evaluation and validates the final candidate. On Windows,
the Worker process tree is managed with a Job Object and resource limits.

The sandbox is defense in depth, not a hard security boundary. An approved
plugin still runs with the permissions of the current user account. Do not
approve source code you do not trust.

The following are outside the current plugin workflow:

- Editing source inside WDS Optimizer.
- Installing arbitrary Python packages or plugin dependencies.
- ZIP-based multi-file plugin packages.
- Remote plugin marketplaces.
- Custom constraint-policy plugins.

Use an external IDE to edit the original source file. The read-only viewer
and in-manager Refresh lifecycle are implemented in the later G3 work
package.
