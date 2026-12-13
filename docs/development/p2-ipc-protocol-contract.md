# P2 A2 IPC Protocol Contract

**Status:** A2.1 handshake and A2.2 focused protocol/subprocess test groups verified on the developer's Windows 10 Pro x64 environment at `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2`; transport profile remains provisional  
**Branch:** `work/p2-windows-sandbox`  
**Scope:** Stage A trusted-code subprocess prototype only. This contract does not authorize user-plugin dispatch or claim native isolation.

## 1. Transport

The Stage A transport uses two unidirectional anonymous byte pipes:

- Host → Worker: Host owns the write endpoint; Worker inherits the read endpoint.
- Worker → Host: Worker inherits the write endpoint; Host owns the read endpoint.

The only inherited handles are the two child endpoints, supplied through the explicit process handle allowlist. Standard input, standard output, standard error, and environment variables are not IPC channels.

Each pipe is byte-oriented. The receiver must handle partial reads and writes. Frames are serialized by one writer per direction; concurrent writers are not supported.

## 2. Run preamble

The Host sends exactly 22 bytes before any framed message:

| Offset | Length | Encoding | Value |
|---:|---:|---|---|
| 0 | 4 | ASCII | `WDSW` |
| 4 | 2 | unsigned big-endian | bootstrap protocol version; currently `1` |
| 6 | 16 | raw bytes | UUIDv4 run ID |

The run ID is generated once for each pipe pair by the Host and passed as a canonical lowercase UUID string to the fixed trusted bootstrap. The Worker validates that the preamble UUIDv4 equals the command-line run ID. Every subsequent envelope repeats the same run ID.

The run ID correlates messages to a run. It is not authentication and does not establish that the Worker is trusted.

## 3. Framing and envelope

Each normal message is encoded as:

1. Four-byte unsigned big-endian body length.
2. Exactly that many bytes of strict UTF-8 JSON.

The current default maximum frame body is 1 MiB. This is a provisional transport default, not yet an approved final profile. The profile must separately set limits for frame bytes, candidate count, dimensions, metadata, diagnostics, strings, nesting, and integer magnitude before the protocol is frozen.

The envelope has exactly these fields:

| Field | Type | Rule |
|---|---|---|
| `protocol_version` | integer | Exactly `1`; booleans are not integers for this check |
| `run_id` | string | Canonical lowercase UUIDv4; must equal the preamble |
| `sequence` | integer | Positive, per-direction sequence beginning at 1 |
| `message_id` | string | Canonical lowercase UUIDv4 |
| `correlation_id` | string or null | UUIDv4; null only where the message schema permits it |
| `type` | string | Registered message type, permitted only in its declared direction |
| `payload` | object | Exact message-specific schema; unknown and missing keys are rejected |

JSON parsing rejects duplicate object keys, non-finite numeric constants, invalid UTF-8, invalid JSON, and frames outside the configured size bound. JSON values must be finite and serializable.

## 4. Initial handshake

The handshake order is deliberately Worker-first after the Host preamble:

1. Host writes the 22-byte run preamble.
2. Worker reads and validates the preamble against its fixed bootstrap argument.
3. Worker sends `hello` with Worker→Host sequence 1, a fresh message ID, null correlation, and payload exactly:
   - `role: "worker"`
   - `bootstrap_version: 1`
4. Host validates the envelope, run ID, direction, sequence, and exact payload.
5. Host sends `ready` with Host→Worker sequence 1, a fresh message ID, correlation equal to the Worker hello message ID, and payload exactly:
   - `role: "host"`
6. Worker validates the Host direction, sequence, run ID, exact payload, and correlation before returning successfully from the bootstrap self-check.

The Host applies a bounded timeout while waiting for the complete Worker hello frame. A timeout, EOF, broken pipe, invalid preamble, wrong run ID, invalid schema, wrong direction, wrong sequence, or correlation mismatch fails the handshake closed.

## 5. Current implementation boundary

Implemented in the initial slice:

