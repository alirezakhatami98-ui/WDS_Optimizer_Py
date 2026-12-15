# Hydraulic Sensitivity Analysis — Phase 1 Technical Contract

**Status:** Proposed implementation contract, derived from the approved scope  
**Branch:** `feature/sensitivity-analysis`  
**Date:** 2026-12-15  
**Parent:** `docs/development/sensitivity-analysis-roadmap.md`

This document translates the approved Phase 1 scope into implementation boundaries and testable contracts. It does not introduce a public API commitment. Names below are proposed internal names and may be refined during implementation without changing the scientific semantics.

## 1. Objective and exclusions

Implement a fixed-design, steady-state hydraulic sensitivity vertical slice using local OAT perturbations and finite differences.

Included:
- demand multiplier on selected junction demand entries;
- pipe roughness on selected pipes, with head-loss-formula-aware validation;
- reservoir base head on selected reservoirs;
- junction pressure and pipe flow/velocity responses;
- minimum selected-junction pressure and maximum selected-pipe velocity, each retaining the attaining element ID;
- WNTR reference execution first, with explicit backend provenance.

Excluded:
- EPS/time-series response metrics;
- automatic optimization between perturbations;
- optimizer-parameter sweeps (existing subsystem);
- optimal-design sensitivity;
- Morris/Sobol;
- arbitrary WNTR attribute mutation;
- automatic Fast Solver support before its parameter mutation semantics are extended and validated.

## 2. Proposed internal package boundaries

Prefer a new focused package, for example `wds_optimizer.hydraulics.sensitivity`, or a sibling package if repository layout review favors it. Do not overload the existing `wds_optimizer.sensitivity` package, whose current contract is optimizer-configuration sweeps.

Proposed responsibilities:

- `models.py`: immutable specifications and result value objects.
- `parameters.py`: typed parameter definitions and adapter implementations.
- `scenario.py`: baseline capture, isolated model construction, parameter application, and scenario provenance.
- `responses.py`: response extraction, ID alignment, units, and aggregate extrema.
- `estimation.py`: pure finite-difference calculations independent of WNTR.
- `runner.py`: sequential orchestration of baseline and OAT scenario evaluations.
- `backends.py` (only if needed): narrow steady-state execution protocol and WNTR implementation.

These are logical boundaries, not a requirement to create one file per responsibility immediately. Keep the first implementation small and avoid speculative abstractions.

## 3. Immutable request and result contracts

The internal request must identify:

- source network path or stable network identity;
- explicit fixed design (full pipe diameter mapping/vector with stable pipe IDs);
- parameter definitions and selectors;
- response selectors (junction IDs and pipe IDs);
- finite-difference policy / optional per-parameter step override;
- requested backend policy;
- unit and model metadata required to interpret values.

Do not rely on array position alone at the feature boundary. Internally ordered arrays may be used for efficient solver calls, but every public-facing or serialized value must retain its node/link identifier and unit.

A scenario record must contain:
- stable scenario ID and role (baseline, plus, minus);
- parameter ID, target IDs, requested value(s), and effective applied value(s);
- perturbation step and direction;
- backend requested and backend actually used;
- success/failure, convergence status, warnings, and error classification;
- raw response values when available.

A sensitivity estimate must contain:
- parameter ID and response ID;
- derivative value and unit (response unit / parameter unit);
- stencil (`central`, `forward`, or `backward`);
- baseline value and actual positive/negative step sizes;
- references to the scenario records used;
- relative/dimensionless sensitivity only when valid, otherwise an explicit omission reason.

Never silently discard failed scenarios or substitute a failed response with zero, infinity, or a plausible numeric value.

## 4. Parameter adapter contracts

Each adapter must expose typed metadata and operations equivalent to:

1. identify supported network/head-loss semantics;
2. enumerate and validate target IDs;
3. read baseline target values;
4. validate proposed values and bounds;
5. apply values to a fresh network model;
6. report effective values and units.

Adapters must not accept arbitrary attribute paths from user input.

### 4.1 Demand multiplier

- Dimensionless scalar multiplier.
- Apply to the base demand values of every demand-timeseries entry on the selected junctions, not to already-patterned time series samples.
- Preserve pattern references, categories, and all other demand metadata.
- The selector must be explicit. A convenience selector for all eligible junctions is acceptable, but the expanded target ID list must be stored in scenario provenance.
- Reject an empty selector and unknown/non-junction IDs.
- Do not also modify the global network demand multiplier in the same operation.
- Define and test whether zero demand is allowed; negative multipliers are invalid.
- Verify that multiple demand categories at one junction are each scaled exactly once.

