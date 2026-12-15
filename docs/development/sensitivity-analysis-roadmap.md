# Sensitivity Analysis — Design and Development Roadmap

**Status:** Draft for review  
**Branch:** `feature/sensitivity-analysis`  
**Document type:** Living design / execution plan  
**Last reviewed:** 2026-12-16

> This document is the working source of truth for the Sensitivity Analysis workstream. It is intentionally revisable: decisions may be changed when code inspection, numerical experiments, benchmark evidence, or review reveals a better approach. Update the decision log and acceptance criteria when changing scope.

## 1. Purpose

Develop scientifically defensible analysis capabilities around the hydraulic and optimization models in WDS Optimizer, while preserving existing public APIs and keeping the work independent of the Windows sandbox unless a concrete requirement proves otherwise.

The work must distinguish three questions that are related but not interchangeable:

1. **Algorithm-parameter sensitivity:** How do optimizer settings (population size, generations, algorithm parameters, seeds, run count) affect optimization performance?
2. **Hydraulic-model sensitivity:** How do physical/network input parameters affect hydraulic outputs for a specified network design?
3. **Optimal-design sensitivity:** How do changes in physical assumptions or model inputs affect the resulting optimized design, objective value, and feasibility?

The existing `wds_optimizer.sensitivity` implementation primarily addresses the first question. It must not be presented as a complete solution to the second or third.

## 2. Current repository baseline

The following is the observed starting point on `feature/sensitivity-analysis`. Re-check the branch before implementation if its head has moved.

### 2.1 Existing sensitivity functionality

Relevant modules include:

- `src/wds_optimizer/sensitivity/config.py`
- `src/wds_optimizer/sensitivity/runner.py`
- `src/wds_optimizer/sensitivity/batch.py`
- `src/wds_optimizer/reporting/sensitivity.py`

Existing tests include:

- `tests/test_sensitivity_dynamic.py`
- `tests/test_sensitivity_batch.py`

This capability sweeps optimizer configurations and aggregates optimization-run outcomes. It is useful for algorithm tuning, but its recommendations/summary statistics must not be interpreted as hydraulic sensitivity indices or formal statistical evidence unless separately justified.

### 2.2 Hydraulic and optimization architecture

Relevant existing components inspected:

- `src/wds_optimizer/hydraulics/backend.py`
- `src/wds_optimizer/hydraulics/simulation.py`
- `src/wds_optimizer/hydraulics/results.py`
- `src/wds_optimizer/hydraulics/fast_solver.py`
- `src/wds_optimizer/algorithm_api/evaluator.py`
- `src/wds_optimizer/algorithm_api/models.py`
- `src/wds_optimizer/algorithm_api/runtime.py`
- `src/wds_optimizer/optimization/problem.py`
- `src/wds_optimizer/optimization/cost.py`
- `src/wds_optimizer/api.py`

Important architectural observations:

- The hydraulic backend has WNTR and EPANET Toolkit execution paths, with a common hydraulic-result abstraction.
- The public API provides `load_network_isolated(inp_path)`, which parses a fresh mutable network copy. This is a promising basis for scenario isolation; its use in a new analysis runner still requires explicit mutation-isolation and repeatability tests.
- The current optimization representation selects a diameter option for each variable pipe. The cost helper calculates cost for the variable pipes using selected unit costs and pipe lengths.
- The current hydraulic simulation helper extracts the first result row. It is therefore not, by itself, a time-series/EPS analysis interface. Any claim about daily patterns, tank evolution, controls, or worst-case values over a simulation horizon requires a separate time-aware design and validation.
- Existing API v2 models are immutable at the public data-model boundary, but that alone does not prove that all underlying WNTR/EPANET scenario state is isolated.

### 2.3 Baseline test evidence

On 2026-12-14, the following command was run locally:

```powershell
pytest tests/test_sensitivity_dynamic.py tests/test_sensitivity_batch.py tests/test_sensitivity_pipeline.py tests/test_hydraulic_backend.py tests/test_fast_solver.py -q
```

Observed result: **101 passed in 22.02s**.

This is a baseline for the selected test set only. It is not evidence that the full repository suite passed, nor does it validate new sensitivity-analysis mathematics.

### 2.4 Benchmark inventory and scope

Available INP files:

- `benchmarks/hanoi/hanoi.inp`
- `benchmarks/twoloop/twoloop.inp`
- `benchmarks/nytp/nytp.inp`

Initial validation scope:

- **Hanoi:** primary reference network.
- **Two-loop:** second reference network with a different topology and smaller scale.
- **NYTP:** deferred until its parallel-pipe design formulation and the current optimizer's representation are reconciled.

The current benchmark verification tests document Hanoi and Two-loop as the standard optimization benchmarks. Do not silently add NYTP to this validation tier before the formulation gap is resolved.

## 3. Scientific scope and terminology

### 3.1 Hydraulic-model sensitivity

For a fixed design and baseline parameter vector (x), evaluate a response (y=f(x)), where (x) may contain physical/network inputs and (y) contains explicitly selected hydraulic responses.

Candidate input parameters, subject to model support and review:

- nodal demand or demand multiplier;
- pipe roughness (with the applicable head-loss formulation made explicit);
- reservoir head / boundary head;
- selected pipe or node attributes supported by the network model.

Candidate responses:

- pressure at named junctions;
- velocity and flow at named links;
- minimum/maximum pressure and velocity over a clearly defined set;
- network-level feasibility/constraint margins;
- convergence status and warnings, reported separately from physical response values.

The first implementation must use a fixed, explicit design. It must not silently optimize the network between perturbations.

### 3.2 Optimal-design sensitivity

For a perturbed input scenario (x_s), solve the optimization problem and compare the resulting design and objective with the baseline optimization.

This is a nested computational experiment: every scenario may require multiple stochastic optimization runs. Separate:
- variation due to the physical scenario;
- variation due to optimizer randomness / seed;
- numerical or solver failure.

Use matched seeds and repeated runs where appropriate. A single optimization run per scenario is not sufficient evidence for a robust conclusion when the optimizer is stochastic.

### 3.3 Algorithm-parameter sensitivity

Keep the existing algorithm-parameter sweep capability conceptually separate. Its metrics may include objective value, feasibility, runtime, convergence, and run-to-run dispersion. Any changes to this subsystem should preserve existing behavior unless a separately reviewed migration is approved.

## 4. Method selection

Methods are selected according to the scientific question, not simply because they are available.

### 4.1 First method: local finite differences / OAT

Start with One-At-a-Time perturbations and finite-difference estimates around a declared baseline.

For input (x_i), a central-difference estimate (when both sides are valid) is:

[
S_i^{mathrm{abs}} approx

rac{f(x_i+h_i)-f(x_i-h_i)}{2h_i}
]

A dimensionless standardized form may be reported as:

[
S_i^{mathrm{rel}} approx

rac{x_i}{f(x)} S_i^{mathrm{abs}}
]

The implementation must define behavior when (x_i=0), (f(x)=0), outputs change sign, or a perturbation violates physical/model bounds. Prefer a documented alternative normalization or report the absolute derivative rather than emitting misleading infinities.

Use one-sided differences when a valid central perturbation is impossible near a bound, and identify the method in the result. Perturbation size must be parameter-specific and scale-aware. Sensitivity conclusions must be checked for step-size stability; one arbitrary step size is not sufficient.

OAT is a local diagnostic. It does not quantify global sensitivity or interactions between inputs.

### 4.2 Later method: Morris screening

Consider Morris elementary effects when the number of uncertain inputs is large and a computationally economical global screening method is needed. Define parameter ranges and scaling before sampling. Report at least the mean absolute elementary effect and its dispersion, with interpretation limits stated.

### 4.3 Later method: Sobol variance-based indices

Consider Sobol first-order and total-order indices only after:
- defensible marginal input distributions/ranges have been specified;
- dependencies/correlations between inputs have been addressed;
- the response is well-defined and sufficiently repeatable;
- the sampling design and computational budget are documented.

Do not assume independent inputs when physical or operational dependencies make that assumption invalid. Report estimator, sample design, convergence diagnostics, and uncertainty/confidence intervals where supported.

### 4.4 Uncertainty propagation is not itself a sensitivity index

