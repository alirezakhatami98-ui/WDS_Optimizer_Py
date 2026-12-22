
# Algorithm API v2 — Contract and Development Roadmap

**Project:** WDS Optimizer  
**Status:** Living technical specification  
**Target:** v1.0.0  
**Last updated:** 2026-12-21

---

## 1. Purpose and Product Vision

### 1.1 Primary Product Goal

The primary goal of this development effort is to provide a secure, transparent, and user-friendly plugin system that allows WDS Optimizer users to create, import, inspect, edit, validate, and execute their own optimization algorithms without modifying the application's core code.

Users should be able to work with optimization code directly through the GUI.

The intended user experience includes:

- Importing a custom algorithm from a file.
- Giving the algorithm a name and a meaningful description.
- Viewing and editing algorithm source code through an integrated code editor.
- Managing built-in and custom algorithms through clear, dedicated GUI dialogs.
- Validating custom algorithms before execution.
- Executing custom code in an isolated environment with appropriate security restrictions.
- Receiving meaningful validation errors, execution errors, and progress information.
- Reusing built-in algorithms as reference templates when developing custom algorithms.

The code editor should provide a professional editing experience, preferably similar to Monaco Editor, subject to Streamlit integration and implementation feasibility.

### 1.2 Constraint Handling Is Also Part of the Product Goal

The system must not make optimization algorithms the only user-visible extension point.

Constraint handling is another important part of the optimization process. Users should be able to understand how constraints and penalties influence the optimization process.

The GUI should therefore provide a clear and separate workflow for:

- Selecting and configuring constraint handling.
- Selecting and managing optimization algorithms.
- Inspecting the relevant source code and descriptions.
- Understanding how algorithms interact with constraint handling.

Custom constraint policies are not part of the v1.0.0 public plugin scope. The initial implementation uses the supported built-in constraint policies.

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
- Internal optimization arrays or dictionaries
- `InitialD`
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
- Units follow `problem.units`.

Failure sentinel:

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
- `category`
- `paper_faithful`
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