### 4.2 Pipe roughness

- Apply only to selected pipe IDs; reject non-pipe links and empty/unknown selectors.
- Inspect the network head-loss formula before interpreting roughness.
- Do not conflate Hazen–Williams coefficients, Darcy–Weisbach absolute roughness, and Chezy–Manning roughness.
- Store both the head-loss formula and the unit/semantic interpretation with the scenario.
- Convert canonical user-facing values to the model's native representation only in the adapter.
- Reject unsupported formula/value combinations until their conversion and physical bounds have dedicated tests.
- Do not change pipe diameter, length, minor-loss coefficient, status, or any other pipe property.

### 4.3 Reservoir head

- Apply to selected reservoir IDs only.
- Validate IDs against the reservoir collection, not merely all nodes.
- Use metres as the canonical analysis unit; convert at the adapter boundary if the model representation requires it.
- Reject non-finite values and values outside explicitly configured physical bounds.
- Do not modify tank levels, reservoir patterns, or other boundary attributes.

## 5. Hydraulic execution and backend policy

The current `HydraulicBackend` in `src/wds_optimizer/hydraulics/backend.py` selects Fast EPANET by default, validates it against the WNTR/EPANET path, and falls back to WNTR only for the classified `FastSolverUnavailable` condition. `WDS_FAST_SOLVER=0` forces the WNTR path.

For this feature:
- Phase 1 reference execution uses a WNTR-backed steady-state evaluator on a fresh network per scenario.
- Do not change the optimization default or global environment variable behavior.
- Do not reuse a single mutable WNTR model across scenarios.
- Keep the original baseline network immutable; each scenario is rebuilt from the same baseline source/state.
- Backend identity and any fallback must be recorded in the scenario result.
- A later Fast sensitivity backend must implement the same parameter mutation contract and pass WNTR cross-validation for each parameter family before it can be selected.

The existing Fast Solver currently mutates pipe diameters in its hot path. That is not evidence that it can evaluate demand, roughness, or reservoir-head perturbations.

## 6. Response contract and hydraulic flow gap

Primary direct responses:
- junction pressure, canonical unit metres of head;
- pipe flow rate, canonical unit cubic metres per second;
- pipe velocity, canonical unit metres per second.

Derived responses:
- minimum pressure over the explicit selected junction set, including the attaining junction ID;
- maximum velocity over the explicit selected pipe set, including the attaining pipe ID.

All selections must be validated before execution. Preserve deterministic ID ordering. Do not silently drop missing, NaN, or infinite values from aggregates.

### 6.1 Additive HydraulicResult extension

The current `HydraulicResult` contains pressures and velocities but no flow-rate array. Since pipe flow is an approved primary response, extend the result additively with an optional `flows` field defaulting to `None`, preserving existing positional/keyword construction and existing callers.

Requirements:
- Existing callers that only need pressure and velocity continue to work unchanged.
- New sensitivity response extraction requires `flows` to be present and shape-aligned with the pipe ID ordering; it must not reconstruct flow from velocity and diameter.
- WNTR result extraction must read the corresponding link flow-rate output. For the installed WNTR 1.5.0 reference path, extracted flowrate values are already SI m³/s; do not divide by 1000 based on an INP LPS declaration. Preserve signed flow direction.
- Add finite-value, dimensionality, immutability, and length-alignment tests.
- Fast Solver flow extraction is a separate follow-up; do not claim Fast sensitivity support until it is implemented and validated.
- Audit all `HydraulicResult` construction sites and serialization/reporting consumers before adding the field.

Unit evidence obtained before implementation: with WNTR 1.5.0, both Hanoi and Two-loop report inpfile_units=LPS, while returned results.link[flowrate] values are SI m³/s. This was checked against the independent continuity identity Q = V·πD²/4 on sample pipes. Pressure and velocity outputs are likewise in metres and metres/second, respectively, for these cases. Reservoir base_head was observed in metres on both inspected fixtures. Do not infer WNTR result units from the INP display-unit label alone.

## 7. Finite-difference policy

For a scalar response (f) and parameter (x_i), the central estimate is:

[
\frac{\partial f}{\partial x_i}
\approx
\frac{f(x_i+h_i)-f(x_i-h_i)}{2h_i}
]

The estimator module must be pure Python/NumPy and independently testable.

