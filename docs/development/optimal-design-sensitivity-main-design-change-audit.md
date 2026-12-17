# Phase 3B — Main-study design-change attribution and pressure-robustness audit

## Status and scope

This audit uses the completed confirmatory main study:

- Study: `main_20261216T232544Z`
- Protocol: `phase3-optimal-design-main-v1`
- Repository source commit recorded by the study: `1cc471b1612b20454748dab63f73aeeb5a8d9c14`
- Verified logical run records: 840/840
- Per-pipe design-change records: 7,560
- Networks: Hanoi and Two-loop
- Re-optimization scenarios: six per network, 30 matched seeds per scenario

The analysis is descriptive and engineering-oriented. It does not rerun SADE or hydraulic simulations. It does not add constraints, pool pilot data, or change the predeclared Pmin-only formulation. Velocity remains diagnostic only.

## Method and interpretation limits

1. Each Stage C pipe record compares the optimized scenario diameter with the corresponding Stage A baseline diameter for the same network and seed.
2. Per-scenario pipe-change frequency has denominator 30 seeds. Aggregate recurrence across all six scenarios has denominator 180 scenario-seed solutions per pipe. This aggregate is a descriptive recurrence count, not a pooled inferential test.
3. Pipe-level recurrence is not a causal sensitivity measure. The optimizer changes a coupled network design; individual pipe changes may co-occur and compensate for one another.
4. The topology comparison uses the benchmark `.inp` connectivity. A pipe being adjacent to a pressure-critical junction is useful mechanistic context, but does not prove that its diameter change alone caused the pressure response.
5. The study establishes feasibility only for the active constraint Pmin = 30 m. It does not establish compliance with a velocity limit, because Vmin and Vmax were disabled by the benchmark formulation.

## 1. Design-change intensity by scenario

Mean changed-pipe fraction across the 30 Stage C runs:

| Network | Scenario | Mean changed-pipe fraction | Mean changed pipes per run |
|---|---|---:|---:|
| Hanoi | Demand −10% | 49.8% | 16.93 / 34 |
| Hanoi | Demand +10% | 53.2% | 18.10 / 34 |
| Hanoi | Roughness C=117 | 52.1% | 17.70 / 34 |
| Hanoi | Roughness C=143 | 49.0% | 16.67 / 34 |
| Hanoi | Reservoir head low | 38.4% | 13.07 / 34 |
| Hanoi | Reservoir head high | 46.6% | 15.83 / 34 |
| Two-loop | Demand −10% | 35.8% | 2.87 / 8 |
| Two-loop | Demand +10% | 56.7% | 4.53 / 8 |
| Two-loop | Roughness C=117 | 63.3% | 5.07 / 8 |
| Two-loop | Roughness C=143 | 35.8% | 2.87 / 8 |
| Two-loop | Reservoir head low | 62.9% | 5.03 / 8 |
| Two-loop | Reservoir head high | 57.5% | 4.60 / 8 |

Hanoi changes a larger absolute number of pipes because it has 34 decision pipes; Two-loop has only eight. On a fraction basis, Two-loop shows the largest redesign intensity under low roughness and low reservoir head.

## 2. Recurrently modified pipes

Across all six scenarios and 30 seeds (180 scenario-seed solutions per pipe), the most frequently modified pipes are:

| Network | Pipe | Changed solutions | Recurrence |
|---|---:|---:|---:|
| Hanoi | 26 | 152 / 180 | 84.4% |
| Hanoi | 28 | 148 / 180 | 82.2% |
| Hanoi | 27 | 146 / 180 | 81.1% |
| Hanoi | 16 | 143 / 180 | 79.4% |
| Hanoi | 17 | 137 / 180 | 76.1% |
| Hanoi | 15 | 134 / 180 | 74.4% |
| Two-loop | 45 | 123 / 180 | 68.3% |
| Two-loop | 43 | 99 / 180 | 55.0% |
| Two-loop | 46 | 98 / 180 | 54.4% |
| Two-loop | 49 | 95 / 180 | 52.8% |
| Two-loop | 48 | 95 / 180 | 52.8% |
| Two-loop | 47 | 95 / 180 | 52.8% |

These rankings identify recurring optimizer decision variables, not universally critical pipes. Scenario-specific direction and magnitude must be retained when interpreting any one pipe.

## 3. Topology and pressure-bottleneck alignment

### Hanoi

The Stage A minimum-pressure junction frequencies were:

- Junction 30: 15/30 seeds
- Junction 13: 9/30
- Junction 29: 5/30
- Junction 26: 1/30

Under Stage C, the pressure bottleneck remained concentrated mainly at junctions 13 and 30:

| Scenario | Junction 13 | Junction 30 | Other bottlenecks |
|---|---:|---:|---|
| Demand −10% | 29 | 1 | — |
| Demand +10% | 24 | 5 | Junction 22: 1 |
| Roughness C=117 | 15 | 15 | — |
| Roughness C=143 | 2 | 9 | Junction 26: 13; 8: 5; 29: 1 |
| Reservoir head low | 28 | 2 | — |
| Reservoir head high | 4 | 21 | Junction 8: 3; 9: 1; 15: 1 |

Topology observations:

- Pipe 12 connects junctions 12–13. Junction 13 is therefore directly served by pipe 12.
- Pipe 12 starts at 609.6 mm. Its Stage C response is directionally consistent with the physical stress:
  - Demand −10%: reduced by 101.6 mm in 30/30 solutions.
  - Demand +10%: increased in 26/30 solutions; mean delta +132.1 mm.
  - Roughness C=117: increased in 28/30 solutions; mean delta +142.2 mm.
  - Roughness C=143: reduced by 101.6 mm in 30/30 solutions.
