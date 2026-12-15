# Phase 3 — Optimal-Design Sensitivity: Experimental Design

**Status:** Design draft — SADE reference choice approved; technical protocol pending validation  
**Branch:** `feature/sensitivity-analysis`  
**Date:** 2026-12-16  
**Parent roadmap:** `docs/development/sensitivity-analysis-roadmap.md`

## 1. Purpose and research question

Phase 3 studies how physically meaningful changes to a water-distribution network affect:

1. the hydraulic feasibility of an already-optimized, fixed design;
2. the design selected after re-optimization;
3. objective cost, constraint satisfaction, and design variability;
4. the variability attributable to stochastic optimization.

This is distinct from Phase 1/2 fixed-design hydraulic OAT. Phase 3 adds a stochastic optimization experiment around each physical scenario.

The initial study uses **SADE as the sole reference algorithm**. GA, PSO, and DE are excluded from this study so that algorithm identity is not confounded with physical-scenario effects. Cross-algorithm comparison belongs in a separate study.

## 2. Approved initial scope

| Dimension | Initial choice |
|---|---|
| Networks | Hanoi and Two-loop |
| Optimizer | SADE only |
| Physical input families | Demand multiplier, Hazen–Williams roughness C, reservoir-head delta |
| Scenario design | One factor at a time (OAT), with baseline and admissible lower/upper engineering scenarios |
| Hydraulic semantics | Existing steady-state optimization evaluation |
| Pilot | 10 matched seeds |
| Main study | At least 30 matched seeds, subject to pilot precision and runtime review |
| Public API | No change in this phase's first implementation |
| NYTP | Excluded pending the separate parallel-pipe formulation gate |
| EPS / time-series | Out of scope |

The three physical input families must be applied through the typed adapters already implemented in `hydraulics/sensitivity/parameters.py`. Initial target selectors should be explicit and recorded. For the first controlled benchmark study, the preferred network-wide selectors are:
- all eligible junction demand-timeseries base values, multiplied uniformly;
- all eligible pipes, only when the network uses Hazen–Williams and the selected pipes share a common baseline C;
- all eligible reservoirs, shifted by a common head delta.

If a network does not satisfy an adapter's assumptions, the scenario must be rejected or split into defensible homogeneous target groups; do not silently broaden support.

## 3. Three complementary evaluation stages

### Stage A — Baseline optimization

For each network and each matched seed, run SADE once on the unperturbed network.

Persist the full variable/fixed-pipe diameter vector, objective score, feasibility, run status, convergence trace, NFE, hydraulic simulation count, execution time, seed, and SADE diagnostics.

The baseline optimization for a network/seed is shared by all six perturbed scenarios for that network. Do not rerun an identical baseline separately for each parameter family.

### Stage B — Fixed-design evaluation under physical scenarios

Take each Stage A baseline design and evaluate that exact design, without optimization, under:
- the baseline physical model; and
- each admissible lower/upper perturbation scenario.

This isolates the **direct hydraulic effect** of the physical change on an unchanged design. Record pressure and velocity arrays in the optimization's full constraint domain, convergence, each enabled constraint's raw margin/violation, and the aggregate violation/feasibility.

The diameter vector is held exactly constant in this stage. Because the current cost function depends on selected diameter options, pipe lengths, and unit costs—not demand, roughness, or reservoir head—the cost of a fixed design must remain unchanged across physical scenarios. This is a useful invariant and regression test. A cost change in Stage B indicates unintended mutation of optimization cost data or a reporting defect.

### Stage C — Re-optimization under each physical scenario

For each perturbed network/seed pair, run SADE from scratch using the same matched seed and the same optimization configuration as Stage A.

Compare the newly selected design with:
- the baseline design from the same seed;
- the fixed-design evaluation from Stage B in the same physical scenario.

This isolates the additional effect of allowing the optimizer to adapt the design. Preserve successful, infeasible, partial, failed, cancelled, and not-started outcomes explicitly. Do not drop failed runs from the denominator without reporting them.

## 4. Physical scenario levels

For each physical parameter family, define:
- the baseline value(s);
- a lower engineering scenario, if physically admissible;
- an upper engineering scenario, if physically admissible;
- canonical units, native units, selected targets, and effective applied values;
- the source/rationale for the chosen engineering range.

**Do not reuse Phase 1 finite-difference step sizes as Phase 3 scenario magnitudes.** Those steps were selected for local derivative estimation, not as engineering uncertainty bounds.