Rules:
- Require a finite, strictly positive effective step.
- Use central difference only if both perturbations are valid and converged.
- At a declared bound, use a valid one-sided stencil only if the baseline and required perturbed scenario are valid; record the stencil and actual step.
- Do not silently switch stencils after an arbitrary solver failure. Solver failure and bound-limited stencils are distinct conditions.
- If a perturbation exceeds a bound, either reject the request or construct a documented admissible one-sided step; record which occurred.
- If either required scenario fails for a reason other than a known bound restriction, mark the estimate unavailable with a reason.
- Relative sensitivity may be computed as ((x/f(x)) (\partial f/\partial x)) only when the baseline input and response are finite and sufficiently separated from zero under a documented numerical threshold. Otherwise omit it and retain the absolute derivative.
- Step-size stability is checked in Phase 2 using at least two appropriate step scales.

Initial step policy should be scale-aware and parameter-specific, with an explicit caller override. Avoid hard-coded universal percentages for all parameter types. The exact default policy and physical bounds must be finalized with unit tests before user-facing defaults are exposed.

## 8. Scenario isolation and reproducibility

For each baseline/perturbation evaluation:
- construct a fresh network from the same source or immutable captured baseline;
- apply exactly one parameter perturbation to the fixed design;
- run the steady-state backend;
- extract responses using explicit IDs;
- retain warnings and failures;
- close/release backend resources deterministically.

Tests must prove:
- baseline attributes are unchanged after all scenario runs;
- running scenarios in a different order produces equivalent per-scenario results;
- running the same scenario twice produces results within a declared tolerance;
- parameter application changes only the intended attributes;
- patterns and multiple demand entries are preserved;
- IDs and arrays remain aligned.

## 9. Test plan and acceptance gates

### Pure mathematical tests
- central, forward, and backward derivatives against analytic functions;
- dimensional units for derivative values;
- zero/near-zero normalization handling;
- invalid/non-finite input and response handling;
- failed scenario behavior and forbidden silent fallback.

### Adapter tests
- valid and invalid target IDs;
- empty selectors;
- finite/bounds validation;
- exact target mutation and non-target preservation;
- multiple demand categories and pattern preservation;
- head-loss formula-specific roughness semantics;
- reservoir type and unit conversion.

### Hydraulic result/backend tests
- optional flow field remains backward compatible;
- flow values are finite, SI-normalized, and ID-aligned;
- WNTR steady-state response extraction for Hanoi and Two-loop;
- backend identity and warnings are preserved.

### Integration tests
- baseline plus OAT scenarios on Hanoi and Two-loop;
- baseline immutability and scenario-order independence;
- analytic/synthetic estimator tests remain independent from EPANET integration;
- existing hydraulic, fast solver, algorithm sensitivity, and API tests remain green.

### Phase 1 acceptance
Do not mark Phase 1 complete until:
- all three adapters have explicit semantics and tests;
- pressure, flow, and velocity extraction is verified;
- scenario isolation and repeatability pass;
- finite-difference estimates match analytic fixtures;
- WNTR benchmark integration tests pass for both networks;
- existing public API behavior remains unchanged;
- no EPS/global-sensitivity claims are made.

## 10. Open implementation questions to resolve during code audit

1. Confirm WNTR flow-rate output units for the installed WNTR version and the two benchmark INP files.
2. Confirm how all demand-timeseries entries are represented and copied by the installed WNTR version.
3. Confirm head-loss enum values and roughness native-unit conversion paths for supported benchmark networks.
4. Audit every HydraulicResult constructor and consumer before adding the optional flow field.
5. Confirm how reservoir base-head is represented and converted for the detected network unit system.

These are code-audit/test questions, not reasons to expand the approved scientific scope.


### 6.2 Implemented WNTR flow extraction (Phase 1 foundation)

The structured WNTR simulation path now captures results.link[flowrate] in pipe-ID order and stores the signed values in HydraulicResult.flows. The field is appended after warnings with a default of None so existing positional and keyword constructors remain compatible. A successful legacy/Fast result is not required to contain flows; the sensitivity response layer must explicitly reject a missing flow array when flow is requested.

Non-finite flow values classify the structured hydraulic run as unsuccessful, consistently with pressure and velocity. The legacy tuple-returning run_hydraulic_simulation contract is unchanged. The Fast Solver does not yet populate flows and is not enabled for flow-dependent sensitivity execution.


### 8.1 Implemented scenario isolation and typed parameter adapters

An internal package at src/wds_optimizer/hydraulics/sensitivity now provides:

- build_isolated_scenario: deep-copies the supplied baseline WNTR model and applies one typed perturbation to the copy only.
- demand_multiplier: scales every demand-timeseries base_value for selected junctions exactly once; pattern references and categories remain unchanged. A multiplier of zero is allowed; negative and non-finite multipliers are rejected. The global hydraulic demand_multiplier is not modified.
- pipe_roughness: currently supports Hazen-Williams C only, requires a finite positive value, and rejects other head-loss formulas. Only selected pipe roughness values are changed.
- reservoir_head_delta: adds a finite delta in metres to selected reservoir base_head values. Optional caller-supplied minimum/maximum bounds are enforced; no universal bounds are invented.
- ScenarioProvenance records parameter identity, target IDs, requested value, effective per-target values, units, and head-loss formula where applicable.

The adapter layer rejects empty, duplicate, malformed, and unknown selectors. It does not accept arbitrary WNTR attribute paths. Each scenario is independently deep-copied from the same caller-supplied baseline. The returned network remains mutable by its scenario owner; the frozen provenance object is metadata, not a claim that the network itself is immutable.

The test suite includes fake-network adapter tests and a real WNTR model construction test covering multiple demand entries, scenario cloning, and baseline immutability. The user subsequently confirmed the scenario tests as part of the integrated Windows regression set (102 tests passed in the latest reported run).


## 17. Identifier-aligned hydraulic response and reference execution

The response extraction layer consumes a converged `HydraulicResult` plus explicit, ordered junction and pipe ID selections. It binds pressure, signed flow, and velocity arrays to those IDs without relying on an implicit project-wide order.

- Junction pressure: metres (`m`).
- Pipe flow: signed cubic metres per second (`m^3/s`); the sign is preserved as the simulated direction.
- Pipe velocity: speed in metres per second (`m/s`); the structured simulation result currently reports absolute velocity.
- Minimum pressure and maximum velocity are calculated only over the respective selected sets. The attaining element ID is retained.
- Ties are resolved deterministically in favor of the first ID in the caller's selection order.
- Empty selections, duplicate IDs, array/ID length mismatches, missing flow arrays, non-finite values, and non-converged runs are rejected. No partial response is emitted.
- The initial execution adapter is explicitly identified as `wntr_epanet` and `steady_state`. It executes the supplied isolated scenario network and uses the selected ID order for the raw result arrays.

The response object is an internal value object and does not change public APIs or imply EPS support. The WNTR runner delegates to the structured simulation helper. The explicit Fast EPANET runner constructs a fresh solver from each already-isolated, physically perturbed WNTR scenario; it does not add live parameter mutation operations to a persistent Toolkit project.



## 18. Pure finite-difference estimator

The internal `estimate_finite_difference` function accepts one scalar baseline parameter/response pair and up to two valid perturbed pairs. It is independent of WNTR and the hydraulic runner.

- With both sides valid, it uses a three-point central derivative. The formula supports unequal actual positive and negative step sizes; it does not assume perfectly symmetric perturbations.
- With only the positive side, it uses a forward stencil; with only the negative side, it uses a backward stencil.
- A one-sided estimate requires an explicit reason why the opposite side is unavailable. This prevents silent fallback after an unexplained solver failure.
- The derivative unit is recorded as response unit / parameter unit.
- Actual parameter values and step sizes, baseline values, stencil, and unavailable-side reason are retained.
- Relative sensitivity is calculated as `(x0 / y0) * dy_dx` only when both baseline values exceed caller-supplied absolute zero tolerances. If omitted, the result carries an explicit reason; the absolute derivative remains available.
- Non-finite values, invalid side ordering, incomplete parameter/response pairs, missing one-sided justification, invalid units, and negative zero tolerances are rejected.

The estimator is a local numerical derivative, not a global sensitivity index. A single estimate does not establish step-size convergence; multi-scale stability remains a Phase 2 validation requirement.



## 19. Sequential OAT orchestration

The internal `run_oat_sensitivity` function now composes scenario construction, WNTR execution, response extraction, and scalar finite-difference estimation for one physical parameter at a time.

- Each baseline/minus/plus run is built by deep-copying the same caller-supplied baseline network. No mutable scenario network is reused between runs.
- The requested step is an absolute step in the parameter's canonical coordinate; the actual parameter values and steps are retained by each `FiniteDifferenceEstimate`.
- Baseline coordinates default to 1.0 for demand multiplier, 0.0 for reservoir-head delta, and the common selected-pipe Hazen-Williams C for roughness. A scalar roughness analysis rejects selected pipes with heterogeneous baseline C values; those targets must be split into separate analyses.
- Demand multiplier has a non-negative lower bound; Hazen-Williams C is strictly positive. Optional caller-supplied bounds are bounds on the analysis parameter coordinate. For reservoir-head delta, these are delta-from-original-head bounds, not absolute reservoir-head values.
- A requested perturbation that crosses a declared bound is not run. The estimator may then use a labelled one-sided stencil. The step is not silently clipped or reduced.
- A hydraulic non-convergence is distinct from a bound. It raises `HydraulicSensitivityExecutionError`; it must not silently trigger a one-sided estimate. Unexpected software/infrastructure exceptions continue to propagate.
- Estimates are generated for each selected junction pressure, each selected pipe signed flow and velocity, plus selected-set minimum pressure and maximum velocity. Response keys retain element IDs (for example, `pressure[J1]` and `flow[P1]`); units remain attached to the estimate.
- The result retains raw baseline/minus/plus response objects, each scenario's effective-value provenance, hydraulic warnings, parameter values, bound metadata, backend, simulation mode, and the response-key-to-estimate mapping. The baseline coordinate is anchored to the supplied physical model: demand multiplier 1.0, reservoir-head delta 0.0, and the selected pipes' common original roughness.

