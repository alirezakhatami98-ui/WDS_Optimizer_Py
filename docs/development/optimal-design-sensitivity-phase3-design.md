# Phase 3 — Optimal-Design Sensitivity: Experimental Design

**Status:** Protocol/design, schema, construction, single-run runner, Stage A/B/C orchestration, persistence, real-network smoke, and 10-seed pilot harness implemented; Windows validation of the pilot harness is pending  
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

## 12. Private orchestration design

### 12.1 Immutable study inputs and scenario construction

At study start, load the unperturbed network and optimization files once through the existing public build_problem path. Treat the returned baseline problem as read-only study input. Snapshot:
- network identity and ordered pipe/junction IDs;
- baseline pipe diameters, pipe lengths, diameter candidate vector, unit-cost vector;
- variable/fixed pipe index arrays;
- constraint dictionary and unit metadata;
- input-file hashes and repository commit.

For each required physical model, construct a new network from the immutable baseline (deep copy, then apply one typed physical adapter). Never derive a scenario from a previously perturbed network. Verify that scenario construction changes only the intended physical fields and leaves pipe IDs/order, diameters, lengths, optimization candidates, costs, and variable/fixed partition unchanged.

A private helper should build the legacy optimization problem from:
- the fresh scenario network;
- copied baseline optimization arrays and index arrays;
- a deep-copied constraint dictionary;
- copied pipe/junction ordering and unit metadata.

It should call the existing build_optimization_problem function rather than duplicate its dictionary schema. Do not change public build_problem or OptimizationRequest for this study.

### 12.2 One isolated SADE run

Implement a private runner around the existing ALGORITHM_REGISTRY["SADE"]["run"] function; do not call the multi-run run_experiment loop.

For one network × scenario × seed:
1. Allocate a fresh scenario network and a fresh optimization problem.
2. Build a fresh AlgorithmConfig with the network's frozen NS/MaxGen and copied SADE settings.
3. Set config.Seed to the exact persisted run seed, config.Cache = {}, config.Restart.Enabled = False, config.Parallel.Enabled = False, and config.constraint_policy = "deb_prefers".
4. Initialize Fast EPANET through the strict existing _validated_solver(problem) function. Do not call generic get_solver to initialize it, because that helper catches validation errors and silently disables Fast EPANET.
5. Inject the validated solver into the fresh problem as problem["_solver"] = solver. This is intentional: the existing evaluate_population calls get_solver(problem), which returns the already-injected instance without another initialization or fallback.
6. Invoke the registered SADE run function with a fresh meta = {}, no shared callbacks, and the fresh problem/config.
7. For a returned best position, perform one final solver.solve_result(position) evaluation using the same physical scenario and backend. Capture raw pressures, signed flows, velocities, convergence and warnings. Recompute feasibility and aggregate violation from this final response and compare with SADE's returned feasibility; record any mismatch as an integrity error, not as a silent correction.
8. Close the solver in finally, including when SADE or final evaluation raises. The solver close operation is idempotent; still track whether initialization succeeded so cleanup errors can be recorded without masking the primary failure.

The runner must preserve the distinction between:
- Success: SADE completed, regardless of hydraulic feasibility;
- Partial: SADE cancellation returned a usable best-so-far result;
- Cancelled: cancellation before a usable design was produced;
- Failed: solver initialization, optimization, or final hydraulic evaluation failed;
- NotStarted: a scheduled run was not attempted because the study was stopped before it began.

A completed but infeasible design is Success with feasible=false; it is not a failed execution. A strict Fast EPANET initialization/validation failure is Failed; it must never be retried on WNTR.

### 12.3 Stage A/B/C execution graph and avoiding duplicate work

For each network and seed:
- Stage A: execute baseline SADE once and save the best-design hydraulic evaluation as part of the Stage A artifact.
- Stage B baseline: reference the exact Stage A final hydraulic evaluation; do not run it a second time.
- Stage B perturbed: evaluate the Stage A baseline diameter vector on each of the six perturbed physical models, each with a fresh network clone and fresh validated Fast EPANET solver. No optimization is run in Stage B.
- Stage C perturbed: execute SADE from scratch on each perturbed physical model using the same seed, but with a different fresh network, problem, cache, and solver from its corresponding Stage B evaluation.

