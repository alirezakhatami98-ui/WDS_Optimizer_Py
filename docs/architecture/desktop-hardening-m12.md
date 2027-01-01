# Desktop hardening (M12)

## Process ownership

```text
wds-desktop (Rust)            owns the outer Job Object: kill-on-close
 +- Python adapter            created already inside that job
     +- plugin worker         also in an inner job owned by the adapter
```

On Windows the adapter is created with `CreateProcessW` and
`PROC_THREAD_ATTRIBUTE_JOB_LIST`, so it is a job member before it runs. It
inherits only its three pipe handles. If the job cannot be applied, no process
is created. The Tauri process and WebView2 are not in the job.

Shutdown: send `shutdown`, wait 10 s, terminate the job. The job is terminated
after a clean exit too, so no descendant survives. If the desktop process
crashes, Windows closes the job handle and kills the tree. An adapter that
exits by itself has its job terminated by a watcher thread.

Writes to the adapter go through a bounded queue on their own thread. Start and
stop run off the main thread; the final stop at application exit does not.
Events from a replaced adapter are dropped.

The containment code is the `desktop/src-tauri/wds-process` crate. It has no
Tauri dependency, so its tests start on Windows without an app manifest.
Other platforms are for development: only the direct child is terminated.

## Worker

Job create, assign, resume or process-count lock failure stops the run with
`SandboxContainmentError`. The worker sends `hello`, then waits for `start`,
which the Host sends after the lock, so no plugin code runs before it.

Host writes are queued (8 messages), so the wall limit and cancel still work
when a worker stops reading. The limit is not checked while the Host is inside
one hydraulic evaluation batch.

## API v2 convergence

| Supplied by the algorithm | Verified by the Host |
|---|---|
| Number and order of rows | Each row's `(best_cost, best_violation, best_feasible)` matches one Host evaluation of this run |
| Which incumbent a row shows (monotonic or not) | Final candidate's score |
| `diagnostics` (untrusted) | Live `best_cost`, `best_violation`, `feasible`, `convergence` |
| Other live metrics | Live `nfe` |

Tolerance: relative 1e-6, absolute 1e-9, so float32 histories pass. A row with
`best_cost=+inf` and not feasible means "no incumbent yet". An unbacked final
row fails the run; unbacked live values are dropped. Values that are not an
evaluated design, such as a population mean, are outside the contract.

## Inspection and consent

1. The file is parsed, not run. Literal `ALGORITHM_META` and an undecorated
   module-level `run` are enough.
2. Otherwise the user is asked to consent to running its top level in the
   Worker. This grants no execution trust.
3. Execution still needs approval of the exact SHA-256. The module is then
   inspected again in the Worker, and must keep its registered `short_id`.

Static reading checks neither imports nor runtime values; those are checked
after approval.

## Permissions

| Restriction | Enforced by |
|---|---|
| Process tree lifetime | Windows Job Object |
| Worker memory and child-process count | Windows Job Object |
| Inherited handles of the adapter | Windows |
| Worker file writes, reads, network, process start | Python audit hook (bypassable) |
| Filtered environment, private profile variables, `-I` | Application |
| Webview capabilities and CSP | Tauri / WebView2 |
| Bundled runtime only in release builds | Application |

Normal use needs no administrator rights. M12 changes no ACLs or accounts.

## Residual risks

- The worker runs as the current user. A hostile approved plugin, or one whose
  top level the user consented to run, can bypass the audit hook and reach
  anything the user can. A restricted token or AppContainer is not implemented.
- Application commands are available to the main window without per-command
  Tauri permissions.
- A killed adapter leaves its run folder until a later start, at least one hour
  old, sweeps it. Folders from before M12 are never removed.
- CSV exports do not neutralise cells that begin with `=`.
- Plugin registry and consent stay in `~/.wds_optimizer`, shared with the CLI.
  M12 migrates and deletes no user data.
