import test from "node:test";
import assert from "node:assert/strict";
import {
  clearOptimizationResult,
  completeOptimizationRequest,
} from "../src/state/optimizationResultLifecycle.mjs";

function optimizationState(overrides = {}) {
  return {
    status: "running",
    activeRequestId: "request-2",
    progress: { generation: 4 },
    summary: { best_cost: 10 },
    result: { runs: [{ id: "run-1" }] },
    selectedResultRunId: "run-1",
    error: null,
    command: { id: "command-1", action: "run" },
    ...overrides,
  };
}

test("clearing a result also clears its selected run but preserves lifecycle state", () => {
  const state = optimizationState();
  const cleared = clearOptimizationResult(state);

  assert.equal(cleared.summary, null);
  assert.equal(cleared.result, null);
  assert.equal(cleared.selectedResultRunId, null);
  assert.equal(cleared.activeRequestId, state.activeRequestId);
  assert.equal(cleared.status, state.status);
  assert.deepEqual(cleared.progress, state.progress);
  assert.deepEqual(cleared.command, state.command);
});

test("a completion from an older request cannot replace the active experiment", () => {
  const state = optimizationState();
  const next = completeOptimizationRequest(
    state,
    "request-1",
    { status: "success" },
    { runs: [{ id: "old-run" }], best_run: { id: "old-run" } },
  );

  assert.equal(next, state);
});

test("completion preserves an explicitly selected alternate run", () => {
  const state = optimizationState({ selectedResultRunId: "run-2" });
  const result = {
    runs: [{ id: "run-1" }, { id: "run-2" }],
    best_run: { id: "run-1" },
  };
  const next = completeOptimizationRequest(state, "request-2", { status: "success" }, result);

  assert.equal(next.status, "completed");
  assert.equal(next.activeRequestId, null);
  assert.equal(next.result, result);
  assert.equal(next.selectedResultRunId, "run-2");
  assert.equal(next.error, null);
  assert.equal(next.command, null);
});

test("completion defaults to the best run when the previous selection is absent", () => {
  const state = optimizationState({ selectedResultRunId: "removed-run" });
  const result = {
    runs: [{ id: "run-1" }, { id: "run-2" }],
    best_run: { id: "run-1" },
  };
  const next = completeOptimizationRequest(state, "request-2", { status: "success" }, result);

  assert.equal(next.selectedResultRunId, "run-1");
});

test("an experiment with no recorded best-run row remains inspectable without a false selection", () => {
  const state = optimizationState({ selectedResultRunId: "stale-run" });
  const result = {
    runs: [{ id: "failed-run" }],
    best_run: { id: "best-not-recorded" },
  };
  const next = completeOptimizationRequest(state, "request-2", { status: "partial" }, result);

  assert.equal(next.status, "completed");
  assert.equal(next.result, result);
  assert.equal(next.selectedResultRunId, null);
});