Monte Carlo or other sampling may be used to propagate uncertainty through the model. The resulting output distribution describes uncertainty propagation; it does not, by itself, attribute output variance to individual inputs. Keep this distinction explicit in APIs and reports.

## 5. Proposed execution architecture

The following is a design direction, not yet an approved public API.

1. **Baseline specification:** immutable description of the input network, design, parameter values, units, solver/backend, and requested response metrics.
2. **Scenario specification:** named parameter perturbations with validated values and provenance.
3. **Isolated scenario construction:** create a fresh network/model instance for each scenario from the same baseline source; never reuse a mutated model across scenarios unless isolation is proven.
4. **Parameter application:** use explicit, typed parameter adapters rather than arbitrary attribute paths or unvalidated string mutation.
5. **Hydraulic evaluation:** run through the existing hydraulic backend abstraction where its semantics match the requested analysis.
6. **Response extraction:** preserve node/link identifiers and units; distinguish missing/invalid outputs from valid numerical values.
7. **Sensitivity estimation:** calculate local derivatives or later global indices from the scenario results.
8. **Reporting:** include baseline, perturbations, raw scenario outputs, derived metrics, solver metadata, warnings, and method assumptions.

### 5.1 API compatibility

- Prefer additive internal modules and new opt-in API surfaces.
- Do not change the meaning or return contract of existing `run_hydraulic_simulation`, `HydraulicResult`, `Evaluator`, or public API v2 models without a separate compatibility review.
- Do not couple this work to the Windows sandbox, plugin execution, or process isolation architecture without a demonstrated technical need.
- Keep GUI/reporting integration downstream of a stable analysis result model.
- Decide public naming, serialization, and versioning only after the first vertical slice has been validated.

### 5.2 Failure semantics
A scenario that fails to converge must not be silently converted into a plausible numeric response or silently dropped from a sensitivity estimate.

Represent at least:
- scenario identity and parameter values;
- success/failure and convergence status;
- solver warnings/errors;
- response availability;
- reason for exclusion from a particular estimator, if excluded.

Define estimator behavior when one or more perturbation runs fail. In particular, do not calculate a central derivative from only one successful side without explicitly switching to and labelling a valid one-sided method.

## 6. Benchmark and validation strategy

### Phase A networks: Hanoi and Two-loop

Use both networks for the first hydraulic sensitivity vertical slice. Establish baseline hydraulic results and verify that:
- repeated baseline evaluations are stable within a declared numerical tolerance;
- scenario runs do not mutate the baseline network or contaminate one another;
- parameter perturbations affect only the intended network attributes;
- node and link names remain aligned with returned arrays;
- units are consistent and explicit;
- WNTR and fast EPANET backends agree within a documented tolerance for supported steady-state cases;
- expected monotonic/physical checks are selected only where theory and network conditions justify them.

Do not assume every output is monotonic under every network condition. Record the physical assumptions behind each validation assertion.

### NYTP deferred gate: parallel-pipe formulation

NYTP is not merely another topology fixture. Its documented reference formulation includes adding a parallel pipe while retaining the existing pipe. For an existing pipe diameter (D_{mathrm{existing}}) and a new parallel pipe diameter (D_{mathrm{new}}), the documented equivalent-diameter relation is:

[
D_{mathrm{eq}} =
left(D_{mathrm{existing}}^{2.63}
+ D_{mathrm{new}}^{2.63}
ight)^{1/2.63}
]

The associated cost is assigned to the added pipe, rather than treating the decision as a simple replacement of the original pipe diameter.

The current optimization representation is a diameter-option selection for each variable pipe, and the current cost helper prices selected variable pipes by their full lengths. This is not automatically equivalent to the NYTP duplication formulation.

Before NYTP can become a validated optimization benchmark, a separate design task must decide and test:
- how an existing pipe and its added parallel pipe are represented;
- whether a decision variable means replacement, duplication, or another operation;
- how parallel links are identified and retain stable identities;
- how equivalent hydraulic capacity is represented in the simulator (explicit parallel links versus a validated equivalent representation);
- how the cost of the added pipe is calculated;
- how constraints and result reporting map back to original and added links;
- how the implementation is checked against the published reference formulation and values.

NYTP may be used earlier for read-only network-structure inspection or hydraulic characterization, but such use must not be described as validation of the parallel-pipe optimization formulation.

## 7. Work phases and acceptance criteria

### Phase 0 — Design contract and baseline audit
**Status: Complete**

Tasks:
- [x] Identify existing algorithm-parameter sensitivity modules and tests.
- [x] Inspect hydraulic backend, result abstraction, evaluator, and isolated network loader.
- [x] Record available Hanoi, Two-loop, and NYTP INP files.
- [x] Record the selected local baseline test result (101 passed).
- [x] Confirm exact hydraulic simulation mode and time semantics for the first release.
- [x] Confirm supported physical parameter adapters and their units.
- [x] Specify the first response metrics and node/link selection rules.
- [x] Specify perturbation bounds, step-size policy, and failure handling.
- [x] Review this document and approve the Phase 1 scope.

Acceptance:
- A reviewer can state exactly what is perturbed, what is held fixed, what is measured, and under which solver/simulation assumptions.
- No ambiguity remains between algorithm sensitivity, hydraulic sensitivity, and optimal-design sensitivity.

### Phase 1 — Local hydraulic sensitivity vertical slice
**Status: Complete**

Tasks:
- [x] Implement a minimal scenario/result model.
- [x] Implement isolated scenario construction and a small explicit set of parameter adapters.
- [x] Implement baseline + OAT perturbations and finite-difference estimates.
- [x] Preserve raw scenario results and method metadata.
- [x] Add deterministic unit tests using controlled/fake solver responses.
- [x] Add integration tests using Hanoi and Two-loop.

Acceptance:
- Baseline model is not mutated by scenario execution.
- Repeated scenarios are independent and reproducible within declared tolerances.
- Derivatives match analytic or hand-computed fixtures.
- Boundary and solver-failure cases are explicitly tested.
- Existing public API behavior remains unchanged.
- The analysis result model explicitly identifies local OAT estimates and does not imply global sensitivity; polished report/GUI integration remains Phase 6 work.

### Phase 2 — Robustness and physical validation
**Status: Complete**

Tasks:
- [x] Add a two-scale OAT check for the selected-set minimum-pressure derivative across all three parameter families and both benchmark networks (5% relative tolerance; local consistency only).
- [x] Add exact-repeat OAT checks comparing raw baseline/minus/plus responses and all derivatives on both benchmark networks.
- [x] Add Fast EPANET signed-flow extraction in SI m³/s and compare baseline pressure, signed flow, and velocity against WNTR on both benchmark networks (28 focused tests and 96 integrated tests confirmed locally).
- [x] Add a Fast scenario runner that initializes EPANET from each already-isolated, physically perturbed WNTR scenario; this avoids introducing mutable Toolkit setters for demand, roughness, and reservoir head.
- [x] Cross-validate Fast OAT baseline/minus/plus responses and derivatives against WNTR for each physical parameter family on Hanoi and Two-loop. The six-case matrix compares pressure, signed flow, velocity, and all finite-difference derivatives.
- [x] Add unit, parameter-bound, and identifier-alignment regression coverage exposed during validation; the runner fixture was corrected to provide explicit junction/pipe inventories while production ID validation remained strict.
- [x] Run the pipe continuity identity and uniform-reservoir-head translation invariants on both benchmark networks and both explicit backends; the user confirmed the benchmark matrix (14 passed) and integrated focused regression set (102 passed).
- [x] Validate two-scale stability for every selected pressure, signed-flow, and velocity derivative, as well as both aggregate responses, on the six network/parameter combinations (user-confirmed benchmark suite: 14 passed; integrated focused regression set: 102 passed).
- [x] Document the current support matrix, unsupported parameter classes, and interpretation limits in the Phase 1 technical contract.

Acceptance:
- Numerical tolerances and their rationale are documented.
- Discrepancies between backends are explained or treated as blockers.
- No sensitivity estimate is emitted without sufficient valid scenario data.

### Phase 3 — Optimal-design sensitivity
**Status: Design draft created; implementation not started**

Design document: `docs/development/optimal-design-sensitivity-phase3-design.md`

