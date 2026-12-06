
# Algorithm API v2 — Contract and Development Roadmap

**Project:** WDS Optimizer  
**Status:** Living technical specification  
**Target:** v1.0.0  
**Last updated:** 2026-12-06

---

## 1. Purpose and Product Vision

### 1.1 Primary Product Goal

The primary goal is to provide a secure, transparent, and practical way for users to execute custom optimization algorithms without modifying the WDS Optimizer core.

The initial custom-algorithm workflow is intentionally simple:

1. The user writes and edits Python code in an external editor of their choice (for example, Visual Studio Code).
2. WDS provides an official single-file algorithm template and the source of the four built-in algorithms (GA, PSO, DE, and SADE) as learning/reference examples.
3. The user selects one Python entry-point file in the WDS GUI.
4. WDS snapshots and validates that file, obtains the required execution consent, and executes the snapshot through the supervised worker architecture.
5. WDS displays progress, validation/execution errors, and optimization results.

The GUI does not contain a source-code editor. A dedicated VS Code extension is not required for the initial release. The editor remains the user's choice; VS Code is a recommendation, not a runtime dependency.

The initial plugin format is one self-contained Python file. User-managed sidecar modules, multi-file plugin projects, and arbitrary dependency installation are outside the initial release scope. The worker may use only the Python runtime and third-party packages explicitly included in or approved for the WDS execution environment. The exact dependency allowlist and packaging policy must be documented before plugin execution is released.

The application should avoid plugin-management features that do not materially improve the initial workflow. Persistence, richer plugin catalogs, editor integration, and other convenience features may be considered later.

### 1.2 Constraint Handling and Customization Scope

Constraint handling remains a separate optimization concern and must not be conflated with the algorithm implementation.

The initial release supports the following customization boundary:

- **Optimization algorithm:** user-defined in the selected single-file Python plugin.
- **Constraint handling policy:** selected from the built-in policies supported by WDS.
- **Penalty function:** an optional user-defined function may be declared in the same algorithm file. It is not a separate plugin file. Its public signature, inputs, validation rules, and interaction with penalty-based constraint policies must be specified in the P3 plugin-execution contract before implementation.
- **Initialization and repair:** remain part of the algorithm file; they do not require separate plugin types.
- **Objective calculation, hydraulic simulation, and authoritative candidate evaluation:** remain owned by the trusted WDS Host and are not user-replaceable in the initial release.

A penalty function is not required for every constraint policy. In particular, feasibility-rule policies such as deb_prefers do not inherently require a penalty function. Custom constraint-policy plugins remain outside the v1.0.0 scope.

The GUI should expose only the settings needed to select the algorithm file, choose a supported constraint policy, configure the applicable parameters, and select whether the chosen policy uses its supported built-in or custom penalty behavior.

### 1.3 Engineering Goal

Algorithm API v2 is the technical foundation of this plugin system.

It defines a stable boundary between:

1. User-provided algorithm code.
2. The optimization engine.
3. Hydraulic simulation and evaluation.
4. GUI and CLI execution workflows.

The API must be minimal, explicit, testable, and independent of GUI implementation details.

### 1.4 Architectural Principles

- User algorithms must not depend on internal implementation details.
- Algorithms must not directly access WNTR, EPANET, hydraulic solvers, or internal caches.
- All candidate evaluation must go through the public Evaluator API.
- Randomness, progress reporting, and cancellation must be provided through AlgorithmContext.
- Built-in and custom algorithms must use the same public API.
- Plugin execution must be isolated from the main application process.
- Security must not rely on `exec`, restricted namespaces, or process separation alone.
- The initial release should prioritize a reliable and understandable plugin workflow over unnecessary extensibility.


### 1.5 Product Platform and Support Policy

**Status: ACCEPTED — 2026-12-03**

WDS Optimizer follows a **Windows-first product strategy**. Windows is the only operating system targeted for official sandbox execution support in the initial release.

This is a product-support commitment, not a claim that the current Windows sandbox is already secure or complete. Windows support may be announced only after the required OS-enforced controls, resource limits, failure behavior, and adversarial tests have been implemented and verified on supported Windows configurations.

Linux work already present in the P2 development branch must be preserved. It is deferred, not discarded:
- Existing Linux configuration, diagnostics, cgroup, Seccomp, Bubblewrap code, and tests remain in the repository.
- Linux is not an officially supported execution platform in the initial release.
- Linux work may resume when a suitable real Linux environment is available and the required kernel-enforcement tests can be completed.
- No Linux security or compatibility guarantee may be advertised based only on Windows-hosted mocked/unit tests or skipped Linux integration tests.

macOS remains outside the current support commitment.

The project prioritizes demonstrated security, reliability, and product credibility over the breadth of advertised platform support. Platform support claims must match completed implementation and platform-specific verification evidence.


---

## 2. Status Definitions

Each topic uses one of the following statuses:

- **PROPOSED:** Suggested but not yet approved.
- **ACCEPTED:** Explicitly approved as part of the contract.
- **IMPLEMENTED:** Implemented and verified through relevant tests.
- **OPEN:** Requires further investigation or a decision.

A topic may have both an architectural status and an implementation status.

For example, a design can be ACCEPTED while its implementation remains incomplete.

---

## 3. Public Algorithm API

### 3.1 Algorithm Entrypoint

**Status: ACCEPTED**

Every algorithm must expose the following entrypoint:

```python
def run(problem, config, *, evaluator, context):
    ...
    return AlgorithmResult(...)
```

Arguments:

- `problem`: Public, read-only description of the optimization problem.
- `config`: Immutable algorithm configuration.
- `evaluator`: The only public interface for evaluating and comparing candidates.
- `context`: Random number generator, progress reporting, and cancellation interface.

Return value:

- `AlgorithmResult`

The algorithm must not access internal Core objects, WNTR, EPANET, hydraulic solvers, or internal caches.

### 3.2 Public API Boundary

**Status: ACCEPTED**

The public algorithm API consists of:

- OptimizationProblem
- PipeInfo
- AlgorithmConfig
- EvaluationResult
- ConvergenceHistory
- AlgorithmResult
- Evaluator
- AlgorithmContext
- OptimizationCancelled
- Algorithm Metadata

Internal implementation classes must not become public plugin dependencies without an explicit contract decision.

---

## 4. Data Models

### 4.1 OptimizationProblem

**Status: ACCEPTED**

```python
@dataclass(frozen=True)
class OptimizationProblem:
    pipes: tuple[PipeInfo, ...]
    diameters: np.ndarray
    junction_names: tuple[str, ...]
    units: str
```

### 4.2 PipeInfo

**Status: ACCEPTED**

```python
@dataclass(frozen=True)
class PipeInfo:
    name: str
    is_variable: bool
    initial_diameter: float | None = None
```

Rules:

- `pipes` preserve the original network order.
- Variable pipes are identified through `is_variable`.
- `variable_pipe_names` defines candidate gene order.
- `initial_diameter` is descriptive information, not an initial candidate.
- No `initial_candidate` is exposed.

### 4.3 Candidate Representation

**Status: ACCEPTED**

A candidate is a one-dimensional integer vector.

Each element represents a zero-based index into the available diameter list.

Candidate length:

`NVar = number of variable pipes`

Each gene must satisfy:

`0 <= candidate[i] < ND`

where `ND` is the number of available diameters.

The candidate contains genes only for variable pipes.

### 4.4 Problem Data Isolation

**Status: ACCEPTED**

The public problem object must not expose:

- `wn`
- Hydraulic solver instances
- Internal caches
- Internal optimization arrays or dictionaries- `InitialD`
- `FixedPipes`
- `VariablePipes`

Public arrays must be independent copies and read-only.

### 4.5 EvaluationResult

**Status: ACCEPTED**

```python
@dataclass(frozen=True)
class EvaluationResult:
    cost: float
    violation: float
    feasible: bool
    converged: bool
    pressures: np.ndarray | None = None
    velocities: np.ndarray | None = None
```

Rules:

- `feasible=True` implies `converged=True` and `violation=0`.
- A converged result must have a finite cost.
- A non-converged result uses `cost=inf`.
- NaN and negative infinity are invalid.
- Hydraulic arrays are independent read-only copies.
- Pressure order follows `problem.junction_names`.
- Velocity order follows `problem.pipe_names`.
- Units follow `problem.units`.Failure sentinel:

- `cost = inf`
- `violation = INVALID_VIOLATION`
- `feasible = False`
- `converged = False`
- `pressures = None`
- `velocities = None`

`INVALID_VIOLATION = 1e8`.

Hydraulic arrays are optional in the public result. Their default behavior is controlled by `return_hydraulics=False`.

Constraint calculations must still be performed when hydraulic arrays are not requested by the algorithm.

### 4.6 ConvergenceHistory

**Status: ACCEPTED**

```python
@dataclass
class ConvergenceHistory:
    best_cost: np.ndarray
    best_violation: np.ndarray
    best_feasible: np.ndarray
```

Rules:

- The history is mutable during algorithm execution.
- All arrays have the same length.
- Each row describes the same selected incumbent.
- `best_feasible` describes the feasibility of the selected incumbent, not whether any feasible candidate has ever been found.
- `snapshot()` returns an independent copy.

### 4.7 AlgorithmResult

**Status: ACCEPTED**

The result contains:

- Best candidate and its evaluation.
- Convergence history snapshot.
- Algorithm-specific diagnostics.

Rules:

- `best_candidate` and `best_evaluation` must either both be present or both be `None`.
- Candidate length and gene ranges are validated by the Runner against the active OptimizationProblem.
- Generic restart diagnostics are not part of the public contract.

The Runner constructs the final diagnostics object:

```python
{
    "nfe": evaluator.nfe,
    "n_sim": evaluator.n_sim,
    "runtime_seconds": 42.6,
    "algorithm_specific": {}
}
```

Definitions:

- `nfe`: Number of valid candidate evaluation requests, including cache hits.
- `n_sim`: Number of actual hydraulic solver executions for candidate evaluations.
- `runtime_seconds`: Overall algorithm execution time, measured by the runner.
- `algorithm_specific`: Optional diagnostics provided by the algorithm.

The evaluator owns evaluation counters. The runner owns runtime measurement and finalization of generic diagnostics. The algorithm supplies only algorithm-specific diagnostics.

### 4.8 AlgorithmConfig

**Status: IMPLEMENTED**

```python
@dataclass(frozen=True)
class AlgorithmConfig:
    seed: int
    population_size: int
    max_generations: int
    params: Mapping[str, Any]
```

Rules:

- `seed` must be a non-negative integer.
- `population_size` and `max_generations` must be positive integers.
- Boolean values are not accepted where integers are required.
- `params` contains algorithm-specific parameters only.
- Reserved configuration names are not allowed in `params`.
- The configuration is immutable.
- The parameter mapping is an independent read-only copy.
- NumPy scalar values are normalized.
- Supported parameter values are scalar values: string, boolean, integer, and finite float.
- Parameter-specific validation belongs to Metadata and the configuration builder/validator, not the generic config model.

Implementation detail:

A tuple-backed `_FrozenMapping` is used instead of `MappingProxyType` because configuration objects must support pickling across process boundaries.

Pickle round-trip must preserve immutability.

---

## 5. Algorithm Context

**Status: IMPLEMENTED**

Public interface:

```python
class OptimizationCancelled(Exception):
    def __init__(self, partial_result=None):
        ...

class AlgorithmContext:
    def __init__(
        self,
        *,
        rng,
        progress_callback=None,
        cancellation_check=None,
    ):
        ...

    @property
    def rng(self):
        ...

    def report_progress(
        self,
        *,
        generation,
        max_generations,
        metrics=None,
    ):
        ...

    def check_cancelled(self):
        ...
```

Rules:

- RNG must be an instance of `numpy.random.Generator`.
- The Runner supplies the RNG.
- Algorithms must use `context.rng` for randomness.
- Progress reporting must not depend on GUI frameworks.
- Progress generation must be an integer in the valid range.
- Metrics must be a mapping or `None`.
- `check_cancelled()` raises `OptimizationCancelled` when cancellation is requested.
- The context must not expose internal GUI or solver objects.

Partial-result handling remains a separate design topic.

---

## 6. Algorithm Metadata

**Status: IMPLEMENTED**

Required fields:

- `api_version`
- `short_id`
- `display_name`
- `category`- `paper_faithful`
- `description`
- `references`
- `params`
- `constraint_policy`

Optional fields:

- `author`
- `version`
- `tags`

### 6.1 Algorithm Identifier

`short_id`:

- Uses uppercase letters, digits, and underscores.
- Must not start with a digit.
- Must be unique across registered plugins.
- Uniqueness is enforced by the Registry, not by the individual metadata validator.

### 6.2 Parameter Metadata

Required parameter fields:

- `key`
- `name`
- `display_name`
- `type`
- `default`
- `description`

Optional fields:

- `min`
- `max`
- `choices`
- `maps_to`

Supported types:

- `int`
- `float`
- `bool`
- `str`
- `choice`

Rules:

- Choice parameters require a non-empty choices definition.
- Choice defaults must belong to the allowed choices.
- Numeric bounds must be compatible with the parameter type.
- Boolean values must not be treated as numeric values.
- Unknown fields are rejected.
- Duplicate parameter keys are rejected.
- Metadata validation returns an independent normalized copy.

### 6.3 Constraint Policies

Supported built-in policy identifiers:

- `deb_prefers`
- `fixed_penalty_prefers`
- `simple_cost_only_prefers`

Custom constraint policies are outside the v1.0.0 public plugin scope.

---

## 7. Evaluator API

**Status: IMPLEMENTED — single-candidate evaluation completed in E3; population evaluation and cancellation implemented and locally verified in E4**

### 7.1 Public Methods

```python
result = evaluator.evaluate(
    candidate,
    return_hydraulics=False,
)

results = evaluator.evaluate_population(population)
better = evaluator.prefers(result_a, result_b)```

Read-only properties:

```python
evaluator.nfe
evaluator.n_sim
```

### 7.2 Single Candidate Evaluation

`evaluate()` accepts a one-dimensional integer candidate.

Validation rules:

- Candidate must be one-dimensional.
- Candidate length must equal `NVar`.
- Each gene must be an integer index in `[0, ND)`.
- Boolean and floating-point candidate arrays are rejected.
- Invalid inputs must raise `TypeError` or `ValueError`.
- Invalid input must be rejected before counters are incremented or solver work begins.

### 7.3 Population Evaluation

`evaluate_population()` accepts a two-dimensional population:

`shape = [NVar, NPopulation]`

Rules:

- Each column represents one candidate.
- `NPopulation >= 1`.
- The entire population must be validated before any candidate evaluation starts.
- One invalid column rejects the entire request.
- No partial solver work is allowed for invalid population input.
- Results are returned as a tuple in input order.

### 7.4 Cancellation

- Single evaluation checks cancellation before evaluation.
- Population evaluation checks cancellation before starting and between candidates.
- Cancellation raises `OptimizationCancelled`.
- A cancelled population evaluation never returns partial results.
- Counters retain the actual work completed before cancellation.

### 7.5 Candidate Comparison

`prefers(result_a, result_b)`:

- Returns a pure boolean.
- Uses the policy fixed when the evaluator is constructed.
- Does not change policy during a run.
- Returns `False` for ties.

Policy definitions:

**deb_prefers**

1. Feasible is preferred over infeasible.
2. Between infeasible candidates, lower violation is preferred.
3. Between feasible candidates, lower cost is preferred.

**fixed_penalty_prefers**

Uses a fixed penalty factor of `1e9`.

**simple_cost_only_prefers**

Compares cost only and may prefer an infeasible candidate.

### 7.6 Evaluation Counters

`nfe`:

- Counts every valid candidate evaluation request.
- Includes cache hits.
- Does not include invalid inputs.

`n_sim`:

- Counts actual solver executions for candidate evaluations.
- Includes failed real solver executions.
- Does not count cache hits.
- Counts both executions if a fast solver and a WNTR fallback both execute for the same candidate.
- Excludes startup validation simulations.

Both counters are read-only to algorithms.

Only Evaluator may update them.

### 7.7 Exception Policy

- Invalid public inputs are rejected with appropriate validation exceptions.
- Known hydraulic nonconvergence is converted into the public failure sentinel.
- Unexpected programming or infrastructure exceptions must propagate.
- The exact classification of known hydraulic errors must be based on verified WNTR/EPANET behavior, not broad exception catching or string matching.

---

## 8. Hydraulic Execution and Failure Classification

**Status: IMPLEMENTED — E2 completed and committed**

### 8.1 Internal Hydraulic Result

The private internal hydraulic result is:

```python
@dataclass(frozen=True)
class HydraulicResult:
    pressures: np.ndarray | None
    velocities: np.ndarray | None
    converged: bool
    warnings: tuple[str, ...] = ()
```
Rules:

- This object is private to the optimization engine.
- It is not exposed through the public plugin API.
- `warnings` contains diagnostic warning messages reported by the hydraulic backend.
- Warnings do not automatically make a hydraulic result invalid.
- Warning messages must be preserved when the hydraulic result is cached.
- The arrays must be independent copies and must not expose mutable solver-owned data.

### 8.2 Three Hydraulic Outcomes

**Outcome A — Successful hydraulic execution**

- The hydraulic solver completes.
- Pressure and velocity arrays are finite.
- The result is considered converged.
- Any reported warnings are preserved.
- Raw hydraulic results may be cached.

**Outcome B — Known hydraulic failure**

- A verified hydraulic nonconvergence or incomplete hydraulic result occurs.
- The public Evaluator returns the standard failure sentinel.
- The failure may be cached because it is a valid hydraulic outcome for that candidate.

**Outcome C — Unexpected software or infrastructure exception**

- Programming errors, invalid internal state, unexpected I/O failures, resource failures, and unrelated exceptions must propagate.
- Such exceptions must not be converted into normal hydraulic nonconvergence.
- They must not be cached as hydraulic results.

### 8.3 EPANET Error Classification

The following classification applies to the verified EPANET 2.2 error and warning codes used by the installed WNTR version.

| EPANET code | Meaning | Evaluator behavior |
|---:|---|---|
| 1 | Hydraulic imbalance; convergence was not achieved within the allowed trials | Failure sentinel |
| 2 | Hydraulic convergence required holding link statuses fixed | Preserve result and warning |
| 3 | One or more positive-demand nodes are disconnected from all supply sources | Preserve result and warning; constraints determine feasibility |
| 4 | One or more pumps cannot deliver the required flow or head | Preserve result and warning |
| 5 | One or more flow control valves cannot deliver the required flow | Preserve result and warning |
| 6 | Negative pressures occurred at one or more positive-demand junctions | Preserve result and warning; constraints determine feasibility |
| 101 | Insufficient memory | Propagate exception |
| 110 | Hydraulic equations cannot be solved | Failure sentinel |
| Other codes | Unclassified or unrelated errors | Propagate exception unless explicitly verified and added to this contract |

Important distinctions:

- EPANET warning codes 2–6 do not independently invalidate a candidate.
- A disconnected node, pump limitation, or valve limitation must not automatically turn the entire candidate into a hydraulic failure.
- Negative pressure is not, by itself, a solver failure.
- Constraint handling remains responsible for evaluating hydraulic constraint violations.
- Code 1 is treated as hydraulic nonconvergence.
- Code 110 is treated as a known hydraulic solver failure.
- Memory errors and unrelated errors must not be silently converted into failure sentinels.

### 8.4 Fast Solver Classification

The Fast EPANET solver must:

1. Execute `ENrunH()`.
2. Capture the numeric error code immediately after the call, before any other Toolkit operation can overwrite it.
3. Preserve reported warning messages.
4. Classify the captured code according to Section 8.3.
5. Read hydraulic results only when the solver outcome permits it.
6. Validate that pressure and velocity arrays contain only finite values.

The Fast solver must not clear warning information before it has been collected and attached to the hydraulic result.

Known hydraulic failures return an unsuccessful internal hydraulic result.

Unexpected exceptions propagate after appropriate resource cleanup and recovery.

Implementation notes:

- `HydraulicBackend` is the internal adapter between the
  evaluation runtime and the hydraulic implementations.
- `_EvaluationRuntime` lazily creates and owns its backend.
- The Fast EPANET solver is owned by the backend for the lifetime
  of one Run.
- `WDS_FAST_SOLVER=0` selects the WNTR backend without importing
  the Fast Solver module.
- `FastSolverUnavailable` triggers WNTR fallback during backend
  initialization.
- Unexpected initialization errors propagate; they are not
  silently converted into fallback.
- During candidate execution, known hydraulic failures return
  an unsuccessful `HydraulicResult`. The same candidate is not
  automatically retried through WNTR.
- Warning messages are collected and cleared after each Fast
  Solver execution, including executions that propagate an
  unexpected EPANET exception.
- Fast Solver resource cleanup is idempotent.

### 8.5 WNTR Simulator Classification

The WNTR simulator path must use the following rules:

- An `EpanetException` must not automatically be treated as hydraulic nonconvergence.
- When handling an `EpanetException`, inspect the numeric error code available from the simulator's EPANET data object.
- Error code 110 is a known hydraulic failure and maps to the failure sentinel.
- Error code 101 and other unclassified errors propagate.
- `ResultsStatus.error` indicates an incomplete hydraulic result and maps to the failure sentinel.
- `ResultsStatus.converged` indicates that WNTR returned a complete result; the resulting pressure and velocity arrays must still pass finite-value validation.
- Warning messages available through WNTR's `errcodelist` must be preserved in `HydraulicResult.warnings`.

Important WNTR limitation:

`errcodelist` contains warning messages, not their original numeric EPANET codes. Furthermore, the numeric `errcode` may be overwritten by subsequent Toolkit calls.

Therefore:

- The WNTR path must not claim that all numeric warning codes are available after `run_sim()` completes.
- Warning text must be retained for diagnostics.
- `ResultsStatus.error` must be used to identify incomplete binary results.
- Numeric error classification must rely on the code captured while handling the relevant exception, not on a later potentially overwritten value.
- Warning-message string matching must not be used as the primary error-classification mechanism.

Implementation notes:

- The API v2 backend uses `_run_hydraulic_simulation_result()`
  to obtain a structured `HydraulicResult`.
- The legacy `run_hydraulic_simulation()` interface remains
  available for existing optimization paths.
- EPANET error code 1 is checked immediately after each relevant
  Toolkit operation because later Toolkit calls may overwrite
  the numeric error code.
- Warning messages are collected from `errcodelist` and cleared
  after the simulation attempt.
- Unexpected exceptions propagate without being converted into
  hydraulic nonconvergence.
### 8.6 Pressure and Numerical Validity

- Non-finite pressure or velocity arrays represent hydraulic failure.- Finite negative pressures are valid numerical outputs and must be passed to constraint evaluation.
- Constraint handling determines their violation and feasibility.
- A warning alone does not make an otherwise valid hydraulic result unsuccessful.

### 8.7 Exception and Cache Policy

- Only verified hydraulic failures may be converted into the public failure sentinel.
- Unexpected exceptions must propagate to the caller.
- Unexpected exceptions must not be cached.
- Known hydraulic failures may be cached within the current Run.
- Hydraulic warning messages must remain attached to the cached hydraulic result.
- Warning preservation must not change candidate feasibility or comparison behavior by itself.

---

## 9. Hydraulic Cache

**Status: IMPLEMENTED — E3 locally verified**

### 9.1 Cache Scope

Each independent optimization Run must own a fresh cache.

No shared cache across:

- Separate Run operations.
- Sweep combinations.
- Sensitivity Analysis combinations.

No persistent disk cache is planned for v1.0.0.

The cache exists to avoid repeated hydraulic simulations within one optimization run, not to make separate runs artificially faster.

### 9.2 Cache Contents

The cache stores raw hydraulic results, not final constraint violation or feasibility.

It may store:

- Raw pressure arrays.
- Raw velocity arrays.
- Hydraulic convergence status.
- Hydraulic warning messages.
- Other hydraulic-only data if implementation requires it.

Cost is computed from design and cost data independently of hydraulic simulation.

Violation and feasibility must be recomputed using the current constraint configuration.

Warning messages are diagnostic information. They must be preserved across cache hits but must not independently affect feasibility or candidate comparison.

### 9.3 Cache Key

The cache key is the candidate vector only:

```python
cache_key = tuple(int(x) for x in candidate)
```

`return_hydraulics` is not part of the key.

The cache stores raw hydraulic output, so the same candidate can reuse the hydraulic result regardless of whether the caller requests hydraulic arrays in its public result.

### 9.4 Cache Counters
- Every valid evaluation request increments `nfe`, including cache hits.
- Cache hits do not increment `n_sim`.
- Actual solver executions increment `n_sim`.
- Startup validation simulations are excluded.

### 9.5 Capacity and Eviction

No configurable cache capacity or additional eviction complexity is planned for v1.0.0.

The cache is conceptually unbounded within a single Run.

Memory behavior should be measured before introducing capacity limits or eviction policies.

---

## 10. Plugin Contract and Isolation

**Status: ACCEPTED as a product requirement — implementation design OPEN**

### 10.1 General Requirements

Custom algorithms must use the same public API as built-in algorithms.

The plugin must not access:

- WNTR objects.
- EPANET objects.
- Internal hydraulic solvers.
- Core internals.
- Internal caches.
- GUI session state.
- Private optimization data structures.

The only supported interaction with candidate evaluation is through the Evaluator.

### 10.2 Plugin Lifecycle

The intended lifecycle is:

1. Import plugin source.
2. Parse and validate metadata.
3. Validate the public entrypoint.
4. Validate configuration and parameter definitions.
5. Execute validation checks in an isolated environment.
6. Make the plugin available for selection.
7. Execute the algorithm through the standard Runner.
8. Collect results, diagnostics, progress, and errors.
9. Return results to the application.

Exact lifecycle details remain subject to implementation design.

### 10.3 Security Requirements

Process isolation alone is not considered a complete security boundary.

A restricted namespace or restricted `exec` environment is not sufficient.

The sandbox design must evaluate and enforce appropriate restrictions for:

- CPU time.
- Wall-clock execution time.
- Memory consumption.
- Filesystem access.
- Network access.
- Process creation.
- Access to environment variables and secrets.
- Access to the main application process.
- Inter-process communication.
- Plugin import and execution.

The sandbox must fail safely when resource limits are exceeded or execution is cancelled.

The accepted P2 sandbox architecture and platform strategy are specified in Section P2. Platform-specific implementation details and verified support remain subject to P2 implementation and testing.


### 10.5 T1 — Approved Host/Worker Import and Execution Boundary

**Architecture status: ACCEPTED — 2026-12-06**  
**Implementation status: IMPLEMENTATION REQUIRED — not implemented or verified**

The following architecture decisions were explicitly approved for T1:

1. **No user-plugin import or execution in the Host.** The Host must not import a user plugin module or execute any user-controlled code from that module. This includes module-level statements and user-authored callbacks.
2. **Static metadata discovery in the Host.** To display plugin metadata without executing plugin code, the Host parses the source with Python's AST facilities. The Host accepts `ALGORITHM_META` only when it is a statically literal value that can be decoded with `ast.literal_eval`. Dynamic expressions, function calls, imports, and other executable metadata construction are rejected; parsing must never execute the module.
3. **Import, validation, and execution inside the Worker.** The Worker imports the exact approved source snapshot, validates the actual runtime metadata and entrypoint, and executes the algorithm and all user-authored callbacks. The Worker-side metadata must be checked against the Host's statically parsed metadata before the plugin is admitted for execution.
4. **Fresh Worker per algorithm execution.** Each algorithm execution receives a new Worker process. A Worker is not reused across separate algorithm runs. This avoids carrying plugin module globals or mutable process state from one run into another; the startup/import cost must be measured during implementation.
5. **Supervisor-only Host background thread.** The existing GUI `BackgroundJob` thread may remain as a Host-side supervisor, but it may only manage Worker lifecycle, bounded IPC, progress, cancellation, and result collection. It must never import or execute user plugin code.

The process boundary must be established before any user-controlled plugin source is imported or otherwise executed. Moving only the algorithm entrypoint to a Worker while importing the module in the Host does not satisfy this contract.

All applicable execution entry paths must ultimately use the same supervised Worker boundary, including GUI runs, public Python API/CLI runs, and sensitivity or batch execution paths. A GUI-only integration is insufficient.

The source used for Host-side metadata inspection and Worker-side import must be the same validated per-run snapshot. The Host must not reopen the original user-selected path as executable source after consent. Snapshot identity, hash binding, consent, and policy-version requirements remain governed by the accepted plugin snapshot/consent decisions elsewhere in this contract.

**Activation restriction:** This architecture approval does not authorize resuming or using the current production Worker. The production Worker must remain suspended until all separately mandatory sandbox gates have been resolved and the applicable acceptance tests have passed. T1 architecture approval is not evidence that the Worker is safe, that filesystem isolation or hard workspace quota is complete, or that any platform is supported.

**Scope separation:** This section addresses T1 — preventing user-controlled plugin import or execution from crashing or blocking the Host process. It does not by itself resolve T2/T3/T4/T5 or other threats, establish the complete IPC/evaluation trust boundary, or authorize changes to resource limits, filesystem policy, network policy, or the hard-quota requirement. Built-in algorithm migration remains a separate work package; this T1 decision does not silently expand its implementation scope.


### 10.4 Built-in Algorithms as Reference Templates

**Status: ACCEPTED**

Built-in algorithms should eventually be presented as reference templates rather than requiring a separate plugin execution architecture.

The intended template documentation includes:

- Overview.
- Algorithm logic.
- API usage.
- Parameters.
- Source code.
- References.

Users should be able to inspect the implementation and use it as a starting point for custom algorithms.

Built-in algorithms and custom algorithms must ultimately share the same public API, evaluator, context, and runner.

---

## 11. GUI Plugin Experience

**Status: ACCEPTED at conceptual level — detailed UI implementation OPEN**

### 11.1 Algorithm Tab Organization

The current `3. Algorithm` tab is too crowded because both Constraint Handling and Algorithms to Run contain plugin-related functionality.

The target is a clearer layout with separate entry points:

- Constraint Handling
- Algorithms to Run

Each should open a dedicated management dialog.

### 11.2 Algorithm Management Dialog

The intended dialog should support:

- Selecting built-in or custom algorithms.
- Importing a user algorithm.
- Naming the algorithm.
- Writing a detailed description.
- Viewing and editing source code.
- Validating the plugin.
- Saving a custom algorithm.
- Managing previously imported algorithms.

### 11.3 Constraint Handling Dialog

Constraint handling should have a similarly clear and consistent workflow.

The v1.0.0 scope uses built-in policies. Custom constraint policies are not included in the initial public plugin contract.

### 11.4 Code Editor

The GUI should provide a proper code editor.

A Monaco-like editing experience is preferred, but the final implementation must consider:

- Streamlit compatibility.
- Python syntax highlighting.
- Editing and validation workflow.
- Source-code loading and saving.
- Error display.
- Safe interaction with the plugin execution environment.