The OAT runner is an internal primitive, not a public API commitment. It does not run an optimizer, does not support EPS, and does not establish global sensitivity. Hanoi and Two-loop integration, exact-repeat checks, two-scale checks, SI continuity checks, uniform reservoir-head translation checks, and WNTR/Fast EPANET cross-validation have been exercised in the user's Windows environment. Phase 2 remains open for response-family stability review and final boundary audit.

## 20. Current implementation support matrix and limitations

This section describes the implemented internal vertical slice, not a promise that every WNTR model or hydraulic feature is supported.

| Area | Supported in this phase | Explicitly unsupported or not yet validated |
|---|---|---|
| Simulation semantics | One steady-state hydraulic result per scenario; demand pattern references may remain attached to base-demand entries as preserved input metadata | EPS evaluation, time-varying pattern response, tank trajectories, controls, event timing, time-window extrema |
| Demand input | A scalar multiplier applied once to every base-demand entry on explicitly selected junctions; demand categories and pattern references are preserved, but patterns are not evaluated as an EPS response | Direct edits to global demand multiplier, tank demand, emitter coefficients, arbitrary demand curves, time-varying sensitivity metrics |
| Pipe roughness | Hazen–Williams C on selected pipe links | Darcy–Weisbach absolute roughness, Chezy–Manning roughness, other head-loss laws, non-pipe link roughness |
| Roughness coordinate | One scalar OAT value for selected pipes with a common baseline C | A single scalar analysis over heterogeneous baseline C values; split targets into homogeneous groups |
| Reservoir boundary | Additive head delta in metres on explicitly selected reservoirs; optional physical head bounds | Tank level/volume, reservoir patterns, pump curves/settings, valve settings, source quality |
| Direct responses | Selected junction pressure; selected pipe signed flow and speed magnitude | Headloss per link, delivered demand, energy/power, water quality, cost, reliability, arbitrary custom metrics |
| Derived responses | Minimum pressure over selected junctions and maximum speed over selected pipes, each with attaining ID | Unselected-network extrema, composite constraint margins, time-series extrema |
| Numerical method | Local scalar OAT finite differences with explicit absolute step and labelled central/one-sided stencil | Input interactions, global screening, probability distributions, Sobol/Morris indices, confidence intervals |
| Backends | Explicit WNTR/EPANET reference and Fast EPANET execution; baseline/minus/plus responses and derivatives cross-checked on Hanoi and Two-loop for all three implemented parameter families | Other engines, automatic fallback, untested network classes or parameter semantics |
| Benchmark scope | Hanoi and Two-loop steady-state cases | NYTP optimization validation until its parallel-pipe decision/cost formulation is implemented and independently checked |

Additional interpretation rules:

- A selected-set minimum or maximum is not a network-wide claim unless the selector contains the entire eligible network element set.
- Pipe flow is signed while velocity is reported as a non-negative speed. The independent continuity check therefore compares absolute flow with velocity multiplied by cross-sectional area.
- Uniformly translating every selected reservoir head is a special physical invariant: for the tested steady-state cases with all reservoirs shifted equally, the pressure field should translate by the same amount while pipe flow and speed remain unchanged. This invariant must not be generalized to shifting only one reservoir or to networks with different active controls/boundaries.
- Demand and roughness derivatives are local to the supplied baseline, selected targets, and perturbation step. Their signs are not asserted for every individual node or pipe because network topology and flow redistribution can make local responses non-monotonic.
- Passing the two benchmark networks establishes evidence for those fixtures and tested parameter ranges only. It is not proof of universal numerical equivalence across all INP models, unit systems, topologies, or EPANET options.
- The internal functions are not yet a stable public API. Serialization, GUI/report integration, default step policies, and broader network qualification remain separate work.