Approved direction:
- [x] Use SADE as the sole reference optimizer in the initial study; defer GA/PSO/DE comparison to a separate study.
- [x] Retain Hanoi and Two-loop as the initial networks and demand multiplier, Hazen–Williams roughness, and reservoir-head delta as the physical parameter families.
- [x] Use a three-stage experiment: baseline optimization, fixed-design evaluation under physical scenarios, and re-optimization under each physical scenario.
- [x] Use matched seeds and a 10-seed operational pilot followed by a main study targeting at least 30 matched seeds, subject to precision/runtime review.

Design tasks still open before the main experiment:
- [ ] Select and justify network-specific lower/upper engineering scenario values; do not reuse Phase 1 finite-difference steps as physical uncertainty ranges.
- [ ] Freeze SADE population/generation/restart/convergence settings and constraint policy.
- [ ] Select one explicit hydraulic backend and define fail/fallback handling; do not silently mix backend results.
- [ ] Finalize paired uncertainty intervals and multiple-comparison handling.
- [ ] Implement and test a private per-seed scenario runner with fresh network/problem/cache/solver state.
- [ ] Preserve per-run raw hydraulic responses and per-constraint margins in addition to the current RunRecord summary fields.

Architecture findings that constrain implementation:
- `run_experiment` generates a deterministic run-seed list from `experiment_seed` and `number_of_runs`; repeated calls with the same inputs produce the same sequence, and each `RunRecord` stores its actual seed.
- `run_experiment` reuses one mutable problem dictionary across its runs. `evaluate_population` caches the Fast Solver on that dictionary under `_solver`; the WNTR path also uses the network held by that problem.
- The current run record does not retain per-run raw pressure/velocity arrays or per-family constraint margins.
- Therefore the Phase 3 runner must guarantee fresh scenario × seed state and complete post-run hydraulic evidence. Do not assume that scenario-level `run_experiment` calls alone satisfy this contract.

Acceptance:
- Reports expose scenario definitions, matched seed list, run counts, status/failure denominators, dispersion, and backend identity.
- Fixed-design cost is invariant across physical scenarios when diameter choices, lengths, and unit costs are unchanged.
- Baseline and perturbed optimization configurations are identical except for the declared physical parameter scenario and matched seed.
- No cross-scenario or cross-seed mutable network, solver, or cache state is shared.
- Conclusions are not based on a single stochastic run where repeated runs are required.
- The 10-seed pilot is treated as operational/descriptive, not as statistically conclusive evidence.

### Phase 4 — Global screening and variance-based analysis
**Status: Not started**

Tasks:
- Evaluate Morris screening for high-dimensional input sets.
- Define probability/range assumptions and dependency handling before Sobol analysis.
- Implement sampling, estimators, diagnostics, and uncertainty reporting only after review.

Acceptance:
- Sampling assumptions and estimator definitions are documented.
- Convergence/precision diagnostics are included.
- Correlated inputs are not treated as independent without explicit justification.

### Phase 5 — NYTP parallel-pipe optimization support
**Status: Deferred; separate formulation workstream**

Tasks:
- Specify a mathematical decision model for pipe duplication.
- Design data representation and cost accounting.
- Implement simulator mapping and result traceability.
- Validate against the published NYTP reference formulation.

Acceptance:
- Parallel-pipe decisions are represented without conflating duplication with replacement.
- Hydraulic equivalence and cost accounting are independently tested.
- Published reference results are reproduced within a documented tolerance before NYTP is promoted to the standard benchmark tier.

### Phase 6 — Reporting and product integration
**Status: Not started**

Tasks:
- Stabilize result schema and serialization.
- Add report tables/plots with units, scenario provenance, and uncertainty/failure disclosure.
- Integrate with GUI/API only after core analysis contracts are stable.

Acceptance:
- Every reported value can be traced to its baseline, scenario, method, and solver metadata.
- Existing reports and APIs remain compatible.

## 8. Test strategy

Use a layered test suite:

1. **Pure mathematical unit tests:** finite-difference formulas, normalization, bounds, invalid values, estimator edge cases.
2. **Scenario construction tests:** parameter adapters, units, model isolation, stable identifiers.
3. **Backend contract tests:** common result semantics, convergence/failure behavior, resource cleanup.
4. **Benchmark integration tests:** Hanoi and Two-loop with documented tolerances.
5. **Regression tests:** existing sensitivity, hydraulic backend, fast solver, and optimization tests.
6. **Statistical validation tests:** synthetic functions with known derivatives or known sensitivity indices before applying methods to real networks.

Do not use a real stochastic optimizer as the only test of a mathematical estimator. Keep mathematical correctness independently testable.

## 9. Reproducibility and reporting requirements

Every analysis result should, as applicable, record:
- network file identity (path-independent identifier or content hash);
- baseline parameter values and units;
- design/diameter configuration;
- scenario definitions and perturbation sizes;
- selected nodes/links and response definitions;
- solver/backend and relevant version/configuration;
- simulation mode and time horizon, if applicable;
- optimizer, configuration, seeds, and run count for optimization studies;
- convergence, warnings, failed scenarios, and exclusions;
- method, estimator, normalization, and numerical tolerances.

Avoid embedding machine-specific absolute paths as the only provenance.

## 10. Risks and explicit non-goals

Risks:
- confusing steady-state output with extended-period behavior;
- mutation leakage between scenarios;
- inconsistent units or node/link ordering;
- derivative estimates dominated by a poor perturbation step;
- failed hydraulic scenarios biasing estimates;- stochastic optimizer noise being mistaken for physical sensitivity;
- treating correlated physical inputs as independent in global analysis;
- treating NYTP pipe duplication as simple diameter replacement.

Non-goals for the first vertical slice:
- full EPS/time-series sensitivity;
- automatic support for arbitrary WNTR attributes;
- Morris and Sobol implementation before the local method is validated;
- NYTP parallel-pipe optimization support;
- GUI/report redesign;
- sandbox/process-isolation changes.

## 11. Decision log

| Date | Decision | Rationale / status |
|---|---|---|
| 2026-12-15 | Keep algorithm-parameter sensitivity distinct from hydraulic and optimal-design sensitivity. | Prevents conflating existing optimizer sweeps with model sensitivity. |
| 2026-12-15 | Start with local OAT / finite differences for a fixed design. | Small, inspectable first vertical slice; global methods follow validation. |
| 2026-12-15 | Use Hanoi and Two-loop as initial benchmark networks. | These are the currently established benchmark cases. |
| 2026-12-15 | Defer NYTP optimization validation pending a parallel-pipe formulation. | Current diameter replacement representation is not equivalent to adding a parallel pipe. |
| 2026-12-15 | Do not change existing public APIs or add sandbox dependencies in the first slice. | Preserve compatibility and isolate scientific feature work. |
| 2026-12-16 | Use SADE as the sole reference optimizer for the initial Phase 3 optimal-design sensitivity study; use matched seeds and separate fixed-design from re-optimized effects. | Prevents algorithm identity from being confounded with physical-scenario effects; detailed protocol is a draft pending closure of scenario levels, backend, and statistics. |

## 12. Session update template

At the end of each development session, update this document with:

- **Phase / task:** what was worked on.
- **Changes:** files and contracts changed.
- **Validation:** exact commands and results; distinguish tests actually run from planned tests.
- **Evidence:** benchmark, numerical, or literature evidence obtained.
- **Decisions:** new decisions and rationale.
- **Open issues:** unresolved questions, risks, and blockers.
- **Next step:** one concrete next action.

Never mark a task complete solely because code was written. Mark it complete only after its acceptance criteria and relevant tests/evidence have been reviewed.


## 13. Approved Phase 1 scope (2026-12-15)

The reviewer approved the following first-release scope. This section resolves the Phase 0 decisions needed to begin the Phase 1 technical contract.

### 13.1 Simulation semantics

- First release is **steady-state only**.
- Do not imply EPS, time-series, tank trajectory, control-event, or simulation-horizon extrema support.
- Every response must be traceable to the steady-state evaluation semantics of the selected backend.
- WNTR's current result extraction reads the first result row; this behavior must be treated as an explicit steady-state contract and verified for the benchmark fixtures rather than generalized to EPS.

### 13.2 Initial physical parameter families

The first adapter set is limited to:

1. **Demand multiplier** — dimensionless multiplier applied to the explicitly selected junction demand base values. The initial default selector may cover all eligible junctions, but the selector must be explicit in the scenario metadata. Preserve each junction's original demand structure and avoid silently multiplying patterns twice.
2. **Pipe roughness** — applied only to explicitly selected pipes. The adapter must inspect and honor the network head-loss formula. Roughness semantics and units differ by formula (for example, Hazen–Williams versus Darcy–Weisbach); unsupported or ambiguous formula/roughness combinations must be rejected rather than guessed.
3. **Reservoir head** — applied to explicitly selected reservoirs. Expose a canonical unit in the analysis contract and convert to/from the network's native units at the adapter boundary.

Parameter adapters must:
- declare parameter identity, target selector, canonical/native unit semantics, baseline value(s), allowed bounds, and application behavior;
- validate finite values and physical/model bounds before running a scenario;
- operate on a fresh isolated network for each scenario;
- preserve all non-target attributes;
- avoid arbitrary attribute-path mutation;
- record the effective values actually applied.

Exact default bounds and perturbation magnitudes are not globally hard-coded in this approval. They must be selected from each network's baseline values and model semantics, with explicit per-parameter overrides available to the caller.

### 13.3 Response metrics

Primary responses:

- pressure at explicitly selected junctions;
- flow and velocity at explicitly selected pipes.

Network-level derived responses:

- minimum pressure over the selected eligible junction set, with the node identifier that attained it;
- maximum velocity over the selected eligible pipe set, with the pipe identifier that attained it.

Response metadata must state the selected IDs, units, aggregation set, and whether a value is a direct hydraulic output or a derived aggregate. Empty selections, missing IDs, and non-finite outputs are validation/failure conditions, not silently ignored data.

### 13.4 Numerical method

- Use local OAT perturbations around a fixed baseline design.
- Use central finite differences when both perturbations are valid.
- Use a one-sided estimate only when a bound or explicitly classified scenario limitation prevents a central estimate; label the stencil and actual step.
- Store raw baseline/perturbed results and effective perturbation sizes.
- Treat absolute derivatives as the reliable base quantity. Emit dimensionless/relative sensitivities only when the normalization is mathematically and numerically valid; otherwise report the absolute derivative with a reason that relative normalization was omitted.
- Step-size stability is a required Phase 2 validation item, not an assumed property of a single Phase 1 estimate.

### 13.5 Backend policy

The repository's current HydraulicBackend selects Fast EPANET by default (WDS_FAST_SOLVER defaults to "1"), validates it against the WNTR/EPANET simulation path at startup, and falls back to WNTR only for the classified FastSolverUnavailable condition. Setting WDS_FAST_SOLVER=0 forces the WNTR path.

Approved policy:

- Do not change the optimization backend default.
- Do not force the sensitivity-analysis feature to use WNTR permanently.
- Initially use WNTR as the reference implementation for validating physical parameter adapters and scenario behavior.
- The existing Fast Solver is currently specialized around changing pipe diameters; do not assume it supports demand, roughness, or reservoir-head perturbations.
- Add or enable a fast sensitivity execution path only after the relevant physical mutations are implemented and cross-validated against WNTR on Hanoi and Two-loop.
- Backend selection and backend identity must be explicit in result provenance. A fallback must be visible, not silent in the analysis report.

### 13.6 Phase 1 entry criteria

Phase 1 may begin with an internal, opt-in implementation after the detailed technical contract defines:
- parameter selector semantics and adapter contracts;
- units and head-loss-formula handling;
- steady-state backend protocol and scenario isolation;
- response identifiers and aggregation rules;
- perturbation generation, bounds, and failure semantics;
- result schema and provenance.

No existing public API contract is to be changed as part of this work.

## 14. Decision log additions

| Date | Decision | Rationale / status |
|---|---|---|
| 2026-12-15 | Phase 1 is steady-state only. | Keeps time semantics precise; current extraction is not a validated EPS interface. |
| 2026-12-15 | Initial physical inputs are demand multiplier, pipe roughness, and reservoir head. | Small explicit adapter set with useful hydraulic coverage. |
| 2026-12-15 | Primary responses are selected-node pressure and selected-pipe flow/velocity; network summaries are min pressure and max velocity with source IDs. | Preserves both local and network-level interpretability. |
| 2026-12-15 | Keep Fast Solver as the optimization default; use WNTR as initial reference for sensitivity adapter validation. | Preserves current performance while separating scientific reference validation from optimization defaults. |
| 2026-12-15 | Fast sensitivity execution is conditional on validated support for each physical parameter adapter. | Existing Fast Solver is diameter-focused and must not be assumed to support new physical mutations. |


## 15. Development session — 2026-12-15

- **Phase / task:** Phase 1 foundation, structured hydraulic flow output.
- **Changes:** Added backward-compatible optional HydraulicResult.flows after the existing warnings field; extended array normalization/copy/read-only behavior to flows; WNTR structured simulation now extracts signed flowrate in pipe order and includes it in finite-value validation. The legacy tuple API and Fast Solver behavior are unchanged.
- **Unit evidence:** WNTR 1.5.0 returned SI flow in m³/s for Hanoi and Two-loop despite their INP LPS declaration; sample values were checked against Q = V·πD²/4. Flow direction is preserved.
- **Tests added:** Optional-field backward compatibility, signed flow preservation, one-dimensionality, defensive copy/read-only behavior, WNTR extraction, and non-finite-flow failure classification.
- **Validation:** Not yet run locally. The previously recorded selected baseline remains 101 passed; it predates these changes and is not evidence for this implementation.
- **Open issues:** Run focused hydraulic result/simulation/backend regression tests; then proceed to isolated network scenarios and typed parameter adapters. Fast Solver flow extraction and cross-validation remain deferred.
- **Next step:** Pull the branch and run the focused regression command provided in the session report.


## 16. Development session — 2026-12-15 (scenario isolation and adapters)

- **Phase / task:** Phase 1, isolated scenario construction and physical parameter adapters.
- **New modules:** src/wds_optimizer/hydraulics/sensitivity/parameters.py, scenario.py, and package exports in __init__.py.
- **Scenario isolation:** build_isolated_scenario deep-copies the same supplied baseline network for each scenario, then applies exactly one supported typed perturbation. Baseline mutation is not part of the adapter path.
- **Demand multiplier:** scales every selected junction demand-timeseries base_value once, preserving pattern/category metadata; zero is allowed, negative/non-finite values are rejected, and the global demand multiplier is untouched.
- **Pipe roughness:** selected pipes only; Phase 1 accepts Hazen-Williams C only and rejects other head-loss formulas.
- **Reservoir head:** adds delta in metres to selected reservoir base_head; optional model-specific bounds can be supplied.
- **Provenance:** records parameter, explicit targets, requested value, effective values, units, and head-loss formula when relevant.
- **Tests added:** fake model tests for target validation, mutation scope, multi-entry demand preservation, formula rejection, reservoir bounds, baseline immutability, scenario-order isolation, plus a real WNTR in-memory network test.
- **Validation:** not yet run locally. The previous confirmed regression result is 51 passed before these scenario changes.
- **Open issues:** run focused scenario tests; if WNTR in-memory test passes, run the focused hydraulic regression set. Then build response extraction and OAT estimator contracts.
- **Important limitation:** this is the scenario/adapter foundation only. It does not yet execute EPANET, calculate responses, or produce sensitivity derivatives.


### Session update — 2026-12-15 (response extraction and WNTR runner)

- **Phase / task:** Phase 1, ID-aligned response extraction and reference scenario execution.
- **Changes:** Added `HydraulicSensitivityResponse`, strict extraction/validation from `HydraulicResult`, deterministic selected-set minimum-pressure and maximum-velocity aggregates with attaining IDs, and a WNTR/EPANET runner for an isolated scenario.
- **Semantics:** Pressure is m, signed flow is m³/s, and velocity magnitude is m/s. Response arrays are bound to explicit caller-provided junction/pipe ID order. The initial backend label is `wntr_epanet`; simulation mode is `steady_state`.
- **Tests added:** Identifier alignment, signed flow, aggregate values and tie-breaking, empty/duplicate selections, non-convergence, missing flows, array length mismatch, non-finite values, and runner ordering.
- **Validation:** Not yet run locally. The previous confirmed result remains 61 passed before these response/runner changes.
- **Open issues:** Run the new response tests and the focused hydraulic regression set. Then implement the finite-difference estimator independently of network execution and validate it with analytic functions before OAT benchmark runs.
- **Next step:** Pull the branch and execute the focused commands from the session report.