No universal percentage or universal reservoir-head range is prescribed. Select values from benchmark documentation, network-specific assumptions, credible operating/design ranges, and explicit physical/model bounds. If only one direction is defensible, use that one-sided scenario and document why. The baseline is common across all three parameter families.

The initial matrix therefore contains up to seven physical models per network:
- one baseline;
- demand low and high;
- roughness low and high;
- reservoir head low and high.

This is a maximum matrix, not a requirement to invent an inadmissible scenario.

## 5. Matched-seed protocol

### 5.1 Seed generation and pairing

Choose one master study seed. Generate one deterministic, unique list of run seeds before any scenario is executed. Reuse that exact list for:
- baseline SADE runs;
- every lower/upper physical scenario;
- both benchmark networks (unless a separately declared network-specific seed design is justified).

A seed is the pairing key. For each network, scenario effects are calculated by comparing the same seed's baseline and perturbed outcomes. The run-seed list must be saved in the result artifact, not regenerated during report creation.

The current `run_experiment` implementation generates a deterministic run-seed list from `experiment_seed` and `number_of_runs`; repeated calls with the same values produce the same sequence. `RunRecord` already stores the actual per-run seed. This is useful evidence, but it does not by itself solve per-run network isolation or result-capture requirements below.

### 5.2 Fixed configuration

Freeze the following before the pilot:
- SADE population size and maximum generations;
- all SADE-specific parameters, including F/CR ranges and convergence policy;
- restart configuration;
- constraint policy;
- enabled constraint families and their SI thresholds;
- diameter candidate set, unit costs, lengths, and variable/fixed pipe partition;
- solver/backend and its version/configuration;
- cancellation and failure policy.

The same configuration is used in every scenario. Do not tune SADE independently for a perturbed scenario. Any later tuning study must be separately identified.

### 5.3 Randomness interpretation

Matched seeds reduce one source of comparison noise; they do not guarantee identical random-number consumption or identical optimizer trajectories when the scenario changes. Interpret them as paired stochastic replicates, not as deterministic counterfactual trajectories.

## 6. Orchestration and state-isolation requirements

Code inspection identified a significant implementation constraint:

- `run_experiment` accepts one mutable problem dictionary and passes that same problem to repeated algorithm runs.
- `evaluate_population` uses `get_solver(problem)`, which caches the Fast Solver on the problem dictionary under `_solver`.
- The WNTR path also evaluates against the network held in the problem dictionary.
- `run_experiment` stores status, seed, score, position, feasibility, runtime, NFE, and simulation counts, but it does not retain per-run raw hydraulic arrays or per-constraint margins as first-class fields.

Therefore the Phase 3 runner must not assume that merely calling `run_experiment` separately for each physical scenario guarantees independent run state or sufficient result detail.

### Required internal execution contract

For every **scenario × seed** run:
1. Start from the same immutable baseline optimization data and a fresh network clone.
2. Apply exactly one physical parameter scenario to that clone.
3. Build a fresh internal optimization problem using that scenario network and independent copies of the unchanged optimization arrays/configuration.
4. Ensure the problem has no solver instance or evaluation cache inherited from another scenario or seed.
5. Set the exact precomputed matched seed on a fresh SADE configuration.
6. Run SADE and capture its complete status and diagnostics.
7. Re-evaluate the returned best design in the same scenario using the declared backend, preserving raw hydraulic responses and constraint margins.
8. Close/release per-run native solver resources deterministically.

A small private problem-construction helper that accepts an already-loaded scenario network is preferable to changing the public `build_problem` or `OptimizationRequest` contracts. It should reuse/copy the baseline diameter candidates, costs, lengths, pipe ordering, fixed/variable indices, constraints, and unit metadata without reloading the original INP and losing the physical perturbation.

A private single-run SADE orchestrator may be preferable to the existing multi-run `run_experiment` loop because it can guarantee one fresh problem/runtime per seed, set the exact matched seed directly, and capture per-run hydraulic evidence. Reuse existing algorithm registry/configuration and `RunRecord` conventions where practical; do not fork or alter generic experiment behavior without a demonstrated need.

### Backend comparability

Use one explicitly selected backend for the complete comparison matrix. Record the actual backend for every run. Do not silently mix WNTR and Fast EPANET results in a single scenario comparison. If a backend cannot execute a scenario, either fail that run under the predeclared policy or classify the backend deviation explicitly; do not quietly substitute another backend and treat the result as equivalent.

