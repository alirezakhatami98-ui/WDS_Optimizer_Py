# Desktop Python IPC Protocol v1

**Status:** M5.4 implementation validated locally; M5.5 integration stabilization in progress.  
**Protocol version:** 1  
**Transport:** one UTF-8 JSON object per line over the Python process's stdin/stdout.  
**Maximum frame:** 16 MiB, excluding the newline delimiter.

## 1. Process boundary

The Tauri Rust layer owns the Python child process. The React frontend cannot launch processes or access general-purpose shell APIs. It invokes three narrow Tauri commands:

- **start_python_adapter:** start the adapter if it is not already running.
- **send_python_adapter_message:** write one JSON line, within the configured size limit, to adapter stdin.
- **stop_python_adapter:** request graceful shutdown, then force-stop the direct child after a bounded wait.

During development, the launcher resolves the repository root from the Tauri manifest directory, prefers the repository's .venv/Scripts/python.exe, and accepts WDS_DESKTOP_PYTHON as an explicit development override. It launches:

~~~powershell
python -u -m wds_optimizer.desktop_adapter
~~~

The repository's src directory is added to PYTHONPATH. This source-runtime launcher is used during development. Production builds use the packaged PyInstaller sidecar produced in M4.

## 2. Envelope

Every request and response uses this envelope:

~~~json
{
  "protocol_version": 1,
  "request_id": "unique-request-id",
  "type": "load_network",
  "payload": {}
}
~~~

Rules:

- protocol_version must equal integer 1.
- Request IDs are non-empty strings no longer than 128 characters. The unsolicited ready event uses a null request ID.
- type must be a supported request/event type.
- payload must be a JSON object.
- Frames are UTF-8, newline-delimited, and limited to 16 MiB.
- Non-finite numeric values are normalized to JSON null.
- Python stdout is reserved for protocol frames. Diagnostics go to stderr.

## 3. Frontend-to-Python requests

### load_network

Payload:

~~~json
{ "inp_path": "C:/project/network.inp" }
~~~

The adapter resolves and validates the path, fingerprints the INP file with SHA-256, loads a fresh WNTR model through the existing load_network_isolated API, detects native units, and returns the canonical path, element counts, and a schema-v1 map payload built by the existing build_network_map_payload function. The active network identity is committed only after parsing and map construction succeed; a failed replacement leaves the previous network active.

### unload_network

An empty payload requests explicit unloading of the active network. The adapter clears its active path and file fingerprint and acknowledges the request. Unloading is rejected with BUSY while an optimization is active.

### run_optimization

Payload fields:

| Field | Type | Default / rule |
|---|---|---|
| inp_path, d_path, cost_path | string | Existing input files; required |
| algorithms | string array | ["GA"] |
| n_runs | integer | 1 or greater |
| seed | integer | 0 or greater |
| ns | integer | 4 or greater; default 20 |
| max_gen | integer | 5 or greater; default 20 |
| diam_unit | mm or in | mm |
| constraints | object | Four API constraint entries |
| constraint_units | network or si | network; adapter converts native pressure/velocity values to API SI units |
| fixed_pipes | integer array or string | API v2 request semantics |
| constraint_policy | string | deb_prefers |

The adapter requires the requested INP path to match the currently loaded canonical path and verifies that the INP SHA-256 fingerprint has not changed since loading. It checks the fingerprint again before publishing results. A different or modified INP file is rejected until it is loaded again. The adapter constructs the existing OptimizationRequest and calls run_optimization. It does not call algorithms directly and does not change the scientific engine.

### cancel

Payload:

~~~json
{ "target_request_id": "id-of-running-optimization" }
~~~

Cancellation is cooperative and is routed to the existing API's cancel_callback. A cancellation acknowledgement means the request was received, not that the scientific operation has already stopped.

### shutdown

Requests adapter shutdown. The adapter signals cancellation to its active optimization before exiting.

## 4. Python-to-frontend events

| Event | Meaning |
|---|---|
| ready | Adapter process initialized; no request ID |
| accepted | Optimization request accepted |
| progress | Generation-level progress from the existing Python runner |
| ack | Control request acknowledged |
| result | Network or optimization result |
| error | Request failed; payload includes code and bounded message |
| protocol_error | Malformed or oversized frame |