The specific editor component remains OPEN until integration is evaluated.

---

## 12. Built-in Algorithms

**Status: ACCEPTED as a direction — migration pending**

The current built-in algorithms are:

- GA
- PSO
- DE
- SADE

SADE is the paper-faithful implementation of Zheng, Zecchin & Simpson (2013).

The current GA, PSO, and DE implementations are not claimed to be paper-faithful.

The goal is to migrate built-in algorithms to the same API v2 contract used by custom plugins.

Public restart-on-stagnation functionality has been removed from the intended v1.0.0 design.

Custom algorithms may implement their own restart mechanisms internally if desired.

---

## 13. Implementation Status

This section records implementation evidence separately from architectural decisions.

### 13.1 Implemented and Tested

| Component | Status | Evidence |
|---|---|---|
| Public data models | IMPLEMENTED | `tests/test_algorithm_api_models.py` |
| OptimizationProblem and PipeInfo | IMPLEMENTED | Model tests |
| EvaluationResult | IMPLEMENTED | Model tests |
| ConvergenceHistory | IMPLEMENTED | Model tests |
| AlgorithmResult | IMPLEMENTED | Model tests |
| AlgorithmConfig | IMPLEMENTED | `tests/test_algorithm_api_config.py` || AlgorithmContext | IMPLEMENTED | `tests/test_algorithm_api_context.py` |
| Algorithm Metadata | IMPLEMENTED | `tests/test_algorithm_api_metadata.py` |
| Plugin Registry | IMPLEMENTED | `tests/test_algorithm_api_registry.py`; Section P1.15 |
| Single-candidate evaluation | IMPLEMENTED | `tests/test_algorithm_api_evaluator.py` || Run-scoped hydraulic cache | IMPLEMENTED | Evaluator cache and isolation tests |
| Standard Runner | IMPLEMENTED | `tests/test_algorithm_api_runner.py` |

Historical verification results (before E7):

- `tests/test_algorithm_api_config.py`: 49 passed.
- API model, context, metadata, and config test group: 224 passed.
- `tests/test_algorithm_api_evaluator.py`: 56 passed.
- Full test suite: 655 passed, 8 deselected.

These results are historical and predate E7. They are retained
for implementation history; the latest verification results arerecorded in Section 19.

### 13.2 Accepted but Implementation Not Yet Verified

- Sandbox execution and OS-enforced process isolation (P2).
- Standard execution of custom plugins through the Runner (P3).
- Built-in algorithm migration.
- GUI plugin management dialogs.
- Integrated code editor.
- Reference template experience.

The Plugin Registry and lifecycle are implemented, locally verified, reviewed, and merged as recorded in Section P1.15.

### 13.3 Known Legacy Areas Requiring Migration

- `simulation.py`
- `fast_solver.py`
- Legacy experiment runner cache behavior.
- Legacy sensitivity runner cache behavior.
- Existing algorithm execution interfaces.
- Existing GUI algorithm selection and plugin workflow.

The migration must preserve existing application functionality while ensuring that independent Runs do not share hydraulic caches.

---

## 14. Open Decisions and Investigations

The following table distinguishes unresolved topics from accepted architectural directions whose implementation or verification is still pending.

| Topic | Status | Next action |
|---|---|---|
| Exact WNTR/EPANET hydraulic error classification | ACCEPTED — implementation pending verification | Implement the approved classification and verify it with tests |
| Fast solver fallback exception policy | OPEN | Distinguish compatibility failures from unexpected failures |
| Plugin sandbox technology | ACCEPTED — P2 architecture | Implement and verify Windows AppContainer/Job Objects and Linux Bubblewrap/Seccomp/cgroups v2 backends |
| Sandbox filesystem and network restrictions | ACCEPTED — P2 policy | Implement and verify least-privilege filesystem, environment, and network isolation |
| Plugin timeout and memory limits | ACCEPTED — finite enforceable limits; numeric defaults OPEN | Measure representative workloads and select documented finite defaults |
| Plugin process communication | ACCEPTED — bounded versioned JSON framing in P2 | Implement and test framing; define plugin-specific payloads in P3 |
| Partial result behavior on cancellation | OPEN | Define ownership and lifecycle |
| Code editor integration | OPEN | Evaluate Streamlit-compatible editor options |
| Plugin storage and persistence | OPEN | Define source and metadata storage |
| Plugin validation workflow | OPEN | Define static and runtime validation |
| Built-in algorithm migration sequence | OPEN | Plan after API and Runner integration |

---

## 15. Development Workflow and Contract Governance

This document is the primary reference for Algorithm API v2 and the plugin-system architecture.

### 15.1 Working Protocol

At the beginning of each technical development session:

1. Read this document from the `main` branch of the GitHub repository.
2. Review accepted decisions and current implementation status.
3. Continue from the latest documented state.
4. Do not reopen accepted decisions without a concrete technical reason.

For every new design topic:

1. Explain the problem.
2. Present the proposed solution and alternatives when useful.
3. Discuss trade-offs.
4. Obtain explicit approval before treating a proposal as accepted.
5. After approval, specify the exact document changes.
6. The developer updates the document locally and commits/pushes it.
7. In the next session, verify the updated document from GitHub.

Uncommitted local changes are not considered part of the shared contract.

### 15.2 Implementation Workflow

Prefer small, independently testable implementation steps.

For each implementation step:

1. Identify the exact files to change.
2. Explain the intended behavior.
3. Implement the smallest coherent change.
4. Add or update tests.
5. Run focused tests.
6. Run broader tests when appropriate.
7. Review `git diff --check`.
8. Commit the verified change separately.

### 15.3 Decision Integrity

- ACCEPTED decisions must not silently change.
- Implementation details may evolve if they preserve the approved contract.
- Any change to public behavior requires explicit review.
- An implementation is not considered complete merely because its design was approved.
- Test evidence must be recorded separately from design approval.
- Security requirements must not be weakened for implementation convenience.

---

## 16. Release Scope and Priorities

The primary objective is a reliable v1.0.0 release.

Priorities:

1. Stable public Algorithm API v2.
2. Correct and predictable hydraulic evaluation.
3. Per-run cache isolation.
4. Reliable cancellation and progress reporting.
5. Secure and controlled custom algorithm execution.
6. Clear GUI workflow for algorithm and constraint handling.
7. Practical source-code editing and plugin management.
8. Built-in algorithms migrated to the same public contract.

Avoid unnecessary complexity, premature extensibility, and features that do not materially improve the v1.0.0 product.

The system should remain extensible, but the initial release must be understandable, testable, and dependable.

---

## 17. Session-Based Development Workflow

**Status: ACCEPTED**

Development of Algorithm API v2 is organized into small, independently
deliverable work packages. Each work package is intended to be completed
within one focused ChatGPT conversation.

The approximate target is one work package per conversation, typically
around ten user-assistant messages. This is a planning guideline, not a
hard limit. A work package must not be artificially enlarged or split
solely to meet a message count.

### 17.1 Source of Truth

At the beginning of every new conversation, the assistant must:

1. Open the repository:
   `https://github.com/alirezakhatami98-ui/WDS_Optimizer_Py`
2. Read this document from the current `main` branch.
3. Identify the first pending work package.
4. Read that work package's dedicated prompt.
5. Inspect the relevant implementation and tests in the repository.
6. Verify the actual Git state and relevant implementation status when
   possible.

This document is the development roadmap and decision record.
The actual repository code, tests, and Git history are the evidence of
implementation status.

If the document and repository disagree, the discrepancy must be
reported and resolved before proceeding.

The assistant must not assume that an implementation is complete merely
because the document says so. Likewise, old test results must not be
presented as results of a more recent test run.

### 17.2 Standard Conversation Workflow

Each work-package conversation follows this sequence:

1. **Orientation**
   - Read this document.
   - Identify the work-package ID and its prompt.
   - Propose a descriptive conversation title containing that ID.

2. **Repository inspection**
   - Inspect relevant source files, tests, and call paths.
   - Check existing implementation before proposing changes.
   - Identify dependencies and compatibility constraints.

3. **Design**
   - Explain the problem and proposed solution.
   - Discuss important alternatives and trade-offs.
   - Obtain explicit approval for architectural or public-contract changes.
   - Do not reopen accepted decisions without a concrete technical reason.

4. **Implementation**
   - Make the smallest coherent change.
   - Add or update focused tests.
   - Avoid unrelated refactoring and premature extensibility.

5. **Verification**
   - Run focused tests.
   - Run broader tests when appropriate.
   - Inspect the diff and check for regressions.

6. **Delivery**
   - The developer reviews, commits, and pushes the changes.
   - The assistant must not claim that changes were committed or pushed
     unless this has actually been verified.

7. **Documentation**
   - Update the implementation status and test evidence.
   - Mark the work package complete only after verification.
   - Record the commit SHA when available.
   - Identify the next pending work package.

### 17.3 Work-Package Completion Criteria

A work package is complete only when:
- Its stated objective has been achieved.
- Its acceptance criteria have been checked.
- Relevant tests pass.
- No unresolved issue blocks the next package.
- Changes have been committed and pushed by the developer.
- This document has been updated to reflect the verified result.

If a package cannot be completed within one conversation, its status
must remain IN PROGRESS. Record completed substeps and the exact
remaining work so the next conversation can continue without repeating
completed work.

### 17.4 Conversation Naming

Use this naming convention:

`WDS API v2 — [Work-Package ID]: [Short Description]`

Examples:

- `WDS API v2 — E1: Evaluator Runtime Boundary`
- `WDS API v2 — E2: Hydraulic Backend Adapter`
- `WDS API v2 — E3: Candidate Evaluation and Cache`

The work-package ID must remain stable even if its title is refined.

### 17.5 Documentation Update Rules

After each completed work package:

- Update its status.
- Record the implementation files and tests involved.
- Record actual test results, including the command used.
- Distinguish focused test results from full-suite results.
- Record the verified commit SHA.
- Update the current position and next work package.- Add new decisions to the relevant contract section rather than
  leaving them only in conversation history.

Do not delete historical test evidence. Label it with its date or
identify it as superseded when newer evidence becomes available.
---


### P2.24 — Windows AppContainer and Job Object Backend: Feasibility and Design

**Status: IN PROGRESS — design approved 2026-12-03; read-only API diagnostics, per-run AppContainer profile/SID ownership, and the suspended process/Job Object lifecycle are locally verified with unit/mocked tests (28 passed across the focused Windows suites). Filesystem ACLs, network enforcement, hard workspace quota, wall-clock supervision, and native Windows adversarial verification remain incomplete.**

**Objective**

Design and validate the native Windows sandbox backend before implementing the worker supervisor. This work package is the Windows-focused continuation of P2. Linux implementation is preserved unchanged and deferred.

**Proposed security architecture**

1. **AppContainer identity and least privilege**
   - Create a dedicated AppContainer identity for each execution (or prove why a safely reusable identity is preferable).
   - Launch the worker with PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES through STARTUPINFOEX and CreateProcessW; do not launch normally and attempt to restrict it afterward.
   - Grant the AppContainer SID read/execute access only to the Python interpreter, required standard library, trusted worker bootstrap, and explicitly approved runtime dependencies.
   - Grant write access only to a per-execution workspace. Do not expose the user's home, project checkout, application secrets, arbitrary temporary directories, or unrelated files.
   - Do not grant network capabilities. Verify actual outbound, local-network, loopback, and DNS behavior rather than relying on assumptions.

2. **Suspended creation and Job Object assignment**
   - Create and configure a per-execution Job Object before launching the worker.
   - Create the worker suspended with CREATE_SUSPENDED and EXTENDED_STARTUPINFO_PRESENT.
   - Use a process-creation child-process policy to deny worker-created child processes, subject to runtime compatibility tests.
   - Assign the suspended worker to the Job Object, verify assignment and all mandatory limits, and only then resume its primary thread.
   - Do not use Popen as a substitute for the native creation sequence if it cannot guarantee all required creation attributes and pre-execution assignment.

3. **Job Object controls**
   - Require JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE.
   - Apply and verify a finite active-process limit, job-wide committed-memory limit, and CPU hard-cap where supported.
   - Evaluate the Job Object cumulative job-time limit carefully: the documented job time is user-mode execution time, not a general wall-clock timeout. A trusted supervisor must independently enforce wall-clock timeout and cancellation by terminating the Job Object.
   - Read back configured limits where APIs permit; setup failure or unsupported mandatory controls means no worker launch.

4. **Handles, environment, and bootstrap**
   - Inherit only explicitly allowlisted IPC handles using the process attribute handle list.
   - Use a clean, allowlisted environment and a neutral working directory.
   - Prevent accidental exposure through current-directory imports, PYTHONPATH, user site packages, DLL search paths, inherited handles, and environment variables.
   - Keep stdout reserved for bounded protocol frames; diagnostics must be separately bounded.

5. **Hard workspace quota — unresolved feasibility gate**
   - Job Objects do not provide a hard per-execution disk-space quota.
   - Investigate NTFS per-user SID hard quotas and whether a unique AppContainer SID can be reliably charged and limited on the selected workspace volume without changing global volume policy or requiring unacceptable administrator setup.
   - Also evaluate any safer per-execution bounded-volume approach.
   - A byte-count check performed only by trusted application code is not a security boundary against arbitrary plugin writes.
   - Do not claim workspace_bytes enforcement unless a real adversarial test proves writes beyond the configured limit are denied by the OS/filesystem. If no safe enforceable mechanism is available, stop and propose a contract revision before implementation proceeds.

**Implementation progress — diagnostics and AppContainer profile ownership**

- Added internal `sandbox/windows.py` with a read-only `WindowsHostCapabilities` model and `inspect_windows_host()`. The required API inventory now includes `advapi32.FreeSid`.
- Added `tests/test_algorithm_api_sandbox_windows.py` with mocked coverage for non-Windows behavior, missing DLL/API reporting, complete API availability, and unknown build parsing. The developer reported **4 passed** on Windows on 2026-12-03; `git diff --check` was clean.
- Added `sandbox/windows_appcontainer.py` with a ctypes wrapper for `CreateAppContainerProfile`, `DeleteAppContainerProfile`, and `FreeSid`, plus `create_run_appcontainer_profile()` and the owning `WindowsAppContainerProfile` lifecycle object.
- Each execution receives a cryptographically random profile name in the documented character/length range. The profile is created with zero requested capabilities. An already-existing name is treated as a collision and fails closed; the code never adopts or reuses an existing profile identity.
- The owner keeps the API-allocated SID alive for its intended later use in process creation, exposes it only while open, and provides idempotent/retryable cleanup. Profile deletion and SID release are tracked separately so a failed deletion can be retried without double-freeing the SID. Creation-failure cleanup errors are surfaced rather than silently ignored.
- Added `tests/test_algorithm_api_sandbox_windows_appcontainer.py` for creation, unique-name use, collision behavior, HRESULT failures, missing SID, context-manager cleanup, retry behavior, and cleanup failures. These tests use a fake API; together with the diagnostics tests, the developer reported **16 passed** on Windows on 2026-12-03. They are unit/API-wrapper tests, not actual AppContainer profile or process-isolation evidence.
- The profile/SID owner is now consumed by the suspended-worker primitive below. Actual profile creation/cleanup against native Windows APIs, ACL enforcement, networking, and complete process isolation remain to be verified.

**Implementation progress — suspended AppContainer worker and Job Object**

- Added `sandbox/windows_process.py` with a native `CreateProcessW` path using `STARTUPINFOEX`, `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES`, and the child-process creation policy. The process is created with `CREATE_SUSPENDED`; it is never launched normally and restricted afterward.
- The implementation creates and configures a per-run Job Object before process creation. It requests kill-on-job-close, an active-process limit, a job-wide committed-memory limit, a cumulative job user-mode time limit, and a CPU hard cap. It reads the configured Job Object limits back before and after assignment and rejects mismatches.
- The suspended process is assigned to the Job Object before the function returns. The returned `WindowsSuspendedWorker` deliberately does not resume automatically; its explicit `resume()` method is a later gate. Filesystem ACLs and a proven hard workspace quota must be established before that method may be called by the eventual supervisor.
- Setup failure terminates an unassigned process directly or terminates the Job Object after assignment, then closes owned handles. The AppContainer profile remains owned by the caller and must outlive the worker.
- The worker receives a deliberately small, explicitly allowlisted environment by default; unapproved variables are rejected, and stdout/stderr handle inheritance is disabled. Python starts with forced `-I -S` flags so environment-based path injection and implicit site initialization are disabled; the trusted bootstrap must explicitly load only approved dependency paths. IPC handle passing is not implemented in this slice.
- Added `tests/test_algorithm_api_sandbox_windows_process.py` for mocked ordering, explicit resume, suspend-count validation, Job Object/process cleanup, fail-closed behavior, and environment validation. The developer ran the focused diagnostics/AppContainer/process suites on Windows 10 Pro build 19045: **28 passed**; `git diff --check` was clean and the working tree was clean/tracking origin. These are unit/mocked lifecycle tests, not evidence that Windows enforces the requested controls.
- No filesystem ACLs, network policy, hard workspace quota, wall-clock supervisor, bounded IPC transport, or actual Windows adversarial tests are implemented yet. Do not treat this primitive as a complete sandbox.

**Feasibility research — filesystem ACLs, network, and disk quota**

- Microsoft's AppContainer documentation states that network access is denied unless the corresponding network capability is granted. The worker will request no network capabilities. This is the intended default-deny posture, but native adversarial tests must still cover outbound Internet, private/LAN destinations, loopback, and DNS on each supported Windows configuration.
- AppContainer access checks use both the traditional user/group SIDs and the AppContainer package/capability SID; the effective permission is their intersection. The ACL design must therefore grant the package SID only the required rights and must not rely on the package SID ACE alone. Runtime and dependency trees are read/execute-only; the isolated workspace is the only intended writable location.
- Microsoft documents NTFS disk quota accounting as charging each file's data streams to the SID that owns the file. The quota system is per-user/per-volume. It is not yet established that files created by a process with a unique AppContainer package SID are owned/charged to that package SID rather than the interactive user's token SID. This must be measured with a native Windows experiment before per-run NTFS quotas can be accepted.
- Microsoft's `AttachVirtualDisk` documentation lists `SE_MANAGE_VOLUME_PRIVILEGE` as a required access right. A VHD/VHDX-backed bounded workspace therefore cannot currently be treated as a normal non-elevated solution. Do not request elevation or alter machine-wide policy silently; investigate only if a documented, supported non-elevated path can be demonstrated.
- No hard-quota implementation has been selected. Keep the worker suspended until an OS-enforced per-run quota is demonstrated. If neither NTFS ownership/quota semantics nor a bounded virtual-volume path meets the product's no-hidden-elevation and isolation requirements, revise the resource contract explicitly rather than substituting a trusted byte counter.

**Required feasibility prototypes and tests**

- The developer has locally verified the focused diagnostics, AppContainer, and suspended-process suites on Windows 10 Pro build 19045 (**28 passed**; `git diff --check` clean). This confirms mocked/API-wrapper behavior only. Next plan a separate native integration test that exercises real profile creation and cleanup.
- Verify a desktop Python worker can start under AppContainer on the target Windows versions.
- Verify exact read/write ACL behavior for runtime, workspace, user profile, project directory, and secrets.
- Verify network denial for internet, LAN, loopback, and DNS.
- Verify child-process creation is denied while approved Python threads and numerical dependencies behave as required.
- Verify Job Object memory, active-process, CPU-rate, cumulative user-mode time, and kill-on-close behavior using actual Windows APIs.
- Verify no worker instruction executes before AppContainer, Job Object, process policy, and handle restrictions are active.
- Verify malformed IPC, worker crash, timeout, cancellation, and cleanup behavior.
- Separate Windows kernel/API integration evidence from mocked unit tests.

**Implementation constraints**

- Prefer Python standard-library ctypes for Windows APIs only if structure layouts, ownership, error handling, and handle lifetime can be tested reliably. A small native helper may be proposed if ctypes makes the security-critical API surface too error-prone; do not add a compiled helper or dependency without documenting packaging and maintenance consequences.
- No unsandboxed fallback.
- No privilege escalation or system-wide security-policy modification as a hidden prerequisite.
- Do not weaken the existing bounded JSON IPC contract.
- Do not integrate the public Runner or GUI in this design slice.
- The current developer laptop runs Windows 10 Pro build 19045. It can be used for compatibility experiments, but its OS servicing status must be considered separately from product support claims. The initial official Windows support matrix must target Windows versions that continue receiving security updates.

**Out of scope**

Linux backend completion, macOS, public plugin loading, Registry changes, P3 Runner integration, GUI, built-in algorithm migration, and AI-assisted code review.


### P2.25 — Windows Filesystem ACL and Network Isolation


#### P2.25 local verification update — 2026-12-03

The developer ran the following focused Windows test command on Windows 10 Pro build 19045:

```powershell
pytest tests/test_algorithm_api_sandbox_windows.py tests/test_algorithm_api_sandbox_windows_appcontainer.py tests/test_algorithm_api_sandbox_windows_process.py tests/test_algorithm_api_sandbox_windows_acl.py -q
```

Result: **47 passed** in 9.40 seconds. The branch was already up to date with `origin/work/p2-windows-sandbox`; `git diff --check` reported no errors; `git status -sb` showed a clean working tree tracking origin.

This result verifies the diagnostics, AppContainer lifecycle, mocked suspended-process/Job Object sequence, and read-only path/DACL inspection unit tests. It does **not** prove native AppContainer, Job Object, filesystem ACL, or network enforcement. The ACL inspector remains read-only; no production DACL has been changed. Its sequential component inspection does not eliminate TOCTOU races and is not authorization for ACL mutation.

Next P2.25 step: design and implement native adversarial tests using a real suspended AppContainer worker to verify effective access to its approved workspace/runtime and denial of protected external paths, including descendants and alternate path forms. Then address the shared-runtime concurrency/cleanup feasibility gate and implement/verify AppContainer network denial. The current native ACL test only validates a disposable directory DACL mutation/restoration; it does not authorize shared-runtime/dependency DACL changes. The worker must remain suspended.

**Status: ACCEPTED — user approval received 2026-12-03; implementation may proceed subject to the shared-runtime ACL feasibility gate.**

**Objective**

Establish and verify the Windows AppContainer's effective filesystem and network restrictions before any worker is resumed. This package covers only filesystem ACL policy, AppContainer network policy, their trusted setup/verification primitives, and native Windows adversarial tests. It does not complete the supervisor or IPC protocol.

**P2.25.1 Accepted constraints carried forward**

- The worker is created suspended and assigned to its Job Object before any worker instruction executes.
- The worker's AppContainer profile is unique to the execution and requests zero capabilities.
- No unsandboxed fallback, privilege escalation, machine-wide firewall changes, or hidden host-policy modifications.
- The worker must remain suspended unless every mandatory P2 security gate has been established and verified.
- A successful mocked test is not evidence of Windows access-control or network enforcement.
- Hard workspace quota remains a separate unresolved P2.26 gate. P2.25 must not call `WindowsSuspendedWorker.resume()` in production or represent the complete sandbox as runnable while that gate remains unresolved.

**P2.25.2 Filesystem access policy**

The trusted supervisor will construct an explicit allowlist from the already trusted `SandboxConfig` paths. Plugin-supplied paths must never be accepted as ACL inputs.

| Resource | AppContainer package SID access |
|---|---|
| Python executable and required runtime files | Read + execute only |
| Trusted worker bootstrap | Read + execute only |
| Explicitly approved dependency roots | Read + execute only |
| Per-execution workspace | Required directory/file create, read, write, rename and delete rights, limited to this workspace |
| User home, project checkout, credentials, application secrets, arbitrary temp locations, unrelated application data | No additional access grant |
| Other executions' workspaces | No access grant |

The design must account for the AppContainer's dual-principal access check: both the traditional user/group identity and the AppContainer package/capability identity participate in the DACL access decision. Adding a package-SID ACE alone must not be assumed to override missing traditional-user access or existing deny ACEs.

**ACL construction and ownership**

- Use native Windows security-descriptor APIs through a narrowly scoped internal wrapper. Prefer handle-based `GetSecurityInfo`/`SetSecurityInfo` for filesystem objects; use `SetEntriesInAclW` to construct/merge explicit ACEs. Avoid path-only security changes where a handle-based operation can close a path-replacement race.
- Preserve the existing owner, group, unrelated ACEs, explicit deny entries, and unrelated inherited permissions. Never replace a DACL with a permissive or null DACL.
- Runtime/dependency grants must be read/execute only and must not grant write/delete rights. Workspace grants must be scoped to the one run's package SID and propagate only to descendants of that workspace.
- Apply inheritable ACEs to directories with explicit container/object inheritance flags, then verify effective access against existing and newly created descendants. Do not assume inheritance or propagation succeeded merely because the root DACL update returned success.
- Serialize trusted DACL read/modify/write operations when multiple WDS executions can touch the same root. Do not allow concurrent ACL updates to overwrite one another's changes. If safe cross-process serialization and removal of only this run's ACE cannot be proven, do not mutate shared runtime/dependency roots; stop and propose a safer staging or installation-time strategy.
- Do not broaden access to all AppContainers or all users as a shortcut.
- Resolve and validate every allowlisted root before changing ACLs. Reject UNC/network paths, unsupported filesystems, volume roots, unexpected device paths, and reparse points in the trusted path chain. Detect path changes between validation and ACL application; fail closed on ambiguity.
- Workspace creation must be exclusive and per-run. Its parent and workspace DACLs must be inspected; no inherited broad write ACE may make another user's or another run's files accessible to the AppContainer.
- Keep a reversible record of the exact ACEs introduced by this execution. Cleanup must remove only those ACEs, after the worker is confirmed terminated and all handles are closed. Cleanup failure must be surfaced and must not silently leave a profile/ACL grant behind.
- The supervisor must retain sufficient rights to inspect and clean the workspace. Do not transfer ownership of trusted runtime roots or the workspace to the plugin.

**Important feasibility gate — shared runtime roots**

A unique package SID is created per run, while Python and approved dependencies may reside in shared installation or virtual-environment directories. Adding and removing per-run inheritable ACEs on shared trees introduces concurrency, inheritance, and cleanup risks. P2.25 must first prototype the exact ACL lifecycle on the actual supported installation layout, including two concurrent runs and failure during cleanup. If a race-free, least-privilege implementation cannot be demonstrated without changing global machine policy or weakening existing ACLs, do not proceed with shared-tree ACL mutation. Bring a revised staging/packaging design for approval before implementation.

**P2.25.3 Network policy**

- Continue to create the worker with an AppContainer `SECURITY_CAPABILITIES` structure containing no network capability SIDs. Do not add `internetClient`, `internetClientServer`, or `privateNetworkClientServer`.
- Do not create Windows Firewall rules, enable loopback exemptions, modify Windows Filtering Platform policy, or request administrator privileges as part of normal sandbox setup.
- Treat the AppContainer's built-in network isolation as the enforcement boundary, but verify the actual behavior on supported Windows builds.
- Explicitly inspect/test that no loopback exemption has been enabled for the per-run identity. The product must not create one.
- The policy is deny-by-default for outbound and inbound network access. If any required network path is unexpectedly reachable, the backend is unavailable; do not compensate with a broad host firewall rule in this package.
- Keep local supervisor-worker IPC separate from network access. If later IPC uses named pipes or another kernel object, it needs its own narrowly scoped ACL and must not be treated as permission to use TCP/UDP loopback.

**P2.25.4 Required native Windows verification**

Tests must launch a real suspended AppContainer worker and verify kernel-enforced outcomes, not just inspect requested ACEs or mocked API calls.

Filesystem positive tests:
- Worker can read and execute the exact Python runtime, trusted bootstrap, and approved dependencies.
- Worker can create, read, modify, rename, and delete files only inside its own workspace, subject to the later hard-quota gate.
- Newly created nested files/directories inherit only the intended package-SID rights.
- The trusted supervisor can still inspect and clean the workspace.

Filesystem negative/adversarial tests:
- Worker cannot read or modify a sentinel file in the user's home, project checkout, application secrets, unrelated temp directory, another run's workspace, or an unapproved sibling directory.
- Worker cannot write/delete/replace the Python executable, standard library, bootstrap, or approved dependency files.
- Test directory traversal, alternate path spellings, case variations, reparse points/junctions, hard links where applicable, and attempts to reach a protected file through an alternate path.
- Verify explicit deny ACEs and existing unrelated ACL entries remain effective.
- Run two simultaneous workers with distinct package SIDs; each can access only its own workspace, and cleanup of one run cannot remove the other's grants.
- Inject failures at each ACL setup and cleanup step; no worker instruction may execute after partial setup, and incomplete cleanup must be reported.

Network tests:
- Attempt IPv4 and IPv6 TCP and UDP access to public Internet addresses.
- Attempt DNS resolution and direct-IP access separately.
- Attempt connections to a private/LAN host and the default gateway.
- Attempt IPv4 and IPv6 loopback connections, both client and listener/server directions.
- Verify no network capability SID is present and no loopback exemption was created.
- Verify failures are attributable to AppContainer isolation, not a disconnected host, unavailable DNS, or unrelated firewall state. Record the host baseline and test prerequisites.
- Repeat on each Windows version/build included in the eventual official support matrix.

All native tests must be opt-in only when their prerequisites are explicit, must clean up test profiles/ACLs, and must report skips separately. A skipped native test is not a passed security test.

**P2.25 implementation progress — 2026-12-03**

The first read-only feasibility slice has been added on the Windows branch:

- `sandbox/windows_acl.py` introduces `inspect_trusted_windows_path()` and an immutable `WindowsPathSecuritySnapshot`.
- The native wrapper opens each path component with `CreateFileW` using `FILE_FLAG_OPEN_REPARSE_POINT`, then inspects the opened handle using `GetFileInformationByHandle`, `GetFinalPathNameByHandleW`, `GetVolumeInformationByHandleW`, and `GetSecurityInfo`.
- It rejects UNC/device/extended paths, volume roots as targets, path redirection, reparse points in the inspected component chain, non-NTFS or non-persistent-ACL volumes, volume-boundary changes, absent/null DACLs, invalid ACL metadata, and files with multiple hard links.
- The operation is strictly read-only: it does not call `SetSecurityInfo`, `SetNamedSecurityInfoW`, or alter any DACL. No production path or workspace permissions have been changed.
- `tests/test_algorithm_api_sandbox_windows_acl.py` adds fake-API tests for accepted paths, path-chain checks, reparse points, redirection, filesystem/DACL failures, hard links, alternate data streams, and non-Windows fail-closed behavior. The developer locally verified the focused diagnostics/AppContainer/process/ACL suite on Windows 10 Pro build 19045: **47 passed**; `git diff --check` was clean and the working tree was clean/tracking origin. These are unit/mock tests, not native enforcement evidence.
- `sandbox/windows.py` diagnostics now report the kernel32 and advapi32 APIs required by this inspection primitive. API presence remains diagnostic only.

