/**
 * Return only finite convergence samples for chart scaling and legend counts.
 * Null and non-finite entries remain in the original series for path gap handling.
 * @param {readonly (number | null)[]} values
 * @returns {number[]}
 */
export function finiteConvergenceValues(values) {
  return values.filter((value) => typeof value === "number" && Number.isFinite(value));
}

/**
 * Return finite samples that have no finite neighbor on either side.
 * These isolated samples need a marker because an SVG move-only path is invisible.
 * @param {readonly (number | null)[]} values
 * @returns {{ index: number, value: number }[]}
 */
export function isolatedConvergenceSamples(values) {
  return values.flatMap((value, index) => {
    if (typeof value !== "number" || !Number.isFinite(value)) return [];
    const previousIsFinite = index > 0 && typeof values[index - 1] === "number" && Number.isFinite(values[index - 1]);
    const nextIsFinite = index + 1 < values.length && typeof values[index + 1] === "number" && Number.isFinite(values[index + 1]);
    return previousIsFinite || nextIsFinite ? [] : [{ index, value }];
  });
}

/**
 * Build an SVG path without bridging missing or non-finite samples.
 * Each valid segment starts with M; subsequent adjacent valid samples use L.
 * @param {readonly (number | null)[]} values
 * @param {(index: number) => number} x
 * @param {(value: number) => number} y
 * @returns {string}
 */
export function buildConvergencePath(values, x, y) {
  let path = "";
  let drawing = false;

  values.forEach((value, index) => {
    if (typeof value !== "number" || !Number.isFinite(value)) {
      drawing = false;
      return;
    }

    path += `${drawing ? " L" : " M"} ${x(index).toFixed(2)} ${y(value).toFixed(2)}`;
    drawing = true;
  });

  return path.trim();
}
