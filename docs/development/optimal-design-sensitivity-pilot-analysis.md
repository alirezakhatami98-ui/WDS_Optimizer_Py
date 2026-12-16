# Phase 3 optimal-design sensitivity pilot analysis

## Purpose and evidence boundary

This analysis consumes a completed study directory produced by
`scripts/run_optimal_design_sensitivity_pilot.py`. It reads the manifest,
per-run JSON metadata, and checksummed NPZ arrays only. It does not load or
modify benchmark INP files, construct hydraulic models, invoke Fast EPANET, or
run SADE.

The 10-seed pilot is descriptive and operational. It is not confirmatory
evidence and must not be pooled with the later 30-seed main study.

Before analysis, the tool requires:
- study status `completed` (or `finalized`);
- exact equality between expected and recorded logical run keys;
- every expected run to pass manifest, metadata, array-inventory, and SHA-256
  verification;
- all expected records to have `success` status.

A failed gate stops analysis rather than silently dropping or imputing runs.

## Stage interpretation

- Stage A / baseline: baseline SADE design and baseline hydraulic evaluation.
- Stage B / fixed design: the exact Stage A diameter vector evaluated under each
  physical scenario. It isolates the physical-model effect without changing
  the design. Stage B baseline is an artifact reference to Stage A, not a new
  independent evaluation.
- Stage C / re-optimized: independent SADE optimization under each perturbed
  physical scenario. It captures the combined physical-model and
  re-optimization response.

All deltas are paired by network and exact seed to that seed's Stage A baseline.

## Report outputs

Run:

```powershell
python scripts/analyze_optimal_design_sensitivity_pilot.py --study-id pilot_YYYYMMDDTHHMMSSZ
```

By default, the tool writes into
`artifacts/optimal_design_sensitivity/<study_id>/analysis/`:

- `pilot_analysis.json`: provenance, verified inventory, scenario/configuration
  metadata, descriptive aggregates, and per-run metrics.
- `pilot_run_metrics.csv`: one row per expected logical run (280 rows for the
  approved two-network, ten-seed pilot).
- `pilot_per_pipe_design_changes.csv`: per-pipe Stage C diameter differences
  against the paired Stage A design.
- `pilot_scenario_summary.csv`: compact network × stage × scenario table for
  feasibility, cost, hydraulic response, design change, and convergence
  progress.

## Metrics and definitions

### Feasibility and cost
- Feasible/infeasible counts by network, stage, and scenario.
- Paired feasibility transition categories relative to Stage A:
  feasible-to-feasible, feasible-to-infeasible, infeasible-to-feasible, and
  infeasible-to-infeasible.
- Objective cost across all runs, plus a separate feasible-only cost summary.
- Absolute and percentage cost differences relative to the same-network,
  same-seed Stage A score, with a separate feasible-only delta summary.
- Stage B cost invariance is checked as an analysis gate; physical
  perturbations must not change the pipe-sizing objective for a fixed design.

### Hydraulic response
- Minimum junction pressure and its attaining junction ID.
- Maximum pipe velocity and its attaining pipe ID.
- Minimum Pmin signed margin, attaining junction ID, and violating-junction
  count.
- Paired changes in minimum pressure, maximum velocity, and minimum Pmin margin
  relative to the same-seed Stage A baseline.

Pressure and velocity metrics are descriptive outputs; only Pmin is enabled as
an optimization constraint in this protocol. The analysis does not reinterpret
disabled Pmax/Vmin/Vmax families as feasibility criteria.

### Design response
- Changed-pipe count and Hamming distance over the full diameter vector.
- Changed-pipe fraction uses all network pipes as its denominator. Fixed pipes
  are invariant by the runner's integrity checks, so changed-pipe count can
  only arise from variable pipes; the fraction is not normalized by the number
  of variable pipes because that mask is not persisted in the current artifact
  schema.
- Sum of absolute diameter changes over the full pipe vector.
- Per-pipe baseline diameter, scenario diameter, signed diameter delta, and
  changed flag for every Stage C scenario and seed.

A length-weighted diameter-change metric is intentionally omitted: pipe lengths
are not persisted in the run NPZ files. Do not infer or reconstruct it from
unverified external data during this analysis.

### Optimizer diagnostics
- Execution time, NFE, hydraulic simulation count, and first feasible
  generation where recorded.
- First feasible generation 0 means the initial population already contained a
  feasible solution. Missing progress data is null, not zero.

## Statistical interpretation

The tool reports descriptive means, medians, sample standard deviations,
minima, maxima, and counts. All-run objective costs and feasible-only costs are
reported separately because conditioning on feasibility can induce selection
bias. It does not compute pilot p-values, confidence
claims, or significance rankings. The 10-seed pilot is intended to expose
operational behavior, feasibility patterns, effect magnitudes, data quality,
and variance for planning the main study.

The paired seed design reduces between-seed noise but does not guarantee
identical random-number consumption or optimizer trajectories after physical
scenario changes. Feasible-only cost comparisons are subject to selection
effects; always read cost summaries alongside feasibility transitions.

## Reproducibility

The JSON report includes study ID, protocol version, repository commit,
configuration, scenario definitions, seed list, and verified run count.
Original manifest, JSON, and NPZ artifacts remain the authoritative evidence.
Analysis outputs are derived files and must not be used to overwrite or replace
the original run artifacts.
