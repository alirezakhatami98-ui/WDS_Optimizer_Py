# Phase 3 optimal-design sensitivity — 30-seed main study

## Frozen protocol

The main study is a separate confirmatory dataset. It does not append to or pool
the 10-seed pilot. It uses the same predeclared 30-seed schedule (master seed
42), both benchmark networks, the same six physical stress scenarios, and the
same SADE settings and strict Fast EPANET backend.

Only Pmin = 30 m is active. Pmax, Vmin, and Vmax remain disabled, consistent
with the published Hanoi and Two-loop benchmark formulations. Maximum pipe
velocity is retained as a diagnostic output, not a feasibility criterion.

## Run matrix and budget

For each of two networks and each of 30 matched seeds:
- Stage A: one baseline SADE optimization.
- Stage B: baseline fixed-design alias plus six fixed-design physical scenario
  evaluations.
- Stage C: six independent SADE re-optimizations.

This yields 840 logical run records: 420 SADE optimizations and 360 additional
Stage B hydraulic evaluations. The Stage B baseline is a reference to Stage A
and does not trigger a duplicate solver call.

Hanoi: NS=200, MaxGen=500. Two-loop: NS=100, MaxGen=300. SADE settings,
restart policy, scenario levels, and seed schedule are unchanged from the
approved pilot protocol.

## Execution

First validate the plan without starting optimization:

```powershell
python scripts/run_optimal_design_sensitivity_main.py --plan-only
```

The plan must report 30 main-study seeds, 840 logical records, 420 SADE runs,
and 360 additional Stage B evaluations.

After confirming a clean Git worktree and committing the exact source revision:

```powershell
python scripts/run_optimal_design_sensitivity_main.py
```

The runner checkpoints after every complete matched seed across both networks.
If interrupted, resume with the exact ID printed by the runner:

```powershell
python scripts/run_optimal_design_sensitivity_main.py --resume --study-id main_YYYYMMDDTHHMMSSZ
```

Failed attempts are not silently overwritten. Retry only after reviewing the
recorded failure:

```powershell
python scripts/run_optimal_design_sensitivity_main.py --resume --retry-failed --study-id main_YYYYMMDDTHHMMSSZ
```

Artifacts are stored under
`artifacts/optimal_design_sensitivity/<study_id>/`. The runner refuses a dirty
worktree and resume requires exact agreement of commit, seed schedule, input
hashes, and configuration.

## Main-study analysis

Only after all 840 logical records are successful and checksum-verified:

```powershell
python scripts/analyze_optimal_design_sensitivity_main.py --study-id main_YYYYMMDDTHHMMSSZ
```

Outputs are written to the study's `main_analysis/` directory:
- `main_analysis.json`
- `main_run_metrics.csv`
- `main_paired_comparisons.csv`

Feasibility is compared pairwise against the same-seed Stage A baseline using
two-sided exact McNemar tests. Holm step-down adjustment is applied to the
single predeclared family of 24 tests (2 networks × 6 scenarios × Stage B/C).

For Stage C cost, the estimand is the mean paired objective-cost difference
among seeds where both the baseline and scenario-specific design are feasible.
A 10,000-resample paired percentile bootstrap produces a 95% interval. The
number of eligible pairs is always reported; this feasible-pair estimand is
subject to selection effects and is not interpreted without feasibility
transitions.

Paired bootstrap intervals are also reported for minimum-pressure margin,
minimum pressure, and maximum velocity changes. These hydraulic metrics are
diagnostic; velocity constraints remain disabled. A feasible design with a
very small positive Pmin margin is not described as robust.

The 10-seed pilot is excluded from all inferential tests and bootstrap samples.
Failed, missing, or checksum-invalid records stop analysis; no run is silently
dropped or imputed.