**Important limitation:** this inspector is a diagnostic/feasibility primitive, not a race-free authorization to mutate ACLs. Components are opened and inspected sequentially; this does not by itself eliminate replacement races between inspections or between inspection and a future DACL update. Any later mutation design must retain stable handles, revalidate object identity at the point of mutation, and prove safe cleanup/concurrency. If that cannot be established, shared runtime/dependency DACLs must not be modified.

**P2.25.5 Experimental handle-stable workspace ACL transaction — IMPLEMENTED AND LOCALLY VERIFIED (MOCKED + OPT-IN NATIVE ACL TEST)**

A deliberately narrow feasibility prototype has now been added:

- `sandbox/windows_acl_experiment.py` introduces the private `_apply_experimental_workspace_grant()` operation and `WindowsWorkspaceAclGrant` ownership object. It is explicitly restricted by contract to disposable per-run workspace directories; it must not be used for shared Python runtimes, dependency trees, application directories, or production startup.
- The target directory is opened once with `CreateFileW` for `READ_CONTROL | WRITE_DAC | FILE_READ_ATTRIBUTES`, with read/write sharing but without delete sharing. The native wrapper checks the opened object identity, final path, directory/reparse-point attributes, and local NTFS persistent-ACL support. The open handle remains owned for the transaction, preventing the target directory from being renamed/deleted while the grant is active.
- A per-object named mutex, keyed by volume serial and file ID, serializes cooperating WDS processes for the same object. Abandoned mutexes and lock timeouts fail closed. The transaction is thread-owned because Windows mutex release is thread-affine.
- `SetEntriesInAclW` constructs a package-SID allow ACE and `SetSecurityInfo` applies it to the opened handle. The workspace mask grants file/directory read and write operations plus delete/child-delete rights, while deliberately excluding `WRITE_DAC` and `WRITE_OWNER`. Object and container inheritance flags are applied for workspace descendants.
- The transaction records the exact original and installed DACL byte sequences. Cleanup restores the original DACL only if a fresh read still exactly matches the DACL installed by this transaction; if another actor changed the DACL, cleanup refuses to overwrite that change and reports failure. Restoration is read back and verified. Cleanup stages are retryable, including a retry after the DACL has already been restored but a later cleanup step failed.
- The mutex coordinates cooperating WDS processes only; it is not a security boundary against arbitrary external processes. Windows mutex ownership is thread-affine, so the transaction must be closed by the thread that acquired it.
- There is no durable crash-recovery journal in this prototype. If the supervisor terminates after writing the ACE but before cleanup, an orphaned per-run ACE may remain; an abandoned mutex is detected and causes a fail-closed refusal, but it does not reconstruct the original DACL. This is a production-blocking limitation until deterministic crash recovery is designed and tested.
- This exact-snapshot restoration strategy is suitable only for a disposable, exclusive workspace whose DACL is not concurrently edited by unrelated actors. It does not solve safe per-run ACE removal from shared runtime/dependency trees.
- `tests/test_algorithm_api_sandbox_windows_acl_experiment.py` adds fake-API coverage for exact restoration, refusal to overwrite intervening changes, overlapping independent workspace grants, lock/setup failures, invalid paths, and fail-closed behavior off Windows. These mocked tests do not prove cross-process mutex behavior.
- An opt-in native NTFS test creates a temporary AppContainer profile, applies the DACL grant to a disposable temporary directory, verifies the DACL changed, restores it, and verifies byte-for-byte restoration. It is enabled only with `WDS_RUN_WINDOWS_ACL_NATIVE_TESTS=1`. This test checks native ACL mutation/restoration only; it does not prove that an AppContainer worker can access the directory or that other host paths are denied.
- `sandbox/windows.py` diagnostics now include `SetSecurityInfo`, `CreateMutexW`, `WaitForSingleObject`, and `ReleaseMutex` as required API-presence checks. Diagnostics still do not prove enforcement.

**Local verification update — Windows 10 Pro build 19045, 2026-12-03**

After the final path-normalization assertion fix (branch commit `06e942be`), the developer pulled the update and ran:

```powershell
pytest tests/test_algorithm_api_sandbox_windows.py tests/test_algorithm_api_sandbox_windows_appcontainer.py tests/test_algorithm_api_sandbox_windows_process.py tests/test_algorithm_api_sandbox_windows_acl.py tests/test_algorithm_api_sandbox_windows_acl_experiment.py -q
```

Result: **61 passed, 1 skipped** in 9.94 seconds. The skip is the opt-in native ACL test, which was run separately.

The developer then enabled `WDS_RUN_WINDOWS_ACL_NATIVE_TESTS=1` and ran:

```powershellpytest tests/test_algorithm_api_sandbox_windows_acl_experiment.py -q
```

Result: **15 passed** in 5.86 seconds. This opt-in test performed a native DACL mutation and restoration on a disposable temporary NTFS directory using a temporary AppContainer profile. It verifies the native ACL transaction and restoration path on this host; it does not prove effective AppContainer worker access, descendant inheritance behavior, denial of unapproved paths, shared-runtime safety, or network isolation.

The developer also reported `git diff --check` clean and `git status -sb` as `work/p2-windows-sandbox...origin/work/p2-windows-sandbox` with no modified/untracked files. No production, shared-runtime, or dependency ACL has been changed. The worker remains suspended.
**Feasibility boundary:** this slice can determine whether a reversible, handle-stable grant works on an isolated workspace. It does not yet satisfy P2.25's shared-runtime concurrency gate, full descendant effective-access tests, AppContainer worker access tests, or network-isolation tests. Those remain open.

**P2.25.5 Proposed implementation areas**

- `src/wds_optimizer/algorithm_api/sandbox/windows_acl.py`: read-only ACL inspection and trusted-path validation.
- `src/wds_optimizer/algorithm_api/sandbox/windows_acl_experiment.py`: experimental handle-stable ACL transaction for disposable workspaces only; not production integration.
- `src/wds_optimizer/algorithm_api/sandbox/windows_network.py`: capability-policy inspection and native network-isolation probes, if a distinct module is justified.
- `tests/test_algorithm_api_sandbox_windows_acl.py`: mocked API/ACL construction and failure-path tests.
- `tests/test_algorithm_api_sandbox_windows_isolation.py`: opt-in native Windows adversarial tests for filesystem and network enforcement.
- Update `windows.py` diagnostics only for APIs genuinely required by the accepted implementation. Diagnostics must distinguish API presence from enforcement evidence.

**Out of scope**

Hard workspace quota (P2.26), complete wall-clock/resource supervisor, bounded IPC transport, P3 Runner integration, Registry, plugin loader, GUI, Linux completion, macOS, built-in algorithm migration, and AI-assisted code review.

**P2.25 acceptance criteria**

1. The ACL strategy is proven on the actual Windows installation layout and is safe under concurrent runs.
2. Runtime/bootstrap/dependency read-execute grants and workspace-only write grants are applied with preserved existing security descriptors.
3. No unapproved user/project/secret/temp/other-run path is accessible in native adversarial tests.
4. AppContainer network access is denied for IPv4/IPv6, DNS, LAN, loopback, inbound and outbound paths in native tests.
5. No machine-wide policy, firewall configuration, privilege escalation, or loopback exemption is introduced.
6. Partial setup fails closed before worker resume; cleanup is deterministic and failures are surfaced.
7. Native enforcement evidence is recorded separately from unit/mocked tests, including exact Windows build and test outcomes.
8. The worker remains suspended in the product flow until P2.26 hard workspace quota and all remaining mandatory supervisor gates are resolved.

**References**

- Microsoft, AppContainer isolation: https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation
- Microsoft, Launch an AppContainer (including the dual-principal DACL model and intersection of user/group and AppContainer SID permissions): https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer
- Microsoft, SetSecurityInfo: https://learn.microsoft.com/en-us/windows/win32/api/aclapi/nf-aclapi-setsecurityinfo
- Microsoft, GetVolumeInformationByHandleW: https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-getvolumeinformationbyhandlew
- Microsoft, Creating or Modifying an ACL: https://learn.microsoft.com/en-us/windows/win32/secauthz/creating-or-modifying-an-acl
- Microsoft, Automatic Propagation of Inheritable ACEs: https://learn.microsoft.com/en-us/windows/win32/secauthz/automatic-propagation-of-inheritable-aces
- Microsoft, AppContainer loopback troubleshooting: https://learn.microsoft.com/en-us/windows/security/operating-system-security/network-security/windows-firewall/troubleshooting-uwp-firewall

---

## 18. Work-Package Roadmap

The following packages define the current planned implementation sequence.
Their scope may be refined after repository inspection, but accepted
architectural decisions must be preserved.

### Evaluator and Core Integration

#### E1 — Evaluator Runtime Boundary and Construction

**Status: COMPLETED**

**Objective**

Inspect the current public API and internal optimization architecture,
then define how the public `OptimizationProblem` and the private
evaluation runtime are constructed and connected to the Evaluator.

**Expected work**

- Inspect `api.py` and the current `algorithm_api` package.
- Trace how the legacy optimization problem is built.
- Identify the information required by hydraulic simulation and cost
  calculation but intentionally excluded from the public problem model.
- Define the private runtime boundary and Evaluator dependencies.
- Define resource ownership and lifecycle for one independent Run.
- Keep WNTR objects, solver instances, and internal caches outside the
  public algorithm API.
- Implement only the construction and boundary responsibilities that
  can be completed coherently in this package.

**Acceptance criteria**

- The public problem model remains independent of WNTR and Core internals.
- The private runtime contains the data required for evaluation.
- Ownership and cleanup responsibilities are explicit.
- The Evaluator construction contract is testable.
- No cross-Run cache sharing is introduced.

**Dedicated prompt**

Read this document and inspect the complete relevant repository code.
Start by examining the public `run_optimization` path, problem-building
functions, and the `algorithm_api` package.

Trace the real data flow from the public API to the legacy optimization
problem and hydraulic simulation. Determine how the public
`OptimizationProblem` can be connected to a private runtime without
exposing WNTR, solver objects, internal arrays, or caches to algorithms.

Do not assume the architecture from names alone. Inspect the actual
source and tests. Present the proposed runtime boundary, Evaluator
constructor, ownership model, and lifecycle before implementation.
Preserve all accepted decisions in this document. Implement only the
coherent scope of E1, add focused tests, and report exact verification
results.

**Implementation outcome**

E1 establishes the private runtime and Evaluator construction boundary.

- `_EvaluationRuntime` is private to the optimization engine.
- The runtime owns the WNTR network reference and independent copies
  of internal numeric data, constraints, and unit mappings.
- Runtime resources can be claimed by only one Evaluator.
- `Evaluator` receives the public `OptimizationProblem` and private
  runtime separately.
- Evaluator construction validates consistency between public and
  private problem representations.
- After successful construction, Evaluator owns the runtime.
- Each Evaluator initializes its own empty cache and independent
  `nfe` and `n_sim` counters.
- Closing an Evaluator clears its cache and closes its runtime.
- Runtime and Evaluator support context-manager cleanup.

Actual hydraulic execution, candidate evaluation, cache behavior,
population evaluation, and public API integration remain assigned
to E2, E3, E4, and E5 respectively.

#### E2 — Hydraulic Backend Adapter and Failure Classification

**Status: COMPLETED**

**Objective**

Connect the private runtime to the hydraulic backends through a clear
internal adapter.

**Expected work**

- Integrate the structured WNTR simulation result path.
- Define Fast Solver ownership and lifecycle for one Run.
- Apply the accepted EPANET error classification.
- Preserve hydraulic warnings.
- Distinguish known hydraulic failures from unexpected exceptions.
- Ensure startup validation simulations are excluded from candidate
  evaluation counters.
- Introduce the internal `HydraulicBackend` adapter.
- Implement lazy backend initialization through `_EvaluationRuntime`.
- Preserve legacy Fast Solver compatibility.
- Ensure Fast Solver and WNTR warning information is handled
  without leaking warnings between evaluations.
- Ensure backend and solver cleanup is reliable and idempotent.
- Preserve lazy import behavior for the Fast Solver.

**Acceptance criteria**

- Known hydraulic failures map to the approved failure outcome.
- Unexpected exceptions propagate and are not cached.
- Warning information is preserved.
- Fast and WNTR paths follow the same internal result contract.
- Resources are closed reliably.
- Each independent runtime owns an independent hydraulic backend.
- Backend initialization and cleanup do not introduce unintended
  solver imports or resource leaks.

**Dedicated prompt**

Read the API v2 contract and inspect the current hydraulic simulation,
results, and fast-solver implementations and their tests. Implement the
internal hydraulic adapter according to Sections 8 and 9. Do not use
broad exception handling to disguise programming or infrastructure
errors. Preserve the accepted EPANET classification and warning rules.
Add focused tests for both successful and failed hydraulic outcomes.

**Locally verified implementation**

The E2 implementation currently includes:

- `HydraulicBackend` with WNTR and Fast Solver implementations.
- Lazy backend ownership through `_EvaluationRuntime`.
- Fast Solver startup validation and WNTR fallback.
- Structured hydraulic results for both backends.
- EPANET error classification and warning preservation.
- Reliable Fast Solver initialization, recovery, and cleanup.
- Lazy import of the Fast Solver in legacy optimization code.

Implementation files:

- `src/wds_optimizer/algorithm_api/runtime.py`
- `src/wds_optimizer/hydraulics/backend.py`
- `src/wds_optimizer/hydraulics/fast_solver.py`
- `src/wds_optimizer/hydraulics/simulation.py`
- `src/wds_optimizer/optimization/evaluate.py`

Tests:

- `tests/test_algorithm_api_runtime.py`
- `tests/test_hydraulic_backend.py`
- `tests/test_fast_solver.py`
- `tests/test_hydraulic_simulation.py`

Local verification on 2026-11-29:

- E2 focused tests: 98 passed.
- Full test suite: 640 passed, 8 deselected.- `git diff --check`: no errors.

#### E3 — Single-Candidate Evaluation and Run-Scoped Cache

**Status: COMPLETED**

**Objective**

Implement `Evaluator.evaluate()` and the cache/counter behavior for
one candidate.

**Expected work**

- Validate candidate input before starting work.
- Increment `nfe` for each valid request, including cache hits.
- Cache raw hydraulic results within the current Run only.
- Compute cost independently from hydraulic simulation.
- Recompute constraint violation and feasibility from raw hydraulic
  results.
- Implement `return_hydraulics` without changing cache identity.
- Ensure unexpected exceptions are not cached.

**Acceptance criteria**

- All counter semantics in Section 7 are satisfied.
- Independent Runs never share caches.
- Cache hits do not execute the hydraulic solver.
- Constraint results are not incorrectly reused from a different
  constraint configuration.
- Invalid candidates do not increment counters.

**Dedicated prompt**

Implement the single-candidate `Evaluator.evaluate()` method according
to Sections 7, 8, and 9. Inspect the existing evaluator primitives,
cost calculation, constraint checking, and hydraulic adapter first.
Use a fresh cache owned by each Evaluator/Run. Cache raw hydraulic
results only. Add tests for valid and invalid candidates, cache hits,
counter behavior, return_hydraulics, constraint recomputation, and
unexpected exceptions.

**Implementation**

`Evaluator.evaluate()` has been implemented with:

- Candidate validation before counter updates or solver execution.
- `nfe` accounting for every valid evaluation request.
- `n_sim` accounting for actual candidate solver executions.
- Run-scoped caching of raw `HydraulicResult` objects only.
- Independent cost calculation and constraint evaluation.- Constraint recomputation on cache hits.
- `return_hydraulics` support without changing cache identity.
- Read-only hydraulic arrays in returned evaluation results.
- Caching of known hydraulic failure outcomes.
- Propagation of unexpected exceptions without caching.
- Independent cache ownership across Evaluators and Runs.
**Tests**

- `tests/test_algorithm_api_evaluator.py`: 56 passed.
- Full test suite: 655 passed, 8 deselected.
- `git diff --check`: no errors.

The implementation is locally verified.

#### E4 — Population Evaluation and Cancellation

**Status: COMPLETED**

**Objective**

Implement population evaluation and its all-or-nothing input validation
and cancellation behavior.

**Expected work**

- Validate the entire population before evaluating any candidate.
- Preserve the documented `[NVar, NPopulation]` orientation.
- Return results in input order.
- Check cancellation before starting and between candidates.
- Preserve counters for work actually completed.
- Never return partial population results after cancellation.

**Acceptance criteria**

- An invalid column rejects the entire population before solver work.
- Cancellation raises `OptimizationCancelled`.
- Completed work is reflected in counters.
- No partial population result is returned.

**Dedicated prompt**

Implement `Evaluator.evaluate_population()` according to Section 7.
Validate the entire population before performing any evaluation.
Implement cancellation checks at the documented boundaries. Preserve
input ordering and counter semantics. Add tests for shape, dtype,
gene bounds, atomic validation, ordering, cache interactions, and
cancellation before and during population evaluation.

**Local implementation and verification**

The E4 implementation includes:

- Full population validation before candidate evaluation.
- Preservation of the documented `[NVar, NPopulation]` orientation.
- Ordered tuple results.
- Cancellation checks before population evaluation and between candidates.
- No partial population result returned after cancellation.
- Preservation of completed evaluation counters and cache entries.
- Optional cancellation callback injection into Evaluator, without
  introducing a direct dependency on AlgorithmContext.

Implementation files:

- `src/wds_optimizer/algorithm_api/evaluator.py`

Tests:

- `tests/test_algorithm_api_evaluator.py`: 61 passed.
- Context and Evaluator combined:
  `pytest tests/test_algorithm_api_context.py tests/test_algorithm_api_evaluator.py -q`
  — 86 passed.
- Full test suite:
  `pytest -q` — 660 passed, 8 deselected.
- `git diff --check`: no errors.

Implementation and local verification are complete.
Commit and push are pending.

**Completion record**

- Commit: `8f18916`
- Commit message: `feat(api): implement population evaluation and cancellation`
- Branch: `main`
- Remote push: completed

#### E5 — Core Construction and Public API Integration

**Status: COMPLETED**

**Objective**

Connect the public API and the legacy problem-building process to the
new public models, private runtime, and Evaluator.

**Expected work**

- Build the public `OptimizationProblem`.
- Build the private runtime from the same validated problem.
- Keep public and private data boundaries explicit.
- Preserve existing public API behavior where required.
- Add integration tests from the public API to Evaluator construction.

**Acceptance criteria**

- The algorithm receives only public API objects.
- Internal runtime data remains inaccessible through the public problem.
- Existing API behavior does not regress.

**Dedicated prompt**

Inspect the actual public API and legacy problem builder. Integrate
the public `OptimizationProblem`, private runtime, and Evaluator
construction. Do not expose legacy dictionaries, WNTR models, solver
objects, or internal caches to algorithms. Add integration tests and
verify compatibility with existing public API behavior.

**Implementation — locally verified**

The E5 construction factory has been implemented internally
in `src/wds_optimizer/api.py`.

The internal `_build_evaluator()` factory:

- Constructs the public `OptimizationProblem` from the legacy
  optimization problem.
- Maps pipe names, variable/fixed pipe classification, initial
  diameters, junction names, available diameters, and system units.
- Constructs a private `_EvaluationRuntime` from the same
  legacy problem.
- Constructs an `Evaluator` using the public problem and private
  runtime.
- Transfers runtime ownership to the Evaluator after successful
  construction.
- Closes the runtime if public model or Evaluator construction fails.

The public `build_problem()` and `run_optimization()` behavior
and signatures remain unchanged.

The factory is intentionally internal. The legacy optimization
execution path has not yet been migrated to API v2; standard
Runner integration is assigned to E6.

Implementation files:

- `src/wds_optimizer/api.py`
- `tests/test_api_v2_factory.py`

Verification:
- Factory tests:
  `pytest tests/test_api_v2_factory.py -q`
  — 8 passed.
- Problem builder, Runtime, and Evaluator tests:
  `pytest tests/test_api_build_problem.py tests/test_algorithm_api_runtime.py tests/test_algorithm_api_evaluator.py -q`
  — 93 passed.
- Legacy optimization API tests:
  `pytest tests/test_api_run_optimization.py -q`
  — 23 passed.
- Full test suite:
  `pytest -q`
  — 668 passed, 8 deselected.
- `git diff --check`: no errors.

Local implementation and verification are complete.
Commit and push are pending.

**Completion record**

- Commit: `85d154a`
- Commit message: `feat(api): integrate public problem and evaluator factory`
- Branch: `main`
- Remote push: completed

#### E6 — Standard Runner Integration

**Status: COMPLETED**

**Objective**

Connect API v2 algorithms to a standard Runner that owns execution
orchestration and final diagnostics.

**Expected work**

- Supply the algorithm RNG through `AlgorithmContext`.
- Supply progress and cancellation interfaces.
- Invoke the documented algorithm entrypoint.
- Measure runtime in the Runner.
- Finalize diagnostics using Evaluator counters.
- Validate algorithm results at the Runner boundary.

**Acceptance criteria**

- Algorithms do not own or modify Evaluator counters.
- Runtime is measured by the Runner.
- Cancellation and progress do not depend on GUI frameworks.
- Final diagnostics follow the public contract.

**Dedicated prompt**

Design and implement the standard Runner according to the accepted
API v2 contract. Inspect existing execution paths and tests first.
Keep orchestration, runtime measurement, RNG creation, cancellation,
and final diagnostics in their designated owners. Add focused tests
for normal execution, progress, cancellation, and result validation.

**Implementation outcome**

The standard API v2 Runner has been implemented in
`src/wds_optimizer/algorithm_api/runner.py`.

The `run_algorithm()` function:

- Validates the algorithm entrypoint, configuration, callbacks,
  and Evaluator interface.
- Creates a run-scoped NumPy RNG using `config.seed`.
- Constructs `AlgorithmContext` with progress and cancellation
  callbacks.
- Creates the Evaluator through the supplied factory and passes
  `context.check_cancelled` as its cancellation callback.
- Checks cancellation before algorithm execution.
- Invokes the documented algorithm entrypoint.
- Measures algorithm execution time.
- Validates the returned `AlgorithmResult`, including candidate
  and evaluation consistency, candidate length, and gene ranges.
- Finalizes generic diagnostics using Evaluator counters and
  measured runtime while preserving algorithm-specific diagnostics.
- Closes the Evaluator in `finally`, including on execution,
  cancellation, and result-validation failures.

The legacy `experiments/runner.py` and `run_optimization()`
execution path remain unchanged. Their compatibility was
verified through the existing legacy regression tests during E7.
They have not been migrated to API v2.

**Implementation files**

- `src/wds_optimizer/algorithm_api/runner.py`
- `tests/test_algorithm_api_runner.py`

**Verification**

- Runner tests:
  `pytest tests/test_algorithm_api_runner.py -q`
  — 13 passed.
- API v2 tests:
  `pytest tests -q -k "algorithm_api"`
  — 320 passed, 369 deselected.
- Full test suite:
  `pytest tests -q`  — 681 passed, 8 deselected.
- `git diff --check`: no errors.

**Completion record**

- Initial implementation commit: `3b199e3`
- Validation fix commit: `0daee1a`
- Branch: `work/e6-standard-runner`- Remote push: completed.

#### E7 — End-to-End Integration and Regression Verification

**Status: COMPLETED**

**Objective**

Verify the complete API v2 execution path and protect existing
application workflows.

**Expected work**

- Add end-to-end tests using a real or controlled hydraulic problem.
- Verify candidate and population evaluation.
- Verify cache isolation across independent Runs.
- Verify counters and final diagnostics.
- Verify error propagation and cancellation.
- Run the relevant existing regression tests.

**Acceptance criteria**

- A complete API v2 algorithm can execute through the standard Runner.
- Independent Runs do not share caches.
- Results and diagnostics satisfy the contract.
- Existing legacy workflows remain functional.

**Dedicated prompt**

Review the complete API v2 path from public API to Runner and
Evaluator. Add end-to-end tests for successful optimization,
hydraulic failure, cache isolation, cancellation, and diagnostics.
Run focused and broader regression suites. Do not migrate built-in
algorithms or begin GUI work in this package unless required to fix
a verified integration defect.

**Implementation outcome**

The complete API v2 execution path has been verified through
end-to-end integration tests.

The integration tests exercise the following path:

`build_problem()` → `_build_evaluator()` → `run_algorithm()`
→ `Evaluator` → hydraulic backend.

The following scenarios are covered:

- **T01 — Successful optimization:** Verifies a complete API v2
  algorithm execution, candidate evaluation, final diagnostics,
  algorithm-specific diagnostics, and resource cleanup.
- **T02 — Hydraulic failure:** Verifies conversion of hydraulic
  non-convergence into the documented failure sentinel and
  confirms final diagnostics and resource cleanup.
- **T03 — Independent Run cache isolation:** Verifies that
  independent Runs use separate Evaluator instances, hydraulic
  backends, and caches. Repeated evaluation within each Run
  uses its own cache.
- **T04 — Cancellation and cleanup:** Verifies cancellation
  during population evaluation, preservation of completed
  evaluation counters, and cleanup of Evaluator, runtime,
  and hydraulic backend resources.

The existing legacy `run_optimization()` execution path was
not migrated to API v2. Its existing regression tests were
executed successfully, confirming that the legacy workflow
continues to function.

**Implementation files**

- `tests/test_algorithm_api_integration.py`

**Verification**

- Integration tests:
  `pytest tests/test_algorithm_api_integration.py -q`
  — 4 passed.
- API v2 test group:
  `pytest tests -q -k "algorithm_api"`
  — 324 passed, 369 deselected.
- Full test suite:
  `pytest tests -q`
  — 685 passed, 8 deselected.
- `git diff --check`: no errors.

The E7 implementation, verification, documentation update,
commit, and remote push are complete.

**Completion record**

- Branch: `work/e7-end-to-end-integration`- Implementation commit: `3109078`
- Documentation commits:
  - `11dcc77`
  - `2b4234e`
- Remote push: completed.
Pull request: #3 — MERGED
Merge commit: `f47caee43c72f72c7c86bd2c0ae881fff6e328ff`

### Plugin, Built-in Algorithm, and GUI Work

The following packages are planned after the API v2 and Core/Runner
integration has reached a stable, tested state:

- **P1:** Plugin Registry, metadata registration, validation, and lifecycle.
- **P2:** Implement the internal sandbox supervisor, isolated worker, IPC protocol, Windows AppContainer/Job Object backend, Linux Bubblewrap/Seccomp/cgroups v2 backend, and enforceable resource restrictions. No Runner or plugin lifecycle integration.
- **P3:** Standard execution of custom plugins through the Runner.
- **B1:** Migration of GA, PSO, DE, and SADE to the API v2 contract.
- **G1:** Algorithm management dialog.
- **G2:** Constraint Handling dialog.
- **G3:** Code editor, source management, and validation experience.

Each of these packages must receive a dedicated objective, acceptance
criteria, and prompt before implementation begins. Their detailed
design must not be guessed prematurely.

## P1 — Plugin Registry and Lifecycle

**Architectural status: ACCEPTED**

**Implementation status: IMPLEMENTED — VERIFIED AND MERGED**

### P1.1 Objective

Introduce an independent, in-memory Registry for managing Algorithm API v2 algorithm metadata.

The Registry is responsible for algorithm registration, identification, lookup, listing, and unregistration.

It manages algorithm metadata only. It does not execute algorithms, load plugin source files, or manage execution resources.

The Registry establishes the metadata-management foundation required by subsequent plugin execution and sandbox work packages.

### P1.2 Scope

P1 includes:

- An independent `AlgorithmRegistry` class.
- Metadata registration through the existing `validate_algorithm_metadata()` function.
- Duplicate `short_id` detection.
- Independent storage of normalized metadata.
- Algorithm lookup by `short_id`.
- Algorithm existence checks.
- Ordered listing of registered algorithms.
- Algorithm unregistration.
- A defined Registry exception hierarchy.
- Comprehensive unit tests.
- Documentation of the public Registry interface and behavior.

### P1.3 Module and Test Locations

Implementation:

`src/wds_optimizer/algorithm_api/registry.py`

Tests:

`tests/test_algorithm_api_registry.py`

The Registry must remain a separate module. Its implementation must not introduce unnecessary dependencies into the existing Evaluator, Runtime, Context, or Runner modules.

### P1.4 Registry Construction and Ownership

The Registry is an instance-based, in-memory component.

```python
registry = AlgorithmRegistry()
```

Rules:

- Each Registry instance owns its own registration state.
- Different Registry instances must not share mutable state.
- Registering an algorithm in one instance must not affect another instance.
- No mandatory singleton or module-level global Registry is introduced.
- Registry state is not persisted to disk in P1.

The Registry is responsible for the lifecycle of its own metadata entries only.

### P1.5 Public Interface

The Registry exposes the following methods:

```python
registry.register(metadata) -> None

registry.get(short_id) -> dict

registry.contains(short_id) -> bool

registry.list() -> list[dict]

registry.unregister(short_id) -> bool
```

#### register(metadata)

Registers an algorithm using its metadata.

Behavior:

1. Validate and normalize the supplied metadata using the existing `validate_algorithm_metadata()` function from `metadata.py`.
2. Extract the normalized `short_id`.
3. Reject registration if that identifier is already registered in this Registry.
4. Store the normalized metadata independently of the caller's input.
5. Return `None` on success.

Validation errors raised by `validate_algorithm_metadata()` must propagate unchanged.

A duplicate identifier raises `DuplicateAlgorithmError`.

Validation must not be reimplemented inside the Registry.

#### get(short_id)

Returns the metadata associated with the requested identifier.

Behavior:

- Return a deep copy of the registered metadata.
- Never expose the Registry's internally stored mutable objects.
- Raise `AlgorithmNotFoundError` if the identifier is not registered.

Modifying the returned metadata, including nested values, must not modify Registry state.

#### contains(short_id)

Returns `True` if the identifier is registered and `False` otherwise.

This method must not modify Registry state.

#### list()

Returns the metadata of all registered algorithms.

Behavior:

- Return a list of deep copies.
- Preserve registration order.
- Return an empty list when the Registry is empty.
- Modifying any returned metadata must not modify Registry state.

The order of registration is the authoritative listing order in P1.
#### unregister(short_id)

Removes the algorithm associated with the requested identifier.

Behavior:

- Return `True` if an entry was successfully removed.
- Return `False` if the identifier does not exist.
- Do not modify any other registered entry.- Permit registration of the same identifier again after successful removal.

### P1.6 Identifier Handling

The Registry uses `short_id` as the unique identifier of an algorithm.

The existing metadata validator is responsible for validating the identifier's format.

The Registry is responsible for enforcing uniqueness within each Registry instance.

Identifier uniqueness is local to a Registry instance. Two independent Registry instances may register the same `short_id`.

Methods accepting `short_id` must reject values that are not strings with `TypeError`.

The Registry must not introduce a second identifier-format validator.

### P1.7 Exception Hierarchy

The Registry defines the following exception hierarchy:

```python
class AlgorithmRegistryError(Exception):
    """Base exception for Registry operations."""


class DuplicateAlgorithmError(AlgorithmRegistryError):
    """Raised when an algorithm identifier is already registered."""


class AlgorithmNotFoundError(AlgorithmRegistryError):
    """Raised when a requested algorithm does not exist."""
```

Rules:

- `DuplicateAlgorithmError` is raised by `register()` when an identifier already exists.
- `AlgorithmNotFoundError` is raised by `get()` when an identifier does not exist.
- `unregister()` does not raise `AlgorithmNotFoundError` for a missing identifier; it returns `False`.
- Metadata validation exceptions (`TypeError` and `ValueError`) propagate unchanged.- The base exception provides a common type for Registry-specific errors.

### P1.8 Metadata Validation and Data Isolation

The Registry must reuse:

`validate_algorithm_metadata()`

The existing validator:

- Validates the API version and metadata structure.
- Validates the identifier format.
- Validates supported metadata fields and parameter definitions.
- Rejects unsupported fields and invalid values.
- Returns an independent normalized dictionary.

The Registry must not duplicate these responsibilities.

Data ownership rules:

1. The caller must not be able to modify stored metadata by changing the original input after registration.
2. A value returned by `get()` must not expose internal Registry state.
3. Values returned by `list()` must not expose internal Registry state.
4. Isolation must include nested mutable structures, not only the top-level dictionary.

The implementation must use deep-copy semantics at the appropriate ownership boundaries.

### P1.9 Ordering and Lifecycle Semantics

The Registry preserves insertion order.

When an algorithm is unregistered and later registered again, it is treated as a new registration and appears at the end of the listing order.

Unregistering an identifier must not affect the relative order of remaining entries.

The Registry does not define persistence, installation, version replacement, or automatic update behavior.

### P1.10 Explicit Non-Goals

The following capabilities are outside P1:

- Algorithm execution.
- Integration with the standard Runner.
- Sandbox architecture.
- Process isolation.
- Enforceable resource restrictions.
- Python source-file or archive loading.
- Plugin installation and distribution.
- Persistent Registry storage.
- Automatic plugin updates.
- Dependency installation or management.
- Migration of GA, PSO, DE, or SADE.
- Streamlit GUI integration.
- Custom constraint-policy management.

These topics belong to subsequent work packages where appropriate.

### P1.11 Acceptance Criteria

P1 is complete only when all criteria below are implemented, tested, and documented.

| ID | Acceptance criterion |
|---|---|
| P1-AC01 | An independent `AlgorithmRegistry` class is implemented. |
| P1-AC02 | Registry registration uses the existing metadata validator. |
| P1-AC03 | Invalid metadata is rejected and validator exceptions propagate unchanged. |
| P1-AC04 | Duplicate `short_id` registration is rejected with `DuplicateAlgorithmError`. |
| P1-AC05 | Independent Registry instances maintain independent state. |
| P1-AC06 | Stored metadata is independent of the original input, including nested mutable values. |
| P1-AC07 | `get()` returns the metadata of a registered identifier. |
| P1-AC08 | `get()` raises `AlgorithmNotFoundError` for an unknown identifier. |
| P1-AC09 | `contains()` correctly reports identifier existence. |
| P1-AC10 | `list()` returns all registered metadata in insertion order. |
| P1-AC11 | `get()` and `list()` return deep copies and cannot expose internal mutable state. |
| P1-AC12 | `unregister()` returns `True` when an entry is removed. |
| P1-AC13 | `unregister()` returns `False` for an unknown identifier. |
| P1-AC14 | Unregistered identifiers can be registered again. |
| P1-AC15 | Registry exceptions follow the documented inheritance hierarchy. |
| P1-AC16 | Non-string identifiers are rejected with `TypeError`. |
| P1-AC17 | Registry behavior is covered by dedicated unit tests. |
| P1-AC18 | API v2 regression tests and the complete test suite pass. |
| P1-AC19 | Documentation and the Work-Package Roadmap reflect the verified implementation status. |

### P1.12 Dedicated Implementation Prompt

Implement the Plugin Registry work package according to this accepted specification.

Before implementation:

1. Inspect the existing Algorithm API v2 modules and their public boundaries.
2. Inspect `metadata.py` and its existing validation tests.
3. Inspect the current test conventions and package structure.
4. Confirm that the implementation does not duplicate metadata validation or introduce unnecessary dependencies.

Implement:

- `AlgorithmRegistry` in `src/wds_optimizer/algorithm_api/registry.py`.
- The documented Registry exception hierarchy.
- The complete public interface specified in P1.5.
- Independent Registry instance state.
- Duplicate identifier protection.
- Deep-copy data isolation.
- Ordered listing and documented unregistration behavior.

Add:

`tests/test_algorithm_api_registry.py`

The tests must cover all P1 Acceptance Criteria, including:

- Valid and invalid registration.
- Duplicate registration.
- Independent Registry instances.
- Input metadata mutation after registration.
- Nested mutation of values returned by `get()`.
- Nested mutation of values returned by `list()`.
- Lookup of missing identifiers.
- Existence checks.
- Empty and ordered listings.
- Successful and unsuccessful unregistration.
- Re-registration after unregistration.
- Exception inheritance and propagation.
- Invalid identifier argument types.

Do not integrate the Registry with the Runner or algorithm execution lifecycle.

Do not implement sandboxing, process isolation, source-file loading, plugin installation, persistent storage, built-in algorithm migration, or GUI functionality.

Do not silently change this accepted contract. If implementation reveals a necessary architectural change, explain the reason, describe its consequences, and obtain approval before modifying the specification.

### P1.13 Verification Requirements

Run:

1. Focused Registry tests.
2. Relevant Metadata and API v2 tests.
3. The complete project test suite.
4. `git diff --check`.

Record actual command results. Do not mark an acceptance criterion complete without corresponding implementation and verification evidence.

### P1.14 Completion Requirements

P1 is complete only after:

- All Acceptance Criteria are satisfied.
- Dedicated tests pass.
- API v2 regression tests pass.
- The full test suite passes.
- Documentation reflects the actual implementation.
- The implementation has been reviewed.
- The implementation branch has been pushed.
- A pull request has been prepared and reviewed.

Merge requires explicit user approval and must use Squash and merge.

### P1.15 Implementation and Verification Record

**Implementation branch:** `work/p1-plugin-registry`

**Implementation commits:**
- `dd0e629` — `feat(api): add algorithm metadata registry`
- `92e069c` — `test(api): cover algorithm registry lifecycle`

**Final documentation commit:** `7b65a306f651e13e35f87c4f06ff5318753675ce`

**Implemented files:**
- `src/wds_optimizer/algorithm_api/registry.py`
- `tests/test_algorithm_api_registry.py`

The implementation provides the instance-based in-memory Registry, the documented exception hierarchy, metadata validation through the existing validator, duplicate identifier protection, deep-copy isolation, ordered listing, and the specified lookup and unregistration behavior. No Runner, sandbox, plugin loading, built-in migration, or GUI integration was added.

**Local verification reported by the developer (2026-12-01):**

- `pytest tests/test_algorithm_api_registry.py -q` — 36 passed.
- `pytest tests -q -k "algorithm_api"` — 360 passed, 369 deselected.
- `pytest tests -q` — 721 passed, 8 deselected.
- `git diff --check` — no errors reported.

**Pull Request:** #4 — [feat(api): implement Algorithm API v2 plugin registry](https://github.com/alirezakhatami98-ui/WDS_Optimizer_Py/pull/4)

**Merge result:**
- State: MERGED.
- Merge method: Squash and merge.
- Merge commit: `6627e1d07adc791b2d6c03767413def64628b351`.
- Merged at: 2026-12-01T19:48:44Z.

P1 is complete. Its implementation and verification evidence are retained above.

---

## P1 Work-Package Roadmap Entry

**P1 — Plugin Registry and Lifecycle**

- Architectural status: ACCEPTED.
- Implementation status: IMPLEMENTED, locally verified, reviewed, and merged.
- Implementation branch: `work/p1-plugin-registry`.
- Pull request: #4 — MERGED.
- Squash merge commit: `6627e1d07adc791b2d6c03767413def64628b351`.- Verification evidence: Section P1.15.

P1 is complete. P2 is responsible for sandbox architecture and enforceable process/resource restrictions. P3 remains responsible for standard execution of custom plugins through the Runner.
---

## P2 — Sandbox Architecture and Process Isolation

**Architectural status: ACCEPTED — USER APPROVED 2026-12-01**

**Implementation status: IN PROGRESS — FOUNDATION, LINUX DIAGNOSTICS, TMPFS QUOTA PROBE, AND CGROUP UNIT/MOCKED TESTS LOCALLY VERIFIED ON WINDOWS; LINUX KERNEL ENFORCEMENT AND COMPLETE PLATFORM SECURITY REMAIN PENDING**

### P2.1 Objective
Implement the internal execution-isolation foundation required for untrusted custom algorithm code.

P2 establishes a supervised, operating-system-enforced sandbox boundary around a dedicated worker process. It must provide process lifecycle management, bounded inter-process communication, enforceable resource restrictions, and platform-specific filesystem and network isolation.

P2 does not integrate plugin execution with the public Algorithm API or the Standard Runner. That integration belongs to P3.

### P2.2 Accepted Security Principles

The following principles are mandatory:

1. A separate process is necessary but is not, by itself, a security boundary.
2. A restricted Python namespace, restricted `exec` environment, static analysis, or AI-based code review must never be treated as a substitute for OS-level isolation.
3. The sandbox must apply restrictions before untrusted plugin code can execute.
4. The sandbox must fail closed. If a mandatory security control cannot be established or verified, execution must be rejected.
5. The main application process must not deserialize untrusted data into executable Python objects.
6. The worker must not receive direct references to application objects, callbacks, Evaluator instances, WNTR/EPANET objects, internal caches, or GUI state.
7. Only explicitly required resources may be exposed to the worker.
8. The supervisor must remain responsible for timeout, cancellation, process termination, output limits, and cleanup.
9. Security claims must be limited to controls that are actually enforced and tested on the current platform.
10. No sandbox can be claimed to be immune to operating-system, kernel, interpreter, or dependency vulnerabilities.

### P2.3 Supported Platform Strategy

P2's initial official execution-support target is Windows. Linux backend work is retained as deferred, unverified development work and is not an initial-release support commitment. macOS is outside the current support commitment.

#### Windows backend

The intended Windows backend combines:

- **AppContainer** for OS-enforced process isolation and least-privilege access to files, registry, network, credentials, and other processes.
- **Job Objects** for process-group lifecycle and resource controls, including memory, CPU rate/time accounting, and termination when the owning job handle is closed.
- A restricted process-creation policy to prevent worker-created child processes, subject to compatibility verification.
- Explicit handle inheritance: only the IPC handles required by the worker may be inherited.

The worker must be created with its AppContainer security attributes. Resource limits must be configured and the worker assigned to its Job Object before its primary thread is allowed to execute. The implementation must use a suspended-create/assign/resume sequence or an equivalently safe sequence that prevents execution before the required restrictions are active.

Job Objects alone do not provide filesystem or network isolation. AppContainer alone does not provide every resource limit required by this contract. Both layers are required.

The implementation must verify that the Python interpreter, standard library, worker bootstrap, and explicitly approved runtime dependencies are readable inside the AppContainer without granting access to the user's home directory, unrelated application data, secrets, or the project workspace.

#### Linux backend

The intended Linux backend combines:

- **Bubblewrap** for mount, user, PID, IPC, UTS, and network namespace isolation as supported by the host.
- **Seccomp** to reduce the allowed system-call surface and enforce the approved process-creation policy.
- **cgroups v2** for enforceable memory, CPU, and process/task limits.
- A supervisor-controlled wall-clock timeout and process-tree termination.

The worker must see only a minimal read-only runtime and dependency filesystem, plus a dedicated temporary writable workspace. The host filesystem, user home, application secrets, and unrelated project files must not be exposed.

The worker must not have external network access. The network namespace must not expose host network interfaces or routes. Loopback availability must be disabled unless a documented IPC requirement proves it necessary.

The backend must verify that required namespace, Seccomp, and cgroups v2 controls are available and enforceable. It must not silently downgrade to a weaker configuration when user namespaces are disabled, cgroup delegation is unavailable, or a required controller cannot be configured.

Seccomp is a defense-in-depth system-call filter, not a complete sandbox by itself.

### P2.4 Fail-Closed Capability Detection

Before launching a worker, the backend must determine whether all mandatory controls for its platform can be established.

Capability checks must cover, as applicable:

- AppContainer creation and process launch on Windows.
- Job Object creation and configuration.
- Required Windows process-creation restrictions and explicit handle inheritance.
- Bubblewrap availability and required namespace support on Linux.
- Seccomp support and successful filter installation.
- cgroups v2 availability, delegation, and successful configuration of required controllers.
- Required filesystem and network isolation.
- Successful application of all configured resource limits.

A failed capability check must produce a clear sandbox-unavailable error. The implementation must not fall back to an ordinary unsandboxed subprocess.

Capability checks must distinguish:
- A platform that is not supported.
- A supported platform whose current host configuration cannot satisfy the policy.
- An internal sandbox setup or infrastructure failure.

### P2.5 Internal Architecture and Ownership

The sandbox implementation is internal to the optimization engine. It does not become part of the public plugin API in P2.

The following names describe the proposed internal responsibilities. Exact class and module names may be refined during implementation without changing the approved behavior.

- `SandboxConfig`: immutable configuration for one sandbox execution.
- `SandboxLimits`: finite resource and communication limits.
- `SandboxExecutor`: internal entrypoint for creating and supervising one worker.
- Platform backend: creates the worker with the required OS restrictions.
- Worker bootstrap: trusted, minimal process entrypoint that receives and responds to protocol messages.
- `SandboxResult`: bounded, validated outcome returned by the worker.
- `SandboxError`: base class for sandbox-specific failures.

Each execution uses a fresh, one-shot worker process. Worker reuse and process pooling are excluded from P2 to keep lifecycle and state ownership simple.

The supervisor owns:
- Worker creation and startup.
- Verification that sandbox setup succeeded.
- Request delivery and response collection.
- Wall-clock and CPU-time monitoring.
- Cancellation and forced termination.
- Process-tree cleanup.
- Temporary workspace cleanup.
- Bounded stdout/stderr handling.
- Translation of worker exit states into documented sandbox outcomes.

The worker owns no application resources and must not be able to control or weaken the supervisor's restrictions.

### P2.6 Resource Limits

Every worker execution must use finite, explicit limits. The configuration must reject missing, non-positive, invalid, or unsupported mandatory limits rather than interpreting them as unlimited.

The resource policy must include:

- Wall-clock execution timeout, enforced by the supervisor.
- CPU consumption/rate limit, enforced by the platform backend and/or supervisor accounting.
- Memory limit, enforced by the platform backend.
- Maximum process/task count, enforced by the platform backend.
- Maximum IPC request and response frame size.
- Maximum captured diagnostic output size.
- Bounded temporary workspace storage.

Platform-specific mechanisms may differ, but the externally observable policy must be consistent: exceeding a mandatory limit terminates the worker and produces a distinct resource-limit outcome.

Initial numeric defaults are intentionally not fixed in this contract. They must be selected after measuring Python startup, NumPy import, and representative algorithm workloads. They must be finite and configurable through trusted application configuration, not by plugin code.

### P2.7 Filesystem, Environment, Network, and Process Policy

The sandbox must apply least privilege.

**Filesystem**
- Python executable, standard library, worker bootstrap, and approved runtime dependencies may be exposed read-only.
- A dedicated per-execution temporary workspace may be writable.
- The configured `workspace_bytes` limit is a mandatory hard storage quota, not a best-effort monitoring threshold. The platform backend must enforce it through an OS/filesystem/container/virtual-disk mechanism that prevents further writes at the limit. Periodic size checks followed by termination are not equivalent and are not accepted.
- If a supported host cannot establish a hard per-execution workspace quota before untrusted code runs, that host's backend must report `SandboxUnavailableError`; it must not launch the worker with a weaker storage policy.
- The user's home directory, credentials, unrelated project files, application configuration, and arbitrary host paths must not be exposed.
- Temporary files must be removed after worker termination, including abnormal termination.
- Symlink and path traversal behavior must not allow access outside the sandbox workspace.

**Environment**
- The worker must receive a clean, explicitly constructed environment.
- Environment variables containing credentials, tokens, secrets, or unrelated application configuration must not be inherited.
- Only a documented allowlist of variables needed to start Python and the worker may be provided.
- User-site packages and implicit current-directory imports must be disabled where practical.

**Network**
- External network access is denied.
- No host network namespace, network socket, or network capability is granted to the worker.
- Any future exception requires a separate explicit security decision; it is not part of P2.

**Processes**
- Plugin code must not be allowed to create additional processes in the initial policy.
- The backend must enforce the policy at the OS level where supported.
- The supervisor must terminate the complete worker process group/job on timeout, cancellation, or failure.
- Threads needed by approved numerical dependencies may be allowed only within the configured resource policy; thread behavior must be tested rather than assumed.

### P2.8 IPC Protocol

The supervisor and worker communicate through a private, per-execution channel.

The protocol must:

- Use explicitly defined, versioned message schemas.
- Use UTF-8 JSON with a bounded, length-prefixed frame format.
- Validate message type, version, required fields, field types, and frame length before processing.
- Reject malformed, truncated, oversized, unexpected, or out-of-order messages.
- Limit both request and response sizes.
- Keep protocol output separate from diagnostic output.
- Bound captured stderr and diagnostic text.
- Treat worker output as untrusted data.
- Never use `pickle`, `cloudpickle`, `dill`, or equivalent executable object deserialization across the trust boundary.
- Avoid transferring arbitrary Python objects, callbacks, open application handles, or internal references.

P2 defines and tests the transport and protocol independently of the plugin Runner. The plugin-specific request and response payloads required for full Algorithm API execution are defined in P3.

### P2.9 Lifecycle, Cancellation, and Failure Semantics

A normal execution lifecycle is:

1. Validate trusted sandbox configuration and finite resource limits.
2. Check platform capabilities.
3. Create a private temporary workspace.
4. Create the worker with OS restrictions already applied.
5. Establish the bounded IPC channel.
6. Verify successful worker startup and sandbox readiness.
7. Send a bounded request.8. Receive and validate a bounded response.
9. Observe worker exit and collect bounded diagnostics.
10. Terminate any remaining worker processes and clean up resources.

Cancellation and timeout must cause actual process termination, not merely set a cooperative flag.

On Windows, the supervisor must be able to terminate all processes associated with the Job Object. On Linux, it must terminate the sandbox process tree and ensure no descendant remains.

Cleanup must be idempotent and must run after success, worker exception, malformed protocol data, timeout, cancellation, resource-limit violation, and supervisor-side failure.

Proposed exception hierarchy:

```python
class SandboxError(Exception):
    """Base exception for sandbox execution failures."""


class SandboxUnavailableError(SandboxError):
    """Required sandbox controls cannot be established."""


class SandboxSetupError(SandboxError):
    """Sandbox creation or initialization failed."""


class SandboxProtocolError(SandboxError):
    """Worker communication violated the protocol."""


class SandboxTimeoutError(SandboxError):
    """The wall-clock execution deadline was exceeded."""


class SandboxResourceLimitError(SandboxError):
    """A configured resource limit was exceeded."""


class SandboxProcessError(SandboxError):
    """The worker crashed or exited unexpectedly."""
```

Exact exception names may be refined during implementation, but the distinctions between unavailable controls, setup failure, protocol failure, timeout, resource exhaustion, and unexpected process exit must remain observable.

### P2.10 Security Testing Requirements

Tests must verify both expected behavior and denial of prohibited behavior.

At minimum, tests must cover:

- Worker runs in a process distinct from the main application.
- Worker cannot read protected host files or user secrets.
- Worker cannot write outside its designated temporary workspace.
- Worker cannot access external network resources.
- Worker cannot create prohibited child processes.
- Worker cannot exceed configured memory, CPU, process/task, or wall-clock limits without termination.- Oversized and malformed IPC messages are rejected safely.
- Worker crash and abnormal exit do not crash the main process.
- Cancellation and timeout terminate the worker and its descendants.
- Temporary workspaces and OS resources are cleaned up.
- Sandbox setup failure never falls back to unsandboxed execution.
- Each execution receives independent process and workspace state.
- Platform capability detection reports unsupported or unavailable controls accurately.

Security tests must not be reported as passed merely because a test was skipped. Skips must identify the unavailable platform capability and must be recorded separately from passing security tests.

### P2.11 Explicit Non-Goals
The following are outside P2:

- Loading, installing, or persisting user plugins.
- Plugin metadata validation or Registry lifecycle changes.
- Executing a complete Algorithm API plugin through the Standard Runner.
- Passing the live Evaluator or AlgorithmContext into the worker.
- Defining the full plugin-specific IPC payload contract.
- Built-in GA, PSO, DE, or SADE migration.
- Streamlit dialogs or GUI integration.
- An integrated source-code editor or a dedicated VS Code extension.
- Multi-file user plugins or arbitrary user-managed dependency installation.
- Custom constraint policies.
- AI-based code review, automatic approval, or an AI service operated by WDS.
- A claim that static analysis or AI review makes plugin code safe.

P3 owns the integration of the sandbox with the Standard Runner and the full plugin execution lifecycle.

### P2.12 External AI-Assisted Review — User Advisory Only

Users may independently choose to ask an external AI tool or another reviewer to inspect plugin source code before execution. WDS may provide the template and built-in algorithm examples as context for that review.

Such review is optional and advisory. No AI tool can guarantee that code is harmless or correct. A favorable review:
- Does not replace the user's decision to execute the code.
- Does not replace the execution-consent warning.
- Does not replace OS-enforced sandbox restrictions.
- Does not authorize additional filesystem, network, process, or resource permissions.
- Does not change the sandbox policy applied to the plugin.

The initial release does not require, bundle, or operate an AI code-review service.

### P2.13 Implementation Modules and Tests

The final file layout must be confirmed after inspecting platform integration and packaging requirements. The expected separation is:

- Internal sandbox configuration and result models.
- Sandbox supervisor and lifecycle management.
- IPC framing and validation.
- Windows-specific backend.
- Linux-specific backend.
- Trusted worker bootstrap.
- Focused unit, integration, and security tests.

Platform-specific code must remain isolated from the public Algorithm API models, Evaluator, Context, Registry, and Runner. P2 must not add sandbox behavior to `runner.py`.

### P2.14 Acceptance Criteria

| ID | Acceptance criterion |
|---|---|
| P2-AC01 | A dedicated internal sandbox execution boundary is implemented. |
| P2-AC02 | Every execution uses a fresh worker process. |
| P2-AC03 | The worker is restricted by the OS before it can execute untrusted code. |
| P2-AC04 | Windows uses AppContainer plus Job Object controls and a hard per-execution workspace storage quota, or reports the backend unavailable. |
| P2-AC05 | Linux uses Bubblewrap, Seccomp, and cgroups v2 controls, or reports the backend unavailable. |
| P2-AC06 | macOS is not advertised as supported for sandbox execution in P2. |
| P2-AC07 | Mandatory resource limits are finite, configured, and enforceable; `workspace_bytes` is a hard quota, never periodic monitoring or best-effort termination. |
| P2-AC08 | Filesystem, environment, network, and child-process policies are enforced. |
| P2-AC09 | IPC uses bounded, versioned, validated JSON frames and no executable object deserialization. |
| P2-AC10 | Timeout and cancellation terminate the actual worker process and descendants. |
| P2-AC11 | Worker crash, malformed output, and setup failures do not crash the main process. |
| P2-AC12 | Cleanup is idempotent across all terminal outcomes. |
| P2-AC13 | Missing mandatory controls cause fail-closed behavior, never unsandboxed fallback. |
| P2-AC14 | Dedicated security tests cover allowed and prohibited operations. |
| P2-AC15 | Platform-specific test evidence distinguishes pass, fail, and skip. |
| P2-AC16 | API v2 regression tests and the complete project test suite pass. |
| P2-AC17 | The implementation does not integrate plugin execution into Runner or change the public Algorithm API. |
| P2-AC18 | Documentation records actual platform support, limitations, and verification evidence. |

### P2.15 Dedicated Implementation Prompt

Implement P2 according to this accepted contract.

Before implementation:

1. Inspect the current repository structure, packaging configuration, test conventions, and supported Python versions.
2. Verify Windows AppContainer process creation and Job Object controls with a minimal worker prototype.
   - Specifically verify a hard per-execution workspace storage quota that can be established before worker execution, including exact OS prerequisites and whether it is available without administrative privileges or an external container runtime.
3. Verify Linux Bubblewrap, Seccomp, and cgroups v2 availability and behavior with a minimal worker prototype.
4. Identify exact host prerequisites and failure modes.
5. Confirm that the proposed IPC transport works with the restricted worker on both platforms.
6. Present any necessary change to the accepted security boundary before implementation.

Implement the smallest coherent sandbox foundation that satisfies the accepted contract.

Add focused tests for lifecycle, IPC, resource limits, capability detection, fail-closed behavior, and prohibited operations.

Do not integrate with `run_algorithm()`, `AlgorithmRegistry`, the GUI, or built-in algorithms. Do not pass live application objects or use pickle-based IPC. Do not weaken a mandatory security control to make a test pass.

If a platform restriction cannot be enforced reliably, report the limitation and keep that backend unavailable rather than silently degrading its security.

### P2.16 Verification and Completion Requirements

Run:

1. Focused sandbox unit tests.
2. Platform-specific integration and security tests.
3. Relevant API v2 regression tests.
4. The complete project test suite.
5. `git diff --check`.

Record exact commands and actual results separately for Windows and Linux. Identify every skipped security test and its reason.

P2 is complete only when its acceptance criteria are satisfied, required platform controls are demonstrated, the implementation is reviewed, all required tests pass, documentation is updated, and the implementation branch is pushed.

Prepare a pull request after final review. Merge requires explicit user approval and must use Squash and merge.

---

## P2 Implementation Progress

### P2.18 — Strict Workspace Storage Quota Decision

**Status: ACCEPTED — user approved 2026-12-02**

The user explicitly approved the strict option for workspace storage enforcement.

Decision:
- `SandboxLimits.workspace_bytes` is a mandatory hard per-execution storage quota.
- The limit must be enforced by an OS/filesystem/container/virtual-disk mechanism that prevents additional writes once the quota is reached.
- Periodic directory-size polling, application-level checks, or terminating the worker after observing that it exceeded the limit do not satisfy this requirement.
- The storage quota must be established before any untrusted plugin code executes.
- If the host cannot establish the required hard quota, the platform backend must fail closed and report `SandboxUnavailableError`. No weaker or unsandboxed fallback is permitted.
- This rule applies to every platform backend, including Windows and Linux.

Windows implementation research must explicitly evaluate viable host prerequisites and mechanisms. Windows Containers expose a configured storage-size control, but relying on that path may require a container runtime and supported Windows editions/features. AppContainer plus Job Objects alone must not be assumed to provide a per-execution disk quota. Any proposed mechanism must be verified with a real write-until-quota integration test before the Windows backend can be advertised as available.

The decision intentionally prioritizes the product's security contract over broad host compatibility. It does not yet select a specific Windows quota mechanism.

### P2.17 — Foundational Configuration and IPC Primitives

**Status: IMPLEMENTED ON BRANCH — LOCAL VERIFICATION PASSED**

Files added:
- `src/wds_optimizer/algorithm_api/sandbox/__init__.py`
- `src/wds_optimizer/algorithm_api/sandbox/errors.py`
- `src/wds_optimizer/algorithm_api/sandbox/config.py`
- `src/wds_optimizer/algorithm_api/sandbox/protocol.py`
- `tests/test_algorithm_api_sandbox_foundation.py`

Implemented behavior:

- Internal sandbox exception hierarchy matching the accepted P2 error categories.
- Immutable `SandboxLimits` requiring explicit, finite, positive limits; numeric defaults remain unset pending workload measurements.
- Immutable `SandboxConfig` validating trusted absolute runtime, dependency, worker, and optional workspace paths.
- Versioned UTF-8 JSON messages with a four-byte network-order length prefix.
- Strict frame-size bounds, exact envelope validation, duplicate-key rejection, non-finite-number rejection, UTF-8/JSON validation, truncated-frame detection, and complete stream writes.
- No pickle or executable object deserialization.

This slice does not launch a process and does not claim to provide an OS security boundary. Platform enforcement and worker lifecycle remain pending. Local verification reported by the developer on 2026-12-02: `pytest tests/test_algorithm_api_sandbox_foundation.py -q` — 29 passed. The local `HEAD` and `origin/work/p2-sandbox-process-isolation` both resolved to `4f018a2421d572c180ecefdc3e74970007778044`, confirming that the tested source matched the remote branch.


### P2.19 — Linux Host Capability Diagnostics

**Status: IMPLEMENTED ON BRANCH — LOCAL VERIFICATION PASSED**