- Junction 30 is connected to pipes 31 and 32. Pipe 32 changes in 18–21 of 30 solutions in several demand/roughness scenarios, while pipe 31 is almost always unchanged. This makes pipe 32 a stronger candidate for follow-up hydraulic attribution than pipe 31.
- Pipes 26 and 27 are also frequently modified and are adjacent to junction 26, which appears as the minimum-pressure junction in a substantial share of the roughness-high solutions.

The pipe 12 pattern is particularly clear. It is still a coupled optimization result: the audit does not isolate its hydraulic contribution from changes elsewhere in the network.

### Two-loop

The Stage A minimum-pressure junction frequencies were:

- Junction 36: 22/30 seeds
- Junction 37: 8/30

Stage C minimum-pressure junctions remained concentrated at 36 and 37:

| Scenario | Junction 36 | Junction 37 | Other bottlenecks |
|---|---:|---:|---|
| Demand −10% | 29 | 1 | — |
| Demand +10% | 15 | 15 | — |
| Roughness C=117 | 18 | 12 | — |
| Roughness C=143 | 29 | 1 | — |
| Reservoir head low | 13 | 17 | — |
| Reservoir head high | 26 | 3 | Junction 33: 1 |

Topology observations:

- Pipe 46 connects junctions 34–36.
- Pipe 47 connects junctions 36–37.
- Pipe 49 connects junctions 35–37.
- These three pipes sit directly on links incident to the two recurrent pressure-bottleneck junctions and are modified frequently:
  - Pipe 46: 10–21 changes per scenario.
  - Pipe 47: 9–22 changes per scenario.
  - Pipe 49: 9–22 changes per scenario.
- Pipe 43 is also frequently changed under demand-high and roughness-low scenarios, indicating that the redesign is not limited to the immediate bottleneck junction links.

## 4. Cost and minimum-pressure margin after re-optimization

All Stage C scenarios remained feasible in 30/30 seeds. This section distinguishes economic recovery from pressure-margin robustness.

### Hanoi

| Scenario | Mean cost delta vs baseline | Mean Pmin margin | Worst observed Pmin margin |
|---|---:|---:|---:|
| Demand −10% | −687,288 | 0.0505 m | 0.0102 m |
| Demand +10% | +993,182 | 0.0840 m | 0.0019 m |
| Roughness C=117 | +1,154,629 | 0.0443 m | 0.0029 m |
| Roughness C=143 | −618,023 | 0.0700 m | 0.0012 m |
| Reservoir head low | +438,874 | 0.0592 m | 0.0040 m |
| Reservoir head high | −346,548 | 0.0388 m | 0.0024 m |

The roughness-low scenario has the largest mean cost increase. More importantly, the minimum observed pressure margin across individual feasible solutions is only about 1.2–2.9 mm in several scenarios. A positive margin technically satisfies Pmin, but it is not meaningful hydraulic slack and should not be described as robust pressure performance.

### Two-loop

| Scenario | Mean cost delta vs baseline | Mean Pmin margin | Worst observed Pmin margin |
|---|---:|---:|---:|
| Demand −10% | −39,900 | 1.0343 m | 1.0271 m |
| Demand +10% | +43,567 | 0.4080 m | 0.3483 m |
| Roughness C=117 | +43,833 | 0.1041 m | 0.0612 m |
| Roughness C=143 | −39,900 | 0.7698 m | 0.7656 m |
| Reservoir head low | +31,800 | 0.2933 m | 0.0406 m |
| Reservoir head high | −5,900 | 0.6297 m | 0.3498 m |

Two-loop retains more pressure slack than Hanoi in most scenarios, but low roughness and low reservoir head still produce substantially smaller margins.

## 5. Engineering conclusions

1. The main study's feasibility recovery is accompanied by substantial redesign, not merely a small correction to the baseline diameters.
2. Hanoi requires broad redesign (roughly 13–18 changed pipes per solution). The pipe 12 response is a strong, topology-consistent pattern for the junction 13 pressure bottleneck.
3. Two-loop redesign is more localized in absolute pipe count, but its low-roughness and low-reservoir scenarios alter roughly 63% of its eight decision pipes on average.
4. Pipe-level recurrence is a useful prioritization signal for further hydraulic analysis, but not a pipe-specific causal sensitivity estimate.
5. Hanoi's post-optimization feasibility is fragile in terms of Pmin margin: the worst feasible run in several scenarios is within a few millimetres of the 30 m threshold.
6. Two-loop generally retains larger margins, although low roughness and low reservoir head deserve attention.
7. No velocity-limit conclusion is warranted. Velocity remains a diagnostic output under the approved benchmark formulation; Vmax and Vmin remain disabled.

## 6. Recommended next step

Before changing the optimizer or adding constraints, perform a targeted hydraulic attribution check on a short list:

- Hanoi: pipes 12, 26, 27, 28, and 32; junctions 13, 26, and 30.
- Two-loop: pipes 43, 46, 47, and 49; junctions 36 and 37.

For each selected pipe, compare its diameter change with the associated junction pressure, pipe flow, velocity, and headloss on the same seed/scenario pair. Use the already persisted per-run hydraulic arrays if they contain the required link-level values; otherwise identify the missing measurement explicitly rather than inferring it from diameter alone.

Do not change Pmin, add Vmax, alter SADE settings, or rerun the 30-seed study as part of this audit. Any formulation change should be a separately declared experiment.