- Exact 22-byte preamble encode/decode and UUIDv4 validation.
- Run ID propagation from Host pipe-pair creation through the fixed bootstrap command line.
- Strict run-scoped envelope encode/decode for `hello` and `ready`.
- Handshake functions return the accepted Worker hello and Host ready message IDs; `ProtocolSession` requires both IDs so application replay detection covers the entire run, including the handshake.
- Exact handshake payload schemas and direction checks.
- Sequence 1 checks for both handshake directions.
- Worker hello message ID and Host ready correlation.
- Existing bounded four-byte length-prefixed UTF-8/JSON framing.
- Real Windows subprocess test updated to exercise the preamble and run-scoped handshake.

A2.2 implementation present in the repository and focused test groups reported passing on the developer's Windows environment:

- Closed application message registry with exact direction and payload keys.
- `ProtocolSession` for independent per-direction sequence counters, run-wide message-ID replay detection (including hello/ready), outstanding request correlation, one in-flight evaluation batch, and fail-closed state transitions.
- DTO validation for API v2 problem/config, normalized metadata, source byte count and SHA-256, fixed `run` entrypoint authorization, candidate dimensions/indices, evaluation/result invariants, progress, diagnostics, and bounded failure envelopes.
- A per-batch `EvaluationCancellationArbiter` for response-reservation versus cancellation ordering.
- Session read/write helpers connected to bounded frame encoding and decoding.
- `WindowsSuspendedWorker.perform_ipc_handshake()` now returns and retains the initialized `ProtocolSession`; Worker teardown marks a non-terminal session as transport-failed and closes its bookkeeping only after process exit is confirmed.
- A trusted bootstrap `--protocol-self-check` mode and Windows real-subprocess test for initialize → source verification → execute authorization. The test deliberately does not import or execute the supplied source.
- Unit tests for valid lifecycle, invalid transitions/correlations, replay, sequence gaps, batch concurrency, candidate bounds, source digest mismatch, failure termination, cancellation, and profile validation.

Verified test evidence reported at commit `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2`:

```powershell
pytest tests/test_algorithm_api_sandbox_protocol_session.py tests/test_algorithm_api_sandbox_ipc.py tests/test_algorithm_api_sandbox_windows_process.py -q
# 90 passed in 3.31s

pytest tests/test_algorithm_api_sandbox_windows_pipes.py -q
# 5 passed in 2.15s

pytest tests/test_algorithm_api_metadata.py tests/test_algorithm_api_models.py tests/test_algorithm_api_plugin_metadata.py tests/test_algorithm_api_sandbox_foundation.py tests/test_algorithm_api_worker_bootstrap.py tests/test_algorithm_api_worker_runtime_builder.py tests/test_algorithm_api_worker_runtime_manifest.py -q
# 231 passed in 11.83s
```

Total: **326 passed, 0 failed**. The Windows subprocess group exercises the trusted bootstrap control exchange and the negative cases included in the suite. This is developer-reported evidence for the tested environment, not a claim of independent CI execution.

Still outstanding:

- Additional adversarial real-subprocess coverage for broken pipes, replay, and failures at later protocol phases, including explicit Supervisor-observed transport failure and cleanup.
- Final transport-profile approval after representative payload measurement/benchmarking.
- Higher-level Supervisor/RPC adapter integration and Host Evaluator ownership remain outstanding; no plugin source import, algorithm execution, or plugin dispatch is enabled.

No plugin source is imported or dispatched by this handshake. Plugin dispatch remains disabled.

## 6. A2.2 application message registry and state contract

The following registry is the closed Stage A application protocol. It is intentionally limited to the single-file API v2 plugin workflow. It does not expose generic RPC, arbitrary method dispatch, arbitrary paths, or arbitrary executable selection.

### 6.1 Registered message types