This yields, per network × seed, one Stage A optimization, six Stage B fixed-design hydraulic evaluations (with the baseline evaluation reused from Stage A), and six Stage C optimizations. Across two networks this is 14N SADE runs and 12N additional Stage B hydraulic evaluations, with Stage A baseline final evaluations reused. Count Stage C final-design hydraulic evaluations separately from the SADE-internal candidate evaluations.

A failure in one stage must not corrupt or suppress unrelated stages. For example, a failed Stage C run does not erase its Stage B fixed-design result. Preserve stage-level status and explicit dependencies.

### 12.4 Per-family constraint evidence

The final hydraulic response must remain aligned to the complete ordered constraint domains:
- pressures: every junction_name in the same order used by the optimization evaluator;
- velocities: every pipe_name in the same order used by the optimization evaluator;
- flows: every pipe_name, signed, in m³/s.

For every constraint family, store:
- enabled flag and threshold in SI units;
- signed raw margin per element (positive = satisfies; negative = violates);
- minimum margin and attaining element ID;
- number of violating elements;
- normalized positive violation array and its mean, matching the current check_constraints normalization.

Margin definitions:
- Pmin: pressure − Pmin;
- Pmax: Pmax − pressure;
- Vmin: velocity − Vmin;
- Vmax: Vmax − velocity.

For disabled families, preserve the enabled=false flag and threshold but mark their constraint interpretation as inactive; do not include them in aggregate feasibility/violation. The aggregate normalized violation and feasibility recomputed from the enabled families must match check_constraints under the same convergence status. Retain raw hydraulic arrays even when the design is infeasible.

### 12.5 Run identity and determinism

Use a stable logical run key composed of:
study_id / network_id / stage / scenario_id / seed.

The same seed list is generated once from master seed 42 using the current run_experiment NumPy procedure: default_rng(42), integer draws in [0, 2**32−1), np.unique to remove duplicates (which also sorts the values), and additional draws only if needed until 30 unique seeds exist; then retain the first 30. Persist the exact resulting list in the manifest. Do not regenerate or rely only on the master seed during later analysis.

The deterministic test contract is same input artifact + same scenario + same seed + same software/backend versions ⇒ matching design, objective, feasibility and hydraulic arrays within declared numerical tolerances. It does not assert identical trajectories across different physical scenarios.

## 13. Artifact and manifest schema

Use a versioned, directory-based study artifact. Keep human-readable metadata separate from dense numeric arrays:

artifacts/optimal_design_sensitivity/<study_id>/
  manifest.json
  runs/<network_id>/<stage>/<scenario_id>/
    seed_<seed>.json
    seed_<seed>.npz

The artifact root is an output location, not a source-controlled fixture. The study implementation should accept an explicit output directory; do not hard-code a developer's local path.

### 13.1 Manifest JSON

The manifest is written before the first run and updated atomically after each completed/failed run. It contains:
- schema name and integer schema version;
- study ID, creation timestamp (UTC), protocol version and status;
- repository commit, Python/platform, WNTR, EPANET and NumPy versions;
- hashes of INP, diameter candidate, and cost input files;
- network IDs and ordered element IDs (or references to a compact topology metadata file);
- scenario definitions, adapter names, targets, requested/effective values, units and provenance;
- exact ordered 30-seed list, master seed 42, pilot/main allocation;
- full SADE, constraint, optimization and backend configuration;
- stage definitions and expected run keys;
- per-run artifact relative paths, status, checksums and completion timestamps;
- aggregate counts by network/stage/scenario/status.

The manifest must distinguish planned, running, completed, interrupted and finalized study states. An interrupted process must be resumable by checking completed run keys and artifact integrity; it must not overwrite valid completed runs silently.

### 13.2 Per-run JSON metadata