better = evaluator.prefers(result_a, result_b)
```

Read-only properties:

```python
evaluator.nfe
evaluator.n_sim
```

### 7.2 Single Candidate Evaluation

`evaluate()` accepts a one-dimensional integer candidate.

Validation rules:

- Candidate must be one-dimensional.- Candidate length must equal `NVar`.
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

- Non-finite pressure or velocity arrays represent hydraulic failure.
- Finite negative pressures are valid numerical outputs and must be passed to constraint evaluation.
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

The exact sandbox technology and operating-system strategy remain OPEN.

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

The shared public restart-on-stagnation feature has been removed from
the built-in configuration/API and experiment, persistence, and reporting
contracts. Custom algorithms may implement private restart strategies
internally, but these are not shared controls or public restart diagnostics.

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
| AlgorithmConfig | IMPLEMENTED | `tests/test_algorithm_api_config.py` |
| AlgorithmContext | IMPLEMENTED | `tests/test_algorithm_api_context.py` |
| Algorithm Metadata | IMPLEMENTED | `tests/test_algorithm_api_metadata.py` |
| Single-candidate evaluation | IMPLEMENTED | `tests/test_algorithm_api_evaluator.py` |
| Run-scoped hydraulic cache | IMPLEMENTED | Evaluator cache and isolation tests |
| Standard Runner | IMPLEMENTED | `tests/test_algorithm_api_runner.py` |

Historical verification results (before E7):

- `tests/test_algorithm_api_config.py`: 49 passed.
- API model, context, metadata, and config test group: 224 passed.
- `tests/test_algorithm_api_evaluator.py`: 56 passed.
- Full test suite: 655 passed, 8 deselected.

These results are historical and predate E7. They are retained
for implementation history; the latest verification results are
recorded in Section 19.
### 13.2 Accepted but Implementation Not Yet Verified

- Built-in algorithm migration.
- Plugin Registry and lifecycle.
- Isolated plugin execution.
- GUI plugin management dialogs.
- Integrated code editor.
- Reference template experience.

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

The following topics must not be treated as finalized until explicitly resolved.

| Topic | Status | Next action |
|---|---|---|
| Exact WNTR/EPANET hydraulic error classification | ACCEPTED — implementation pending verification | Implement the approved classification and verify it with tests |
| Fast solver fallback exception policy | OPEN | Distinguish compatibility failures from unexpected failures |
| Plugin sandbox technology | OPEN | Evaluate realistic process and resource isolation |
| Sandbox filesystem and network restrictions | OPEN | Define security boundary |
| Plugin timeout and memory limits | OPEN | Define enforceable limits |
| Plugin process communication | OPEN | Design serialization and IPC |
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
- Update the current position and next work package.
- Add new decisions to the relevant contract section rather than
  leaving them only in conversation history.

Do not delete historical test evidence. Label it with its date or
identify it as superseded when newer evidence becomes available.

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
- Full test suite: 640 passed, 8 deselected.
- `git diff --check`: no errors.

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
- Independent cost calculation and constraint evaluation.
- Constraint recomputation on cache hits.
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
  `pytest tests -q`
  — 681 passed, 8 deselected.
- `git diff --check`: no errors.

**Completion record**

- Initial implementation commit: `3b199e3`
- Validation fix commit: `0daee1a`
- Branch: `work/e6-standard-runner`
- Remote push: completed.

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

`build_problem()` → `_build_evaluator()` → `run_algorithm()`→ `Evaluator` → hydraulic backend.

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

- Branch: `work/e7-end-to-end-integration`
- Implementation commit: `3109078`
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
- **P2:** Sandbox architecture, process isolation, and enforceable resource
  restrictions.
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

**Implementation status: IMPLEMENTED — VERIFICATION PASSED; FINAL REVIEW PENDING**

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
- Do not modify any other registered entry.
- Permit registration of the same identifier again after successful removal.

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
- Metadata validation exceptions (`TypeError` and `ValueError`) propagate unchanged.
- The base exception provides a common type for Registry-specific errors.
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

**Implemented files:**
- `src/wds_optimizer/algorithm_api/registry.py`
- `tests/test_algorithm_api_registry.py`

The implementation provides the instance-based in-memory Registry, the documented exception hierarchy, metadata validation through the existing validator, duplicate identifier protection, deep-copy isolation, ordered listing, and the specified lookup and unregistration behavior. No Runner, sandbox, plugin loading, built-in migration, or GUI integration was added.

**Local verification reported by the developer (2026-12-01):**

- `pytest tests/test_algorithm_api_registry.py -q` — 36 passed.
- `pytest tests -q -k "algorithm_api"` — 360 passed, 369 deselected.
- `pytest tests -q` — 721 passed, 8 deselected.
- `git diff --check` — no errors reported.

The implementation and test suite are present on the branch, and the reported focused, API v2, and full-suite tests pass. Final code/documentation review and pull-request review remain pending. P1 must not be marked complete or merged until those steps are finished.

---

## P1 Work-Package Roadmap Entry

**P1 — Plugin Registry and Lifecycle**

- Architectural status: ACCEPTED.
- Implementation status: IMPLEMENTED; local verification passed; final review pending.
- Scope and Acceptance Criteria: Defined in Section P1.
- Implementation branch: `work/p1-plugin-registry`.
- Implementation commits: `dd0e629`, `92e069c`.
- Next action: Complete final code/documentation review, then prepare the P1 pull request.

P1 must not include algorithm execution, sandboxing, process isolation, or GUI integration.

P2 remains responsible for sandbox architecture and enforceable process/resource restrictions. P3 remains responsible for standard execution of custom plugins through the Runner.

---

## 19. Current Development Position

**Last verified: 2026-12-22**  
**Verification branch:** `feature/b1-builtin-algorithms-api-v2`  
**Verified implementation baseline before this status update:** `0f2f9cd9023972040457e7444b6035b1f59160a2`

This section supersedes earlier roadmap status statements in this document. Historical implementation records remain for traceability; they are not the current status.

### 19.1 Completed Work Packages

| Work package | Status | Current result |
|---|---|---|
| E1–E7 | **COMPLETED** | Public API v2 models, runtime, hydraulic backend, Evaluator, cache, cancellation, construction factory, standard Runner, and regression integration. |
| P1 | **COMPLETED** | Instance-based metadata Registry with validation, duplicate protection, deep-copy isolation, and ordered lifecycle operations. |
| P2 | **COMPLETED** | Plugin worker isolation, Windows Job Object resource controls, process-tree termination, guard hooks, consent/trust workflow, and worker-side inspection. |
| P3 | **COMPLETED** | API v2 plugin inspection, registration, parameter resolution, strict wire protocol, Host-side evaluation, and execution through the standard API v2 Runner. |
| B1 | **COMPLETED** | GA, PSO, DE, and SADE migrated to API v2; shared Restart functionality removed; backward reading of legacy snapshot/history data retained. |

P2 sandbox execution is enabled by default; `WDS_PLUGIN_SANDBOX=0` is the explicit opt-out. The sandbox is a defense-in-depth boundary, not a claim that arbitrary Python code is absolutely contained.

### 19.2 Remaining Work Packages

| ID | Work package | Status | What remains |
|---|---|---|---|
| G1 | Algorithm management dialog | **NOT STARTED** | Design and implement the dedicated GUI workflow for selecting, importing, and managing built-in and custom algorithms. |
| G2 | Constraint Handling dialog | **NOT STARTED** | Design and implement the constraint-policy workflow. Initial public scope remains limited to supported built-in policies. |
| G3 | Code editor, source management, and validation | **NOT STARTED** | Define source viewing/editing, persistence, validation, and error presentation; evaluate Streamlit editor integration before selecting technology. |

G1–G3 remain separate packages. No GUI implementation is implied or approved by completion of P3 or B1. The next package should be selected only after the intended GUI direction and acceptance criteria are agreed.

### 19.3 Current API and Execution Boundaries

The API v2 execution contract is shared by built-in algorithms and API v2 plugins:

```python
def run(problem, config, *, evaluator, context):
    ...
    return AlgorithmResult(...)
