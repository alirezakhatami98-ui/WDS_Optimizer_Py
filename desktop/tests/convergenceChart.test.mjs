import test from "node:test";
import assert from "node:assert/strict";
import {
  buildConvergencePath,
  finiteConvergenceValues,
} from "../src/components/convergenceChart.mjs";

const x = (index) => index * 10;
const y = (value) => value * -2;

test("empty history produces no finite samples and no SVG path", () => {
  assert.deepEqual(finiteConvergenceValues([]), []);
  assert.equal(buildConvergencePath([], x, y), "");
});

test("one-point history produces a single move command", () => {
  assert.deepEqual(finiteConvergenceValues([12.5]), [12.5]);
  assert.equal(buildConvergencePath([12.5], x, y), "M 0.00 -25.00");
});

test("null samples split the path instead of being bridged", () => {
  assert.equal(
    buildConvergencePath([10, null, 8], x, y),
    "M 0.00 -20.00 M 20.00 -16.00",
  );
});

test("NaN and infinities are excluded from scaling and split path segments", () => {
  const values = [5, Number.NaN, 4, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY, 3];
  assert.deepEqual(finiteConvergenceValues(values), [5, 4, 3]);
  assert.equal(
    buildConvergencePath(values, x, y),
    "M 0.00 -10.00 M 20.00 -8.00 M 50.00 -6.00",
  );
});

test("history with no finite samples produces no drawable path", () => {
  const values = [null, Number.NaN, Number.POSITIVE_INFINITY];
  assert.deepEqual(finiteConvergenceValues(values), []);
  assert.equal(buildConvergencePath(values, x, y), "");
});

test("different history lengths end at their actual final sample", () => {
  const shortHistory = buildConvergencePath([9, 7], x, y);
  const longHistory = buildConvergencePath([9, 8, 7, 6], x, y);
  assert.equal(shortHistory, "M 0.00 -18.00 L 10.00 -14.00");
  assert.equal(longHistory, "M 0.00 -18.00 L 10.00 -16.00 L 20.00 -14.00 L 30.00 -12.00");
});