Each run JSON stores:
- schema version and stable run key;
- network, stage, scenario, seed and paired baseline seed;
- start/end timestamps, elapsed seconds, status, error class/message and traceback reference where appropriate;
- algorithm identity and full effective SADE configuration;
- backend identity, backend validation outcome and version information;
- NFE, NFE-to-best, hydraulic simulation count, convergence/stagnation flags, generations, restart history, and SADE diagnostics (Cv, mean F, mean CR);
- objective score, feasibility, aggregate violation, full diameter position and a clear statement whether the result is optimized or fixed-design;
- references/checksums for numeric arrays;
- per-family enabled flags, SI thresholds, extrema, attaining IDs, violation counts, mean normalized violations;
- fixed-design comparison reference and paired baseline reference where applicable.

JSON must be standards-compliant: encode unavailable numeric values as null, not NaN or Infinity. Store traceback text in a separate bounded diagnostic field/file if it becomes large.

### 13.3 Numeric NPZ arrays

Use one compressed NPZ per run when numeric data exists. Arrays use explicit names and stable ordering:
- junction_ids, pipe_ids (string arrays);
- pressures_m, flows_m3_s, velocities_m_s;
- pmin_margin_m, pmax_margin_m, vmin_margin_m_s, vmax_margin_m_s;
- corresponding positive normalized-violation arrays;
- diameter_position_m, convergence, and optional per-generation SADE diagnostic arrays.

If no valid hydraulic result exists, do not fabricate an NPZ or zero arrays; record the absent array artifact and the reason in JSON. Partial/cancelled runs may store raw arrays only if a final best-so-far design was successfully re-evaluated. Keep raw arrays even for hydraulically infeasible completed designs.

### 13.4 Integrity and resume rules

- Write each JSON/NPZ to a temporary sibling path, flush and close it, then atomically replace the final path.
- Compute SHA-256 for each finalized artifact and store it in the manifest.
- Never mark a run complete before its required metadata and numeric artifact have been written and verified.
- On resume, validate schema version, run key, file existence, checksum and status before skipping a run.
- A failed run may be retried only through an explicit retry record/attempt number; preserve the original failure rather than overwrite it.
- Do not use pickle for study artifacts. JSON + NPZ is sufficient for the required structured metadata and numeric arrays.

## 14. Implementation sequence and acceptance gates

1. **Schema-only layer — implemented and locally validated:** typed internal models/constants for manifest, run keys/statuses, artifact paths, validation and strict JSON serialization are in place. Dense NumPy arrays are rejected from JSON metadata; non-finite scalar metadata is represented as null. The user confirmed 12 focused tests passing.
2. **Pure construction layer — implemented and locally validated:** exact run-seed schedule reproduction, isolated scenario-specific problem construction, and ID-aligned per-family constraint margins are implemented. The user confirmed 23 combined schema/construction tests passing.
3. **Single-run execution layer — implemented; local validation pending:** `run_sade_once` builds a fresh problem/config/cache, initializes Fast EPANET through `_validated_solver` (never the fallback-capable `get_solver`), injects the validated solver, invokes the registered SADE function, re-evaluates the final design, preserves raw pressure/flow/velocity and per-family margins, maps cancellation/failure statuses, and closes the solver in `finally`. Synthetic runner tests are committed but await local execution.
4. **Stage orchestrator — implemented; local validation pending:** `run_study_matrix` schedules Stage A baseline optimization, Stage B baseline alias plus perturbed fixed-design evaluations, and Stage C independent perturbed re-optimizations for each exact seed. Stage B baseline is a reference to the Stage A result, not a duplicate hydraulic run. Stage B fixed-design objective cost is checked as an invariant across physical scenarios. Stage C is not suppressed by Stage A/B failure; only dependent Stage B evaluations are marked NotStarted when Stage A has no usable design. Study cancellation preserves explicit NotStarted records for unattempted work.
5. **Artifact persistence:** implement atomic JSON/NPZ writes, SHA-256 integrity records, manifest updates, and checksum-validated resume/retry behavior.
6. **Synthetic matrix tests — committed; local validation pending:** verify stage counts and exact seed pairing, Stage B baseline reuse, independent Stage C after Stage A failure, cancellation/NotStarted behavior, fixed-design cost invariance, no network/problem/cache/solver sharing, hydraulic array alignment, aggregate feasibility parity, and later atomic writes/checksum resume.
7. **Real-network smoke tests:** run one deliberately small SADE configuration and one seed per network, then repeat the same run to check determinism and resource cleanup. This is a technical smoke test only, not a pilot result.
8. **Pilot gate:** only after all previous gates pass, run the predeclared 10-seed matrix. Review wall time, NFE, simulation counts, failure modes, feasibility, and paired dispersion before deciding whether the minimum 30-seed main study is adequate.