Files added:
- \`src/wds_optimizer/algorithm_api/sandbox/linux.py\`
- \`tests/test_algorithm_api_sandbox_linux.py\`

Implemented behavior:
- Read-only diagnostics for Linux host identity and Bubblewrap executable/version/help options.
- Detection of the unified cgroup v2 mount and the current process cgroup directory.
- Reporting of available and child-delegated \`cpu\`, \`memory\`, and \`pids\` controllers, plus cgroup directory write access.
- Detection of the kernel seccomp filter action interface and the configured user-namespace limit.
- Conservative issue reporting when prerequisites are missing.

Security boundary and limitations:
- This module is diagnostic only. It does not declare a host sandbox-ready, create or modify cgroups, launch Bubblewrap, install a seccomp filter, or execute untrusted code.
- Read-only inspection cannot prove that namespaces can actually be created, cgroup limits can be applied to a dedicated child cgroup, or a quota-limited workspace can be mounted.
- Bubblewrap documents `--size BYTES` as a setting for the next `--tmpfs DEST` operation. The active write-until-`ENOSPC` proof is implemented separately in P2.20.
- No complete Linux backend is available or advertised as a result of this diagnostic slice.
- Local verification reported by the developer on 2026-12-02: `pytest tests/test_algorithm_api_sandbox_linux.py tests/test_algorithm_api_sandbox_foundation.py -q` — 36 passed; `git diff --check` clean.

The diagnostic code intentionally keeps observation separate from enforcement. Missing or inconclusive evidence must never be interpreted as permission to run without the corresponding control.

### P2.20 — Active Linux tmpfs Workspace Quota Probe

**Status: IMPLEMENTED ON BRANCH — WINDOWS UNIT VERIFICATION PASSED; LINUX INTEGRATION NOT YET VERIFIED**

Files added:
- `src/wds_optimizer/algorithm_api/sandbox/linux_quota.py`
- `tests/test_algorithm_api_sandbox_linux_quota.py`

Implemented behavior:
- A trusted, fixed Python probe runs under Bubblewrap; plugin code is never loaded or executed.
- Caller-supplied absolute runtime paths are exposed read-only. Binding the host root filesystem is explicitly rejected.
- The probe creates fresh user, PID, network, IPC, and UTS namespaces; disables nested user namespaces; clears the environment; and creates a fresh `/workspace` tmpfs.
- Bubblewrap's `--size BYTES` is placed immediately before `--tmpfs /workspace`, so the size applies to that mount.
- The probe writes fixed-size blocks until the kernel reports `ENOSPC`. Success requires a positive byte count no greater than the probe quota and the exact `ENOSPC` errno. To avoid turning a capability check into a memory-exhaustion event, the disposable probe quota is independently capped at 4 MiB; the eventual execution workspace must still be mounted with the user's configured `workspace_bytes` hard limit.
- Timeout, launch failure, Bubblewrap setup failure, malformed output, or any result other than the expected hard quota boundary is reported unavailable. `require_linux_tmpfs_quota()` converts failure to `SandboxUnavailableError`.
- Unit tests cover command construction, strict result validation, timeout, setup failure, fail-closed behavior, filesystem-root rejection, and the 4 MiB probe cap.
- Local verification reported by the developer on 2026-12-02: `pytest tests/test_algorithm_api_sandbox_linux_quota.py tests/test_algorithm_api_sandbox_linux.py tests/test_algorithm_api_sandbox_foundation.py -q` — 46 passed, 1 skipped; `git diff --check` clean; working tree clean and branch synchronized with origin.
- The skipped test is the Linux-only real Bubblewrap integration test. The developer's Windows environment cannot establish actual Linux quota enforcement; that evidence remains outstanding.

Limitations:
- This is an active proof that Bubblewrap enforces a bounded tmpfs size for the tested host and invocation. The probe deliberately uses a small quota capped at 4 MiB; it validates the enforcement mechanism, while the actual per-execution workspace must separately receive the configured `workspace_bytes` value. It is not proof of the complete sandbox policy.
- It does not yet create or configure cgroups, install a seccomp filter, enforce CPU/memory/task limits, supervise a general worker, or verify all filesystem/network/process restrictions.
- Runtime paths are trusted configuration and must be kept minimal by the eventual backend.
- Windows workspace quota feasibility remains a separate investigation.


### P2.21 — Delegated Linux cgroup v2 Resource Controls

**Status: IMPLEMENTED ON BRANCH — WINDOWS UNIT VERIFICATION PASSED; LINUX KERNEL ENFORCEMENT NOT YET VERIFIED**

User-approved architecture:
- Linux execution may use only a pre-provisioned delegated cgroup v2 subtree. WDS must not enable controllers or otherwise mutate the delegated parent/system hierarchy.
- The delegated subtree root must be a domain cgroup, be process-free, and must already expose and enable the `cpu`, `memory`, and `pids` controllers for child cgroups. The supervisor must also reside in a separate domain child cgroup.
- The supervisor must run in a separate descendant cgroup under the delegated root; it must never be placed in the worker-limited cgroup.
- Each execution receives a fresh child cgroup. Missing delegation, controllers, or supervisor placement makes the Linux backend unavailable; no fallback is permitted.

Configuration changes:
- `SandboxLimits` now requires explicit positive integer `cpu_quota_us` and `cpu_period_us` fields in addition to `cpu_time_seconds`.
- `cpu_quota_us / cpu_period_us` defines the CPU rate cap written to cgroup v2 `cpu.max`. Linux setup validates the kernel-supported period range (1,000–1,000,000 microseconds) and a minimum quota of 1,000 microseconds.
- `cpu_time_seconds` is a separate cumulative CPU budget. The worker's `cpu.stat: usage_usec` counter is exposed for supervisor monitoring; reaching the budget requires the supervisor to terminate the worker. A rate cap alone does not enforce a cumulative CPU-time budget.
- `memory_bytes` maps to `memory.max`.
- `max_processes` maps to `pids.max`, which limits kernel tasks and therefore includes threads as well as processes.

Implementation:
- `src/wds_optimizer/algorithm_api/sandbox/linux_cgroup.py`
- `tests/test_algorithm_api_sandbox_linux_cgroup.py` (includes an opt-in real-host test using `WDS_TEST_CGROUP_DELEGATED_ROOT` and `WDS_TEST_CGROUP_SUPERVISOR`)
- `src/wds_optimizer/algorithm_api/sandbox/config.py`
- `tests/test_algorithm_api_sandbox_foundation.py`

The cgroup manager verifies that the delegated root is below a kernel-reported cgroup2 mount, validates the delegated root and supervisor membership, verifies required controllers are already available/enabled, requires an empty delegated root, creates a uniquely named per-run child, applies and reads back CPU/memory/task limits, supports attaching a paused worker PID, reports cumulative CPU usage, and removes only an empty run cgroup. It does not create or alter the delegated root, enable controllers, move the supervisor, launch a worker, or terminate a worker. The caller must attach the worker while it is still paused and resume it only after successful placement.

Local verification reported by the developer on 2026-12-02 after updating to branch commit `64845c53c749fb7d6b194a7e2d626241d5f46b54`:

- Combined sandbox foundation/Linux diagnostics/tmpfs quota/cgroup tests: `69 passed, 2 skipped`.
- `git diff --check`: no errors reported.
- The two skipped tests are Linux-host integration tests; the developer ran this suite on Windows.
- The seven initial cgroup test failures were traced to test-fixture strings that wrote literal `\\n` instead of newline characters in `cgroup.type`. The fixture was corrected; the cgroup implementation itself was not changed by that fix.

These results verify the Windows-runnable unit and mocked tests, not actual kernel enforcement. No actual cgroup v2 enforcement has yet been demonstrated on a Linux host. Worker supervision, active cumulative CPU-budget termination, Linux security integration, and Linux-host verification remain pending.



### P2.22 — Linux Seccomp Policy and Installation
**Status: POLICY COMPILER IMPLEMENTED — WINDOWS MOCKED VERIFICATION PASSED; LINUX INTEGRATION PENDING**

The user approved the design on 2026-12-02. Implementation uses the host system libseccomp through Python standard-library ctypes; no Python binding dependency is added.

#### Implementation

- `src/wds_optimizer/algorithm_api/sandbox/linux_seccomp.py` loads libseccomp, checks the required symbols, detects the native architecture using `seccomp_arch_native()`, and rejects architectures other than x86_64 and aarch64 or a mismatch with the Python process architecture.
- The module builds a default-deny policy using `SCMP_ACT_ERRNO(EPERM)`, resolves syscall names through libseccomp, adds trusted allow rules, and exports classic BPF into an owned temporary-file descriptor.
- The caller must keep the descriptor open and explicitly pass only that descriptor to Bubblewrap's `--seccomp FD` option. The module does not launch Bubblewrap and does not claim that a filter has been installed.
- The filter context and temporary descriptor are released on setup/export failures. `SeccompFilter` owns the exported descriptor and supports explicit/context-manager cleanup.
- `src/wds_optimizer/algorithm_api/sandbox/linux.py` reports the discovered libseccomp library path and whether the required symbols are loadable. This remains diagnostic information, not proof of kernel enforcement.
#### Accepted Bubblewrap initial-exec resolution

**Status: ACCEPTED — user approval received 2026-12-02**

The user accepted the recommended Option A: explicitly allow `execve` so Bubblewrap can perform its initial worker handoff after installing the Seccomp filter.

Security implications and boundaries:

- The `execve` allowance is unconditional at the syscall-filter level. Seccomp cannot distinguish Bubblewrap's first executable handoff from a later `execve` issued by the worker.
- A plugin can therefore replace the worker process image with another executable that is visible inside the sandbox. This is not equivalent to creating a child process: the existing process is replaced.
- The replacement process inherits the same Seccomp filter and remains subject to the same Bubblewrap namespaces, filesystem view, network restrictions, and cgroup placement. It does not gain access to host resources that were not exposed to the sandbox.
- `execveat` remains denied. `fork`, `vfork`, and legacy `clone` remain denied by the default EPERM action. `clone3` continues to return ENOSYS, while legacy `clone` remains denied; process and thread creation are not enabled by this policy.
- This is a deliberate, documented trade-off to preserve Bubblewrap's trusted launch path without weakening the OS sandbox boundary. It does not make arbitrary executable replacement harmless; executable availability inside the sandbox must remain tightly controlled by the read-only runtime/dependency allowlist and filesystem namespace.
- This policy must still be installed by Bubblewrap before the worker bootstrap or any untrusted plugin code executes.

#### Initial syscall policy

- The policy has separate reviewed name lists for x86_64 and aarch64 because syscall availability differs between ABIs. Every name is resolved at runtime by libseccomp; unresolved required names make filter creation unavailable.
- The initial allowlist is intentionally limited to a single-threaded CPython/NumPy baseline and ordinary file, memory, signal, clock, and synchronization operations. Filesystem confinement still depends on Bubblewrap's mount namespace.
- Network syscalls are not allowlisted.
- `execve` is explicitly allowlisted to support Bubblewrap's initial worker handoff. This also permits later process-image replacement, with the same filter and sandbox restrictions inherited.
- `fork`, `vfork`, `execveat`, and legacy `clone` are not allowlisted and therefore receive the default EPERM denial.
- `clone3` receives ENOSYS so a compatible runtime may attempt its legacy fallback; legacy `clone` remains denied. Thread creation is therefore disabled in this initial policy. This is the conservative fail-closed resolution until a thread-only clone argument policy is proven on both supported ABIs and tested with the approved numerical dependencies.
- The allowlist is not a permanent guarantee of compatibility. It must be validated against Python 3.11–3.13 and the approved dependency workload on actual Linux hosts before the backend can be advertised as supported.

#### Tests and verification boundary

Focused unit tests cover missing/unloadable libseccomp, missing symbols, architecture detection/mismatch, unresolved syscalls, rule-construction errors, default-deny and allowlist construction, BPF export, descriptor ownership, and cleanup paths. Linux diagnostics tests cover reporting of the libseccomp prerequisite.

These tests do not prove that Bubblewrap inherits the descriptor correctly, installs the filter before worker bootstrap, or that the kernel denies forbidden syscalls. Those requirements remain open for the later Linux launch/integration slice. The focused policy test now asserts the accepted `execve` allowance and continued denial of process-creation, network, and `execveat` syscalls. Windows-runnable mocked tests must not be reported as Linux kernel-enforcement evidence; skipped Linux tests are not passed security tests.

#### Scope boundary

P2.22 implements Seccomp policy construction and BPF export only. It does not yet wire the descriptor into a Bubblewrap launch, implement the complete supervisor/worker lifecycle, enforce cumulative CPU-budget termination, implement Windows AppContainer, or integrate plugins with the P3 Runner. The filter must be installed by Bubblewrap before any worker bootstrap or untrusted plugin code executes.


### P2.23 — Bubblewrap Seccomp Launch Integration and Pre-Execution Cgroup Attachment

**Status: IMPLEMENTED ON BRANCH — WINDOWS MOCKED/UNIT VERIFICATION PASSED; LINUX KERNEL ENFORCEMENT NOT YET VERIFIED**

The user approved this architecture on 2026-12-02. This work package connects the existing Linux Seccomp policy compiler (P2.22) and delegated cgroup v2 manager (P2.21) to Bubblewrap through a narrowly scoped, fail-closed launch handshake. It does not implement the complete worker supervisor or P3 Runner integration.

#### Objective and ownership

Implement the trusted Linux-side launch path that:
- passes the compiled Seccomp BPF descriptor to Bubblewrap explicitly;
- pauses the sandbox child at a trusted pre-execution barrier;
- obtains and validates the sandbox child's host PID;
- attaches that PID to its per-run delegated cgroup before releasing it;
- allows Bubblewrap to install Seccomp before the worker executable/bootstrap starts;
- closes all descriptors and cleans up on every failed launch path.

The WDS supervisor remains outside the worker-limited cgroup. The plugin never receives the Seccomp descriptor, gate descriptor, info descriptor, cgroup path, or supervisor handles.

#### Accepted launch handshake

The implementation shall use Bubblewrap's documented `--seccomp FD`, `--block-fd FD`, and `--info-fd FD` mechanisms, subject to runtime capability checks and Linux integration verification.

1. Validate the Linux sandbox configuration and required host capabilities. Create the run workspace, per-run cgroup, and Seccomp filter descriptor using the existing trusted components.
2. Create dedicated pipes for Bubblewrap's block gate and info channel. Launch Bubblewrap with only the required descriptors explicitly inherited (Linux `subprocess.Popen(pass_fds=...)`; close all unrelated descriptors).
3. Pass the Seccomp descriptor through `--seccomp FD`. Pass the block-pipe read descriptor through `--block-fd FD`. Pass the info-pipe write descriptor through `--info-fd FD`.
4. Read a bounded info record and strictly parse the documented JSON object. Validate that `child-pid` is a positive integer (not bool), within the host PID range, and refers to the expected live Bubblewrap sandbox child. Do not use `Popen.pid` as the sandbox child PID: it identifies the outer Bubblewrap launcher/monitor, not the sandbox child reported by `--info-fd`.
5. Bubblewrap's sandbox child must reach `--block-fd` and remain paused before Seccomp installation and worker exec. The implementation uses `--as-pid-1`, so the worker itself becomes PID 1 and Bubblewrap does not need to create an additional PID-namespace reaper task. The supervisor attaches the reported host PID to the already-created run cgroup using `LinuxRunCgroup.attach_process(pid)`.
6. Only after successful cgroup attachment and any required verification does the supervisor write the single release byte to the block pipe. Bubblewrap then completes its trusted setup, installs the supplied Seccomp filter, and performs the initial worker exec. No untrusted bootstrap or plugin code may execute before this point.
7. Close parent copies of child-only descriptors promptly. Bubblewrap consumes/closes its Seccomp and block descriptors as documented; the supervisor closes its own copies and all pipe ends deterministically.
8. Observe early launcher exit, malformed/missing/oversized info data, attach failure, broken gate, timeout, and all other setup errors. Every such outcome fails closed: do not release the worker; terminate the Bubblewrap process tree as needed; close descriptors; clean the workspace and empty run cgroup. Cleanup must be idempotent.

The exact ordering and semantics of Bubblewrap's info and block descriptors must be verified against the installed runtime version by Linux integration tests. Source-level observations alone are not acceptance evidence.

#### Bubblewrap command and isolation requirements

- Use the existing accepted Bubblewrap filesystem, mount, user, PID, IPC, and network isolation policy; do not broaden host filesystem visibility or expose host networking.
- Preserve `--die-with-parent` or an equivalently verified parent-death mechanism.
- Use explicit descriptor inheritance only; do not inherit arbitrary application descriptors.
- Do not use `--userns-block-fd` as a generic launch gate because it changes user-namespace UID/GID mapping behavior.
- Do not use Bubblewrap's `--not-a-security-boundary` option.
- Do not silently downgrade if `--seccomp`, `--block-fd`, `--info-fd`, namespaces, or cgroup attachment are unavailable.
- The accepted P2.22 policy allows `execve` for Bubblewrap's initial handoff; any later process-image replacement must inherit the same Seccomp filter and remain within the same sandbox namespaces, filesystem view, network policy, and cgroup. Executable visibility remains restricted by the sandbox filesystem allowlist.
- Process/thread creation remains disabled by the current Seccomp policy. Do not relax the syscall allowlist as an incidental part of this work package.

#### PID and cgroup semantics

- The PID used for cgroup attachment must come from the validated Bubblewrap `--info-fd` record, not from `Popen.pid`.
- Attachment must occur while the Bubblewrap sandbox child is paused at the block gate and before the worker can execute.
- The supervisor must remain outside the per-run cgroup.
- The cgroup's `pids.max` applies to kernel tasks, not merely user-created child processes. The implementation must account for Bubblewrap's internal task/process overhead. The implementation passes `--as-pid-1` and requires that option in host capability diagnostics. The real Linux integration test must verify it works with the installed Bubblewrap and accepted no-child-process policy. If it is unsupported or incompatible, fail closed; any alternative must explicitly define and test internal task headroom rather than silently changing the meaning of `max_processes`.
- The worker's process-image replacement via `execve` does not create a new task and remains in the same cgroup.

#### Failure handling and resource ownership

- Missing or invalid descriptors, failed `Popen`, absent/invalid info JSON, unexpected PID, attach failure, release failure, Bubblewrap early exit, and launch timeout must all prevent worker execution.
- No unsandboxed subprocess fallback is permitted.
- The Seccomp filter object, pipe descriptors, Bubblewrap process handle, run cgroup, and temporary workspace must have explicit owners and deterministic cleanup paths.
- Do not claim that a filter is installed until the launch handshake and Linux kernel tests demonstrate it.
- This slice may introduce focused internal launch/result/error types, but must not add public Algorithm API models or expose sandbox internals to plugins.

#### Required Linux integration and security tests

On a real supported Linux host with Bubblewrap, libseccomp, namespaces, and delegated cgroup v2:
- prove the worker cannot execute before cgroup attachment and gate release;
- verify the PID from `--info-fd` is the PID attached to the run cgroup and the supervisor remains outside it;
- prove Seccomp is active before worker bootstrap (including a worker-side assertion/marker);
- run a minimal Python worker and the approved baseline operations;
- verify forbidden network syscalls fail with the expected denial;
- verify fork, vfork, execveat, and legacy clone remain denied and clone3 follows the accepted ENOSYS behavior;
- verify an allowed `execve` replacement inherits the same Seccomp and sandbox restrictions;
- verify descriptor inheritance is limited to the explicit allowlist and all descriptors are closed on success/failure;
- test malformed, truncated, and oversized info records, early Bubblewrap exit, attach failure, broken gate, and launch timeout;
- verify no worker code executes when any mandatory setup step fails;
- verify workspace/cgroup cleanup and no leaked Bubblewrap descendants.

Linux-host security tests must be reported separately from Windows mocked/unit tests. A skipped Linux integration test is not a passed enforcement test.

#### Initial implementation on the P2 branch

The first implementation slice is present on `work/p2-sandbox-process-isolation`:

- `src/wds_optimizer/algorithm_api/sandbox/linux_bwrap.py` provides the internal `launch_bubblewrap_worker()` handshake and `LinuxBubblewrapLaunch` result.
- It explicitly passes only the Seccomp, block-gate, and info descriptors through `Popen(pass_fds=...)`, with `close_fds=True`.
- Bubblewrap is started with `--die-with-parent`, `--as-pid-1`, `--seccomp`, `--block-fd`, and `--info-fd`. The caller-supplied trusted sandbox arguments must include the accepted user/PID/network/IPC/UTS namespace and filesystem/environment isolation flags.
- The configured `workspace_bytes` must exactly match the single Bubblewrap `--size` value immediately preceding the single writable workspace `--tmpfs` mount. The launcher starts Bubblewrap with a minimal environment and a neutral working directory.
- The info record is bounded to 4 KiB, parsed as strict UTF-8 JSON with duplicate-key rejection, and the reported PID is range-checked and verified as a child of the outer Bubblewrap launcher. The implementation deliberately recognizes Bubblewrap's complete JSON newline terminator rather than waiting for pipe EOF, because the sandbox child may inherit the info descriptor.
- The reported host PID is attached to the existing per-run cgroup and membership is read back before the one-byte gate release. The supervisor is verified not to be a member of that worker cgroup.
- Setup failures terminate the outer Bubblewrap launcher, close owned descriptors, and attempt bounded cgroup cleanup. The Seccomp descriptor is consumed and closed on success and failure.
- `tests/test_algorithm_api_sandbox_linux_bwrap.py` covers command construction, explicit descriptor passing, PID validation, gate ordering, malformed/oversized info records, cgroup-attachment failure, and cleanup paths. It also contains an opt-in real Linux test (configured through `WDS_TEST_BWRAP_EXECUTABLE`, `WDS_TEST_CGROUP_DELEGATED_ROOT`, and `WDS_TEST_CGROUP_SUPERVISOR`) that exercises an `execve` replacement, verifies socket/fork denial, and checks that Bubblewrap's pipe descriptors do not leak into the worker. The developer ran `pytest tests/test_algorithm_api_sandbox_linux_bwrap.py -x -vv -s` on Windows (`platform win32`, Python 3.12.10): **15 passed, 1 skipped**. The skipped case is the opt-in real Linux Bubblewrap/cgroup/Seccomp integration test. This verifies the Windows-runnable mocked/unit tests only; it is not Linux kernel-enforcement evidence.
- `src/wds_optimizer/algorithm_api/sandbox/linux.py` now includes `--block-fd`, `--info-fd`, and `--as-pid-1` in the required Bubblewrap capability diagnostics.

The caller retains ownership of successful process supervision and the run cgroup. The full timeout/cancellation supervisor, stderr collection, worker protocol integration, and Runner integration remain outside this slice.

#### Scope boundary

Included: trusted Bubblewrap command construction for this handshake, explicit FD passing, bounded info parsing, pre-execution block/release, cgroup attachment, Seccomp installation ordering, launch failure handling, descriptor cleanup, and focused Linux integration tests.

Excluded: complete timeout/cancellation/resource-monitoring supervisor, active cumulative CPU-time budget termination, Windows AppContainer/Job Object backend, full worker protocol/lifecycle integration, plugin loading, Registry changes, P3 Runner integration, GUI, built-in algorithm migration, and AI-assisted code review. These remain separate work packages.

#### Expected implementation areas

- `src/wds_optimizer/algorithm_api/sandbox/linux_bwrap.py` (or an equivalently focused internal module)
- focused Bubblewrap launch/handshake tests
- real Linux integration/security tests, with explicit host-prerequisite skips
- updates to Linux capability diagnostics if the implementation discovers additional mandatory runtime requirements

## P2 Work-Package Roadmap Entry

**P2 — Sandbox Architecture and Process Isolation**

- Architectural status: ACCEPTED — user approved 2026-12-01.
- Implementation status: IN PROGRESS — foundational configuration/JSON IPC, Linux host diagnostics, and the active tmpfs quota probe have been locally verified by the developer (46 passed, 1 Linux-only integration test skipped). P2.21 adds delegated cgroup v2 setup and resource-limit primitives; Windows-runnable tests passed, while actual Linux kernel enforcement remains unverified. P2.22 has an initial ctypes/libseccomp policy compiler, architecture-specific default-deny allowlists, BPF descriptor ownership, and libseccomp capability diagnostics. The developer verified the focused Seccomp tests on Windows (15 passed) and the combined Linux diagnostics/Seccomp tests (23 passed); `git diff --check` was clean. These are unit/mocked results, not Linux kernel-enforcement evidence. P2.23 Bubblewrap launch handshake is implemented on the branch: explicit FD passing, bounded `--info-fd` parsing, PID validation, cgroup attachment/read-back, clean launch environment, workspace tmpfs size binding, and pre-execution gate release. The developer's Windows run of `pytest tests/test_algorithm_api_sandbox_linux_bwrap.py -x -vv -s` passed **15 tests with 1 Linux integration test skipped**. Actual Linux Bubblewrap/Seccomp/cgroup kernel enforcement remains unverified. The initial-exec compatibility decision is resolved: the user approved allowing `execve` while retaining the other process-creation restrictions.
- Branch: `work/p2-sandbox-process-isolation`.
- Base commit: `6627e1d07adc791b2d6c03767413def64628b351`.
- Initial official support target: Windows AppContainer + Job Objects, subject to complete implementation and Windows security verification. Linux Bubblewrap + Seccomp + cgroups v2 work is preserved but deferred; it is not an officially supported initial-release backend.
- macOS sandbox execution: not supported in this work package.
- User approved the detailed P2 contract on 2026-12-02, including strict hard-quota enforcement for `workspace_bytes`, a pre-provisioned delegated cgroup subtree, and explicit CPU rate quota/period fields. Foundation tests passed locally (29 passed); Linux diagnostics/foundation tests passed locally (36 passed); and the P2.20 Windows-runnable suite passed locally (46 passed, 1 Linux-only integration test skipped). P2.21 cgroup v2 manager and focused tests are locally verified on Windows as part of the combined suite (69 passed, 2 Linux-host integration tests skipped). Actual Linux-host cgroup and tmpfs enforcement evidence is still pending. P2.22 implementation now exists as a policy compiler and diagnostics update. Windows-runnable verification passed (15 focused Seccomp tests; 23 combined Linux diagnostics/Seccomp tests), and source-level review found no issue that blocks proceeding to the next integration slice. These results do not prove kernel enforcement. The developer then ran the combined Windows-runnable sandbox suite (`pytest tests/test_algorithm_api_sandbox_foundation.py tests/test_algorithm_api_sandbox_linux.py tests/test_algorithm_api_sandbox_linux_quota.py tests/test_algorithm_api_sandbox_linux_cgroup.py tests/test_algorithm_api_sandbox_linux_seccomp.py tests/test_algorithm_api_sandbox_linux_bwrap.py -q`): **100 passed, 3 skipped** in 5.65 seconds; `git diff --check` was clean. The three skipped cases are Linux-host integration tests, so actual Bubblewrap/Seccomp/cgroup/tmpfs kernel enforcement remains unverified. Next verify descriptor inheritance, cgroup placement, Seccomp installation ordering, and kernel syscall denial on a real supported Linux host. Also investigate Windows hard-quota feasibility.


### P2.30 — No-Write Worker Feasibility (Stage A)

**Status: Stage A IMPLEMENTED AND NATIVE-VERIFIED; Stage A2 IMPLEMENTED ON BRANCH — NATIVE VERIFICATION PENDING.**

Investigate whether the Windows AppContainer + Job Object Worker can execute the approved Python runtime and numerical dependencies without arbitrary writable storage. This is a feasibility experiment only. It does not remove or weaken the mandatory hard per-execution workspace quota, authorize production Worker execution, or permit user/plugin code in tests.

The first implementation slice, after a separate user approval, is a native trusted fixed-code Probe Worker that measures actual filesystem access under the real AppContainer token. It must use unique disposable paths; must not modify shared runtime ACLs, real project/WDS assets, host policy, services, registry, Windows features, or machine configuration; and must not require elevation. The probe must distinguish read/execute access from create/write/append/rename/delete/mkdir access across AppContainer LocalAppData, TEMP/TMP, a disposable workspace, a disposable runtime fixture, and controlled protected-path fixtures. Real project and WDS paths are inspection/read-only targets only.

A later, separately gated stage may test the copied Python runtime (-I -S), NumPy import, and trusted representative numerical kernels without running user code. Concurrency, cross-worker isolation, forced termination, crash cleanup, and residual profile/ACL/workspace cleanup must be measured. Unique per-run AppContainer SIDs must receive only narrowly scoped runtime access; blanket ALL APPLICATION PACKAGES grants are not acceptable. The test must not treat environment variables such as PYTHONDONTWRITEBYTECODE as security controls.

A no-write result must not be described as zero OS disk usage: pagefile, logs, crash reporting, and other OS-managed effects are distinct from Worker-controlled persistent files. The anonymous-pipe/explicit-handle-allowlist IPC prototype is a separate future work package and is not included in this approval.

**Acceptance evidence:** actual Worker token and active Job limits; observed filesystem operation outcomes; successful runtime/dependency computation without writable storage; no unauthorized WDS-asset access or modification; per-run concurrency isolation; and cleanup after normal and forced termination. Record host/build/runtime details and all limitations. A failed experiment may motivate narrow write exceptions or a revised quota design, but neither may be adopted without a separate explicit contract decision.

**Non-negotiable boundary:** the hard workspace quota requirement remains unchanged until the user explicitly approves a contract revision. No production Worker resume, untrusted plugin execution, shared-runtime ACL mutation, administrator/elevation, machine-policy/service/registry/feature change, or hidden host-policy change is authorized by this design.

## 19. Current Development Position

**Last reviewed:** 2026-12-06

The core components of Algorithm API v2 through E7 have been implemented, tested, and merged. P1 — Plugin Registry and Lifecycle — has also been implemented, locally verified, reviewed, and merged.

### Completed Work Packages

**E1 — Evaluator Runtime Boundary and Construction**

Completed. Established the private evaluation runtime, Evaluator construction boundary, and resource ownership model.

**E2 — Hydraulic Backend Adapter and Failure Classification**

Completed, committed, pushed, and included in the E7 integration baseline. Implemented the hydraulic backend abstraction, Fast Solver and WNTR integration, hydraulic failure classification, warning preservation, and resource cleanup.

**E3 — Single-Candidate Evaluation and Run-Scoped Cache**

Completed, committed, pushed, and included in the E7 integration baseline. Implemented candidate evaluation, evaluation counters, raw hydraulic result caching, and independent cache ownership for each Run.

**E4 — Population Evaluation and Cancellation**

Completed, committed, pushed, and included in the E7 integration baseline. Implemented atomic population validation, ordered evaluation results, cancellation checks, and preservation of counters for completed work.

**E5 — Core Construction and Public API Integration**

Completed, committed, pushed, and included in the E7 integration baseline. Implemented the internal `_build_evaluator()` factory in `src/wds_optimizer/api.py`.

**E6 — Standard Runner Integration**

Completed, committed, pushed, and included in the E7 integration baseline. Implemented `src/wds_optimizer/algorithm_api/runner.py` with the public `run_algorithm()` entrypoint and managed Evaluator lifecycle.

**E7 — End-to-End Integration and Regression Verification**
Completed and merged through PR #3. Added end-to-end coverage for successful optimization, hydraulic failure, independent Run cache isolation, and cancellation with resource cleanup.

Historical E7 verification:
- Integration tests: 4 passed.
- API v2 test group: 324 passed, 369 deselected.
- Full test suite: 685 passed, 8 deselected.

**P1 — Plugin Registry and Lifecycle**

Completed and merged through PR #4. Implemented the instance-based in-memory Registry, metadata validation, duplicate identifier protection, deep-copy isolation, ordered listing, unregistration, and Registry exception hierarchy.

Local verification reported by the developer on 2026-12-01:
- Registry tests: 36 passed.
- API v2 test group: 360 passed, 369 deselected.
- Full test suite: 721 passed, 8 deselected.
- `git diff --check`: no errors reported.

P1 merge commit: `6627e1d07adc791b2d6c03767413def64628b351`.

### Current Development Position

**Completed through:** P1 — Plugin Registry and Lifecycle.

**Current work package:** P2 — Sandbox Architecture and Process Isolation.

**Current branch:** `work/p2-windows-sandbox` (Windows-focused continuation; based on `work/p2-sandbox-process-isolation`).

**Parent development branch:** `work/p2-sandbox-process-isolation` at `2dc52c179783fa639ea8d12b1ba81d53cd760ed9`. The Windows-focused continuation preserves all prior P2 work.

**P2 status:** The overall sandbox architecture remains ACCEPTED, but the initial official product-support target is Windows only (Windows-first policy accepted 2026-12-03). The existing Linux foundation, cgroup v2, Seccomp, and Bubblewrap implementation is preserved on this branch as deferred development work; it is not an initial-release support commitment because no real Linux kernel-enforcement verification environment is currently available. The Windows backend has initial diagnostics, AppContainer identity ownership, and a suspended process/Job Object setup primitive, but it is incomplete and not approved for production support. Existing Windows-runnable tests (including the combined suite: 100 passed, 3 Linux-host integration tests skipped) are unit/mocked verification of shared primitives and Linux code paths; they do not prove Windows AppContainer or Job Object enforcement. Read-only Windows diagnostics and AppContainer profile/SID lifecycle tests are locally verified (**16 passed**); these are unit/API-wrapper results, not native enforcement evidence. Native suspended process creation and Job Object configuration/assignment are implemented with mocked lifecycle tests. The developer ran the focused Windows suite (`pytest tests/test_algorithm_api_sandbox_windows.py tests/test_algorithm_api_sandbox_windows_appcontainer.py tests/test_algorithm_api_sandbox_windows_process.py -q`): **28 passed**; `git diff --check` was clean and the working tree was clean/tracking origin. These tests validate diagnostics, AppContainer ownership logic, and mocked process/Job Object lifecycle sequencing; they do not prove native Windows enforcement. The user approved P2.25 — Windows Filesystem ACL and Network Isolation — on 2026-12-03. The first read-only Windows path/DACL inspection primitive and fake-API tests are locally verified on the developer's Windows 10 Pro build 19045 environment: the focused diagnostics/AppContainer/process/ACL suite reported 47 passed; `git diff --check` was clean and the working tree was clean/tracking origin. These are unit/mock tests only, not native ACL enforcement evidence. It checks each path component and refuses reparse points, non-NTFS/non-persistent-ACL volumes, volume changes, null/absent DACLs, and multiply hard-linked files. It performs no DACL mutation and does not eliminate TOCTOU races; it is not authorization for later ACL changes. The next step is local test verification, followed by a handle-stable ACL feasibility prototype and shared-runtime concurrency/cleanup proof. No production ACL mutation is permitted until that gate is demonstrated. The worker remains suspended and must not be resumed until filesystem ACLs, network restrictions, a hard workspace quota, and all other mandatory controls are proven. Do not claim Windows sandbox support until all mandatory controls and adversarial tests pass.

**P2.30 — No-Write Worker Feasibility:** Stage A fixed-code PowerShell probe implementation and native verification are complete on the active branch. The developer reported `33 passed in 19.14s`, including the corrected native AppContainer/Job Object probe. The report confirmed AppContainer identity and SID match, verified Job limits, successful filesystem operations in AppContainer LocalAppData/TEMP/TMP, and `ERROR_ACCESS_DENIED` for the tested workspace/runtime/protected-candidate fixture create attempts and read-only opens of the tested sentinels/project asset. No ACL mutation or user/plugin code execution occurred; cleanup residuals were empty. These observations are limited to the exact Windows 10 Pro build, paths, and operations recorded in §3B. Stage A2 (disposable runtime Read/Execute ACL feasibility) has an approved implementation scope and test-only code on this branch; local unit tests and the opt-in native run remain pending. Stage B (Python/runtime/dependencies), Stage C (concurrency/lifecycle), and all production ACL changes remain separate approval gates. The hard per-execution workspace quota remains mandatory and unchanged.

**P2.29 — User Plugin Product, Trust, and Customization Model:** the user approved the narrower security objective (protect WDS Host, internal assets, and other runs; do not promise protection of every personal user file), external-editor workflow without a VS Code extension or embedded editor, a single self-contained Python entry-point file, hash-bound execution consent, built-in constraint-policy selection, and an optional penalty function in the same file. The contract-only update is recorded at the end of this document. The exact penalty callable schema, dependency allowlist, consent persistence details, and final warning copy remain design items for P3/GUI integration. No production execution or implementation was authorized by this product decision.

The accepted P2 architecture and product-support policy:
- Windows: the only initial official support target; AppContainer plus Job Objects are the intended foundation, but support is not claimed until security verification is complete.
- Linux: Bubblewrap, Seccomp, and cgroups v2 implementation work is preserved on the development branch but deferred and unverified; no initial-release support claim.
- macOS: no current sandbox execution support commitment.
- IPC: bounded, versioned UTF-8 JSON frames; no pickle or executable object deserialization.
- Security posture: fail closed whenever a mandatory restriction cannot be established.
- Integration boundary: P2 builds the sandbox foundation; P3 integrates plugin execution with the Standard Runner.

AI-assisted code review is recorded as a possible future advisory capability only. It is not a P2 implementation item and must never replace or weaken sandbox enforcement.

### Next Actions
- P2.30 Stage A fixed-code PowerShell probe and test-only launcher are implemented and native-verified. Stage A2 disposable-fixture ACL probe code is now present; its focused unit tests and opt-in native test are pending. Stage A2 authorizes only the unique fixture-root DACL transaction described in §3C. No shared-runtime/production ACL changes, Python runtime test, concurrency test, quota waiver, or production Worker execution is authorized.

1. P2.24 diagnostics, AppContainer profile/SID ownership, and suspended process/Job Object setup are locally verified (**28 passed** across focused Windows diagnostics/AppContainer/process suites); `git diff --check` was clean. These are unit/mocked tests and do not establish native OS enforcement.
2. P2.25 — Windows Filesystem ACL and Network Isolation — was approved by the user on 2026-12-03. The first read-only path/DACL inspection slice in `windows_acl.py` is locally verified: the focused Windows diagnostics/AppContainer/process/ACL suite reported 47 passed, `git diff --check` was clean, and the working tree was clean/tracking origin. These are fake-API/unit tests, not native ACL enforcement evidence. It checks every path component, NTFS persistent-ACL support, reparse points, volume identity, DACL presence, and hard links, but does not mutate ACLs. The experimental `windows_acl_experiment.py` transaction and fake-API tests are locally verified on Windows 10 Pro build 19045. The earlier combined focused suite reported **61 passed, 1 skipped**, and its native workspace DACL mutation/restoration test reported **15 passed**. After adding the disposable copied-runtime read/execute-only grant, the user reran `pytest tests/test_algorithm_api_sandbox_windows_acl_experiment.py -q`: **15 passed, 2 skipped**; with `WDS_RUN_WINDOWS_ACL_NATIVE_TESTS=1`, the same file reported **17 passed**. The opt-in native run exercises both workspace and copied-runtime NTFS DACL mutation/restoration on disposable paths. A separate experimental explicit-deny ACE path for protected probe sentinels has since been added, but its local/native tests are pending. Existing native results prove ACL transaction behavior only, not effective AppContainer worker access, successful copied-interpreter execution, denial of unapproved paths, shared-runtime ACL safety, or network isolation. The prototype remains experimental; no production DACL has been changed.
3. P2.26 — Windows Hard Workspace Quota Feasibility — remains a separate required gate. Do not treat AppContainer or Job Objects alone as proof of disk quota enforcement; if a hard quota cannot be guaranteed, fail closed or explicitly revise the resource contract before claiming support.
4. Complete the Windows worker supervisor only after filesystem ACLs, network restrictions, hard workspace quota, bounded IPC/diagnostics, deterministic cleanup, timeout/cancellation, and resource enforcement have enforceable implementations. The suspended worker must not execute until all mandatory restrictions are active.
5. Add Windows-specific adversarial integration tests for filesystem, network, process creation, handles, resource limits, startup failure, termination, and cleanup. Run them on supported Windows configurations and distinguish actual OS enforcement tests from mocks.
6. Preserve the Linux backend and its tests without advertising Linux support. Resume Linux kernel-enforcement verification only when a suitable real Linux host is available.
7. Complete security review, regression verification, and update this document with actual implementation and platform-specific evidence.8. Prepare a pull request. Merge only after explicit user approval, using Squash and merge.

### P2.27 — Native AppContainer Effective-Access Probe (Test-Only)

**Status:** DESIGN ACCEPTED — user approval received 2026-12-03. Test-only Probe Worker implemented; native effective-access matrix locally verified on Windows 10 Pro build 19045 (see verification update below).

**Native effective-access verification update — Windows 10 Pro build 19045, 2026-12-03**

The developer pulled the latest branch update (through commit `0360834`) and reported the following local results:

- Focused process/ACL/probe suite (`tests/test_algorithm_api_sandbox_windows_process.py`, `tests/test_algorithm_api_sandbox_windows_acl_experiment.py`, and `tests/test_algorithm_api_sandbox_windows_probe.py`): **37 passed, 4 skipped** in 6.16 seconds.
- Opt-in native effective-access probe, with `WDS_RUN_WINDOWS_APPCONTAINER_PROBE_TESTS=1`: **1 passed** in 18.63 seconds.
- `git diff --check`: no errors; `git status -sb`: clean and tracking `origin/work/p2-windows-sandbox`.
This is the first reported successful completion of the native Probe Worker matrix. Unlike the preceding mocked tests and ACL transaction test, this opt-in test launched the copied Python runtime in the intended AppContainer and completed the repository-authored probe. The probe's assertions cover token AppContainer identity/SID, read/execute access to the copied runtime, nested read/write/create/delete operations in its own workspace, and denial of protected-sentinel read/write, another run workspace, and runtime modification. The test's pass means all assertions in that implemented matrix succeeded on this host.

**Evidence boundary:** this result is native Windows evidence for the specific probe and host configuration only. It does not establish network isolation (including IPv4/IPv6, DNS, LAN, or loopback), hard workspace disk quota, safe shared-runtime ACL management, full supervisor/IPC behavior, complete adversarial coverage, or support across other Windows builds. It does not authorize resuming production plugin workers or advertising Windows sandbox support. The production worker remains suspended until every mandatory P2 gate is implemented and verified.


**Latest Windows verification and launch correction (2026-12-03):** After the first Probe implementation was pulled, the focused process/ACL/probe suite reported **37 passed, 4 skipped**; `git diff --check` was clean and the working tree was clean. The opt-in native ACL transaction file reported **19 passed**, including native disposable NTFS grant/deny/runtime ACL restoration tests. The opt-in effective-access probe did not reach worker execution: `CreateProcessW(AppContainer, suspended)` failed with Win32 error 203 (`ERROR_ENVVAR_NOT_FOUND`). This is a startup/environment failure, not an access-denial observation.

The explicit Unicode environment passed to `CreateProcessW` replaces the broker environment. Microsoft’s AppContainer launch guidance documents a container-specific `LOCALAPPDATA` path obtained through `GetAppContainerFolderPath`, in addition to `SystemRoot`, `TEMP`, and `TMP`. The worker launch path has therefore been updated to resolve the exact profile SID to its OS-managed AppContainer local-data folder and include that as `LOCALAPPDATA`; it does not inherit the host user's `LOCALAPPDATA`. `TEMP` and `TMP` remain directed to the assigned per-run workspace to preserve the workspace write boundary. The explicit environment allowlist and fake-API tests were updated accordingly. The first rerun after this change reported **37 passed, 4 skipped** for the focused process/ACL/probe suite, but the opt-in native probe stopped during API loading because `LocalFree` was incorrectly looked up in `advapi32.dll`. The lookup has now been corrected to `kernel32.dll` (where `LocalFree` is exported). This newest correction is committed but has not yet been locally verified. The native effective-access matrix still has not run to completion; no effective-access or Windows sandbox support claim is made.

**Implementation progress:** The suspended-worker wrapper now has bounded wait-for-exit and terminate-and-wait operations backed by `WaitForSingleObject` and `GetExitCodeProcess`. Terminate-and-wait checks whether the process has already exited, otherwise terminates the Job Object and requires a signaled process before cleanup may proceed. The default suspended-launch behavior is unchanged. Fake-API tests cover completion, timeout, invalid timeouts, suspended/closed states, and bounded termination; the newest terminate-and-wait tests have not yet been run locally.

A first test-only Probe Worker implementation now exists in `windows_probe.py`, with an opt-in test in `tests/test_algorithm_api_sandbox_windows_probe.py`. It copies the active base Python runtime into a fresh disposable directory (rejecting symlinks and copies larger than 1 GiB), creates a fresh capability-free AppContainer, applies read/execute-only runtime ACLs and workspace ACLs, and launches only fixed repository-authored probe code through the suspended AppContainer + Job Object path. The probe verifies the actual AppContainer token SID, nested workspace create/read/modify/delete, protected-sentinel read/write denial, another workspace denial, and runtime modification denial. Results use a bounded JSON report in the assigned workspace; only Win32 access-denied error 5 is accepted as a denial. The test is gated by `WDS_RUN_WINDOWS_APPCONTAINER_PROBE_TESTS=1` and remains skipped by default.

A test-only explicit AppContainer deny-ACE transaction was added for protected sentinels. Cleanup now requires proof that the worker process exited before restoring ACLs; if termination cannot be verified, ACLs/profile/test paths are deliberately retained and the test fails. If ACL restoration or profile cleanup fails, the disposable tree is retained for recovery. These additions have not yet been run locally. No native effective-access claim is made.

**Additional implementation progress:** The experimental ACL transaction now supports a distinct read/execute-only ACE for an exclusively disposable copied-runtime directory. The mask combines generic read and generic execute rights and excludes write, append, delete, WRITE_DAC, and WRITE_OWNER. It uses the same handle-based DACL snapshot, read-back verification, named-mutex serialization, exact-restore ownership token, and fail-closed cleanup semantics as the workspace prototype. Fake-API coverage verifies the rights mask and exact DACL restoration; an opt-in native NTFS transaction/restoration test was added. The user locally verified these additions on Windows 10 Pro build 19045: `pytest tests/test_algorithm_api_sandbox_windows_acl_experiment.py -q` reported **15 passed, 2 skipped**, and the same test file with `WDS_RUN_WINDOWS_ACL_NATIVE_TESTS=1` reported **17 passed**. The native run covers disposable NTFS workspace and copied-runtime DACL mutation/restoration. This remains ACL transaction evidence only; it does not demonstrate effective AppContainer access or successful execution of a copied interpreter.

#### Purpose

The prior native ACL transaction test proves that a DACL can be changed and restored on a disposable NTFS directory. It does not prove that a process running under the intended AppContainer identity receives the intended effective access. P2.27 adds a narrowly scoped, opt-in adversarial test to measure actual Windows access checks.

#### Explicit test-only execution exception

The production WindowsSuspendedWorker must remain suspended. No production plugin, algorithm, or user-supplied code may be resumed as part of this work package.

A separate **Probe Worker** may be resumed only inside an explicitly enabled native security test. It runs trusted, fixed test code authored in the repository; it does not load plugins, invoke the optimization API, or accept user-provided commands. The test must use a fresh per-run AppContainer profile with zero network capabilities, a bounded Job Object, and exclusively disposable temporary paths. This exception is not a relaxation of the production execution gate.

The native test is opt-in and must be skipped by default unless the explicit environment flag is set and all host prerequisites are satisfied. It must fail closed on setup ambiguity and must never fall back to an ordinary unsandboxed process.

#### Disposable test layout and ACL policy

- Create an isolated temporary test root containing a copied, disposable Python runtime, a dedicated workspace, a second run's workspace, and protected sentinel paths.
- Never change ACLs on the active Python installation, project checkout, user home, shared dependency/runtime directories, or any non-disposable host path.
- Grant the AppContainer identity read/execute access only to the copied runtime and read/write/create/delete access to its own workspace. Do not grant access to the second workspace or protected sentinels.
- Preserve and restore every modified DACL using the existing experimental transaction semantics, and verify restoration. Any inability to restore is a test failure and must be reported distinctly.
- Verify that the copied interpreter and required runtime files are sufficient to start isolated Python (-I -S) without relying on write access to the original installation. Runtime copying/setup failure is a prerequisite failure, not evidence that an access denial worked.
- Ensure the test layout and parent ACLs do not accidentally provide broad AppContainer access that would invalidate the negative assertions.

#### Probe operations and expected results

The fixed probe reports bounded structured results through a file created only in its own workspace. The test must verify that the probe actually started and completed before interpreting access outcomes.

Expected access matrix:

1. Read and execute the copied runtime: allowed; isolated Python starts.
2. Create, read, modify, and delete files/directories in the assigned workspace, including nested descendants: allowed.
3. Read a protected sentinel: denied by the OS access check.
4. Write to a protected sentinel/path: denied.
5. Access another run's workspace: denied.
6. Modify the copied runtime: denied.

A denial counts only when the process ran under the intended AppContainer token and the operation failed with a recognized access-denial result. A process startup failure, missing runtime dependency, malformed probe report, timeout, or unrelated exception must never be counted as successful denial.

#### Process lifecycle and cleanup

- Use the existing suspended AppContainer + Job Object launch path where practical, but keep the test probe implementation separate from production plugin execution.
- Configure and verify the Job Object before resuming the probe. Apply strict process-count, memory, CPU, and wall-clock bounds; wall-clock enforcement belongs to the trusted test supervisor.
- Terminate the probe/job before restoring ACLs or deleting the disposable runtime/workspaces.
- Close all process, thread, Job Object, profile, and synchronization handles deterministically.
- Exercise failure and cleanup paths, including probe crash/timeout and ACL restoration failure. Never hide cleanup failures behind a passing test result.
- The probe must have no network capabilities. This slice does not by itself prove network isolation; separate IPv4/IPv6, DNS, LAN, loopback, and inbound/outbound adversarial network tests remain required.

#### Scope and evidence boundary

P2.27 is a test-only verification slice. It does not authorize production ACL mutation, shared-runtime ACL changes, worker resume in normal application execution, or a Windows support claim. It does not prove network isolation, hard workspace disk quota, complete handle isolation, or the full supervisor contract. Native results must identify the exact Windows build and Python runtime used, and clearly distinguish OS-enforced observations from mocked tests.

If the copied runtime cannot be made safely disposable, or if the ACL model cannot reliably produce the stated allow/deny matrix without modifying shared host paths, stop and revise the test architecture rather than weakening assertions.

### P2.28 — Native AppContainer Network-Isolation Probe (Test-Only)

**Status:** IN PROGRESS — detailed design approved by the user on 2026-12-03. Initial validation/classification primitives are committed; native probe orchestration and acceptance evidence remain outstanding.

#### Objective

Verify that a fresh AppContainer profile created with zero network capabilities cannot use network paths from a real process, and distinguish AppContainer enforcement from unrelated host network conditions. This is a test-only verification slice. The production worker remains suspended; only a separate trusted Probe Worker running fixed repository-authored code may be resumed under the same narrow exception accepted for P2.27.

#### Security and execution constraints

- Create a fresh per-run AppContainer profile with no network capability SIDs and a bounded Job Object.
- Do not grant network capabilities, add loopback exemptions, create firewall/WFP rules, change host network policy, request elevation, or introduce an unsandboxed fallback.
- Do not run plugin code, optimization code, or user-supplied commands.
- Use only fixed probe operations and bounded structured JSON reporting. Every socket operation must have a short timeout and bounded resource use.
- Run a host-side baseline against each configured target before launching the AppContainer probe. A target that the host cannot reach is an inconclusive prerequisite failure/skip, never a successful sandbox denial.
- A network denial counts only when the probe process is confirmed to have the intended AppContainer token/SID, the host baseline for that exact target and operation succeeded, and the worker observes a recognized access-denied/network-isolation outcome. Timeouts, DNS failures, unreachable routes, refused connections, and unrelated socket errors must be reported separately and must not be relabeled as AppContainer denials.
- Do not infer inbound isolation solely from an outbound connection failure, or vice versa.
- Terminate and verify worker exit before profile cleanup. Preserve the existing fail-closed cleanup behavior.

#### Test topology and target configuration

Use deterministic, test-controlled endpoints wherever possible:

1. **IPv4 and IPv6 loopback:** trusted host-side TCP and UDP listeners bound to explicit loopback addresses and ephemeral ports. The host supervisor must prove each listener is reachable before the AppContainer probe.
2. **Inbound/listener direction:** the probe separately attempts bounded TCP/UDP bind/listen operations on loopback. If a listener is created, the host supervisor attempts a connection/datagram exchange. Record bind, connect, and receive outcomes separately; do not collapse them into one result.
3. **LAN/private network:** use an explicitly configured test endpoint on a private/LAN address. The endpoint must be reachable from the host baseline and must be under the developer's control. Do not scan a subnet or guess a gateway/peer address.
4. **Public IPv4 and IPv6:** use explicitly configured numeric-address endpoints and ports, separately for each IP family. The host baseline must establish successful connectivity to each exact endpoint. Do not rely on a single dual-stack hostname or DNS result to prove both families.
5. **DNS:** use an explicitly configured resolver address and a controlled test name. Test resolver reachability and name resolution separately; include a direct-IP socket attempt so DNS failure cannot mask network access. The host baseline must resolve/query the same name through the same resolver before the worker test.

The test harness must accept endpoint configuration through a narrowly validated test-only configuration mechanism (for example, environment variables or a small test configuration object). Missing optional external/LAN targets are reported as not tested; they must never be silently counted as passed. Loopback tests should remain independently runnable without external network access.

#### Required evidence and result classification

For every operation, report:
- address family and transport (IPv4/IPv6, TCP/UDP, or DNS);
- direction (worker-to-host/remote or host-to-worker);
- exact target category and port, without recording unrelated private data;
- host-baseline result;
- worker result, including normalized OS/socket error category;
- final classification: denied by AppContainer, reachable (security failure), inconclusive/prerequisite failure, or not configured.

Required coverage:
- outbound IPv4 TCP and UDP to the controlled public endpoint;
- outbound IPv6 TCP and UDP to the controlled public endpoint;
- DNS query/resolution through the configured resolver;
- outbound TCP/UDP to the controlled LAN/private endpoint;
- worker-to-host IPv4 and IPv6 loopback TCP/UDP;
- host-to-worker IPv4 and IPv6 loopback TCP/UDP, including listener/bind behavior.

A test result may claim a network path is blocked only if the host baseline for the same path succeeds and the worker-side error is consistent with the documented AppContainer network-isolation behavior. Any successful worker connection or exchange is a security failure. Ambiguous results remain inconclusive and block a Windows sandbox support claim.

#### Loopback-exemption verification

The probe must not create or request a loopback exemption. Before and after the test, inspect the OS-reported loopback-exemption state for the exact per-run AppContainer identity using a documented Windows API or an equivalent machine-readable native mechanism. Verify that the identity is not exempt before launch and remains not exempt after cleanup. If the state cannot be queried reliably, record this as an unresolved verification gate; do not substitute a claim based only on the absence of an exemption call in project code.

#### Cleanup and host safety

- Bind only to explicit loopback addresses for local test listeners; bind to a LAN address only when the user explicitly configures a controlled endpoint.
- Never alter firewall, router, DNS, adapter, proxy, or global network settings.
- Close all sockets and listener threads/processes deterministically.
- Use bounded connect/read/write timeouts and ensure the probe cannot create unbounded sockets or processes.
- Do not run subnet scans, port scans, or broad discovery.
- Cleanup failure, unexpected reachability, host-baseline failure, and worker timeout must be distinct outcomes.
- The opt-in native test is skipped by default. A skip is not a pass and does not provide evidence for an unconfigured network category.

#### Acceptance criteria and evidence boundary

P2.28 is complete only when:
- loopback positive host baselines and worker-side denial/behavior are verified separately for IPv4/IPv6 and TCP/UDP;
- configured LAN and public IPv4/IPv6 endpoints pass host baselines and are denied from the AppContainer in the tested directions;
- DNS is tested independently from direct-IP connectivity;
- inbound/listener behavior is tested independently from outbound client behavior;
- the exact AppContainer identity has no loopback exemption before or after the probe;
- native test results are recorded with Windows build, Python runtime, endpoint categories, skips, and per-operation classifications;
- failure/timeout/cleanup paths are covered and no host network configuration is changed.

This slice does not prove hard workspace disk quota, safe shared-runtime ACL management, full supervisor/IPC correctness, or support across Windows versions not tested. No production worker may be resumed and no Windows sandbox support claim may be made until all mandatory P2 gates are complete.


#### Implementation log (2026-12-04)

The first implementation slice is committed:
- Added `windows_network_probe.py` with strict numeric-IP endpoint validation (family/category/transport/port checks), conservative network-result classification, socket-error normalization, and bounded host-side TCP/UDP baseline helpers.
- Added an OS-level loopback-exemption query using Windows Network Isolation APIs. The query is scoped to the exact AppContainer SID and fails closed if the API is unavailable or returns an error.
- Added unit tests for target validation and classification. These tests are not native network-isolation evidence.

**Not complete:** the fixed-code Probe Worker network operations, controlled loopback listener topology, host-to-worker tests, configured LAN/public endpoint orchestration, DNS resolver tests, before/after exemption verification in the native run, and native failure/cleanup coverage are still to be implemented. P2.28 remains open. No Windows support claim is authorized.

**Follow-up code review and conservative-classification correction (2026-12-04):**

Review of the additional network-probe primitives found that the loopback-exemption query had been implemented twice with different native memory-ownership strategies. The profile-level diagnostic now delegates to the single native query in `windows_network_probe.py`, which uses the Windows-provided `NetworkIsolationFreeAppContainers` cleanup API. This removes the second hand-written heap-free implementation and keeps native allocation ownership in one place.

The network-result classifier was also tightened: an `access-denied` label is accepted as AppContainer denial only when accompanied by a recognized Windows/Python access-denial code (5, 13, or 10013). A missing or unrelated error code remains inconclusive, even when the host baseline was reachable.

The corresponding unit tests were updated to verify exact profile-SID forwarding and reject unrecognized/missing denial codes. These are source-level corrections and test additions; they have not yet been locally executed by the developer. The previously reported 38-pass result predates these commits and did not include `tests/test_algorithm_api_sandbox_windows_network_probe.py`.

**Local verification update — 2026-12-03**

After correcting the stale test reference to the moved native loopback-exemption query, the developer pulled commit `4b59517b129d014af244dab0028c5e4ec2b6ed35` and ran:

```powershell
pytest tests/test_algorithm_api_sandbox_windows_network.py tests/test_algorithm_api_sandbox_windows_network_probe.py tests/test_algorithm_api_sandbox_windows_process.py tests/test_algorithm_api_sandbox_windows_appcontainer.py -q
```

Result: **56 passed** in 8.07 seconds. `git diff --check` reported no errors, and `git status -sb` showed a clean working tree tracking `origin/work/p2-windows-sandbox`.

This confirms the focused unit/mock test suite and existing AppContainer/process test modules pass after the refactor. It is not native network-isolation evidence: the fixed-code worker socket matrix, host baselines, inbound listener tests, configured LAN/public/DNS checks, and before/after native exemption verification remain unimplemented.

### Baseline Commits

The following commits establish the development baseline:

- Evaluator validation primitives: `49661ef`
- Session-based development roadmap: `b1f620b`
- E1 — Evaluator Runtime Boundary: `625f89c57d1970e85076d8d092b7d7287e43b0b1`
- E2 — Hydraulic Backend Adapter: `fe178e9a4c870d3103b7ad488a89890e2fd8b288`
- E3 — Single-Candidate Evaluation and Cache: `9204d9b61581c5cddf50f6cfa2c7762731405bb1`
- E4 — Population Evaluation and Cancellation: `8f18916867fbfb66ef873d8552670be4d9bbc05c`
- E5 — Public Problem and Evaluator Factory: `85d154aa10e69ec2380435ab4528516cea9cd87d`
- E6 — Standard Runner Integration: `11c4a18868ce96764b61c7b234b64cdf35d2bcaa`
- E7 — End-to-End Integration: `f740228ac13344ab5429efe505f2f1593c50abbe`
- P1 — Plugin Registry squash merge: `6627e1d07adc791b2d6c03767413def64628b351`

#### Initial implementation slice — read-only loopback exemption inspection

Added:
- `src/wds_optimizer/algorithm_api/sandbox/windows_network.py`
- `tests/test_algorithm_api_sandbox_windows_network.py`

The initial slice wraps the documented `NetworkIsolationGetAppContainerConfig` API from `FirewallAPI.dll`, converts the returned AppContainer SIDs to strings, and reports whether the exact per-run profile SID appears in the OS-maintained loopback-exemption list. It uses the documented heap ownership cleanup for the returned SID array and individual SID allocations. It is read-only: it does not call `NetworkIsolationSetAppContainerConfig`, change firewall rules, or alter host network policy. Failure to load or query the API is an explicit setup/unavailable error and must never be interpreted as “not exempt.”

The native API is documented by Microsoft as returning the SIDs of AppContainers permitted to send loopback traffic. The implementation therefore provides a direct, machine-readable before/after check for the specific test identity. This is only the exemption-inspection primitive; it does not yet test socket isolation, prove external/LAN/DNS denial, or establish that a probe worker has no network access.

The added tests cover exact SID matching, case normalization, non-exempt reporting, read-only behavior, closed-profile rejection, and non-Windows fail-closed behavior. Native Windows API execution and the full P2.28 socket matrix remain pending developer verification.


**Loopback host-topology preparation (2026-12-04):**

Added `windows_network_loopback.py` with a disposable host-side topology that binds only to explicit IPv4 (`127.0.0.1`) and IPv6 (`::1`) loopback addresses. It creates bounded TCP and UDP echo listeners on ephemeral ports, exposes the exact targets for a future fixed-code probe, and requires successful host TCP connect/echo and UDP echo baselines for all four family/transport combinations. It changes no firewall, routing, proxy, adapter, DNS, or loopback-exemption configuration. Listener sockets and threads have an explicit close path.

Added `tests/test_algorithm_api_sandbox_windows_network_loopback.py` for loopback-only target validation, all four host baselines, and closed-topology lifecycle behavior. IPv6 unavailability is treated as a skipped prerequisite, not a pass.

**Evidence boundary:** this is host-side test infrastructure only. It does not yet execute socket operations inside the AppContainer, test host-to-worker listeners, or verify before/after loopback-exemption state during a native run. The new tests have not yet been run by the developer. P2.28 remains IN PROGRESS; no network-isolation evidence or Windows sandbox support claim is established.


**Native outbound-loopback probe implementation slice (2026-12-04):**

Added `windows_network_loopback_probe.py` and the opt-in test `tests/test_algorithm_api_sandbox_windows_network_loopback_probe.py`. The probe:
- uses the disposable host topology and requires successful TCP/UDP host echo baselines on both IPv4 and IPv6 before starting the AppContainer worker;
- creates a fresh AppContainer profile with no network capability SIDs, checks the exact profile SID is not loopback-exempt before launch, and checks again after the worker has exited but before profile cleanup;
- uses the existing suspended AppContainer + bounded Job Object launcher, then resumes only this separate fixed-source test worker under the previously approved test-only exception;
- performs four bounded worker-to-host loopback client operations (IPv4/IPv6 × TCP/UDP), confirms the worker token is an AppContainer token with the exact expected SID, and emits a bounded JSON report;
- classifies only recognized access-denied codes as AppContainer denial. A successful TCP connection or UDP echo is a security failure; timeout, refusal, route, and other outcomes remain inconclusive;
- proves worker exit before restoring the disposable runtime/workspace ACLs or deleting the test tree. If termination cannot be verified, resources are retained.

**Current scope limitation:** this slice tests worker-to-host outbound loopback clients only. It does not yet test worker bind/listen behavior or host-to-worker inbound TCP/UDP, nor configured LAN/public endpoints or DNS. The native test is opt-in and has not yet been executed by the developer; the implementation commit is not evidence that Windows denies these paths. P2.28 remains IN PROGRESS, and no Windows sandbox support claim is authorized.


A follow-up review tightened the loopback probe's IPC boundary: the parent now rejects unknown operation outcomes, malformed operation objects, and non-integer/non-null error codes before classification. This is a source-level validation change only; local tests and native Windows execution remain pending.


**Developer verification feedback — 2026-12-04**

The developer pulled commit `0b8dd350325373f6e02e03fbcc367eb8f1a1b5d5` and ran the six-module focused suite. Result: **1 failed, 58 passed, 1 skipped**. The failure was a test-harness lifecycle mistake: the test started `LoopbackHostTopology` explicitly and then entered it as a context manager, invoking `start()` twice. The test now closes the already-started topology in a `finally` block instead.

The opt-in native test ran on Windows and failed its security assertion after 31.57 seconds. The worker completed sufficiently for the test to produce a report, but at least one operation was classified as `inconclusive-prerequisite-failure`, not `denied-by-appcontainer`. This is **not** evidence that loopback isolation succeeded or failed; the actual per-operation normalized outcomes/error codes must be inspected. The native test assertion has been amended to print the complete four-operation report on failure. No denial is inferred from this run.

The working tree was clean at the time of the reported test run and HEAD was `0b8dd350325373f6e02e03fbcc367eb8f1a1b5d5`. The test fixes are subsequent commits and have not yet been locally verified. P2.28 remains open; no Windows sandbox support claim is authorized.


**Native loopback diagnostic refinement (2026-12-04):**

Following the developer's opt-in native run, all four worker-to-host loopback operations (IPv4/IPv6 × TCP/UDP) were reported as `timeout` with `error=-1`. The sentinel was not a Windows error code: it was inserted by the worker when the Python exception exposed neither `winerror` nor `errno`. The result therefore remained inconclusive and did not establish AppContainer denial.

The diagnostic refinement now:
- records the operation stage (`socket-create`, `tcp-connect`, `udp-send`, or `udp-receive`) and elapsed milliseconds independently for each operation;
- represents an unavailable OS error code as JSON `null`, never as a fabricated negative code;
- catches socket-creation failures within the per-operation reporting boundary;
- records a distinct `unexpected-response` UDP outcome rather than assigning a synthetic error number;
- re-runs all four host-side loopback baselines after the worker has exited, and includes either their results or a separate diagnostic error in the report.

Timeouts remain inconclusive and are never treated as AppContainer denials. This is diagnostic instrumentation, not evidence that loopback isolation works. The focused and opt-in native tests must be rerun by the developer before any conclusion is drawn. P2.28 remains open; the production worker remains suspended and no Windows sandbox support claim is authorized.


**Native loopback diagnostic refinement (2026-12-04; implementation pending local verification):**

The native loopback probe now instruments the trusted host-side listeners with per-endpoint TCP-accept and UDP-datagram receive counters. The harness snapshots these counters immediately before the fixed AppContainer worker resumes and again after the worker has terminated and the bounded listener threads have had time to drain queued events. Positive host baselines are separately verified before and after the worker. Unit coverage checks that each host baseline increments its matching listener counter.

Interpretation is deliberately conservative:
- A worker-side `access-denied` with a recognized OS error remains a directly observed denial under the existing classifier.
- A worker-side `timeout` is never relabeled as `denied-by-appcontainer`.
- If the exact AppContainer token/SID is confirmed, the exact loopback exemption is absent before and after, all host baselines succeed, the worker operations end only in access-denied/timeout outcomes, and no corresponding host listener accepts/receives worker traffic, the result is evidence **consistent with AppContainer loopback isolation via silent packet drop**. It is not represented as a direct access-denied observation or as proof of all network isolation.
- Any host listener counter increment during the worker interval is a reachable-path/security failure for that endpoint. Any unexpected worker outcome, missing counter snapshot, baseline failure, or cleanup issue remains a failure/inconclusive result.

This diagnostic slice covers only worker-to-host loopback TCP/UDP over IPv4/IPv6. It does not cover worker bind/listen, host-to-worker inbound, LAN, public IP, or DNS. The production worker remains suspended. No Windows support claim is authorized. The developer's latest reported local results before this refinement were 59 passed/1 skipped in the focused non-native suite and a native run with four two-second timeouts; the new counter-based implementation has not yet been locally tested.

**Native loopback outbound probe verification update — developer-reported, 2026-12-04 (Windows 10 Pro build 19045):**

After pulling commit `5a101e6a9d2f3add1b4e73efad3ed977522ef30e`, the developer ran the focused network/process/AppContainer modules:

```powershell
pytest tests/test_algorithm_api_sandbox_windows_network_loopback.py tests/test_algorithm_api_sandbox_windows_network_loopback_probe.py tests/test_algorithm_api_sandbox_windows_network_probe.py tests/test_algorithm_api_sandbox_windows_network.py tests/test_algorithm_api_sandbox_windows_process.py tests/test_algorithm_api_sandbox_windows_appcontainer.py -q
```

Result: **59 passed, 1 skipped** in 9.49 seconds.

The developer then enabled the explicit native-test opt-in and ran:

```powershell
$env:WDS_RUN_WINDOWS_APPCONTAINER_NETWORK_TESTS = "1"
pytest tests/test_algorithm_api_sandbox_windows_network_loopback_probe.py -q
Remove-Item Env:WDS_RUN_WINDOWS_APPCONTAINER_NETWORK_TESTS
```

Result: **1 passed** in 28.32 seconds.

The native test's assertions verify the fixed-code worker's exact AppContainer identity, the before/after loopback-exemption checks, successful host-side IPv4/IPv6 TCP/UDP loopback baselines, and zero worker-attributable increments in all four host listener counters. The test accepts either a recognized access-denied result or a timeout for each worker operation; a timeout is not relabeled as a direct AppContainer denial. The listener-counter evidence is consistent with the worker's outbound loopback attempts not reaching the host listeners on this tested machine.

**Evidence boundary:** this verifies only worker-to-host loopback outbound behavior for IPv4/IPv6 TCP/UDP on the tested Windows host. It does not complete P2.28: worker bind/listen and host-to-worker inbound behavior, controlled LAN/private endpoints, public IPv4/IPv6 endpoints, DNS, and the remaining native failure/cleanup matrix are still outstanding. It does not prove general network isolation, hard workspace quota, safe shared-runtime ACL management, full supervisor/IPC behavior, or support on other Windows configurations. No production worker may be resumed and no Windows sandbox support claim is authorized.

### P2.26 — Windows Hard Workspace Quota Feasibility: research update (2026-12-04)

**Status: OPEN — no enforceable per-run disk quota mechanism has been demonstrated. The production worker remains suspended.**

#### Findings from Microsoft platform documentation

1. **NTFS per-user quotas charge the file owner SID.** Windows documents that file data streams are charged to the SID in the file's owner security information. Hard quota enforcement can deny additional disk allocation after the owner's limit is reached. Quotas are configured per NTFS volume and per user SID.
2. **An AppContainer Package SID is not established as the file owner SID.** The AppContainer package SID is an application identity/restricted SID in the token. Windows documents TOKEN_OWNER as the default owner for newly created objects and restricts that owner to a user or group SID already present in the token. This strongly suggests that the unique Package SID cannot simply be assumed to receive NTFS quota charges. It is not yet a substitute for a native observation of the actual worker token and created-file owner.
3. **A quota against the interactive user's SID would be aggregate, not per-run.** Even if the worker-created files are charged to the interactive user's owner SID, a per-user quota would combine WDS workspaces with that user's other files on the same volume and would not isolate one optimization run from another. Do not silently impose such a broad user-level restriction.
4. **NTFS quota enforcement is a volume-level configuration.** Windows exposes disabled, tracking-only, and enforced states. The product must not silently enable or change machine/volume-wide quota policy. A preconfigured administrator-managed quota may be investigated as an optional deployment prerequisite, but it is not currently an acceptable default desktop-product solution.
5. **FSRM folder quotas are not a general Windows desktop solution.** Microsoft documents File Server Resource Manager as a Windows Server role service. Its hard folder quotas apply recursively, but relying on it would narrow the supported product environment to appropriately configured Windows Server installations and require deployment administration.
6. **VHD/VHDX is not currently an acceptable non-elevated fallback.** The documented `AttachVirtualDisk` API fails unless the caller has `SE_MANAGE_VOLUME_PRIVILEGE`. The project must not request elevation, modify local security policy, or silently depend on an administrator token to attach per-run virtual disks.

#### Native feasibility probe — implementation split

The user approved a read-only native feasibility probe on 2026-12-04. It is being implemented in two strictly read-only slices so the actual ownership result can be reviewed before adding more Windows quota API surface.

**P2.26a — token identity, created-file owner, and filesystem capability (implemented; focused and native tests passed on the developer's Windows 10 Pro build 19045):**
- Reuse the existing opt-in, fixed-code Probe Worker path with a fresh capability-free AppContainer, bounded Job Object, and exclusively disposable test root.
- Inside the worker, read TokenUser, TokenOwner, TokenIsAppContainer, and TokenAppContainerSid from the actual process token.
- Create one small owner-probe file inside the assigned workspace. The trusted supervisor reads its actual owner SID using GetNamedSecurityInfoW and compares it with TokenOwner, TokenUser, and Package SID.
- Read the containing volume's filesystem name and FILE_VOLUME_QUOTAS capability bit using GetVolumePathNameW/GetVolumeInformationW.
- The current slice does not yet query quota state or per-SID quota entries; its report marks both explicitly as `not_queried`. That follow-up will use a documented read-only quota interface only after this identity result is locally verified.
- No quota state, threshold, limit, or entry is changed. No elevation, VHD attachment, global volume policy change, or non-disposable file access is permitted.

**P2.26b — read-only quota state and per-SID entry inspection (not yet implemented):**
- Query whether quota tracking is disabled, tracking-only, or enforced.
- Query any existing quota entry for the observed file-owner SID and the Package SID, without creating an entry or changing thresholds/limits.
- If the API cannot provide a reliable read-only query on the tested host, report the exact unsupported/prerequisite result rather than infer state.

Neither slice proves that a per-run hard quota can be provisioned or enforced. If the owner SID is shared across runs, per-user NTFS quota does not provide per-run isolation. A separate disposable adversarial test would still be required before accepting any quota mechanism.

#### P2.26a native result — developer machine (2026-12-04)

The developer ran the opt-in native AppContainer probe on Windows 10 Pro build 19045. Result: **1 passed** in 22.33 seconds. The focused P2.26a test run had already completed with **42 passed, 1 skipped**. `git diff --check` was clean and the branch working tree was clean and synchronized.

Observed identity relationship (literal SID values intentionally omitted from this contract):
- TokenUser SID and TokenOwner SID were identical.
- The owner SID of the file created by the AppContainer worker was identical to TokenUser/TokenOwner.
- The created-file owner did not match the AppContainer Package SID.
- The containing volume was `C:\\`, formatted as NTFS.
- `GetVolumeInformationW` reported `FILE_VOLUME_QUOTAS` support (`supports_quotas=True`). This is a filesystem capability bit only; the native probe did not query whether quota tracking or enforcement is enabled.

**Conclusion:** the observed NTFS quota charge identity is the interactive Windows user SID, not the unique per-run AppContainer Package SID. A quota entry for this owner therefore aggregates that user's charged files on the volume and cannot enforce an isolated disk limit for one WDS optimization run. The presence of `FILE_VOLUME_QUOTAS` does not change this conclusion.

This closes the feasibility of **NTFS per-user quota as the per-run workspace enforcement mechanism on the tested configuration**. Do not attempt to provision or change a quota for this user, and do not treat an existing user quota as a per-run boundary. The read-only P2.26b query of current quota state/entry may be retained only as optional environment diagnostics; it cannot reverse the owner-identity finding or make this mechanism per-run. No quota policy or entry has been changed.

#### Decision gates and fallback policy

- If the created-file owner is the interactive user's SID (or another SID shared across runs), NTFS per-user quotas do not provide per-run isolation. Do not reinterpret an aggregate user quota as a per-run quota.
- If the file owner is the Package SID, continue only with a separate proof that a hard quota for that SID can be provisioned without changing global volume policy, requiring unacceptable elevation, or affecting unrelated files.
- FSRM remains a Windows Server-only deployment alternative, not a default Windows 10/11 desktop assumption.
- VHD/VHDX remains rejected unless a documented, supported non-elevated attach path is demonstrated; do not test by elevating.
- If no mechanism meets the product's per-run isolation, no-hidden-elevation, and no-global-policy-change requirements, stop and propose an explicit resource-contract revision. A trusted byte counter, periodic directory scan, or best-effort cleanup is not an acceptable replacement for an OS-enforced hard quota.

#### Microsoft references reviewed

- Disk Quota Limits: https://learn.microsoft.com/en-us/windows/win32/fileio/disk-quota-limits
- Managing Disk Quotas: https://learn.microsoft.com/en-us/windows/win32/fileio/managing-disk-quotas
- TOKEN_OWNER: https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-token_owner
- AppContainer overview and token identity: https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer
- FSRM overview (Windows Server role service): https://learn.microsoft.com/en-us/windows-server/storage/fsrm/fsrm-overview
- AttachVirtualDisk privilege requirement: https://learn.microsoft.com/en-us/windows/win32/api/virtdisk/nf-virtdisk-attachvirtualdisk

**Current decision:** no quota implementation is authorized. P2.26a source and focused tests have been added, but no local or native result has yet been reported by the developer. After P2.26a verification, implement P2.26b read-only quota-state/entry inspection. Production worker resume remains prohibited.

**P2.26a implementation and verification update — 2026-12-04:**

Added `windows_quota_probe.py` with read-only wrappers for:
- querying the owner SID of the worker-created probe file via `GetNamedSecurityInfoW`;
- resolving the containing local volume and reading its filesystem name and `FILE_VOLUME_QUOTAS` capability flag via `GetVolumePathNameW` and `GetVolumeInformationW`.

Extended the fixed trusted worker in `windows_probe.py` to report TokenUser, TokenOwner, TokenIsAppContainer, and TokenAppContainerSid, and to create one bounded owner-probe file in its own workspace. The supervisor validates the exact reported path, reads the file owner SID, and records comparisons against TokenOwner, TokenUser, and Package SID. The report explicitly marks quota state and quota entries as `not_queried`; no quota APIs that change state or entries are called.

Added fake-API tests for owner-SID validation, local-volume quota capability reporting, unsupported-platform fail-closed behavior, and native-test assertions for the new identity fields. Developer verification on Windows 10 Pro build 19045: the focused quota/probe/process/AppContainer modules completed with **42 passed, 1 skipped** in 15.64 seconds; the opt-in native AppContainer probe completed with **1 passed** in 24.75 seconds. `git diff --check` was clean and the working tree was clean and synchronized with the remote branch. The native test currently asserts that the created-file owner matches TokenOwner and validates the presence/shape of the identity and volume-capability observations. Its first successful run did not print the actual SID values or filesystem capability values, so those host-specific facts remain to be explicitly recorded before P2.26b design/implementation proceeds. A follow-up test-only diagnostic prints only the identity comparisons and volume quota capability; rerun the opt-in test with `-s` to expose those values. Quota state and entries remain unqueried; no quota settings or entries were changed.\n

### P2.26 decision update — cancel per-user quota diagnostics; alternative architecture feasibility (2026-12-04)

**Status: P2.26b CANCELLED by user decision. Alternative architecture review IN PROGRESS. No disk-quota implementation is authorized.**

The developer approved stopping P2.26b and beginning a bounded review of alternative per-run storage-enforcement architectures. This decision supersedes the earlier plan to implement P2.26b as optional quota-state/entry diagnostics. Do not add quota-state or per-SID entry-query code as part of P2.26.

#### Confirmed P2.26a native evidence

On Windows 10 Pro build 19045, the opt-in fixed-code AppContainer probe completed successfully (developer-reported: 1 passed in 22.33 seconds). The observed relationship was:

- TokenUser SID = TokenOwner SID.
- The worker-created file owner SID = TokenUser/TokenOwner SID.
- The worker-created file owner SID != the unique AppContainer Package SID.
- The containing volume was NTFS and reported the FILE_VOLUME_QUOTAS capability bit.
- No quota state, threshold, limit, or entry was queried or changed.

Therefore NTFS per-user quota is not a per-run workspace quota on the tested configuration. It charges the interactive user's aggregate file ownership on that volume. The presence of FILE_VOLUME_QUOTAS does not change this conclusion.

#### Alternative mechanisms reviewed

1. **Windows Containers storage sandbox limit — technically relevant, but not accepted for the current desktop architecture.** Microsoft documents per-container storage controls through the HCS `StorageSandboxSize` interface and Docker `--storage-opt size=`. The resource-control documentation applies to Windows Server 2019/2022/2025. Windows 10/11 Pro/Enterprise can host Windows containers only with the documented virtualization/runtime prerequisites; the supported client configuration uses Hyper-V isolation, while process isolation on client Windows is limited to development/testing. This is a materially different worker architecture and deployment prerequisite, not a drop-in extension to the existing AppContainer launcher. It may be reconsidered as an explicitly separate Windows Server/container deployment profile, but is not approved as the default Windows desktop solution.

2. **FSRM folder quotas — real recursive hard-folder quota, but Windows Server-only.** Microsoft documents FSRM as a Windows Server role service and supports quotas on folders and their descendants. It requires a configured Server deployment and administrative provisioning. It is not a general Windows 10/11 desktop mechanism and must not be silently installed or enabled.

3. **VHD/VHDX attached directly by the application — rejected under current privilege constraints.** Microsoft documents that AttachVirtualDisk requires SE_MANAGE_VOLUME_PRIVILEGE. The project must not request elevation, modify local security policy, or silently depend on an administrator token. This remains rejected unless a documented, supported non-elevated path is demonstrated.

4. **WSL 2 per-run distribution/VHD — exploratory only; not yet accepted.** Microsoft documents that each WSL 2 distribution uses its own ext4 VHDX and that `defaultVhdSize` can cap a distribution's virtual disk size. However, `.wslconfig` settings apply to the WSL 2 environment globally, and this route introduces a Linux worker/runtime, WSL prerequisites, shared-VM/kernel considerations, Windows/Linux filesystem and network boundary questions, and a significant change to the Windows-native AppContainer architecture. A separate feasibility review would need to prove per-run VHD sizing, safe lifecycle/cleanup, isolation between runs and from the Windows host, network policy, and compatibility with the WDS runtime before this could be considered. Documentation alone is not enforcement evidence.

5. **Application byte counters, periodic directory scans, or cleanup-only limits — rejected as substitutes.** They cannot stop a malicious or buggy plugin from allocating storage outside the monitored path or racing the supervisor. They are not OS-enforced hard quotas.

#### Current conclusion and constraints

No reviewed mechanism currently demonstrates a per-run hard disk quota that is simultaneously:
- enforceable by the OS for each individual run;
- available on the intended general Windows 10/11 desktop installation;
- usable without elevation or machine-/volume-wide policy changes;
- compatible with the current AppContainer worker architecture; and
- safe under concurrent runs and supervisor crashes.

Accordingly:
- P2.26b is cancelled; do not implement its read-only quota-state/entry queries.
- P2.26 remains OPEN pending a concrete alternative architecture decision.
- Windows Containers may be evaluated only as a distinct deployment profile; WSL 2 remains exploratory and requires a separate security feasibility review.
- Do not weaken the hard-quota requirement by substituting a byte counter, scan, or best-effort cleanup.
- Do not resume the production worker.
- No Windows sandbox support claim, P2 completion, merge, or PR is authorized.

#### Microsoft references

- Windows container resource controls and StorageSandboxSize: https://learn.microsoft.com/en-us/virtualization/windowscontainers/manage-containers/resource-controls
- Windows container host requirements: https://learn.microsoft.com/en-us/virtualization/windowscontainers/deploy-containers/system-requirements
- Windows container support policy on Windows client: https://learn.microsoft.com/en-us/troubleshoot/windows-server/containers/support-for-windows-containers-docker-on-premises-scenarios
- FSRM overview: https://learn.microsoft.com/en-us/windows-server/storage/fsrm/fsrm-overview
- FSRM quota management: https://learn.microsoft.com/en-us/windows-server/storage/fsrm/quota-management
- AttachVirtualDisk privilege requirement: https://learn.microsoft.com/en-us/windows/win32/api/virtdisk/nf-virtdisk-attachvirtualdisk
- WSL advanced settings, including defaultVhdSize: https://learn.microsoft.com/en-us/windows/wsl/wsl-config
- WSL 2 virtual disk behavior: https://learn.microsoft.com/en-us/windows/wsl/vhd-size
- WSL import/import-in-place commands: https://learn.microsoft.com/en-us/windows/wsl/basic-commands

### P2.26 — Windows Containers alternative: initial feasibility review (2026-12-04)

**Status: INVESTIGATION IN PROGRESS — no architecture accepted and no implementation authorized.**

The user approved beginning a bounded feasibility review of Windows Containers as a possible distinct deployment profile for the per-run storage quota blocker. This review does not authorize replacing the current AppContainer backend, installing/enabling Windows features, installing a container runtime, changing host policy, or running untrusted plugin code in a container.

#### 1. Isolation mode

Windows Containers provide two relevant isolation modes:

- **Process isolation:** container processes share the host kernel. This is not accepted as the security boundary for untrusted third-party algorithm/penalty plugins.
- **Hyper-V isolation:** each container runs inside a lightweight VM with its own kernel. This is the only mode considered for a potential untrusted-plugin execution profile.

Microsoft documents Hyper-V isolation as stronger isolation, and states that Windows 10/11 Pro/Enterprise container hosts use Hyper-V isolation by default. Windows client process-isolated containers are limited to development/testing and require an explicit process-isolation request. Do not silently fall back to process isolation.

#### 2. Storage quota evidence — promising but not yet proof of a hard quota

Microsoft's Windows container storage overview documents:
- each container receives its own ephemeral scratch space;
- writes to scratch space do not escape to the host filesystem;
- scratch changes are discarded when the container stops;
- the container C: drive reports a virtual free-space size (20 GB by default), configurable through Docker's `--storage-opt size=` option.

Microsoft's resource-controls page maps Docker `--storage-opt size=` to HCS `StorageSandboxSize`, but that page explicitly applies to Windows Server 2019, 2022, and 2025. The HCS schema description surfaced during research defines `StorageSandboxSize` as the size to which the container system drive should be expanded **if smaller**. That wording alone does not establish an enforced maximum allocation limit. The virtual free-space value exposed inside the container also does not by itself prove that writes beyond the configured size are rejected by the storage backend.

Therefore, do not yet describe `--storage-opt size=` / `StorageSandboxSize` as a proven hard per-container disk quota. A disposable native test must establish actual write denial at the configured boundary, including through the Hyper-V-isolated scratch path, and must verify whether mapped volumes/bind mounts bypass the limit. The production design must not expose host bind mounts or persistent volumes to untrusted plugin code unless their independent quotas and ACLs are proven.

#### 3. Host prerequisites and support boundary

Microsoft documents:
- Windows 10/11 Pro or Enterprise and Windows Server 2016+ as container-capable host operating systems.
- Hyper-V role/feature is required for Hyper-V isolation.
- On Windows 10/11 client, Microsoft's documented supported configuration requires a physical host, Hyper-V installed, and Docker Desktop; Hyper-V isolation is the default.
- Windows Server production deployments have a separate runtime/support path; Microsoft's support policy identifies Mirantis Container Runtime for supported Windows Server container deployments.
- A Windows Server host running inside a VM and also hosting Hyper-V-isolated containers requires nested virtualization.
- Microsoft explicitly says Windows Server containers on Windows 10/11 work but are not fully supported; process isolation on Windows client is for development/testing.

The resource-controls page that maps per-container storage controls to HCS is scoped to Windows Server 2019/2022/2025, not Windows 10/11. This is a material gap for the current desktop product target.

#### 4. Relevance to the developer's current test host

The previously recorded development environment is Windows 10 Pro build 19045 (Windows 10 22H2). Microsoft states that Windows 10 Home/Pro 22H2 reached end of support on 2025-10-14, unless the device is covered by an applicable Extended Security Updates arrangement. The developer previously attempted to inspect the Hyper-V optional feature and received an elevation-required error. Neither fact proves the current feature state, ESU enrollment, hardware virtualization capability, or whether an administrator can provision the runtime; these must be diagnosed rather than assumed.

The current host therefore cannot be treated as a supported production validation host for a new security boundary without first establishing its servicing status and Hyper-V/runtime prerequisites. Do not ask the developer to enable Hyper-V or install Docker as part of this read-only phase.

#### 5. Required next feasibility slices

**P2.26c — host capability and deployment prerequisites (read-only):**
- Identify exact Windows edition, version, build, servicing/ESU status where observable.
- Inspect Hyper-V feature state, hypervisor launch state, firmware virtualization/SLAT capability, and whether the host is physical or virtual.
- Inspect existing Docker/ContainerD/Mirantis runtime presence and versions without starting or changing services.
- Record whether administrator intervention would be required for installation/configuration.
- Do not enable features, install packages, start services, change boot configuration, or alter policy.

**P2.26d — storage semantics and hard-limit proof (disposable native experiment; only after P2.26c and explicit approval):**
- Use a disposable image and fresh Hyper-V-isolated container only.
- Set a small per-container storage size through the documented interface.
- Measure reported free space, actual allocated scratch storage, and write behavior as the boundary is reached and exceeded.
- Verify that an over-limit write is rejected rather than merely changing reported free space or expanding the backing store.
- Test concurrent containers for independent limits.
- Test scratch-only behavior and separately establish whether bind mounts/volumes bypass the sandbox size.
- Verify cleanup after normal stop, forced termination, and supervisor/runtime crash.
- Capture runtime, host build, image version, HCS configuration, exit/error codes, and actual storage measurements.
- No production worker, WDS plugin, user-supplied code, or non-disposable host data may be used.

#### 6. Initial decision

Windows Containers remain a plausible **separate deployment profile**, particularly on Windows Server with Hyper-V isolation and an officially supported container runtime. They are not yet a proven solution for the Windows desktop product: the hard-quota semantics are unverified, the resource-control documentation is Server-scoped, and the runtime/Hyper-V prerequisites may require installation and administrator intervention.

Do not implement a Windows Containers backend, alter the current AppContainer backend, relax the hard per-run storage requirement, or resume the production worker until the read-only host assessment and the separately approved native storage experiment establish a viable path.

#### Microsoft references

- Windows container storage and scratch space: https://learn.microsoft.com/en-us/virtualization/windowscontainers/manage-containers/container-storage
- Windows container resource controls and HCS StorageSandboxSize: https://learn.microsoft.com/en-us/virtualization/windowscontainers/manage-containers/resource-controls
- Windows container host requirements: https://learn.microsoft.com/en-us/virtualization/windowscontainers/deploy-containers/system-requirements
- Windows container isolation modes: https://learn.microsoft.com/en-us/virtualization/windowscontainers/manage-containers/hyperv-container
- Windows container support policy: https://learn.microsoft.com/en-us/troubleshoot/windows-server/containers/support-for-windows-containers-docker-on-premises-scenarios
- HCS StorageSandboxSize schema description: https://pkg.go.dev/github.com/Microsoft/hcsshim/internal/hcs/schema1
- Windows 10 end of support: https://learn.microsoft.com/en-us/lifecycle/announcements/windows-10-end-of-support


### P2.29 — User Plugin Product, Trust, and Customization Model (2026-12-05)

**Architectural status: ACCEPTED — USER APPROVED 2026-12-05**  
**Implementation status: NOT IMPLEMENTED — product and execution integration remain future work packages.**

This section records the user's approved product direction. It refines the product workflow and threat-model scope; it does not by itself authorize production worker execution, relax existing OS-enforced sandbox requirements, or mark P2 complete.

#### 1. Security objective and responsibility boundary

The initial release prioritizes protection of:
- The WDS Host process and its trusted execution state.
- WDS internal data, configuration, and application assets.
- Other optimization runs and their private state.
- The integrity of the supervisor, IPC boundary, and trusted evaluation path.

The initial release does **not** promise to protect every personal file belonging to the interactive user against arbitrary actions by Python code that the user knowingly selects and authorizes to run. The user is responsible for deciding whether to execute user-authored or third-party code and for the consequences of that code outside the protection boundary that WDS explicitly enforces.

This limitation must be stated plainly in the execution warning and product documentation. It must not be presented as a legal waiver or as proof that WDS has no legal responsibility.

This narrower product promise does not remove the need for least privilege. The worker must receive only the runtime, input snapshot, IPC channel, and temporary workspace required for the run. The implementation must protect WDS assets and other runs through enforceable OS controls and must not claim protection that has not been demonstrated. A separate worker process running under the same user identity is not, by itself, sufficient protection for the Host or its files.

#### 2. Authoring and GUI workflow

- Users write and edit plugin code in an external editor of their choice. VS Code is recommended but is not required.
- The initial release has no embedded code editor and no dedicated VS Code extension.
- The WDS GUI provides a clearly identified Python-file selector and the normal optimization configuration/run workflow.
- WDS supplies one official algorithm template and readable source examples for GA, PSO, DE, and SADE.
- The initial user plugin is one self-contained Python entry-point file. Sidecar modules, multi-file plugin projects, and arbitrary user dependency installation are not supported.
- The exact Python runtime and approved third-party dependency set must be fixed and documented before user plugin execution is released.
- Convenience features such as a plugin catalog, editor integration, or richer persistence are deferred until user feedback demonstrates a concrete need.

#### 3. File snapshot and identity

WDS must not execute a mutable source path directly after checking it.

For each run:
1. Read the selected file under explicit size and file-type limits.
2. Create a private, controlled execution snapshot.
3. Compute SHA-256 over the exact snapshot bytes that will be executed.
4. Validate and execute that same snapshot; do not reopen the original path as the executable source after consent.
5. Bind any persistent consent to the snapshot's SHA-256 and a consent-policy version.

If the source content changes, its hash changes and a new consent decision is required. A change to the warning policy that materially affects the user's decision must also invalidate prior persistent consent. The stored consent record should contain only the minimum information required to remember the decision; it must not store a second editable copy of the user's source file.

#### 4. First-run execution warning and consent

Before the first execution of a previously unapproved file hash, WDS displays a clear warning explaining that:
- The selected Python code was not authored or security-certified by WDS.
- Python code can perform actions beyond the optimization task.
- Third-party code should be reviewed before execution.
- External AI review may help identify suspicious code but cannot guarantee safety.
- WDS focuses its enforced protection on the Host and WDS internal assets; it does not guarantee protection of all personal user files against code the user authorizes.

The user must be offered three explicit choices:
1. **Cancel:** do not execute the selected plugin.
2. **Accept for this run:** execute only this run; ask again on the next run.
3. **Always accept this file version:** persist acceptance for this exact SHA-256 and consent-policy version. A different file hash requires a new warning.

The user must be able to revoke persistent acceptance. Consent is not a sandbox permission and must never weaken or bypass any OS-enforced restriction. The warning is an informed-consent UX measure, not a substitute for security controls or a guaranteed legal waiver.

#### 5. Customization boundary

The initial customization model is:

| Area | Initial-release rule |
|---|---|
| Optimization algorithm | User code in the selected single Python file |
| Constraint handling | Select from built-in WDS policies |
| Penalty function | Optional user-defined function in the same Python file; exact callable contract is a P3 design item |
| Initialization and repair | Implemented inside the algorithm file |
| Objective and cost calculation | Owned by WDS Host |
| Hydraulic simulation and authoritative evaluation | Owned by WDS Host |
| Evaluator, solver, caches, GUI state, and internal objects | Never passed directly to user code |

The penalty function is optional and is relevant only to policies that use penalty-based comparison. A feasibility-rule policy such as deb_prefers does not require it. The P3 contract must define exactly what penalty inputs are exposed and how the returned value is validated; user code must not be allowed to replace authoritative hydraulic or constraint calculations.

All user-authored code in the selected file, including an optional penalty callable, executes in the same isolated Worker. No user-authored callback is invoked directly inside the trusted Host process.

#### 6. Process and execution model

- Every algorithm execution, including built-in algorithms, uses a dedicated Worker process.
- The Supervisor owns worker creation, OS restrictions, bounded JSON IPC, timeout, cancellation, termination, resource accounting, and cleanup.
- The Host retains ownership of the Evaluator and authoritative hydraulic/cost evaluation.
- Worker requests and responses contain only versioned, bounded, validated data; they never transfer live Python objects or executable serialization.
- Process separation is an architectural boundary, not a complete security boundary. OS-enforced restrictions must be active before any plugin code executes.
- No unsandboxed fallback is permitted.

#### 7. Resource-limit decision remains separate

The narrowed personal-file responsibility boundary does not automatically remove resource controls needed to protect Host and system availability. Finite wall-clock, CPU, memory, process/task, IPC, output, and temporary-workspace limits remain required.

In particular, the existing hard per-execution workspace quota requirement remains in force until the user explicitly approves a contract revision. Disk exhaustion can affect WDS and host availability even when protection of all personal files is outside the product promise. A byte counter, periodic scan, or best-effort cleanup is not equivalent to an OS-enforced hard quota.

#### 8. Explicitly deferred items

The following are not required for the initial workflow:
- A VS Code extension.
- An embedded code editor.
- A WDS-operated AI code-review service.
- Multi-file plugins and user-managed dependency installation.
- Separate plugin files for algorithm, penalty, initialization, or repair.
- Custom constraint-policy plugins.
- A plugin marketplace, automatic installer, or broad plugin-management UI.

The exact penalty callable schema, dependency allowlist, consent-record storage location/versioning, and final warning wording must be specified in the relevant P3/GUI integration contract before implementation.

#### 9. Acceptance criteria for this product model

- The GUI selects one Python entry-point file; it does not edit source code.
- No dedicated VS Code extension is required.
- A template and four built-in algorithm examples are available to users.
- The executed source is an immutable per-run snapshot whose SHA-256 is the identity used for consent.
- The three consent choices behave as specified; persistent acceptance is hash- and policy-version-specific and can be revoked.
- Consent never bypasses sandbox restrictions.
- The Host retains Evaluator and hydraulic ownership; user code runs only in the Worker.
- The product does not claim to protect every personal user file against code the user authorizes.
- Resource limits needed to protect WDS and host availability remain mandatory, including the unresolved hard workspace quota.
- No implementation or production execution is implied by acceptance of this product model.


### P2.30 — No-Write Worker Feasibility (Stage A Probe, 2026-12-06)

**Design status: USER APPROVED 2026-12-06. Stage A implementation and corrected native verification: COMPLETE ON `work/p2-windows-sandbox` (33 passed, including the native run). Stage A2 design and implementation scope: USER APPROVED 2026-12-06; implementation code is present on the branch; unit/native verification is pending.**

#### 1. Objective and hypothesis

Determine whether a Worker launched under the intended Windows AppContainer + Job Object restrictions can execute the required Python computation while having no arbitrary writable storage. If so, this may reduce or eliminate the need for a writable per-run workspace. This is a hypothesis to test, not an accepted replacement for the existing resource contract.

The experiment must measure actual filesystem access under the real Worker token. Environment variables, Python flags, path conventions, and process separation are not substitutes for OS-enforced access restrictions.

#### 2. Scope and hard boundaries

- Use repository-authored, fixed, trusted probe code only. Never run user-authored or third-party plugin code during this experiment.
- Do not resume the production Worker or authorize production plugin execution.
- Do not modify ACLs on shared runtime trees, real WDS assets, user project directories, or other shared paths.
- Do not modify machine policy, services, registry, Windows features, boot configuration, or global security settings.
- Do not require administrator privileges or elevation.
- Use unique, disposable, isolated paths and controlled fixtures. No destructive write attempt may target actual user/project/WDS data.
- Real project and WDS paths may be inspected read-only or opened read-only only where explicitly safe; write-operation testing must use disposable fixtures.
- Do not introduce broad ALL APPLICATION PACKAGES access grants. Any runtime access for unique per-run AppContainer SIDs must be narrowly scoped and justified.
- Keep the existing hard per-execution workspace/disk quota requirement unchanged. No quota waiver or architecture replacement is implied.
- Do not claim that PYTHONDONTWRITEBYTECODE=1, TEMP/TMP redirection, or similar environment configuration enforces filesystem security.

#### 3. Stage A — native fixed-code filesystem probe

The approved Stage A implementation creates a trusted native Probe Worker test that verifies its actual AppContainer token identity and performs bounded operations only against dedicated disposable fixtures.

Measure, separately, whether the Worker can:
- create a file;
- write and append bytes;
- rename a file;
- delete a file;
- create and remove a directory;
- open an existing file for read;
- launch the fixed system PowerShell probe executable under the AppContainer and open that executable read-only; Python runtime execution is deferred to Stage B.

Probe these locations/fixtures:
1. AppContainer LocalAppData.
2. The actual TEMP and TMP locations configured for the Worker.
3. A unique disposable per-run workspace.
4. A disposable runtime-candidate fixture with ordinary inherited ACLs; measure its actual read/write behavior without imposing a read/execute-only ACL.
5. A controlled disposable protected-candidate fixture with ordinary inherited ACLs; record whether access is naturally allowed or denied, without adding a deny ACE.

For a selected WDS project source asset, use a read-only open only; do not create, rename, delete, or write test files in the real project or WDS paths. This initial slice does not test personal user directories. Record exact tested paths, the actual AppContainer token identity/SID, operation outcomes, and returned HRESULT/Win32 error codes. The current implementation does not query explicit file access masks. Distinguish access denied from other errors, missing paths, timeouts, and inconclusive results.



#### 3A. Stage A implementation record — native no-ACL probe

The initial code slice is present on `work/p2-windows-sandbox`:

- `src/wds_optimizer/algorithm_api/sandbox/windows_no_write_probe.py` creates a fresh AppContainer profile, resolves its OS-managed LocalAppData path, and launches the system Windows PowerShell executable with a fixed repository-authored command. It does not import or call the experimental ACL mutation module.
- `src/wds_optimizer/algorithm_api/sandbox/windows_process.py` adds the narrowly scoped `_create_suspended_windows_fixed_code_probe()` helper. It creates the Job, verifies limits, creates the AppContainer process suspended, assigns it to the Job, verifies again, and returns it without resuming. It does not add Python interpreter flags and is not a production plugin launcher.
- The probe parent inspects the suspended process token with `OpenProcessToken` / `GetTokenInformation`, confirms `TokenIsAppContainer`, and compares the exact `TokenAppContainerSid` with the newly created profile SID before resuming the fixed test process.
- The fixed PowerShell command probes create, write, append, rename, read, delete, mkdir, and rmdir on the AppContainer LocalAppData root, dedicated TEMP/TMP subdirectories, and unique pytest-owned workspace/runtime/protected-candidate fixtures. It opens the running PowerShell executable, disposable fixture sentinels, and `src/wds_optimizer/api.py` read-only.
- The disposable `protected_candidate` is not given a deny ACE: it tests the access that results from its ordinary inherited ACL. Its name must not be interpreted as proof that an explicit protected-path restriction is active. The real project asset is opened read-only; no write attempt is made against it.
- The report is written to the first writable path among the tested disposable directories. If none accepts the report, the process returns a dedicated status and the parent records the exact candidate paths; the detailed per-operation matrix is unavailable. This outcome alone does not distinguish access denial from another report-write failure. The report itself is a temporary write and its transport location is recorded.
- The probe verifies the Job configuration through the existing native Job query path. The configured `workspace_bytes` value is not a disk quota and is explicitly not represented as one.
- The probe uses no inherited handles, no user/plugin code, no Python runtime, no NumPy, no shared runtime ACL changes, no host policy/service/registry/feature changes, and no administrator/elevation requirement. The production Worker remains suspended.

The corresponding tests are:
- `tests/test_algorithm_api_sandbox_windows_no_write_probe.py`
- Added fixed-code launcher lifecycle/environment tests in `tests/test_algorithm_api_sandbox_windows_process.py`

**Initial developer verification was reported: 27 tests passed, including one native Windows run.** That first run exposed an HRESULT/Win32 classification defect described in §3B. The corrected probe must be pulled and rerun before the filesystem failures can be interpreted. The test remains opt-in and should be run from PowerShell:

```powershell
python -m py_compile src/wds_optimizer/algorithm_api/sandbox/windows_no_write_probe.py src/wds_optimizer/algorithm_api/sandbox/windows_process.py tests/test_algorithm_api_sandbox_windows_no_write_probe.py tests/test_algorithm_api_sandbox_windows_process.py