| Type | Direction | Correlation | Permitted phase | Purpose |
|---|---|---|---|---|
| `hello` | Worker→Host | null | Handshake | Worker identifies its fixed bootstrap protocol |
| `ready` | Host→Worker | required: `hello.message_id` | Handshake | Host completes initial handshake |
| `initialize` | Host→Worker | null | Ready | Supplies public problem and algorithm configuration |
| `initialized` | Worker→Host | required: `initialize.message_id` | Initializing | Confirms DTO/config validation |
| `source_snapshot` | Host→Worker | null | Initialized | Transfers the immutable single-file source snapshot and normalized metadata |
| `source_verified` | Worker→Host | required: `source_snapshot.message_id` | Source transfer | Confirms byte count, SHA-256, strict decoding, and metadata validation; does not import source |
| `execute` | Host→Worker | null | Source verified | Authorizes the fixed API v2 entrypoint `run` for the verified snapshot |
| `progress` | Worker→Host | null | Executing/cancelling | Reports bounded progress and metrics |
| `evaluate_batch` | Worker→Host | null | Executing/cancelling | Requests Host-owned candidate evaluation |
| `evaluation_result` | Host→Worker | required: matching `evaluate_batch.message_id` | Executing/cancelling | Returns the one complete correlated evaluation response |
| `cancel` | Host→Worker | null | Executing | Requests cooperative cancellation |
| `complete` | Worker→Host | null | Executing | Successful terminal result |
| `cancelled` | Worker→Host | null | Cancelling | Cooperative cancellation terminal result |
| `failure` | Worker→Host | null | Any post-handshake phase | Bounded deterministic Worker failure |

No other message type is valid. In particular, there is no message that selects an executable, shell, Python interpreter, module path, arbitrary Host method, or Service operation. A malformed frame or invalid state transition is a protocol failure; the receiver does not attempt to negotiate an unknown message.

### 6.2 Exact payload schemas

All objects below reject missing and unknown keys. Booleans are not accepted as integers. Integers must fit the approved transport integer range. Strings, arrays, maps, nesting, and total frame size are bounded by the transport profile. The profile values are a separate A2.2 acceptance item and are not yet frozen.

**Initialization**

- `initialize`:
  - `api_version: integer` — exactly 2.
  - `problem: object` — exactly:
    - `pipes: array[PipeInfo]`, each exactly `{name: string, is_variable: boolean, initial_diameter: finite_number|null}`.
    - `diameters: array[finite_number]`.
    - `junction_names: array[string]`.
    - `units: string`.
  - `config: object` — exactly:
    - `seed: non_negative_integer`.
    - `population_size: positive_integer`.
    - `max_generations: positive_integer`.
    - `params: object` of scalar string, boolean, integer, or finite-number values.
- `initialized`: `{api_version: 2}`.

**Source snapshot and execution authorization**

- `source_snapshot`:
  - `filename: string` — display/diagnostic name only; never interpreted as a path.
  - `source_text: string` — strict UTF-8-decoded snapshot content.
  - `source_size_bytes: non_negative_integer` — exact UTF-8 byte length.
  - `source_sha256: lowercase 64-character hexadecimal string` — hash of exact original source bytes under the agreed BOM/decoding policy.
  - `metadata: object` — normalized API v2 metadata accepted by `validate_algorithm_metadata`.
- `source_verified`: `{source_sha256: sha256, metadata_sha256: sha256}`; both values must match Host expectations.
- `execute`: `{entrypoint: "run", source_sha256: sha256}`; the entrypoint literal is fixed and the digest must match the verified snapshot.

**Progress and Host evaluation RPC**

- `progress`:
  - `generation: positive_integer`.
  - `max_generations: positive_integer`.
  - `metrics: object` containing only bounded JSON scalar/list/object data under the metrics sub-profile.
- `evaluate_batch`:
  - `candidates: array[array[integer]]` — candidate-major; each candidate contains exactly NVar integer diameter indices.
  - `return_hydraulics: boolean`.
  - If `return_hydraulics` is true, exactly one candidate is permitted.