### Session update — 2026-12-15 (finite-difference estimator)

- **Phase / task:** Phase 1, pure scalar finite-difference estimator.
- **Changes:** Added `FiniteDifferenceEstimate` and `estimate_finite_difference`, independent of hydraulic execution. The central stencil supports unequal actual positive/negative steps; forward/backward stencils require an explicit reason for the unavailable opposite side.
- **Metadata:** Derivative units, stencil, baseline values, actual side steps and perturbed values, unavailable-side reasons, and relative-sensitivity omission reason are retained.
- **Normalization:** Relative sensitivity is `(x0/y0) * dy/dx`; caller-configured absolute zero tolerances determine when normalization is omitted. The absolute derivative is always retained when a valid stencil exists.
- **Tests added:** Linear analytic derivative, non-uniform central quadratic derivative, forward/backward stencils, relative normalization and zero/near-zero omission, invalid inputs, and prevention of silent one-sided fallback.
- **Validation:** Not yet run locally. The last confirmed result is 70 passed before estimator implementation.
- **Open issues:** Run estimator tests and focused regression tests. After passing, integrate parameter perturbation orchestration with baseline and OAT hydraulic runs on Hanoi and Two-loop.
- **Next step:** Validate the pure estimator locally before connecting it to the hydraulic runner.


### Session update — 2026-12-15 (OAT orchestration)

- **Phase / task:** Phase 1, sequential fixed-design OAT orchestration.
- **Changes:** Added `hydraulics/sensitivity/oat.py` with immutable scenario/result records and `run_oat_sensitivity`; exported the internal orchestration symbols from the sensitivity package.
- **Execution:** Baseline, minus, and plus scenarios are independently deep-copied from the same baseline model. The runner uses the WNTR/EPANET reference path and retains raw response objects. It estimates all selected node pressures, pipe signed flows, pipe velocities, minimum selected pressure, and maximum selected velocity.
- **Parameter coordinates:** Demand multiplier baseline defaults to 1.0; reservoir-head delta to 0.0; roughness to the common selected-pipe Hazen-Williams C. Heterogeneous selected-pipe roughness is rejected for a single scalar analysis. Step sizes are absolute and caller-specified; no universal percentage is introduced.
- **Bounds and failures:** Declared-bound crossings produce an explicitly labelled one-sided stencil without clipping the requested step. Hydraulic non-convergence raises a dedicated execution error and cannot be mistaken for a bound. Unexpected exceptions are not swallowed.
- **Tests added:** Synthetic OAT tests for central derivatives across all response families, baseline immutability, explicit forward stencil at the demand lower bound, solver-failure rejection, heterogeneous roughness rejection, and invalid steps/bounds. Added real WNTR OAT integration tests for Hanoi and Two-loop using a 1% demand-multiplier perturbation.
- **Validation:** Tests have been committed but have not yet been run locally. The last confirmed local result remains 82 passed before OAT orchestration.
- **Open issues:** Run the new OAT tests, then focused regression tests. After they pass, add real WNTR benchmark integration checks for Hanoi and Two-loop, including repeatability and scenario-order independence.
- **Next step:** Validate the OAT orchestration locally before adding benchmark-level acceptance tests.


### Session update — 2026-12-15 (OAT regression and benchmark validation expansion)

- **Phase / task:** Phase 1, OAT integration regression and physical-direction benchmark checks.
- **Validation reported from the Windows environment:** `tests/test_hydraulic_simulation.py` — 12 passed; `tests/test_hydraulic_sensitivity_oat.py` — 5 passed; the initial Hanoi/Two-loop OAT benchmark tests — 2 passed; integrated focused hydraulic/sensitivity regression set — 89 passed.
- **Fix confirmed:** Pandas row selection now uses explicit `.loc[list(ids)]` for pressure, flow, and velocity selectors, including the legacy pressure/velocity selection path. This resolves tuple-selector failures.
- **New benchmark coverage committed, pending local execution:** Parameterized real-WNTR OAT tests now exercise demand multiplier, Hazen-Williams roughness, and reservoir-head delta on both Hanoi and Two-loop. They check central stencils, finite derivatives, baseline immutability, and expected minimum-pressure derivative direction/translation.
- **Physical invariants under test:** Increasing all selected demands should lower the selected minimum pressure; increasing common Hazen-Williams C should raise it; adding the same head delta to every reservoir should translate minimum pressure by approximately the same delta.
- **Open issues:** The new six-case benchmark matrix has not yet been run. Step-size stability at two perturbation scales remains to be measured; do not infer convergence from the existing single-step tests.
- **Next step:** Pull and run the expanded benchmark test, then inspect any numerical failures before selecting step-size stability tolerances or declaring Phase 1 accepted.


### Session update — 2026-12-15 (two-scale OAT stability check)
- **Phase / task:** Phase 1 numerical validation, first step-size stability gate.
- **Confirmed validation:** The user reports all six one-scale WNTR benchmark cases passing (three physical parameter families × Hanoi/Two-loop) and the focused integrated suite passing (93 tests).
- **New test committed, pending local execution:** Each benchmark case now repeats OAT at half the original step and compares the selected-set minimum-pressure derivative between scales. The acceptance tolerance is 5% relative with a small absolute floor; the reservoir-head translation invariant remains checked separately.
- **Interpretation boundary:** This is a local two-scale consistency check for the minimum-pressure aggregate, not proof of convergence for every response derivative or a global sensitivity result.
- **Next step:** Run the benchmark matrix and inspect observed scale differences. If a case fails, diagnose numerical/physical causes before relaxing tolerances; do not tune tolerance merely to make the test pass.


### Session update — 2026-12-15 (Phase 2 repeatability and backend-parity tests)

- **Phase / task:** Phase 2, repeatability and cross-backend baseline validation.
- **Confirmed validation carried forward:** The user reports the six two-scale OAT benchmark cases passing and the integrated focused suite passing (93 tests).
- **New tests committed, pending local execution:** The six benchmark OAT cases now repeat the exact same parameter step and compare every baseline/minus/plus pressure, signed-flow, and velocity response, plus every derivative, with tight numerical tolerances. This is an exact-repeat reproducibility check; it does not yet test arbitrary scenario execution order.
- **New tests committed, pending local execution:** Hanoi and Two-loop baseline pressure/velocity results are compared between WNTR EPANET and the existing Fast EPANET solver using the established tolerances (1e-3 m pressure; 1e-4 m/s velocity). Flow is intentionally excluded because Fast Solver currently returns no flow array.
- **Backend limitation:** The Fast Solver currently mutates pipe diameters only. Passing baseline parity would not establish support for demand, Hazen-Williams roughness, or reservoir-head perturbations. Those require a separately designed and validated mutation contract.
- **Next step:** Pull and run the benchmark file. Diagnose any repeatability or backend discrepancy before changing tolerances; do not broaden the Fast Solver claim beyond the outputs and scenarios actually tested.


### Session update — 2026-12-15 (Fast EPANET flow-result foundation)

- **Phase / task:** Phase 2, complete the common hydraulic response surface for Fast EPANET.
- **Implementation committed, local validation pending:** FastEpanetSolver now reads EPANET's signed link-flow result, converts configured EPANET flow units to SI m³/s through WNTR's unit conversion utility, and includes flow in finite-result validation and HydraulicResult. Pressure remains metres; velocity remains absolute m/s.
- **Tests updated:** Fast solver unit tests now check flow extraction, failure-state absence, and non-finite-flow classification. Hanoi and Two-loop baseline parity tests now compare pressure, signed flow, and velocity against WNTR.
- **Flow parity gate:** Flow comparison currently uses atol=1e-8 m³/s and rtol=1e-6, tighter than the existing pressure/velocity startup gates. If it fails, inspect unit conversion, ordering, and signed direction before adjusting the criterion.
- **Architecture decision for next step:** Rather than adding live mutation operations to the long-lived Fast Toolkit project, construct a fresh FastEpanetSolver from each already-isolated WNTR scenario. The scenario's demand/roughness/reservoir-head mutations are serialized into the EPANET input before the solve. This keeps parameter mutation in the existing typed adapters and limits Fast Solver to hydraulic execution.
- **Next step:** Run Fast solver tests and the two-network baseline parity tests. If they pass, implement the scenario runner and cross-backend OAT checks.