## 7. Outcome metrics

### 7.1 Optimization/run outcomes

For every scenario:
- attempted, started, successful, partial, failed, cancelled, and not-started run counts;
- feasible count and feasibility rate;
- failure rate and explicit error classification;
- per-run seed, status, runtime, NFE, hydraulic simulation count, and NFE-to-best;
- SADE convergence/adaptation diagnostics where available.

Report completion and feasibility rates with their denominators. A failed optimizer execution is not the same as a completed but hydraulically infeasible optimization result.

### 7.2 Objective and constraint outcomes

Report:
- cost distribution for feasible completed runs (mean, median, sample standard deviation, IQR, minimum, maximum);
- best-so-far objective separately from best feasible objective;
- aggregate constraint violation for infeasible completed runs;
- raw hydraulic extrema and margins for every enabled constraint family.

If a scenario has no feasible runs, feasible-cost statistics are **not available**; do not substitute a penalty or zero and do not imply a feasible optimum exists.

The current `check_constraints` returns an aggregate normalized violation and feasibility. Phase 3 reporting should also retain raw pressure/velocity values and per-family margins so the aggregate does not hide which constraint is active or violated.

### 7.3 Design-change outcomes

Compare each perturbed optimized design with its same-seed baseline design using:
- changed variable-pipe count;
- changed-variable-pipe fraction;
- per-pipe diameter-option/diameter changes;
- Hamming distance over the discrete variable-pipe choices;
- length-weighted absolute diameter change;
- objective-cost difference.

Keep fixed pipes out of the changed-variable-pipe denominator. Preserve pipe IDs and candidate-option mapping so design changes remain traceable.

### 7.4 Optimizer variability

Within each scenario, report run-to-run dispersion in:
- feasible cost;
- feasibility;
- design choices/diversity;
- runtime and NFE.

Across scenarios, use paired seed-level differences for cost and design metrics. For feasibility, report the paired transition table (baseline feasible/infeasible × scenario feasible/infeasible), not only two independent percentages.

Do not make inferential claims from the 10-seed pilot. The pilot is for feasibility of the protocol, runtime, and preliminary dispersion. The main study should report paired uncertainty intervals using a predeclared method; the exact interval estimator and any precision/power-based increase above 30 seeds must be finalized before the main run.

## 8. Computational budget

With both perturbation directions admissible for all three parameter families, the matrix has:
- 2 networks;
- 1 baseline + 6 perturbed scenarios per network;
- N matched seeds per network/scenario.

Therefore the optimization-run budget is:

`2 × 7 × N = 14N SADE runs`

| Study | Matched seeds | SADE runs |
|---|---:|---:|
| Pilot | 10 | 140 |
| Main (minimum target) | 30 | 420 |

If a physical parameter has only one admissible direction, reduce the scenario count accordingly. Do not spend the saved budget inventing unsupported scenarios.

Additional fixed-design and post-optimization hydraulic evaluations are required and should be counted separately from SADE runs. The optimization evaluation budget per run depends on population, generations, convergence, restarts, and cache behavior; record observed NFE and hydraulic simulation counts rather than assuming a single exact number.

The pilot must measure wall time and actual hydraulic simulation counts before committing to the main study. If the measured cost is excessive, review the experimental budget/configuration before running the main matrix; do not silently change optimizer settings between scenarios.

## 9. Statistical analysis plan

The 10-seed pilot is descriptive and operational. It must not be used to claim statistically established physical sensitivity.

For the main study:
- use paired seed-level scenario-minus-baseline differences;
- report effect size and uncertainty interval, not only p-values;
- retain all run statuses and report missing-pair counts;
- analyze feasible-cost differences on the subset where both paired runs are feasible, while separately reporting feasibility transitions to expose selection effects;
- report design-change distributions alongside objective changes;
- state clearly when a scenario has too few feasible paired observations for a stable cost comparison.

The paired confidence-interval method, resampling count (if bootstrap is selected), and any multiple-comparison handling across the six perturbations must be declared before examining main-study outcomes.

## 10. Validation gates before full study

### Gate A — synthetic orchestration tests
- deterministic seed list and exact pairing across scenarios;
- one fresh network/problem/cache/solver per scenario × seed;
- no baseline or cross-scenario mutation;
- repeated same-seed/same-scenario execution gives matching outputs within declared tolerance;
- scenario order does not change results;
- failures are retained and denominators are correct.

