function isRecord(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isFiniteOrNull(value) {
  return value === null || (typeof value === "number" && Number.isFinite(value));
}

function hasString(value) {
  return typeof value === "string";
}

function hasFiniteNumber(value) {
  return typeof value === "number" && Number.isFinite(value);
}

function validateMeasurement(value) {
  return isRecord(value) &&
    hasString(value.id) &&
    (value.status === "available"
      ? hasFiniteNumber(value.value)
      : ["missing", "invalid"].includes(value.status) && value.value === null);
}

/**
 * Validate the versioned DTO at the IPC boundary before React panels consume it.
 * The Python adapter remains authoritative; this guards the UI against malformed
 * or incompatible payloads and returns a user-safe diagnostic.
 */
export function validateDesktopOptimizationResult(value) {
  if (!isRecord(value)) return "Optimization result must be an object.";
  if (value.result_schema_version !== 1) return "Unsupported optimization result schema version.";
  if (!isRecord(value.experiment) || !hasString(value.experiment.id) ||
      !hasString(value.experiment.timestamp) ||
      !Array.isArray(value.experiment.algorithms) ||
      !value.experiment.algorithms.every(hasString) ||
      !isRecord(value.experiment.constraints)) {
    return "Optimization result contains invalid experiment metadata.";
  }
  if (!isRecord(value.best_run) || !hasString(value.best_run.id) ||
      !hasString(value.best_run.algorithm) ||
      !Number.isInteger(value.best_run.run_index) ||
      !isFiniteOrNull(value.best_run.cost) ||
      typeof value.best_run.feasible !== "boolean" ||
      typeof value.best_run.hydraulics_converged !== "boolean") {
    return "Optimization result contains invalid best-run metadata.";
  }
  if (!Array.isArray(value.runs)) return "Optimization result runs must be an array.";
  const runIds = new Set();
  for (const run of value.runs) {
    if (!isRecord(run) || !hasString(run.id) || !run.id ||
        runIds.has(run.id) || !hasString(run.algorithm) ||
        !Number.isInteger(run.run_index) || !Number.isInteger(run.seed) ||
        !hasString(run.status) ||
        !(run.feasible === null || typeof run.feasible === "boolean") ||
        !isFiniteOrNull(run.cost) || !isFiniteOrNull(run.elapsed_seconds) ||
        !Number.isInteger(run.nfe) || !Number.isInteger(run.simulations) ||
        !Number.isInteger(run.nfe_to_best) || !hasString(run.error) ||
        !isRecord(run.design) ||
        !["available", "unavailable"].includes(run.design.status) ||
        !Array.isArray(run.design.pipes) ||
        !isRecord(run.convergence) ||
        !["available", "unavailable", "empty"].includes(run.convergence.status) ||
        !hasString(run.convergence.x_axis) ||
        !Array.isArray(run.convergence.values) ||
        !run.convergence.values.every(isFiniteOrNull)) {
      return "Optimization result contains a malformed run record.";
    }
    runIds.add(run.id);
    for (const pipe of run.design.pipes) {
      if (!validateMeasurement(pipe) || !hasString(pipe.unit) ||
          !["fixed", "variable"].includes(pipe.design_status)) {
        return "Optimization result contains malformed pipe-design data.";
      }
    }
  }
  if (!isRecord(value.hydraulics) || !hasString(value.hydraulics.run_id) ||
      typeof value.hydraulics.converged !== "boolean" ||
      !["available", "unavailable"].includes(value.hydraulics.status)) {
    return "Optimization result contains invalid hydraulic metadata.";
  }
  for (const key of ["pressure", "velocity"]) {
    const series = value.hydraulics[key];
    if (!isRecord(series) || !["available", "unavailable"].includes(series.status) ||
        !hasString(series.unit) || !Array.isArray(series.values) ||
        !series.values.every(validateMeasurement)) {
      return "Optimization result contains malformed hydraulic measurements.";
    }
  }
  for (const [key, constraint] of Object.entries(value.experiment.constraints)) {
    if (!isRecord(constraint) || typeof constraint.enabled !== "boolean" ||
        !(constraint.enabled ? hasFiniteNumber(constraint.value) : constraint.value === null) ||
        !hasString(constraint.unit)) {
      return "Optimization result contains malformed constraint metadata.";
    }
  }
  return null;
}
