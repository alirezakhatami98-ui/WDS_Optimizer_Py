import test from "node:test";
import assert from "node:assert/strict";
import {
  alignResultRows,
  hydraulicsBelongToSelectedRun,
  mapResultAttribution,
  measurementStatusLabel,
} from "../src/components/engineeringResults.mjs";

test("result rows preserve source order and values while flagging unmatched identities", () => {
  const rows = [
    { id: "P2", value: 180, unit: "mm" },
    { id: "P1", value: 150, unit: "mm" },
    { id: "P-missing", value: 200, unit: "mm" },
  ];
  assert.deepEqual(alignResultRows(rows, new Set(["P1", "P2"])), [
    { id: "P2", value: 180, unit: "mm", selectable: true },
    { id: "P1", value: 150, unit: "mm", selectable: true },
    { id: "P-missing", value: 200, unit: "mm", selectable: false },
  ]);
});

test("hydraulic arrays are available only for the run they identify", () => {
  assert.equal(hydraulicsBelongToSelectedRun("GA:1", "GA:1", "available"), true);
  assert.equal(hydraulicsBelongToSelectedRun("DE:1", "GA:1", "available"), false);
  assert.equal(hydraulicsBelongToSelectedRun("GA:1", "GA:1", "unavailable"), false);
});

test("map attribution distinguishes the experiment-best run from alternate selection", () => {
  assert.equal(mapResultAttribution("GA:1", "GA:1"), "selected-best");
  assert.equal(mapResultAttribution("DE:2", "GA:1"), "experiment-best-only");
  assert.equal(mapResultAttribution(null, "GA:1"), "experiment-best-only");
});

test("measurement availability never converts missing or invalid values to zero", () => {
  assert.equal(measurementStatusLabel("available", 12.5), "Available");
  assert.equal(measurementStatusLabel("missing", null), "Missing");
  assert.equal(measurementStatusLabel("available", null), "Missing");
  assert.equal(measurementStatusLabel("invalid", null), "Invalid");
});