### Gate B — optimization invariants
- fixed-design objective cost is unchanged across physical scenarios;
- physical scenario changes affect only intended WNTR attributes;
- candidate diameters, unit costs, lengths, pipe IDs/order, constraints, and variable/fixed partition are identical across scenarios;
- all returned positions are valid full diameter vectors;
- post-run hydraulic evaluation reproduces the run's feasibility classification under the same backend/configuration, or any discrepancy is explained.

### Gate C — small real-network smoke test
Run a deliberately small, fixed-configuration SADE case on Hanoi and Two-loop with a tiny seed set before the 10-seed pilot. Verify resource cleanup, backend identity, raw hydraulic capture, and scenario isolation.

### Gate D — pilot review
Run the 10-seed matrix only after Gates A–C pass. Review wall time, NFE, hydraulic simulation counts, failure modes, feasibility, and observed dispersion. Then freeze the main-study configuration and statistical analysis plan.

### Gate E — main study
Run at least 30 matched seeds using the frozen configuration. Increase N if pilot variance/precision review shows 30 is insufficient. Preserve raw per-run artifacts so tables and figures can be regenerated without rerunning the optimizer.

## 11. Resolved protocol decisions

The following values are the controlled Phase 3 protocol for the initial benchmark study. They are **study-defined stress perturbations**, not empirical probability distributions or claims about real-world uncertainty. The benchmark sources provide nominal model values but do not provide uncertainty intervals for demand, roughness, or reservoir head.

### 11.1 Physical scenario levels

Use network-wide selectors: all junction demand base values, all pipes, and all reservoirs. Each benchmark has one reservoir, all pipes share Hazen–Williams C=130, and all junctions have a single base-demand entry in the supplied INP. The demand adapter must still preserve any pattern/category metadata and scale each selected base value exactly once.

| Parameter | Hanoi baseline | Two-loop baseline | Low scenario | High scenario |
|---|---:|---:|---:|---:|
| Demand multiplier | 1.00 | 1.00 | 0.90 | 1.10 |
| Hazen–Williams C | 130 | 130 | 117 | 143 |
| Reservoir head | 100 m | 210 m | Network-specific delta below | Network-specific delta below |

Demand and roughness use symmetric ±10% stress levels. These are deliberately transparent, easy to reproduce, and sufficiently separated from numerical finite-difference steps. They must not be described as measured uncertainty bounds.

For reservoir head, use a network-scaled perturbation equal to ±10% of the nominal static head reserve above the benchmark's Pmin requirement:

H_reserve = H_reservoir - max(junction elevation) - Pmin

With Pmin=30 m:
- Hanoi: 100 - 0 - 30 = 70 m reserve; apply delta_head = ±7.0 m.
- Two-loop: 210 - 165 - 30 = 15 m reserve; apply delta_head = ±1.5 m.

This scaling avoids imposing the same absolute head shift on networks with very different static head reserves. It remains a controlled stress-test convention, not a published operating envelope. The resulting reservoir heads remain positive and above the highest junction elevation.

If a future study obtains documented utility operating ranges or uncertainty distributions, those should replace these stress levels in a separately versioned study protocol; do not retroactively relabel this experiment as probabilistic uncertainty analysis.

### 11.2 Constraints and benchmark model

- Enable Pmin=30 m only for both networks.
- Keep Pmax, Vmin, and Vmax disabled, consistent with the benchmark READMEs and reference formulations.
- Capture raw pressure and velocity arrays and constraint margins for every run. Velocity remains a reported hydraulic response, not an active feasibility constraint in this experiment.
- Keep the physical scope steady-state and Hazen–Williams only.
- Record actual effective demand values, C values, reservoir heads, and target IDs in each scenario's provenance.

### 11.3 Frozen SADE configuration

Use the benchmark reproduction settings documented in the network READMEs, unchanged across all scenarios within each network:

| Setting | Hanoi | Two-loop |
|---|---:|---:|
| Population (NS) | 200 | 100 |
| Maximum generations | 500 | 300 |

Freeze SADE-specific settings to the paper-faithful implementation defaults:
- F range: [0.1, 0.9].
- CR range: [0.1, 0.9].
- Coefficient-of-variation convergence enabled.
- Tolerance: 1e-6.
- Stagnation safeguard: 300 generations.
- Restart disabled.
- Constraint policy: deb_prefers.
- Parallel execution disabled for the initial controlled study.
- A new empty evaluation cache for every scenario × seed run.