### Session update — 2026-12-15 (Fast EPANET flow validation and scenario runner)

- **Confirmed local validation:** The user reports `tests/test_fast_solver.py` plus `tests/test_hydraulic_sensitivity_oat_benchmarks.py` — 28 passed; the integrated focused hydraulic/sensitivity regression set — 96 passed.
- **Fast result surface:** Fast EPANET now returns signed link flow in SI m³/s alongside pressure in metres and velocity magnitude in m/s. Baseline parity is tested on Hanoi and Two-loop.
- **Implementation committed:** Added `run_fast_scenario`, which validates selected IDs, constructs a fresh `FastEpanetSolver` from the already-isolated physically perturbed WNTR network, solves the selected pipe/junction response, closes the Toolkit project, and returns the shared ID-aligned response type.
- **OAT backend selection:** `run_oat_sensitivity(..., backend="wntr_epanet"|"fast_epanet")` now explicitly selects the scenario runner. WNTR remains the default/reference; Fast EPANET does not silently replace it or fall back without reporting.
- **Cross-validation confirmed locally:** The user reports the six-case Hanoi/Two-loop × demand/roughness/reservoir-head matrix passing. Fast and WNTR baseline/minus/plus pressure, signed flow, velocity, and all finite-difference derivatives are compared.
- **Fixture correction:** The WNTR runner test double now declares its junction and pipe ID inventories. Production identifier-membership validation was retained unchanged.
- **Confirmed local validation after the fixture correction:** `tests/test_hydraulic_sensitivity_response.py tests/test_hydraulic_sensitivity_oat.py tests/test_hydraulic_sensitivity_oat_benchmarks.py` — **28 passed in 11.03s**; integrated focused hydraulic/sensitivity regression set — **102 passed in 10.18s**.
- **Interpretation:** This closes the current cross-backend OAT validation gate for the three implemented physical parameter families on the two Phase A benchmark networks. It does not establish global sensitivity, EPS/time-series behavior, or validation for untested parameter classes.
- **New physical invariants committed, local execution pending:** For every selected pipe and baseline/minus/plus scenario, check the SI continuity identity abs(flow) = velocity × cross-sectional area. For uniform shifts to all reservoir heads, check that every selected junction pressure translates by the requested delta while all pipe flows and speeds remain unchanged. Apply these checks to WNTR and Fast EPANET on Hanoi and Two-loop.
- **Support boundaries documented:** The Phase 1 contract now lists supported/unsupported input families, response metrics, simulation semantics, backend qualification, and limits on generalizing benchmark evidence.
- **Next step:** Run the new physical-invariant tests locally, diagnose any failure from raw scenario values, then review response-family derivative stability and parameter-bound semantics before treating Phase 2 as complete.

### Session update — 2026-12-15 (hydraulic physical-invariant precision)
- **Phase / task:** Phase 2, physical-invariant validation across WNTR and Fast EPANET.
- **Observed local result:** The newly added continuity invariant tests produced 12 failures and 2 passes. All 12 failures originated from the shared test assertion comparing `abs(Q)` with `V × πD²/4`; the maximum observed relative residual was approximately `5.55e-6` on both Hanoi and Two-loop.
- **Diagnosis:** Flow and velocity are independently returned/rounded EPANET result fields. The measured residual is consistent with finite output precision; it is not evidence by itself of a unit conversion, ordering, or solver defect. The test's previous `rtol=1e-6` was below the observed representation-level residual.
- **Change committed:** The continuity assertion now uses `rtol=1e-5`, retaining `atol=1e-8 m³/s`. This is a narrow allowance above the measured maximum residual and continues to detect material unit/order errors. Production flow/velocity values and solver code were not changed.
- **Validation status:** The revised test has not yet been run locally. No claim is made that the 12 cases now pass. Existing cross-backend parity tolerances remain unchanged pending the next test result.
- **Next step:** Re-run the benchmark invariant matrix. If it passes, run the integrated focused hydraulic/sensitivity regression set; then inspect the remaining response-family derivative stability and unsupported parameter boundaries.


### Session update — 2026-12-15 (physical invariants confirmed; response-family stability expansion)
- **Confirmed Windows validation:** The user reports the physical-invariant benchmark suite — **14 passed in 15.64s**; the integrated focused hydraulic/sensitivity regression set — **102 passed in 8.76s**.
- **Physical invariant gate:** SI continuity identity and uniform-reservoir-head translation checks now pass for Hanoi and Two-loop on both WNTR and Fast EPANET. The continuity comparison retains its evidence-based `rtol=1e-5` allowance for independently rounded flow and velocity result fields; production solver values were not changed.
- **Next validation refinement committed:** The two-scale OAT test now compares every response derivative (each selected junction pressure, each selected pipe signed flow and velocity, minimum pressure, and maximum velocity), rather than only the minimum-pressure aggregate. It uses a 5% relative criterion with a family-specific absolute floor scaled by the requested parameter step and the corresponding raw-output parity tolerance.
- **Validation status:** The expanded response-family stability test is committed but has not yet been run in the user's Windows environment. Do not treat Phase 2 as complete until its results and the final parameter-bound audit are reviewed.


### Session update — 2026-12-15 (custom roughness lower-bound semantics)
- **Confirmed Windows validation carried forward:** The user reports the expanded OAT benchmark matrix — **14 passed in 10.27s**; integrated focused hydraulic/sensitivity regression set — **102 passed in 9.76s**.
- **Audit finding:** OAT previously treated a perturbation exactly equal to any declared roughness lower bound as unavailable. That is correct for the strict physical positivity boundary at zero, but incorrect for a caller-supplied positive inclusive lower bound.
- **Fix committed:** A positive custom lower bound is now inclusive; the physical roughness constraint remains strictly greater than zero. Added a regression test where baseline C=130, custom minimum C=125, and the requested minus step lands exactly at C=125; expected behavior is a central stencil.
- **Validation status:** The boundary fix and regression test are committed but have not yet been run in the user's Windows environment. Phase 2 remains open pending this focused test, the integrated regression run, and final review.

### Session update — 2026-12-15 (Phase 1/2 acceptance confirmed)
- **Phase / task:** Close the fixed-design hydraulic OAT vertical slice and robustness/physical-validation gates.
- **Confirmed Windows validation:** The user reports `tests/test_hydraulic_sensitivity_oat.py` — **6 passed in 7.55s**; the integrated focused hydraulic/sensitivity regression set — **103 passed in 9.23s**.
- **Boundary semantics:** The inclusive positive custom lower-bound fix is now validated. With baseline roughness C=130, minimum C=125, and a requested negative step of 5, the lower-side scenario at C=125 is retained and a central stencil is used. Physical roughness positivity remains strict.
- **Phase 1 acceptance:** Scenario/result models, isolated typed adapters, baseline/minus/plus OAT execution, finite-difference estimation, raw scenario provenance, deterministic unit tests, and Hanoi/Two-loop integration tests are implemented. The result model explicitly labels local OAT and steady-state/backend semantics; broader report/GUI integration remains Phase 6 work.
- **Phase 2 acceptance:** Cross-backend baseline and OAT parity, signed-flow SI extraction, exact repeatability, physical invariants, response-family two-scale stability, ID alignment, parameter-bound behavior, and failure semantics have focused regression coverage. The user-confirmed integrated set is 103 passing tests.
- **Status:** Phase 1 and Phase 2 are marked complete for the defined scope. This does not claim EPS/time-series support, global sensitivity, untested parameter families, or NYTP parallel-pipe optimization support.
- **Next step:** Review `docs/development/optimal-design-sensitivity-phase3-design.md`; close network-specific scenario levels, SADE configuration, backend/fallback policy, and paired statistical analysis before implementing the Phase 3 runner.


