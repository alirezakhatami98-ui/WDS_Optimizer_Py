export function finiteConvergenceValues(values: readonly (number | null)[]): number[];
export function isolatedConvergenceSamples(
  values: readonly (number | null)[],
): { index: number; value: number }[];
export function buildConvergencePath(
  values: readonly (number | null)[],
  x: (index: number) => number,
  y: (value: number) => number,
): string;