No implementation may silently change the approved physical scenario levels, SADE settings, seed list, backend, or statistical plan. Any change requires a versioned protocol amendment before examining main-study outcomes.

## 15. Current conclusion

The Phase 3 protocol and private orchestration/artifact design are specified. The implementation now contains the schema layer, pure construction helpers, and an initial isolated single-run SADE runner. The runner reuses the existing problem builder, SADE registry entry, strict Fast EPANET validator and constraint semantics without changing public API contracts or generic run_experiment behavior. Each invocation gets a fresh problem/config/cache/solver; it retains raw hydraulic evidence and per-family margins, and closes the solver in a finally path. The generic fallback-capable get_solver path is not used for solver initialization.

The user has locally validated the schema, construction and single-run runner layers (27 combined tests). The Stage A/B/C in-memory orchestrator and isolated fixed-design evaluator are now implemented with synthetic tests committed; local validation is pending. Stage B baseline reuses the Stage A result, Stage B fixed-design costs are checked for invariance, and Stage C remains independent of Stage A/B failures. Atomic artifact persistence/resume, real-network smoke tests and the 10-seed pilot remain gated.


## 16. Implementation status — 2026-12-16

The user has confirmed the following Windows validation for the schema, construction, runner, and Stage A/B/C orchestration layers:

`pytest tests/test_optimal_design_sensitivity_schema.py tests/test_optimal_design_sensitivity_construction.py tests/test_optimal_design_sensitivity_runner.py tests/test_optimal_design_sensitivity_orchestration.py -q` — **33 passed in 6.76s**. `git diff --check` produced no output.

The persistence layer is now implemented in `optimal_design_sensitivity/persistence.py`:
- Atomic sibling-temp writes for manifest JSON, per-run JSON, and compressed NPZ.
- SHA-256 digests stored in the manifest and checked before a run is accepted for resume.
- NPZ uses `allow_pickle=False` for verification; object and non-finite numeric arrays are rejected.
- Full hydraulic arrays, ID arrays, design positions, convergence traces, and per-family raw/normalized margins are separated from JSON metadata.
- Stage B baseline aliases are persisted as metadata references to Stage A without duplicating numeric arrays.
- `save_execution` persists the matrix in dependency-safe Stage A → Stage B → Stage C order, skips already verified completed artifacts, and marks the study completed when all expected logical keys have records.
- Explicit retry creates a new attempt-specific artifact path and preserves the previous attempt metadata in the manifest record's `attempt_history`; no completed artifact is silently overwritten.
- Interrupted or incomplete studies can be reopened from the manifest. Only successful/partial runs with valid metadata, run identity, array inventory, and checksums are returned as resumable completed keys.

**Persistence validation is pending.** Do not treat this layer as accepted until the focused persistence tests and the complete Phase 3 focused suite pass in the user's Windows environment. Real-network smoke tests and the 10-seed pilot remain gated.


## 17. Real-network smoke preparation — 2026-12-16

The user has now confirmed Windows validation of all previously implemented Phase 3 layers:

- Persistence-only tests: **11 passed in 6.27s**.
- Combined schema, construction, runner, orchestration, and persistence suite: **44 passed in 5.86s**.
- `git diff --check` produced no output.

The next integration gate is prepared, but has **not yet been executed**:

- `scenarios.py` constructs six independent OAT physical models from an untouched baseline network. Demand scaling applies to every junction demand time-series base value; Hazen–Williams C applies to every pipe only after confirming the H-W formula and homogeneous C=130 baseline; reservoir-head shifts apply to every reservoir only after checking the network-specific documented baseline.
- Network-specific reservoir shifts are Hanoi ±7.0 m and Two-loop ±1.5 m. Demand levels are 0.90/1.10 and roughness levels are C=117/143.
- Unsupported headloss formulas, heterogeneous roughness baselines, missing demands/reservoirs, and unexpected reservoir heads fail closed. No adapter silently broadens its target domain.
- `scripts/smoke_optimal_design_sensitivity.py` runs the full one-seed Stage A/B/C matrix for selected benchmark networks with an explicitly reduced technical-smoke budget (NS=8, MaxGen=5), writes a separate artifact directory, then repeats each network's baseline SADE run with the same seed/config and compares design, objective, feasibility and hydraulic arrays.
- The smoke seed is the first seed from the approved 30-seed schedule. The smoke artifact is explicitly classified as technical-only and must not be treated as pilot data.
- The script persists run evidence and a smoke summary. Any failed/not-started run or baseline repeatability mismatch yields a nonzero process exit while preserving the diagnostic artifacts.

**Current status:** scenario-adapter unit tests and the smoke script have been committed but are awaiting local Windows validation. Do not start the 10-seed pilot. First run the scenario tests and full Phase 3 focused suite; only after those pass should the real-network smoke script be run.


## 18. Ten-seed pilot execution harness

The predeclared pilot runner is `scripts/run_optimal_design_sensitivity_pilot.py`. It is separate from the reduced-budget technical smoke script and uses the frozen production-study settings:

- Hanoi: NS=200, MaxGen=500.
- Two-loop: NS=100, MaxGen=300.
- Master seed 42; generate and persist the full 30-seed schedule; execute the first 10 seeds for the pilot.
- Both networks are run with the same matched seed before the next seed checkpoint is committed.
- Per matched seed: Stage A baseline optimization, Stage B fixed-design baseline reference plus six physical evaluations, and Stage C six independent scenario re-optimizations.
- Total pilot budget: 140 SADE runs and 120 additional Stage B fixed-design hydraulic evaluations. Stage B baseline is an alias of Stage A, not another solver run.

### 18.1 Exact feasibility-progress evidence

For instrumented study runs only, SADE emits a callback every generation. The normal application/UI callback remains throttled. The callback also identifies whether the initial population already contained a feasible solution; the pilot records this as first feasible generation 0. Otherwise it records the exact first generation in which the global best becomes feasible. The optimizer's existing convergence, NFE, simulation-count, F/CR, and cost traces remain in the run diagnostics/artifacts.

### 18.2 Checkpoint and resume semantics

- A checkpoint is written after the complete matched-seed matrix for both networks has been persisted and checksummed.
- If the process is interrupted inside a seed, that seed is rerun in full on resume. Earlier fully checkpointed seeds are verified and skipped.
- Resume requires the original study ID, unchanged benchmark input hashes, frozen seed schedule, protocol/configuration, software identity, and repository commit.
- Valid completed artifacts are not silently overwritten. `--retry-failed` explicitly creates new attempts for failed runs; interrupted/incomplete seed work is retried while valid successful artifacts are retained.
- The manifest contains all 30 precomputed seeds, but the pilot's expected run-key matrix contains only the first 10. Pilot outputs are explicitly classified as descriptive/operational and must not be pooled into confirmatory main-study inference.

Example commands:

```powershell
# Validate inputs, scenarios, seed list and run budget without starting SADE
python scripts/run_optimal_design_sensitivity_pilot.py --plan-only

# Start a new pilot
python scripts/run_optimal_design_sensitivity_pilot.py
python scripts/run_optimal_design_sensitivity_pilot.py --resume --study-id pilot_YYYYMMDDTHHMMSSZ
python scripts/run_optimal_design_sensitivity_pilot.py --resume --retry-failed --study-id pilot_YYYYMMDDTHHMMSSZ
```

The generated `pilot_summary.json` is a derived convenience summary; the manifest, per-run JSON, and NPZ files remain the authoritative evidence.

**Validation gate:** the pilot harness and exact-progress callback changes are committed but require the focused Windows test suite and a final script review. Do not start the 10-seed pilot until the user confirms those checks.
