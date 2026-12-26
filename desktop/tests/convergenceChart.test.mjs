import test from "node:test";
import assert from "node:assert/strict";
import {
  buildConvergencePath,
  finiteConvergenceValues,
  isolatedConvergenceSamples,
} from "../src/components/convergenceChart.mjs";

const x = (index) => index * 10;
const y = (value) => value * -2;

test("empty history produces no finite samples and no SVG path", () => {
  assert.deepEqual(finiteConvergenceValues([]), []);
  assert.deepEqual(isolatedConvergenceSamples([]), []);
  assert.equal(buildConvergencePath([], x, y), "");
});

test("one-point history is identified as an isolated drawable sample", () => {
  assert.deepEqual(finiteConvergenceValues([12.5]), [12.5]);
  assert.deepEqual(isolatedConvergenceSamples([12.5]), [{ index: 0, value: 12.5 }]);
  assert.equal(buildConvergencePath([12.5], x, y), "M 0.00 -25.00");
});

test("continuous samples use a line without redundant point markers", () => {
  assert.deepEqual(isolatedConvergenceSamples([12, 11, 10]), []);
});

test("null samples split the path and expose isolated samples without bridging", () => {
  const values = [10, null, 8, 7, null, 6];
  assert.equal(
    buildConvergencePath(values, x, y),
    "M 0.00 -20.00 M 20.00 -16.00 L 30.00 -14.00 M 50.00 -12.00",
  );
  assert.deepEqual(isolatedConvergenceSamples(values), [
    { index: 0, value: 10 },
    { index: 5, value: 6 },
  ]);
});

test("NaN and infinities are excluded from scaling and split path segments", () => {
  const values = [5, Number.NaN, 4, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY, 3];
  assert.deepEqual(finiteConvergenceValues(values), [5, 4, 3]);
  assert.deepEqual(isolatedConvergenceSamples(values), [
    { index: 0, value: 5 },
    { index: 2, value: 4 },
    { index: 5, value: 3 },
  ]);
  assert.equal(
    buildConvergencePath(values, x, y),
    "M 0.00 -10.00 M 20.00 -8.00 M 50.00 -6.00",
  );
});

test("history with no finite samples produces no drawable path or markers", () => {
  const values = [null, Number.NaN, Number.POSITIVE_INFINITY];
  assert.deepEqual(finiteConvergenceValues(values), []);
  assert.deepEqual(isolatedConvergenceSamples(values), []);
  assert.equal(buildConvergencePath(values, x, y), "");
});

test("different history lengths end at their actual final sample", () => {
  const shortHistory = buildConvergencePath([9, 7], x, y);
  const longHistory = buildConvergencePath([9, 8, 7, 6], x, y);
  assert.equal(shortHistory, "M 0.00 -18.00 L 10.00 -14.00");
  assert.equal(longHistory, "M 0.00 -18.00 L 10.00 -16.00 L 20.00 -14.00 L 30.00 -12.00");
});