### Session update — 2026-12-16 (Phase 3 experimental protocol finalized)
- **Phase / task:** Phase 3, close experimental design decisions before implementation.
- **Source inspection:** Reviewed the Hanoi and Two-loop INP files and benchmark READMEs, SADE configuration/defaults, optimization problem builder, population evaluator, constraint evaluator, generic experiment runner, and Fast EPANET validation/fallback path.
- **Benchmark facts:** Both networks use Hazen–Williams with common baseline C=130; Hanoi has one reservoir at 100 m and junction elevations at 0 m; Two-loop has one reservoir at 210 m and maximum junction elevation 165 m. Both benchmark READMEs specify Pmin=30 m only; velocity constraints remain disabled.
- **Scenario protocol:** Demand multiplier 0.90/1.10; roughness C=117/143; reservoir-head shifts are ±10% of static head reserve above Pmin (Hanoi ±7.0 m; Two-loop ±1.5 m). These are explicitly study-defined stress perturbations, not measured uncertainty intervals or published operating ranges.
- **SADE protocol:** Hanoi NS=200/MaxGen=500; Two-loop NS=100/MaxGen=300; F and CR ranges [0.1,0.9], convergence enabled at Tol=1e-6, StagnationMax=300, restart disabled, Deb constraint policy, serial execution, fresh cache per scenario × seed.
- **Seed protocol:** Master seed 42; precompute and persist 30 unique seeds; pilot uses first 10 and the main study extends with the remaining 20 if pilot review accepts the frozen protocol.
- **Backend protocol:** Fast EPANET is the sole optimization backend. Phase 3 must use strict _validated_solver initialization per fresh scenario × seed and inject that solver into the isolated problem; initialization/validation failure is a failed run, never a silent WNTR fallback. Always close resources in finally.
- **Statistics:** Paired seed-level analysis; 10,000-resample paired bootstrap with 95% percentile intervals for continuous outcomes; exact McNemar for paired feasibility transitions; Holm correction across six physical contrasts within each outcome family. Pilot remains descriptive.
- **Changes:** Updated docs/development/optimal-design-sensitivity-phase3-design.md with resolved scenario levels, SADE configuration, seed schedule, strict backend policy, and statistical plan. No executable code changed.
- **Validation:** Documentation-only change; no tests run.
- **Next step:** Design the private per-run orchestration and artifact schema, then implement synthetic isolation/seed tests before a tiny real-network smoke test. Do not start the 10-seed pilot until those gates pass.


### Session update — 2026-12-16 (Phase 3 orchestration and artifact design)
- **Phase / task:** Phase 3, define isolated per-run execution and reproducible result storage before implementation.
- **Code inspection:** Reviewed the current problem builder, SADE entry point/configuration, population evaluator, constraint normalization, Fast EPANET solver lifecycle and validator, and generic experiment runner.
- **Execution boundary:** Use a private single-run SADE orchestrator invoking the existing registry entry. Build each problem from a fresh physical-scenario network and copied baseline optimization arrays. Give every run a fresh SADE config/cache and a strict _validated_solver instance injected into problem["_solver"]; never use generic get_solver for initialization because it can silently fall back to WNTR. Re-evaluate the best design with the same solver and close it in finally.
- **Stage graph:** Stage A baseline optimization once per network/seed; Stage B baseline fixed-design result reuses Stage A final evaluation; Stage B perturbed scenarios evaluate the unchanged baseline design; Stage C independently re-optimizes each perturbed scenario. A failure in one stage must not erase another stage's result.
- **Constraint evidence:** Preserve full ID-aligned pressure, signed flow and velocity arrays plus signed per-element margins and normalized positive violation arrays for Pmin/Pmax/Vmin/Vmax. Recomputed aggregate feasibility/violation must match check_constraints; disabled families remain inactive.
- **Seed detail:** The existing run-experiment procedure uses default_rng(42), integer draws, and np.unique (therefore sorted unique seeds), adding draws only if necessary. Persist the exact resulting 30-seed list; never regenerate it during analysis.
- **Artifact design:** Versioned manifest.json, per-run JSON metadata, and compressed NPZ numeric arrays; SHA-256 checksums, atomic writes, explicit status/attempt records, and checksum-validated resume. No pickle.
- **Implementation sequence:** Schema-only models and serialization → pure seed/scenario/problem/margin helpers → single-run runner → stage orchestration → synthetic isolation/resume tests → tiny real-network smoke tests → 10-seed pilot.
- **Changes:** Expanded docs/development/optimal-design-sensitivity-phase3-design.md with orchestration, stage reuse, constraint evidence, stable IDs, manifest/run schema, NPZ layout, integrity/resume rules and implementation gates. No executable code changed.
- **Validation:** Documentation-only change; no tests run.
- **Next step:** Implement the schema-only layer and pure construction helpers with focused tests. Do not start the pilot.


### Session update — 2026-12-16 (Phase 3 schema layer implemented)
- **Phase / task:** Phase 3 implementation step 1 — metadata schema and artifact identity.
- **Added package:** src/wds_optimizer/experiments/optimal_design_sensitivity/
- **Files added:** __init__.py; schema.py; tests/test_optimal_design_sensitivity_schema.py.
- **Schema surface:** versioned study manifest, study lifecycle/status enums, Stage A/B/C identifiers, run status enum, stable RunKey, per-run manifest index record, artifact layout/path model, UTC timestamp helper, strict JSON-safe conversion and deterministic manifest JSON serialization.
- **Validation details:** rejects unsafe path components/traversal, invalid timestamps, duplicate/negative seeds, unknown schema versions, unexpected run keys, malformed SHA-256 values, and NumPy arrays in JSON metadata. Supports NumPy scalar values (including integer seeds) and maps non-finite scalar metadata to JSON null. Artifact paths use normalized relative POSIX form for cross-platform reproducibility.
- **Design boundary:** no optimizer, hydraulic solver, file writing, public API, or generic experiment-runner behavior changed.
- **Validation status:** focused schema tests are committed but not yet run locally. No test pass is claimed.
- **Commits:** package init d57c344; schema model bc6c7cf; seed/path validation ccdf4e4; schema tests 7e23036 and d2da6aa; design/roadmap follow-up commits recorded separately.
- **Next step:** run the focused schema test file; after the user confirms results, implement deterministic seed generation, scenario-specific problem construction and per-family constraint-margin helpers.
- **Pilot status:** not started; all pilot gates remain in force.


### Session update — 2026-12-16 (Phase 3 construction validation and single-run SADE runner)

- **Phase / task:** Phase 3 implementation steps 2–3 — pure construction layer acceptance and initial isolated SADE execution.
- **Confirmed Windows validation:** The user reports `tests/test_optimal_design_sensitivity_schema.py tests/test_optimal_design_sensitivity_construction.py` — **23 passed in 6.28s**; `git diff --check` produced no output.
- **Construction acceptance:** Exact deterministic seed schedule, scenario-specific isolated problem construction, and ID-aligned signed/normalized constraint-margin calculations are now locally validated. The disabled-family regression explicitly confirms that aggregate normalization matches `check_constraints` by averaging over that family’s own element domain.
- **Runner implementation:** Added `optimal_design_sensitivity/runner.py` with `run_sade_once` and `SingleRunResult`. Each call creates a fresh scenario problem, SADE config, empty cache and strict Fast EPANET solver; injects the solver before invoking the existing SADE registry entry; re-evaluates the final best design with the same solver; captures pressure, signed flow, velocity, warnings and per-family margins; and closes the solver in `finally`.
- **Fail-closed backend rule:** The runner calls `_validated_solver` directly and does not initialize through fallback-capable `get_solver`. A strict Fast EPANET startup/validation failure is retained as Failed; it is never silently switched to WNTR. The validator's WNTR reference comparison is a startup parity check, not an optimization fallback.
- **Integrity checks:** The runner verifies full-vector shape, fixed-pipe invariance, candidate diameter membership, recomputed objective cost, hydraulic array ordering/finite values, and agreement between SADE feasibility and final same-backend re-evaluation. If a post-run integrity check fails, the failed result retains any already-captured design and hydraulic evidence.
- **Status semantics:** Completed-but-infeasible runs remain Success with feasible=false; usable SADE cancellation output is Partial; cancellation without a usable design is Cancelled; strict startup, execution or integrity failures are Failed.
- **Synthetic tests added, local validation pending:** Fresh problem/network/cache/solver across repeated calls, exact seed/configuration, result arrays and margins, fail-closed startup, feasibility mismatch evidence retention, partial-result retention, and solver cleanup.
- **Documentation:** Updated `docs/development/optimal-design-sensitivity-phase3-design.md` with implementation status and sequence. No public API or generic `run_experiment` behavior changed.
- **Open issues:** Run the new runner test file together with schema/construction tests and inspect all failures before proceeding. Stage orchestration, atomic JSON/NPZ persistence, resume logic, real-network smoke tests and the pilot remain gated.
- **Next step:** Pull `feature/sensitivity-analysis`, run `git diff --check`, then execute the focused Phase 3 schema/construction/runner test set. Do not start the 10-seed pilot.