Optimization results include the selected best run, feasibility, cost, elapsed time, run summaries, and a real WNTR-derived schema-v1 map payload. Map vectors are checked against network element ordering before they are converted to name-keyed values.

## 5. Concurrency and lifecycle

- One optimization may be active at a time. A second optimization request receives BUSY.
- Network replacement and unloading are rejected while optimization is active.
- A failed network replacement preserves the previous active network; explicit unload and adapter disconnect clear it.
- The adapter reads stdin on its main thread while optimization runs on a worker thread, allowing cancellation and control frames to be received during optimization.
- Progress and terminal events are serialized through a write lock.
- The Rust layer drains stdout and stderr independently. Stdout framing is buffered up to the configured frame limit; oversized or unterminated output is reported without buffering an unbounded line.
- A malformed, oversized, unterminated, or incompatible IPC frame is a fatal session fault. The Python adapter stops accepting input and signals cancellation; the desktop shell stops the adapter, clears pending request correlations and loaded-network state, and exposes a reconnectable engine error.
- An unexpected adapter exit clears the loaded network and pending request state. An optimization active at process exit is marked failed rather than left busy.
- A user can recover from a fatal protocol fault or unexpected exit by reconnecting the Python engine and loading the network again.
- The Tauri application requests adapter shutdown on exit and allows up to 10 seconds for cooperative cancellation and adapter shutdown before force-killing the direct Python child.

The Tauri layer supervises the direct Python child. Full Windows process-tree containment and proof that no plugin-worker descendant survives forced application termination remain explicit M12 hardening work. Do not interpret the current bounded direct-child shutdown as a complete OS process-tree security boundary.

## 6. Error codes

Initial codes include:

- INVALID_REQUEST
- LOAD_FAILED
- EXECUTION_FAILED
- BUSY
- NOT_RUNNING
- CANCELLED

## 7. Compatibility policy

A breaking envelope or payload change requires a protocol version increment. The frontend and Python adapter must agree on the same major protocol version before requests are sent. The scientific API v2 is a separate contract and is not versioned by this desktop IPC number.


## 8. M5.5 lifecycle verification

The adapter lifecycle test suite covers these invariants:

- A second optimization request is rejected with BUSY while one is active.
- Network replacement and unload are rejected with BUSY during optimization; the loaded network identity is preserved.
- A cancellation request affects only the matching active request ID.
- Shutdown signals cooperative cancellation before acknowledging exit.
- Fatal protocol faults signal cancellation and stop further request processing.
- The process reports a truncated/unterminated final frame as a fatal protocol error and exits.

The desktop manual verification additionally covers unexpected process exit, reconnect and network reload, cancellation followed by another run, and application exit during optimization. M5.5 is complete only after the automated suite, frontend build, Rust checks, and manual lifecycle checks pass on the target Windows environment.

## 9. Network workspace inventory (M6.2)

The schema-v1 map payload now contains two related projections:

- `nodes` and `links` are the drawable map projection. They contain only elements whose required endpoint coordinates are valid and finite.
- `inventory.nodes` and `inventory.links` are the complete WNTR model inventory. They include every supported junction, reservoir, tank, and pipe regardless of whether it can be drawn. Node coordinates are represented as a nullable pair; a pipe's geometry is null when either endpoint lacks valid coordinates. Model properties, endpoint identities, and available run values remain inspectable.

The Network Explorer and Inspector use the complete inventory. The map renderer continues to consume only the drawable projection. Selecting an inventory-only element therefore keeps its identity and properties available without fabricating coordinates or drawing geometry. Coordinate diagnostics continue to explain why an element is absent from the map.

## 10. Inspection consent (M12)

`inspect_plugin_source` and `refresh_registered_plugin` accept an optional
boolean `allow_execution`. When metadata cannot be read statically and it is
not `true`, the adapter replies `error` with code
`INSPECTION_CONSENT_REQUIRED` and runs nothing. `plugin_source_inspected`
carries `executed`, telling whether module-level code ran.