- `evaluation_result`:
  - `status: "ok" | "cancelled"`.
  - `results: array[EvaluationResult]`.
  - `nfe: non_negative_integer` and `n_sim: non_negative_integer` — authoritative cumulative counters reported by the Host Evaluator; `n_sim <= nfe`, and both counters must be monotonic across responses. An `ok` response contains exactly one result per input candidate in the same order; a `cancelled` response contains an empty array.
  - Each `EvaluationResult` is exactly `{cost, violation, feasible, converged, pressures, velocities}`. `cost` is finite or null only for a non-converged result representing positive infinity. `violation` is finite and non-negative. `feasible` and `converged` are booleans. Hydraulic arrays are finite-number arrays or null and must obey the API v2 result invariants.
  - Host-owned counters/timing are never accepted from Worker payloads. The Host includes its cumulative `nfe` and `n_sim` in each Host→Worker `evaluation_result`; the Worker façade exposes only those Host-reported values.

**Terminal results and failures**

- `complete`:
  - `result: AlgorithmResult`, exactly:
    - `best_candidate: array[integer]|null`.
    - `best_evaluation: EvaluationResult|null`.
    - `convergence: object`, exactly `{best_cost: array[finite_number|null], best_violation: array[finite_non_negative_number], best_feasible: array[boolean]}`; all three arrays have equal length. Null cost represents positive infinity only where API v2 permits it.
    - `diagnostics: object`, exactly `{algorithm_specific: object}`; Host supplies authoritative evaluation counters and elapsed runtime separately.
- `cancelled`: `{partial_result: AlgorithmResult|null}`.
- `failure`: `{code: bounded_registered_code, phase: bounded_registered_phase, message: bounded_string}`. The code and phase are enums defined by the implementation registry; raw tracebacks, paths, secrets, and arbitrary object representations are not sent.

### 6.3 Session sequencing, identity, and correlation

A `ProtocolSession` owns:

- one immutable UUIDv4 `run_id`;
- independent Host→Worker and Worker→Host send/receive sequence counters;
- a run-wide set of accepted `message_id` values (both directions);
- a closed message registry;
- the current protocol state;
- an outstanding-request map keyed by request message ID.

Rules:

1. Each direction starts at sequence 1 for the handshake and increments by exactly one for every accepted/sent message in that direction. Gaps, duplicates, negative values, booleans, and wraparound are protocol failures.
2. Every message ID is a fresh UUIDv4 and may appear only once across both directions for the entire run. A repeated ID is rejected even if the earlier message was otherwise valid.
3. Correlation IDs must refer to an outstanding request of the exact expected request type. Unknown, stale, duplicate, or cross-type responses are rejected.
4. At most one `evaluate_batch` request may be outstanding. Its `evaluation_result` must match the request ID and is consumed exactly once.
5. `ready`, `initialized`, and `source_verified` must correlate to their matching preceding Host request as specified above. Unsolicited acknowledgements are rejected.
6. Correlation is not authentication. UUIDs are identifiers, not secrets.

### 6.4 State machine

The protocol state is monotonic; terminal states cannot transition back to active states.

| State | Accepted next event | Next state |
|---|---|---|
| `HANDSHAKE` | valid `hello` / `ready` exchange | `READY` |
| `READY` | Host `initialize` / Worker `initialized` | `INITIALIZED` |
| `INITIALIZED` | Host `source_snapshot` / Worker `source_verified` | `SOURCE_VERIFIED` |
| `SOURCE_VERIFIED` | Host `execute` | `EXECUTING` |
| `EXECUTING` | `progress`, one `evaluate_batch`, matching `evaluation_result` | `EXECUTING` |
| `EXECUTING` | Host `cancel` | `CANCELLING` |
| `EXECUTING` | Worker `complete` or `failure` | `TERMINAL` |
| `CANCELLING` | `progress`, matching outstanding `evaluation_result`, Worker `cancelled` or `failure` | `CANCELLING` or `TERMINAL` |
| `TERMINAL` | close transport after terminal arbitration | `CLOSED` |
| Any non-closed state | EOF, broken pipe, timeout, invalid frame, illegal transition | `FAILED` |

A `complete` message after cancellation has been accepted is invalid; the Worker must resolve the run as `cancelled` unless terminal commitment had already won the separately specified atomic terminal arbiter. The Supervisor's observed ordering and terminal arbitration remain authoritative. A terminal message is accepted exactly once.