### Session update — 2026-12-16 (Phase 3 Stage A/B/C orchestration implementation)

- **Confirmed Windows validation from prior step:** the user reports the schema + construction + single-run runner focused set — **27 passed in 7.62s**; `git diff --check` produced no output. Git emitted several pack-index unlink warnings after the user answered `n` to retry prompts, but the pull completed as a fast-forward to `978be0f` and the focused tests ran successfully.
- **New fixed-design evaluator:** added `evaluate_fixed_design_once`, which builds an isolated scenario problem, validates the unchanged full diameter vector, recomputes its pipe-sizing objective, starts strict Fast EPANET, captures raw hydraulic arrays and per-family margins, records non-convergence as a completed infeasible evaluation, and closes the solver.
- **New orchestration module:** added `orchestration.py` with `NetworkStudySpec`, `StudyExecution`, and `run_study_matrix`.
- **Stage A:** one baseline SADE optimization per network and seed.
- **Stage B baseline:** explicit reference to the exact Stage A result; no duplicate hydraulic evaluation.
- **Stage B perturbed:** evaluates the Stage A design on each perturbed network/seed with a fresh Fast EPANET solver. The objective cost is checked against Stage A as a physical-scenario invariant; a mismatch is marked Failed with `FixedDesignCostInvariantError`.
- **Stage C perturbed:** independent SADE re-optimization per perturbed scenario/seed. Stage C is not blocked by Stage A or Stage B failure. Stage B fixed-design evaluations are NotStarted only when Stage A has no usable best-so-far position.
- **Cancellation:** all unattempted logical runs are represented as NotStarted rather than silently omitted.
- **Synthetic tests added, local validation pending:** stage counts and exact seed pairing; Stage B baseline object/reference reuse; Stage C continuation after Stage A failure; cancellation/NotStarted behavior; fixed-design cost invariant; fixed-design solver cleanup and non-convergence evidence.
- **Scope boundary:** this is in-memory orchestration only. Atomic JSON/NPZ persistence, manifest updates, checksums, resume/retry, and real-network smoke tests have not been implemented. The 10-seed pilot remains prohibited until these gates pass.
- **Next step:** pull `feature/sensitivity-analysis`, run `git diff --check`, then execute the Phase 3 schema/construction/runner/orchestration focused tests.


### Session update — 2026-12-16 (Stage A/B/C validation and artifact persistence implementation)

- **Confirmed Windows validation:** the user reports the combined Phase 3 schema, construction, single-run runner, and Stage A/B/C orchestration suite — **33 passed in 6.76s**. `git diff --check` produced no output.
- **Orchestration gate:** Stage A baseline optimization, Stage B fixed-design evaluation with baseline aliasing, and independent Stage C re-optimization are locally validated by the reported test suite. This is still synthetic validation; no real-network smoke test or pilot has been run.
- **Persistence implementation:** added `optimal_design_sensitivity/persistence.py` and exported `StudyArtifactStore`.
- **Atomicity and integrity:** manifest, per-run JSON, and compressed NPZ files are written through temporary sibling files and atomically replaced. SHA-256 digests are recorded in the manifest. Verification checks schema version, run key/status, artifact paths, NPZ array inventory, file checksums, and disallows pickle/object arrays.
- **Run evidence:** numeric arrays include ordered element IDs, pressures, signed flows, velocities, diameter position, convergence, and per-family raw margins/normalized violations. JSON holds status, score, feasibility, diagnostics, errors, margin summaries, and array references.
- **Stage B alias:** the baseline fixed-design logical key is stored as a metadata reference to its Stage A artifact; numeric arrays are not duplicated.
- **Resume/retry:** valid successful/partial artifacts are skipped during matrix persistence. Explicit retry writes attempt-specific files and preserves prior attempt metadata in the manifest history. Invalid or interrupted entries are not silently treated as completed.
- **Validation status:** new persistence tests are committed but have not yet been run locally. No persistence test pass is claimed.
- **Next step:** pull `feature/sensitivity-analysis`, run `git diff --check`, then run the persistence test file and the complete Phase 3 focused suite. Do not start real-network smoke tests or the 10-seed pilot until this gate passes.


### Session update — 2026-12-16 (Persistence validated; real-network smoke prepared)

- **Confirmed Windows validation:** persistence tests — **11 passed in 6.27s**; combined Phase 3 schema/construction/runner/orchestration/persistence suite — **44 passed in 5.86s**. `git diff --check` produced no output.
- **Physical scenario adapters:** added `optimal_design_sensitivity/scenarios.py`. It builds six independent OAT network clones from an untouched baseline: demand multiplier 0.90/1.10, Hazen–Williams C=117/143, and reservoir head ±7.0 m for Hanoi / ±1.5 m for Two-loop.
- **Fail-closed adapter rules:** roughness scenarios require Hazen–Williams and homogeneous baseline C=130; reservoir scenarios require the documented network-specific baseline head; demand scenarios require valid junction demand time series; all reservoir targets are explicit. Unsupported or heterogeneous models are rejected rather than silently modified.
- **Scenario tests:** added six synthetic tests covering independence, target values, network-specific head deltas, and rejection of unsupported headloss/roughness/head baselines. Local validation is pending.
- **Real-network smoke harness:** added `scripts/smoke_optimal_design_sensitivity.py`. It builds and persists the complete one-seed Stage A/B/C matrix for Hanoi and Two-loop using NS=8 / MaxGen=5 solely as a reduced technical smoke configuration, then repeats baseline SADE with the same seed/config and compares design, cost, feasibility, and hydraulic arrays.
- **Classification:** smoke artifacts use the first seed from the approved 30-seed schedule but are stored under a separate `phase3-smoke-v1` study ID and are explicitly not pilot data. The 10-seed pilot remains blocked.
- **Next gate:** pull the branch, run the six scenario tests plus all Phase 3 focused tests, then run the real-network smoke script only if the unit suite passes. Inspect the generated summary and artifact manifest before any pilot decision.


### Session update — 2026-12-16 (10-seed Phase 3 pilot harness)

- **Task:** Prepare the actual predeclared Phase 3 pilot; do not launch it before local validation.
- **Execution script:** Added `scripts/run_optimal_design_sensitivity_pilot.py`, separate from the reduced-budget technical smoke script. It freezes the first 10 seeds from the full 30-seed schedule, uses Hanoi NS=200/MaxGen=500 and Two-loop NS=100/MaxGen=300, and declares the complete Stage A/B/C matrix before execution.
- **Budget:** 140 SADE optimizations plus 120 additional Stage B fixed-design hydraulic evaluations across both networks. Stage B baseline aliases Stage A.
- **Exact feasibility timing:** Added optional every-generation progress reporting for instrumented study runs only. The normal UI callback rate is unchanged. The pilot records generation 0 if the initial population already contains a feasible design; otherwise it records the exact first feasible generation.
- **Persistence/recovery:** The pilot checkpoints only after a complete matched-seed matrix across both networks. If interrupted inside a seed, that seed is rerun on resume; verified earlier seed checkpoints are skipped. Resume validates the original commit, software/configuration identity, benchmark input hashes, seed schedule, and run-key matrix. Explicit `--retry-failed` creates new attempts rather than overwriting failed artifacts.
- **Outputs:** The full 30-seed schedule is recorded, while the pilot expected-key matrix contains only its first 10 seeds. Per-run JSON/NPZ and manifest remain authoritative; `pilot_summary.json` is derived. Pilot is descriptive/operational only and is not confirmatory main-study data.
- **Validation status:** New harness, keyed progress callback, and SADE progress instrumentation are committed but not yet validated in the user's Windows environment. Do not launch the pilot yet.
- **Preflight:** Added `--plan-only` to validate benchmark inputs, physical scenario construction, frozen seeds, and the 280-key/140-optimization/120-fixed-evaluation budget without starting SADE or creating study artifacts. The pilot also refuses to start/resume with a dirty Git worktree.
- **Next step:** Pull the branch, run `git diff --check`, the complete Phase 3 focused suite plus the new SADE progress test, then review the pilot script and its CLI help before deciding whether to launch.
