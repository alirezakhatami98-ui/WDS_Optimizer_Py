# P3 — API v2 Custom Plugin Execution

**Status:** IMPLEMENTATION IN PROGRESS — CODE ADDED; LOCAL VERIFICATION PENDING  
**Branch:** `feature/p3-api-v2-plugin-execution`  
**Scope:** Connect API v2 custom algorithms to the standard Runner while preserving P2 worker-process isolation.

## 1. Problem statement

P2 currently executes custom plugins in a separate worker, but the worker protocol and adapter still implement the legacy entrypoint:

```python
run(problem, config, *, progress_callback, cancel_callback, meta)
```

API v2 defines a different contract:

```python
run(problem, config, *, evaluator, context) -> AlgorithmResult
```

The existing `run_algorithm()` is implemented, but it invokes its callable in the process that owns the Runner. Calling it directly with a plugin function would therefore move arbitrary plugin code into the Host and violate the P2 isolation requirement.

P3 must bridge these contracts without moving plugin code into the Host.

## 2. Accepted execution architecture

### 2.1 Ownership

The Host remains authoritative for:

- constructing and owning the real API v2 `Evaluator`;
- validating every candidate before evaluation;
- running the hydraulic backend and applying the selected constraint policy;
- maintaining `nfe` and `n_sim`;
- enforcing the evaluation budget, wall-clock timeout, cancellation grace period, and worker process limits;
- validating the final `AlgorithmResult`;
- measuring run time and finalizing generic diagnostics.

The Worker owns only:

- importing and executing the user plugin;
- the plugin's algorithm-local state and random-number generator;
- a remote Evaluator proxy that forwards candidate requests to the Host;
- a remote AlgorithmContext that forwards progress and observes cancellation.

The plugin must never receive the Host's real Evaluator, private runtime, WNTR model, solver, cache, or internal optimization dictionaries.

### 2.2 Call flow

1. Plugin discovery/inspection imports the file only inside the inspection Worker.
2. The loader validates API v2 metadata and the `run(problem, config, *, evaluator, context)` entrypoint.
3. The application resolves the plugin's source path and normalized metadata.
4. The Host calls `run_algorithm()` with a Host-side adapter as the algorithm callable and a real Evaluator factory.
5. The adapter starts a P2 Worker under the existing Job Object/process-tree controls.
6. The Worker reconstructs only public `OptimizationProblem` and `AlgorithmConfig` values.
7. The Worker invokes the plugin with remote Evaluator and AlgorithmContext interfaces.
8. Evaluation requests cross IPC. The Host validates and evaluates candidates using its real Evaluator, then returns public `EvaluationResult` data and Host-owned `nfe`/`n_sim` counters.
9. Progress and cancellation cross the same framed protocol. The Worker exposes only the last Host-confirmed evaluator counters and the shared public comparison policy.
10. The Worker returns an untrusted serialized result. The Host reuses a bounded Host-owned evaluation for the returned candidate when available, or evaluates that candidate itself if it was never evaluated. Worker-supplied scores and feasibility are never authoritative. The Host reconstructs public result models and lets `run_algorithm()` perform final result validation and generic diagnostics.
11. The Runner closes the real Evaluator in all success, failure, and cancellation paths. The Worker session always terminates the process tree and cleans its work directory.

### 2.3 IPC contract

The API v2 protocol must use the existing length-prefixed JSON-header/binary-payload framing. It must not use pickle.

Required message types:

- `init_v2`: public problem, normalized config, and protocol/resource limits;
- `hello`: worker startup complete and ready for Job Object child-process locking;
- `evaluate_v2`: request ID, candidate matrix, batch size, and optional hydraulic-return flag;
- `evaluation_v2`: matching request ID and host-produced evaluation results;
- `progress_v2`: bounded JSON-safe progress metrics;
- `cancel`: host cancellation request;
- `done_v2`: serialized `AlgorithmResult` proposal;
- `error`: bounded exception message and traceback.

The Host must reject unknown messages, malformed IDs, wrong dimensions, invalid candidate indices, oversized batches/frames, out-of-order replies, and mismatched response sizes. The Host must not trust Worker-supplied scores, feasibility flags, counters, or generic diagnostics.

The final result's best evaluation must come from the Host. A bounded Host-owned record may be reused when the exact candidate was already evaluated during the run; otherwise the Host evaluates it before returning. This avoids charging an unnecessary duplicate NFE while never trusting Worker-supplied evaluation data.

### 2.4 API and compatibility

- API v2 plugins declare `ALGORITHM_META["api_version"] == 2`.
- API v1 plugins continue using the existing P2 legacy adapter during the migration period.
- A plugin's API version selects exactly one execution path; there is no silent fallback from v2 to v1.
- The accepted API v2 metadata validator and `AlgorithmRegistry` are reused.
- Plugin source is never imported in the Host when sandboxing is enabled.
- `WDS_PLUGIN_SANDBOX=0` remains an explicit legacy/development opt-out and must be clearly separated from the default sandboxed path.
- P3 does not migrate GA, PSO, DE, or SADE; that remains B1.
- P3 does not implement GUI dialogs or source editing; G1–G3 remain on hold.

## 3. Security and correctness invariants