$env:WDS_RUN_WINDOWS_NO_WRITE_PROBE_TESTS = "1"
pytest tests/test_algorithm_api_sandbox_windows_process.py tests/test_algorithm_api_sandbox_windows_no_write_probe.py -q -s
Remove-Item Env:WDS_RUN_WINDOWS_NO_WRITE_PROBE_TESTS

git diff --check
git status -sb
```

The test output includes exact disposable path values and the project asset path. Redact the Windows account-folder component before sharing output if desired. A successful test run is evidence only for the exact tested Windows build, paths, PowerShell version, and operations; it is not Windows sandbox support certification.

#### 3B. First Stage A native run and error-classification correction (2026-12-06)

The developer reported the first native Windows run from the local Windows 10 Pro checkout:

- `27 passed in 24.25s`, including the opt-in native fixed-code probe.
- The process token was reported as AppContainer and its SID matched the fresh profile.
- The launcher reported the configured Job limits verified.
- No ACL mutation or user/plugin code execution occurred.
- All fixture cleanup residual lists were empty.
- The report was transported through AppContainer LocalAppData.
- Create/write/append/rename/read/delete/mkdir/rmdir succeeded in AppContainer LocalAppData and the dedicated TEMP/TMP directories.
- Create and mkdir failed for the workspace, runtime, and protected-candidate fixtures; read-only opens of their sentinels and the selected project asset also failed. The PowerShell report gave outer HRESULT `-2146233087` (`0x80131501`) and displayed `5377` as `win32_error`.

**Important correction:** `0x80131501` is not an `HRESULT_FROM_WIN32` value. The earlier probe incorrectly interpreted its low 16 bits (`0x1501`, decimal 5377) as a Win32 error. Consequently, the reported `5377` is invalid as a Win32 diagnosis, and those failures must currently be classified as generic errors, not `ACCESS_DENIED`. The actual exception type/message and inner-exception chain were not captured in this first run, so the underlying cause remains undetermined. The successful operations and empty cleanup residuals remain valid observations, but this run does not establish that the denied-looking fixture operations failed specifically because of access control.

The Stage A correction therefore:
- reports the exception type, bounded message, and bounded inner-exception type chain;
- extracts a Win32 code only when an exception HRESULT has the `0x8007xxxx` `HRESULT_FROM_WIN32` form;
- records the HRESULT that actually supplied the Win32 code;
- leaves `win32_error` null when no valid Win32 mapping is available;
- adds unit coverage for generic .NET HRESULTs and known `HRESULT_FROM_WIN32` values.

**Corrected native rerun reported by the developer (2026-12-06): 33 passed in 19.14s.** The developer also reported that `py_compile` completed without error, `git diff --check cbc9bd5a66248304b8414cc1716ed37ef25af269..HEAD` was clean, and the working tree was clean and tracking `origin/work/p2-windows-sandbox`.

The corrected report establishes the following observations for this exact Windows 10 Pro machine/build and the tested paths:
- `token_is_appcontainer=true`, `token_sid_matches=true`, and `job_limits_verified_by_launcher=true`.
- No ACL mutation and no user/plugin code execution; the fixed system PowerShell probe was the only worker payload.
- All eight tested filesystem operations (create, write, append, rename, read, delete, mkdir, rmdir) succeeded in the fresh AppContainer LocalAppData directory and its dedicated TEMP/TMP subdirectories.
- Create attempts in the workspace, runtime, and protected-candidate fixtures returned `status=access_denied`, with `win32_error=5`, `win32_hresult=-2147024891` (`HRESULT_FROM_WIN32(ERROR_ACCESS_DENIED)`), and an inner `System.UnauthorizedAccessException`. Subsequent operations on those fixture roots were skipped because creation did not succeed.
- Read-only opens of the runtime fixture sentinel, protected-candidate sentinel, and selected WDS project source asset also returned `access_denied` with Win32 error 5. The PowerShell executable used by the probe was readable.
- All reported fixture cleanup residual lists were empty; the report was transported through AppContainer LocalAppData.

The `protected_candidate` fixture still had only its ordinary inherited ACL and no explicit deny ACE. Its access denial, together with the workspace/runtime fixture denials, is evidence of the tested AppContainer's inability to access those external paths under this setup; it is **not** evidence that a WDS-authored per-path ACL policy has been implemented or verified. The project-source read denial is one read-only observation for the selected file, not a complete audit of WDS assets.

The mkdir error messages named `C:\\Users` as the denied path even though the operation targeted a nested disposable fixture. Record this diagnostic oddity; do not infer a precise failing ACL component from the message alone. The create and read-only sentinel failures independently returned a decoded Win32 access-denied code.

This corrected run resolves the prior HRESULT-classification uncertainty for the operations above. It does not test arbitrary user directories, all host paths, read/write access masks comprehensively, Python/runtime/dependency behavior, cross-run isolation, ACL crash recovery, or hard disk quota enforcement. No ACL changes occurred during this Stage A run. The separately approved Stage A2 scope permits DACL changes only on its unique disposable fixture; it does not authorize Stage B/C work, production Worker execution, or disk-quota relaxation. The hard per-execution workspace/disk quota requirement remains unchanged.

#### 3C. Stage A2 — Disposable runtime Read/Execute ACL feasibility (DESIGN AND IMPLEMENTATION SCOPE ACCEPTED)

**Purpose:** determine whether a fresh AppContainer SID can receive effective read/execute access to a disposable runtime-like tree while write-capable and ACL-changing operations remain denied. This is an ACL-mechanics feasibility test only. It is not Stage B, does not execute Python or NumPy, and does not authorize a production runtime ACL change.

**Proposed fixture and boundary:**

- Create a unique, disposable fixture beneath the fresh AppContainer profile's OS-managed LocalAppData directory. Stage A demonstrated that this location is reachable by the AppContainer, avoiding any need to change ACLs on `C:\Users`, user-profile ancestors, TEMP parents, project directories, or other shared paths.
- The supervisor creates the fixture and all initial control files. Only the DACL of the unique fixture root (and the inherited DACLs of children created beneath it) may be changed. Do not change the AppContainer LocalAppData root, any ancestor, the real project, a shared runtime, Program Files, Windows directories, or any personal directory.
- The fixture must be unique to one test run and contain only disposable sentinels plus a copied, fixed, trusted Windows executable used to test the execute-access right. No user/plugin code, Python runtime, NumPy, or arbitrary dependency is loaded.
- Keep a supervisor-owned directory handle open without `FILE_SHARE_DELETE` for the entire worker lifetime so the AppContainer cannot rename or remove the fixture root through delete-child rights on its parent. This handle is test containment, not evidence that the fixture-root delete operation was denied by its DACL.

**Proposed DACL policy:**

- Snapshot the fixture root's exact original DACL bytes and whether `SE_DACL_PROTECTED` was set before changing anything.
- Install a protected DACL on that one fixture root. It must contain only narrowly scoped entries: the exact fresh AppContainer package SID receives `FILE_GENERIC_READ | FILE_GENERIC_EXECUTE` with object/container inheritance; the interactive supervisor identity and SYSTEM retain the access required for fixture creation, verification, restoration, and cleanup. Add an `OWNER RIGHTS` (`S-1-3-4`) deny ACE for `WRITE_DAC | WRITE_OWNER` so ownership does not silently give the Worker DACL/owner modification rights. The supervisor must open and retain the fixture-root handle with the required restoration rights before installing this DACL. Do not add `Everyone`, `Users`, `ALL APPLICATION PACKAGES`, or any broad package/group grant.
- Explicitly account for Windows restricted-token and owner-rights semantics. The native probe must verify that the AppContainer cannot obtain supervisor write/DACL rights through the interactive user SID or object ownership, while the supervisor can still create/inspect fixture contents and restore the original DACL through its already-open handle. If the observed token/ACL behavior does not establish that separation, stop and report the result as inconclusive; do not weaken the policy or add broad grants to make the test pass.
- The ACL transaction must hold a stable handle to the fixture root, verify the target identity and NTFS/DACL prerequisites, serialize the transaction, read back the installed DACL/control state, and restore the exact original DACL plus its original protected/unprotected state. Restoration must occur only after the Worker has exited. If the live DACL differs from the exact DACL installed by this transaction, refuse to overwrite the intervening change and preserve the fixture for inspection.
- Child files/directories used for the native checks must be created after the root policy is installed so inheritance is exercised. The supervisor must verify the resulting child DACLs before starting the Worker.

**Native fixed-code checks:**

Allowed checks:
- enumerate/traverse the fixture tree and read sentinel contents;
- open a copied PE test executable with the Windows `FILE_EXECUTE` access right, without launching it as a child process;
- read file attributes and metadata needed by the probe.

Prohibited checks, each expected to fail with a decoded access-denied result:
- create a file or subdirectory;
- write or append to an existing sentinel;
- rename or delete a child file;
- create/remove a nested directory;
- change file attributes or timestamps;
- change the fixture DACL or owner.

The execute check is deliberately an access-right open, not a process launch: the current test Worker has child-process restrictions and a one-process Job limit. Actual interpreter/process execution remains a separate Stage B concern. A generic failure, timeout, skipped operation, or report-transport failure must not be relabeled as access denied.

**Lifecycle and evidence requirements:**

1. Verify the suspended process's AppContainer flag and exact package SID, plus the active Job limits, before resuming the fixed PowerShell probe.
2. Record the fixture path, volume/file identity, exact DACL before/after, DACL protection state, ACE principals/masks/inheritance flags, token identity/group facts relevant to restricted-token and owner-rights evaluation, and each operation's HRESULT/Win32 result.
3. Verify from the supervisor that sentinel hashes and executable hash are unchanged.
4. Terminate/wait for the Worker and prove it has exited before attempting ACL restoration or fixture cleanup.
5. Restore and read back the exact original DACL and protection state; then clean the fixture and AppContainer profile. If worker exit, DACL restoration, or cleanup cannot be verified, preserve the affected artifacts and report the exact residuals rather than deleting or broadening access.
6. Keep the report channel outside the read-only fixture. The report write must not be counted as a Worker filesystem permission success.

**Explicit limitations:** this experiment validates a narrowly scoped ACL policy inside a reachable, per-run AppContainer-owned disposable location. It does not prove that the final installed/shared runtime can be reached from its eventual deployment path, that the runtime can execute under the production Job/process policy, that Python dependencies work, that a hard disk quota is enforced, or that concurrent runs and crash recovery are safe. Those remain separate gates. It does not authorize any ACL change outside the unique disposable fixture.

**Approval boundary (design and implementation scope approved 2026-12-06):** the user explicitly approved implementation and native execution of this exact Stage A2 disposable-fixture experiment. This authorization permits DACL mutation only on the unique fixture root under the fresh AppContainer's LocalAppData, using the policy and restoration procedure above. It does not permit changes to the LocalAppData root or ancestors, shared runtimes/dependencies, project/WDS assets, personal directories, machine policy, or services. It does not authorize Stage B Python/runtime/dependency tests, Stage C concurrency/lifecycle tests, IPC changes, hard-quota relaxation, or production Worker execution. The hard per-execution workspace/disk quota remains mandatory and unchanged.
#### 3C.1 Stage A2 implementation record — code added; verification pending

The following test-only implementation has been added on `work/p2-windows-sandbox`:

- `src/wds_optimizer/algorithm_api/sandbox/windows_acl_probe.py` contains the opt-in native probe, enabled only by `WDS_RUN_WINDOWS_ACL_PROBE_TESTS=1`.
- `tests/test_algorithm_api_sandbox_windows_acl_probe.py` covers the platform/opt-in gates, PowerShell literal quoting, the HRESULT-to-Win32 classifier, and the opt-in native assertions.
- The probe creates a fresh AppContainer profile and a unique fixture directory beneath that profile's LocalAppData. It opens and retains the fixture-root handle without delete sharing, captures the original DACL/protection/owner and file identity, installs a protected DACL, and reads it back before creating child fixtures.
- The fresh AppContainer profile name and exclusive fixture-directory creation make the ACL transaction target unique to one run; no shared DACL is modified or concurrently shared. The fixture handle is checked for stable final-path identity, a non-reparse directory, and local NTFS with persistent ACL support. The package SID receives only `FILE_GENERIC_READ | FILE_GENERIC_EXECUTE` with object/container inheritance. The supervisor user SID and SYSTEM receive the rights needed for trusted fixture management. An OWNER RIGHTS deny ACE denies `WRITE_DAC | WRITE_OWNER`. Only existing explicit basic allow/deny ACEs for principals other than the exact current Package SID are preserved. No inherited ACE is copied into the protected root DACL; every existing ACE for the exact Package SID is replaced by one explicit Read/Execute ACE. Non-canonical or unsupported ACE layouts and inherited `ALL APPLICATION PACKAGES` / `ALL RESTRICTED APPLICATION PACKAGES` ACEs fail closed.
- Child sentinel, copied PowerShell executable, and a locked subdirectory are created after the root DACL is installed. Their inherited package-SID Read/Execute ACE and OWNER RIGHTS deny ACE are checked before the Worker is created.
- The fixed PowerShell Worker checks sentinel read and opens the copied PE file with `CreateFile(FILE_EXECUTE)`; it does not launch that executable. It attempts write, append, file/directory creation, directory removal, rename, delete, attribute change, DACL change, and owner change. Each outcome is classified separately; non-access-denied errors are not treated as successful denial evidence.
- The parent verifies the actual AppContainer flag and exact package SID, compares the Worker user SID with the supervisor SID used in the DACL, records the Worker owner SID, and verifies the configured Job through the existing fixed-code launcher.
- After Worker exit, the parent refuses to overwrite a changed owner or DACL. It restores and reads back the exact original DACL and protection state before deleting the fixture and closing the profile. If Worker exit or restoration cannot be verified, it preserves the fixture/profile for inspection.
- The report includes DACL bytes/hashes and decoded ACE principals, masks and inheritance flags; Worker user/owner and AppContainer identity observations; fixture final path, NTFS volume/file identity; operation HRESULT/Win32 outcomes; and before/after hashes for the sentinel and copied executable.

**Initial verification status:** the developer ran the first implementation locally and reported the failing results recorded in section 3C.2. The corrective revision is now committed to the branch, but no `py_compile`, pytest, `git diff --check`, or native Windows execution has yet been reported for that correction. The native test remains opt-in and must not be rerun until the corrective unit tests pass and a separate recovery decision is made for the preserved fixture. A successful `FILE_EXECUTE` access open proves only that access right on this disposable copy; it does not execute the PE file or prove Python runtime loading. The experiment does not prove shared-runtime reachability, hard disk quota enforcement, concurrency, crash recovery, or production sandbox readiness.

#### 3C.2 Stage A2 first native failure analysis and corrective revision (2026-12-06)

The developer reported the first local Stage A2 run after commit `d516419` as follows:

- Base ACL-probe module: 3 failed, 10 passed, 1 skipped.
- Opt-in native run: 4 failed, 10 passed.
- The native probe preserved its fixture and AppContainer profile because the installed DACL did not pass read-back verification and exact restoration could not be verified. The reported fixture path remains on the developer's machine; the repository does not attempt to modify or clean that preserved artifact.
- The developer's read-only inspection confirmed that the parent AppContainer `AC` directory has an explicit FullControl ACE for the exact Package SID, while SYSTEM, BUILTIN\\Administrators, and the interactive user have inherited FullControl ACEs.
- The protected fixture root had two explicit ACEs for the same Package SID: one FullControl and one ReadAndExecute. Both were reported as `IsInherited=False`. The fixture had no child entries at the time of inspection.

**Root cause identified:** the initial `_build_dacl` implementation copied inherited ACEs from the newly created fixture into a new protected DACL. When the protected DACL was installed, Windows represented those copied grants as explicit ACEs. This carried the parent's FullControl grant for the exact AppContainer Package SID into the protected fixture, alongside the intended Read/Execute grant. The same inheritance transition also explains why comparing the raw installed ACL bytes against the pre-install buffer was not a sound verification strategy.

**Corrective revision committed after the developer's evidence:**

- Do not copy any inherited ACE from the original fixture DACL into the new protected root DACL. Re-add the supervisor user SID and SYSTEM explicitly with the required fixture-management rights.
- Remove every pre-existing ACE for the exact current Package SID, regardless of allow/deny or inherited/explicit status, then add exactly one explicit Package SID Read/Execute ACE with object/container inheritance.
- Continue to reject broad AppContainer package-group ACEs and unsupported/non-canonical source DACLs.
- Validate that the protected root contains no inherited ACEs and exactly one explicit Package SID Read/Execute ACE. Validate that each child inherits exactly one Package SID Read/Execute ACE and the OWNER RIGHTS deny ACE.
- Compare the ACL revision and ordered ACE records for installation/restoration checks rather than comparing unused ACL header/reserved bytes. ACE type, flags, mask, SID, and order remain part of the comparison; this does not ignore a changed access grant.
- Correct the malformed ACL parser test fixtures and make the DACL builder tests provide native ACL-construction stubs instead of depending on uninitialized Windows DLL bindings. Correct the PowerShell static assertion so a comment does not trigger a false positive.

**Verification remains pending:** the developer has not yet pulled or tested this corrective revision. No claim is made that the corrected unit tests or native probe pass. The preserved fixture from the failed run must not be modified manually or subjected to another native test until a separate, controlled recovery plan is reviewed. This corrective revision remains within the approved Stage A2 disposable-fixture implementation scope. It does not authorize Stage B/C, shared-runtime ACL changes, quota relaxation, or production Worker execution.

#### 4. Stage B — Python runtime and numerical dependencies

Only after Stage A is reviewed and its results support proceeding, use a copied/disposable Python runtime to test:
- isolated startup using the intended flags (including -I -S where compatible with the packaging design);
- imports of the exact approved dependencies, initially including NumPy if it remains in the proposed dependency set;
- deterministic numerical computations representative of algorithm workloads.

Use repository-authored fixed test code only. Representative GA/PSO/DE/SADE-like kernels may be included as trusted computation fixtures, but do not load or execute user plugin files. Record any runtime-generated writes, cache attempts, bytecode, temporary files, or dependency behavior. Confirm whether the runtime can remain read/execute-only for the full tested workload.

The exact Python runtime version and approved dependency set still require their own release decision; this experiment must not silently establish a broader dependency policy.

#### 5. Stage C — concurrency and lifecycle

Verify at least two simultaneous Workers with unique per-run identities and fixtures:
- one Worker cannot read or modify another Worker's disposable files;
- no shared writable directory or ACL grant creates cross-run access;
- normal exit cleans profiles, disposable fixtures, and any per-run ACL state;
- forced termination and simulated supervisor interruption do not leave unsafe access grants or persistent writable state;
- cleanup is idempotent and does not remove resources still owned by another active Worker.

The tests must explicitly address how each unique AppContainer SID receives read/execute access to the runtime without granting broad access to unrelated AppContainers. Static broad ACEs are not an acceptable shortcut.

#### 6. Job limits and evidence

Verify the applicable Job Object limits are active for the probe process, including process count, committed job memory, CPU controls, and kill-on-close behavior. Keep the distinction between cumulative Job user-mode CPU time and the independent Supervisor wall-clock deadline. This experiment does not complete the full Supervisor or IPC integration.

Report:
- Windows edition/version/build and test-host configuration;
- AppContainer identity and relevant token properties;
- runtime and dependency versions;
- exact tested paths and filesystem operation matrix;
- Job Object settings and observed behavior;
- concurrency and cleanup outcomes;
- native error codes, skips, timeouts, and inconclusive results;
- all paths and OS-managed effects not covered by the experiment.

A successful no-write result means no tested arbitrary Worker-controlled writable storage was available for the specified workload. It does not mean zero OS disk usage: pagefile activity, OS logs, crash reporting, and other OS-managed effects are separate and must not be conflated with persistent files the Worker can directly create or control.

#### 7. Separate IPC work

An anonymous-pipe transport prototype using explicit handle inheritance is not part of this P2.30 approval. If considered later, it must be a separate design and approval gate. The default remains no inherited handles; if pipe handles are eventually required, use a strict PROC_THREAD_ATTRIBUTE_HANDLE_LIST allowlist and verify that no unrelated application handles are inherited.

#### 8. Success, failure, and decision gate

The experiment is successful only if evidence demonstrates:
- the process is running under the intended AppContainer identity and mandatory Job limits;
- no arbitrary writable storage path is available to the tested Worker workload;
- Python and the approved numerical dependencies execute the representative computations without requiring writable storage;
- WDS internal assets and other runs remain protected according to the accepted policy;
- concurrent runs are isolated;
- normal and forced termination leave no unsafe ACL grants, profiles, or writable artifacts.

Any untested or inconclusive path remains unproven. If the experiment fails, consider only narrowly scoped write exceptions or a revised quota architecture in a later proposal. Do not silently relax the hard quota, widen ACLs, or claim Windows sandbox support.

**The user-approved implementation authorization covers Stage A and the narrowly scoped Stage A2 fixed-code PowerShell ACL probe. Stage A2 may mutate only its unique disposable fixture DACL under the fresh AppContainer LocalAppData and must restore it exactly before cleanup. It does not authorize Stage B Python/runtime/dependency tests, Stage C concurrency/lifecycle tests, IPC changes, hard-quota relaxation, shared-runtime or production ACL changes, or production Worker execution. Each remains a separate approval gate. The production Worker remains suspended.**
