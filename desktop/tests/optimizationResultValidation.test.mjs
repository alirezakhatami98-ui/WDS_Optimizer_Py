import test from "node:test";
import assert from "node:assert/strict";
import { validateDesktopOptimizationResult } from "../src/state/optimizationResultValidation.mjs";

function validResult() {
  return {
    result_schema_version: 1,
    experiment: {
      id: "experiment-1", timestamp: "2026-12-26T00:00:00Z",
      algorithms: ["GA"], constraints: {
        Pmin: { enabled: true, value: 30, unit: "m" },
      },
    },
    best_run: {
      id: "GA:1", algorithm: "GA", run_index: 1, cost: 100,
      feasible: true, hydraulics_converged: true,
    },
    runs: [{
      id: "GA:1", algorithm: "GA", run_index: 1, seed: 42, status: "Success",
      feasible: true, cost: 100, elapsed_seconds: 2, nfe: 20,
      simulations: 10, nfe_to_best: 12, error: "",
      design: {
        status: "available",
        pipes: [{ id: "P1", value: 200, unit: "mm", status: "available", design_status: "variable" }],
      },
      convergence: { status: "available", x_axis: "sample_index_zero_based", values: [120, null, 100] },
    }],
    hydraulics: {
      status: "available", run_id: "GA:1", converged: true,
      pressure: { status: "available", unit: "m", values: [{ id: "J1", value: 30, status: "available" }] },
      velocity: { status: "unavailable", unit: "m/s", values: [{ id: "P1", value: null, status: "missing" }] },
    },
  };
}

test("accepts a complete version-1 result with explicit unavailable measurements", () => {
  assert.equal(validateDesktopOptimizationResult(validResult()), null);
});

test("rejects an unsupported schema before consumers access nested fields", () => {
  const result = validResult();
  result.result_schema_version = 2;
  assert.match(validateDesktopOptimizationResult(result), /schema version/);
});

test("rejects missing run collections", () => {
  const result = validResult();
  delete result.runs;
  assert.match(validateDesktopOptimizationResult(result), /runs must be an array/);
});

test("rejects duplicate run identities", () => {
  const result = validResult();
  result.runs.push({ ...result.runs[0] });
  assert.match(validateDesktopOptimizationResult(result), /malformed run record/);
});

test("rejects malformed hydraulic measurements", () => {
  const result = validResult();
  result.hydraulics.pressure.values[0].status = "unknown";
  assert.match(validateDesktopOptimizationResult(result), /hydraulic measurements/);
});

test("rejects non-finite numeric values instead of letting them leak into UI", () => {
  const result = validResult();
  result.runs[0].cost = Number.POSITIVE_INFINITY;
  assert.match(validateDesktopOptimizationResult(result), /malformed run record/);
});

test("rejects a measurement marked available when its numeric value is missing", () => {
  const result = validResult();
  result.hydraulics.pressure.values[0].value = null;
  assert.match(validateDesktopOptimizationResult(result), /hydraulic measurements/);
});

test("rejects an enabled constraint with no finite threshold", () => {
  const result = validResult();
  result.experiment.constraints.Pmin.value = null;
  assert.match(validateDesktopOptimizationResult(result), /constraint metadata/);
});