1. No pickle or arbitrary object deserialization crosses IPC.
2. Only JSON primitives and bounded, fixed-layout numeric buffers cross IPC.
3. The Worker never constructs or receives the real hydraulic Evaluator.
4. Every candidate is evaluated by the Host's real Evaluator.
5. Worker-reported `nfe`, `n_sim`, score, feasibility, and generic diagnostics are ignored.
6. The final best candidate is validated against the active public problem and re-evaluated by the Host.
7. Cancellation, timeout, protocol failure, plugin exception, and worker crash all close the Worker session and terminate its process tree.
8. API v1 behavior remains regression-tested.
9. Existing public API v2 models and Runner semantics are not weakened to accommodate the Worker.
10. No GUI or built-in algorithm migration is bundled into P3.
11. The worker verifies the SHA-256 digest approved by the user and compiles the exact verified source bytes; a changed file is rejected before plugin execution.

## 4. Acceptance criteria

P3 is complete only when all of the following are true:

- A valid API v2 plugin is inspected in a Worker and registered with normalized metadata.
- Invalid metadata, missing entrypoints, and invalid signatures produce a load failure without crashing the application.
- A plugin executes in a separate Worker through the standard Host-side `run_algorithm()`.
- The plugin receives public model/config objects and the API v2 Evaluator/Context interfaces.
- Single-candidate and population evaluation requests are validated and executed by the Host.
- Cache hits and solver executions preserve the existing `nfe`/`n_sim` semantics.
- The selected constraint policy is consistent between `Evaluator.prefers()` and Host evaluation.
- Progress is forwarded and bounded.
- Cancellation is observed cooperatively and escalated to process-tree termination after the configured grace period.
- Wall timeout, evaluation budget, frame size, batch size, and Windows Job Object controls remain enforced.
- Forged score, feasibility, counter, or diagnostics data cannot alter the Host result.
- Final candidate, evaluation, convergence history, and algorithm-specific diagnostics are reconstructed and validated.
- Worker errors, malformed protocol messages, worker crashes, and timeouts are surfaced as controlled plugin execution errors.
- A plugin file modified after consent is rejected by the Worker before its source is executed.
- Existing API v1 plugin and P2 sandbox tests continue to pass.
- Focused P3 tests, API v2 tests, plugin tests, sandbox tests, and the full test suite pass locally.
- `git diff --check` passes and the implementation is reviewed before merge.

## 5. Implementation sequence

### P3.1 — Worker protocol and remote API v2 interfaces

Implement bounded serialization for public problem/config, candidate requests, evaluation results, progress, cancellation, and final AlgorithmResult. Add protocol-level tests.

### P3.2 — Host-side Runner adapter

Add a sandbox adapter callable that is invoked by `run_algorithm()`. It must service Worker evaluation requests through the real Host Evaluator and return a reconstructed AlgorithmResult. Add fake-worker tests before connecting plugin loading.

### P3.3 — API v2 plugin inspection and registration

Extend plugin inspection/loading to distinguish API v1 and API v2, validate v2 metadata/signature in the Worker, and register v2 metadata/source references without importing plugin code into the Host.

### P3.4 — Integration and regression verification

Add an end-to-end fake hydraulic backend test for a sandboxed API v2 plugin. Verify result integrity, counters, cache, progress, cancellation, timeout, resource limits, and API v1 compatibility. Update the roadmap only after all acceptance criteria are verified.

## 6. Implementation progress

The following code has been added on the P3 feature branch. This is implementation status, not a claim that the tests have passed.

| Stage | Code status | Verification status |
|---|---|---|
| P3.1 — wire models | Strict JSON serialization/deserialization for public API v2 models; no pickle; bounded payloads; non-JSON diagnostics rejected. | Focused wire tests added; not yet run locally. |
| P3.2 — Runner bridge | Host adapter runs through `run_algorithm()`; Worker receives public models and remote Evaluator/Context; Host services evaluations, progress and cancellation; Host counters and comparison policy are exposed remotely; Worker claims are not trusted. | Worker integration tests added for evaluation, progress, counters, hydraulic arrays, comparison policy, budget, cancellation, timeout, private-import blocking and source pinning; not yet run locally. |
| P3.3 — plugin integration | API v2 inspection in Worker, metadata/signature validation, registry registration, parameter resolution, and `run_experiment()` dispatch are implemented. Both API versions are pinned to the consented source digest at worker import. | Loader and experiment integration tests added; not yet run locally. |
| P3.4 — regression verification | Full verification and any fixes revealed by actual Windows execution. | Pending. |

A contract mismatch was also corrected: the public API v2 contract documented `Evaluator.prefers()`, but the Host Evaluator did not implement it. A shared, data-only comparison module now supplies the same policy implementation to the Host Evaluator and Worker proxy.

### Remaining verification

1. Run focused API v2 wire, Evaluator, plugin loader, Worker, and experiment tests.
2. Run the existing API v1 plugin and P2 sandbox regression tests.
3. Run the full test suite and `git diff --check`.
4. Exercise a real API v2 plugin on Windows and verify timeout, cancellation, Job Object termination, no orphan process, and final result integrity.
5. Review and resolve all failures before marking P3 complete or merging it into `main`.

P3 remains **IN PROGRESS** until those checks pass. No completion claim is based solely on code presence.