```

- The Host owns the real Evaluator, hydraulic execution, cache, evaluation counters, constraint-policy comparisons, and final result validation.
- Algorithms use `Evaluator` for candidate evaluation/comparison and `AlgorithmContext` for RNG, progress, and cancellation.
- API v2 plugins execute in the sandbox Worker; the Worker cannot supply trusted evaluation results or generic counters.
- API v1 plugin compatibility remains supported through its separate compatibility path.
- Built-in GA, PSO, DE, and SADE use the API v2 contract and standard execution path; their legacy entrypoints remain only where required for compatibility and regression support.

### 19.4 Verification and Evidence Policy

The completion claims below are tied to recorded local commands, benchmark comparisons, and GitHub Actions runs. Historical results from earlier work packages remain historical and must not be represented as fresh verification of a later commit.

For future work packages:

- Inspect the current branch implementation before editing.
- Define acceptance criteria before implementation.
- Add focused tests for new behavior and compatibility boundaries.
- Run relevant API v2 and regression tests, followed by the full suite when appropriate.
- Run `git diff --check`.
- Record the actual command output, commit SHA, and verified branch.
- Do not mark work complete based only on code presence or isolated tests.

---

## 20. B1 Completion Record — Built-in Algorithms on API v2

**Status: COMPLETED**  
**Implementation branch:** `feature/b1-builtin-algorithms-api-v2`  
**Restart-removal implementation commit:** `0f2f9cd9023972040457e7444b6035b1f59160a2`  
**Completion verification date:** 2026-12-22

### 20.1 Scope Delivered

B1 migrated all four built-in optimizers to the public Algorithm API v2 execution model:

- **GA:** API v2 entrypoint, Host-owned Evaluator, context-provided RNG/progress/cancellation, and API v2 regression coverage.
- **PSO:** API v2 entrypoint and metadata; public Evaluator and AlgorithmContext integration; legacy cancellation compatibility retained.
- **DE:** API v2 entrypoint and metadata; public Evaluator and AlgorithmContext integration; deterministic candidate behavior and cancellation coverage.
- **SADE:** API v2 entrypoint and metadata; adaptive per-individual F/CR behavior, Deb selection, clipping, convergence behavior, and the independent stagnation safeguard retained.

All four algorithms use the standard API v2 execution boundary. The Host, not an algorithm, owns hydraulic evaluation and generic evaluation counters.

### 20.2 Shared Restart Removal

The shared Restart-on-stagnation feature was removed from the product and execution contract:

- Removed `RestartConfig` and `AlgorithmConfig.Restart`.
- Removed shared restart branches from GA, PSO, DE, and SADE.
- Removed restart controls from the public API, GUI, experiment configuration/results, sensitivity runners, statistics, reports, and sandbox result metadata.
- Removed `restart_gens` and `epoch_bests` from current result/reporting output.
- New snapshots and history entries omit obsolete restart settings and restart-history fields.
- Legacy snapshots and history files containing those keys remain readable; the obsolete values are ignored.
- SADE's `StagnationMax` remains supported. It is an independent stagnation safeguard, not the removed shared Restart feature.
- The migration benchmark scripts no longer assign the deleted configuration field or emit a current `restart_enabled` setting.

Historical changelog entries, compatibility tests/fixtures, and the explicit statement that generic restart diagnostics are outside the API contract may still contain the word “restart”. These are historical or compatibility references, not active configuration or execution features. In particular, legacy snapshot/history test fixtures intentionally retain old keys to verify backward compatibility.

### 20.3 Behavioral Equivalence Evidence

Controlled migration benchmarks compared legacy and API v2 execution using paired seeds on the Two-loop and Hanoi networks. The comparisons were run with the shared Restart feature disabled in the pre-removal baseline. The compared result fields included seed, status, cost, feasibility, NFE, N_SIM, NFE-to-best, selected diameters, convergence/algorithm diagnostics, and independent hydraulic validation. Runtime was excluded from exact-equivalence assertions because it is environment-sensitive.

| Algorithm | Networks | Paired runs | Exact behavioral comparison |
|---|---|---:|---|
| PSO | Two-loop and Hanoi | 10 | **PASS** — all compared fields matched for all paired seeds. |
| DE | Two-loop and Hanoi | 10 | **PASS** — zero mismatches across the paired records. |
| SADE | Two-loop and Hanoi | 10 | **PASS** — exact equivalence on all compared fields. |
| GA | API v2 regression and integration tests | Covered by test suite | Full test suite and API v2 regression tests pass; no separate paired migration benchmark is claimed in this record. |

For PSO, DE, and SADE, all benchmark runs also passed the independent hydraulic feasibility/convergence checks recorded by their benchmark procedures. These compact paired runs establish migration equivalence for the tested configurations; they are not publication-grade optimization studies and do not establish general performance superiority.

The benchmark JSON artifacts generated during local verification are retained in the developer's local `artifacts/` directory. They are not part of the tracked source changes.

### 20.4 Final Verification

**Developer-reported local verification on Windows, 2026-12-22:**

- `python -m py_compile` on the changed core API, algorithm, persistence, reporting, GUI, and sensitivity modules — passed.
- `pytest -q` — **1074 passed, 1 skipped, 8 deselected** in **264.45 seconds**.
- `git diff --check` — passed with no whitespace errors.
- `git status --short --branch` — branch aligned with `origin/feature/b1-builtin-algorithms-api-v2`; the only untracked path reported was the intentionally retained local `artifacts/` directory.

**GitHub Actions for the Restart-removal implementation commit `0f2f9cd`:**

- Lint — success.
- Full pytest on `windows-latest`, Python 3.12 — success.
- Full pytest on `ubuntu-latest`, Python 3.12 — success.
- Linux CLI smoke test — success.

The benchmark-script cleanup following that verification only removes obsolete Restart assignments/metadata from the three migration scripts; the historical benchmark result files are left untouched. The final documentation and script-cleanup commits must still pass the branch's normal CI before the branch is treated as fully current.

### 20.5 B1 Acceptance Summary

| Acceptance area | Result |
|---|---|
| GA, PSO, DE, SADE migrated to API v2 | **PASS** |
| Host-owned evaluation and API v2 context usage | **PASS** |
| Shared Restart removed from active runtime/public configuration | **PASS** |
| SADE `StagnationMax` preserved | **PASS** |
| Legacy snapshot/history read compatibility | **PASS** |
| New snapshot/history omit obsolete fields | **PASS** |
| Paired behavioral equivalence for PSO, DE, and SADE | **PASS** |
| Full local test suite | **PASS** |
| Windows and Ubuntu CI plus Linux CLI smoke | **PASS** |

B1 is complete. This record does not authorize GUI work packages G1–G3; those remain pending a separate design decision and acceptance criteria.