The same network-specific configuration is used for baseline, fixed-design comparisons, and all perturbed re-optimizations. Do not tune settings after observing pilot scenario outcomes. The two benchmark READMEs recommend Hanoi NS=200/MaxGen=500 and Two-loop NS=100/MaxGen=300; the source script's shorter generation caps are not used for this study.

### 11.4 Seed schedule

Use master experiment seed 42, matching the existing benchmark experiment convention. Generate 30 unique run seeds once using the same deterministic NumPy generator/unique-seed procedure as run_experiment. Persist the exact ordered seed list in the study manifest before execution:
- Pilot: first 10 seeds.
- Main study: all 30 seeds, reusing the pilot's first 10 results and executing only the remaining 20, unless the pilot review changes the frozen protocol.
- Reuse the same ordered seed list across both networks and every physical scenario.

The seed list is a reproducibility key, not a guarantee of identical random-number consumption or trajectories across different physical models.

### 11.5 Backend and failure policy

Use **Fast EPANET as the sole optimization backend**, with strict per-run validation against the WNTR reference path. This is the practical choice for the 140-run pilot and 420-run minimum main matrix, while preserving the Phase 2 cross-backend validation evidence.

The generic get_solver helper catches Fast Solver initialization/validation errors and silently selects WNTR. That behavior is unsuitable for this study. The private Phase 3 runner must:
1. create a fresh scenario-specific optimization problem;
2. call the existing strict _validated_solver(problem) path and inject the returned solver into that problem before SADE starts, so get_solver reuses the already-validated instance;
3. treat initialization or validation failure as an explicit failed run—never fall back to WNTR;
4. record backend identity, WNTR/EPANET version information, and validation outcome;
5. close the solver in a finally path after optimization and final response capture.

The final best-design evaluation must use the same validated Fast EPANET solver/backend. If the strict backend cannot be established, retain the failure status and error; do not replace the missing result with a different backend's output.

### 11.6 Paired statistical analysis

Predeclare six physical contrasts per network (low/high for each of the three parameter families).

- **Feasibility:** report the complete paired feasible/infeasible transition table and paired feasibility-rate difference. Use exact McNemar tests for paired binary transitions when inferential testing is reported.
- **Feasible objective cost:** calculate paired seed-level cost differences only for pairs where both baseline and scenario runs completed successfully and are feasible. Report the paired sample size and explicitly disclose the resulting feasible-pair selection. If no adequate paired sample exists, report cost comparison as unavailable rather than imputing a penalty.
- **Continuous paired outcomes** (cost differences, design-distance metrics, and selected hydraulic margins): use a paired, seed-resampling bootstrap with 10,000 resamples and 95% percentile intervals. Resample complete seed pairs, not individual scenario observations.
- **Multiplicity:** apply Holm correction across the six physical contrasts separately within each declared inferential outcome family. Report unadjusted effect estimates and intervals alongside adjusted p-values where tests are used.
- Report mean and median paired differences, sample standard deviation, IQR, and the number of usable pairs. The 10-seed pilot remains descriptive/operational and is not used for confirmatory claims.

For the main study, 30 seeds is the minimum target. Reassess interval width and missing-pair rate after the pilot; any increase above 30 must be declared before inspecting main-study outcomes.

## 12. Remaining implementation decisions

The main experimental choices are now fixed. The following engineering details remain to be designed during implementation:
1. A versioned study-manifest and per-run artifact schema that preserves raw hydraulic arrays without duplicating large data unnecessarily.
2. The private single-run orchestration boundary and deterministic cleanup behavior.
3. How to capture per-family raw constraint margins alongside the existing aggregate check_constraints result.
4. Synthetic isolation tests and a tiny real-network smoke-test configuration before the 10-seed pilot.

These are implementation details, not reasons to alter the approved scenario levels, SADE settings, backend policy, or statistical protocol without a documented protocol revision.

## 13. Current conclusion

The initial Phase 3 study protocol is now specified: SADE only; Hanoi and Two-loop; network-wide demand, Hazen–Williams roughness, and reservoir-head stress scenarios; Pmin=30 m only; matched seed master 42; network-specific benchmark SADE budgets; strict Fast EPANET with no fallback; and paired bootstrap/McNemar analysis with Holm multiplicity control.

The stress levels are explicitly study-defined and must not be interpreted as measured real-world uncertainty ranges. No Phase 3 implementation or local test result is claimed by this design document.