### 6.5 Cancellation and evaluation response arbitration

The accepted cancellation contract in the master plan remains authoritative:

- Host batch-response reservation and Host cancellation decision share one arbitration lock.
- If response reservation wins, the complete `evaluation_result` frame is written before a later `cancel`.
- If cancellation wins first, Host writes `cancel` and then the one matching `evaluation_result(status="cancelled", results=[])`.
- Worker retains the evaluation RPC as pending until its matching result arrives; receiving `cancel` alone does not resolve the RPC.
- Worker terminal arbitration commits exactly one of `complete`, `cancelled`, or `failure`.
- If transport breaks, Supervisor reports transport failure/forced termination; it does not fabricate a terminal protocol message.

### 6.7 Provisional transport profile defaults

The code currently defines profile version 1 with these conservative defaults. They are implementation defaults for testability, **not an approved final product profile**:

| Limit | Default |
|---|---:|
| Maximum frame body | 1 MiB |
| Source snapshot | 512 KiB |
| Candidate count per batch | 256 |
| Variable dimensions (NVar) | 4,096 |
| Diameter catalogue (ND) | 4,096 |
| Pipes / junctions | 100,000 / 100,000 |
| Normalized metadata | 64 KiB |
| Algorithm diagnostics | 64 KiB |
| Progress metrics | 16 KiB |
| Ordinary string | 16 KiB |
| JSON nesting | 12 levels |
| Safe integer magnitude | 2^53 − 1 |
| Convergence history items | 1,000,000 |

The frame limit is checked against the complete encoded envelope. Source text has its own byte cap rather than the ordinary-string cap. All values must be benchmarked against representative hydraulic networks and algorithm workloads; changing a cap requires updating the profile version/contract and its tests. The profile does not itself enforce CPU, memory, disk, or OS-level resource limits.

### 6.8 A2.2 implementation and acceptance checklist

The following implementation is present; the focused test groups and Windows subprocess control exchange were reported passing at commit `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2`:

1. Closed immutable message registry with exact direction, payload fields, correlation policy, and allowed states.
2. `ProtocolSession` with independent sequence counters, handshake-seeded run-wide message-ID uniqueness, outstanding correlations, and one in-flight evaluation batch.
3. Fail-closed Host/Worker state transitions, serialized across session threads.
4. API v2 problem/config/metadata/result validation without importing Host Evaluator or hydraulics into Worker bootstrap.
5. Versioned provisional transport profile with frame, source, candidate, dimension, metadata, diagnostics/metrics, string, nesting, integer, and history caps.
6. Unit tests for valid lifecycle, illegal phases, replay, stale/cross-type correlations, sequence gaps, batch concurrency, nested DTOs, candidate/hydraulic bounds, cancellation, failure, and profile validation.
7. A real Windows subprocess control-exchange test for initialize/source verification/execute authorization; negative subprocess tests for malformed initialize and EOF before initialize. These tests use trusted repository code only and deliberately do not import the source snapshot.

The focused Windows verification is recorded above: 326 tests passed across the three command groups. Further broken-pipe/replay/phase-specific negative cases and full Supervisor/RPC integration remain outstanding. No plugin source is imported in the protocol self-check. The `execute` message remains an authorization-only test boundary; actual dispatch remains disabled until A4 and all security release gates are complete.

No plugin source is imported in the protocol self-check. The `execute` message is only a future protocol authorization point; actual dispatch remains disabled until A4 and all security release gates are complete.

## 7. Security and verification limits

Passing this protocol test establishes only the tested transport mechanics and validation behavior. The run ID is not an authentication secret. The protocol does not prove AppContainer, Job Object, ACL, network, filesystem, or hard-storage isolation. It does not authorize arbitrary user code execution.


## 8. A3.1 Host Evaluator RPC adapter and Worker Remote Evaluator

The first A3 implementation slice is present at the repository head following A2.2:

- `sandbox/evaluator_rpc.py` defines `HostEvaluatorRpcAdapter`, which is given one Host-owned API v2 Evaluator, handles only the registered `evaluate_batch` request, and closes the owned Evaluator when its lifecycle owner closes the adapter. This Host-only module is excluded from the Worker runtime.
- `sandbox/remote_evaluator.py` defines `WorkerRemoteEvaluator`, which exposes the narrow `problem`, `nfe`, `n_sim`, `evaluate`, `evaluate_population`, and `close` interface expected by `run_algorithm`. It has no reference to the Host Evaluator, hydraulic runtime, or Host cache.
- Pure problem/config DTO conversion and EvaluationResult conversion live in `sandbox/evaluator_rpc_dto.py`; the Worker runtime contains only this DTO module and `remote_evaluator.py`, not the Host adapter or Host Evaluator implementation.
- Public API population orientation remains `[NVar, NPopulation]`; the wire format is candidate-major and the Host adapter transposes it back before evaluation. Result ordering follows request ordering.
- Hydraulic details are allowed only for a one-candidate request, as enforced by the protocol and the adapter.
- Each Host evaluation response includes the cumulative Host `nfe` and `n_sim` counters. The protocol checks safe integer bounds, `n_sim <= nfe`, and monotonicity; Worker-side counters are snapshots of Host values, not independently fabricated counts.
- The curated Worker runtime allowlist includes the RPC façade module. It imports only API v2 public models/context and sandbox protocol support; it does not import Host Evaluator or hydraulic modules.

**A3.1 status: VERIFIED for the reported Windows test groups** at `fcb595fecdf81dff4aef1269a09819a9745bee34`: 30 Evaluator RPC/Protocol Session tests, 28 Worker Runtime/bootstrap tests, and 108 IPC/process/pipes/foundation tests passed (166 total). These tests establish the in-memory RPC slice and regression groups, but do not by themselves establish real subprocess RPC.

Still outstanding for A3:

1. Run the new RPC tests and all impacted protocol/runtime regression tests on Windows; fix any failures.
2. Add a fixed trusted-bootstrap real-subprocess RPC test using repository-owned fake hydraulic/evaluator code, not user plugin source.
3. Integrate the adapter with the actual per-run Host Supervisor/evaluator factory and define explicit shutdown/ownership ordering.
4. Add cancellation while a batch is being evaluated, ensuring Host cancellation arbitration and evaluator cancellation checks produce the correlated cancelled response.
5. Keep plugin source import and algorithm dispatch disabled. A3 RPC plumbing does not enable user algorithms.


### 8.1 A3.2 fixed-bootstrap real-subprocess RPC test path

A fixed test-only bootstrap mode and Windows integration test have been added:

- worker_bootstrap.py --rpc-self-check verifies and activates the curated Worker runtime, completes the normal run-scoped handshake, receives and validates initialize/source-snapshot/execute messages, and constructs the real Worker-side WorkerRemoteEvaluator façade.
- The fixed bootstrap performs one population evaluation and one single-candidate hydraulic evaluation over the inherited anonymous pipes. It sends a normal complete terminal message after both Host responses. It never imports or executes the source snapshot; the execute message is only the protocol authorization boundary for this fixed self-check.
- tests/test_algorithm_api_sandbox_windows_rpc.py launches this bootstrap as a real Windows subprocess. The Host side uses HostEvaluatorRpcAdapter with a deterministic repository-owned fake Evaluator, and verifies ordering, population orientation, hydraulic dimensions, Host-authoritative counters, terminal state, and process exit.
- The test creates a fresh curated runtime using the exact pinned NumPy wheel for the active CPython version. It skips if the wheel is not available in .worker-runtime-input or WDS_NUMPY_WHEEL.

**A3.2 status: IMPLEMENTED — NOT YET VERIFIED on Windows.** This test covers trusted fixed code and a fake Host Evaluator; it does not yet integrate the adapter with the production per-run Supervisor/evaluator factory, run an algorithm, or test cancellation during evaluation. No plugin source import or dispatch is enabled.
