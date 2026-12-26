export function clearOptimizationResult(optimization) {
  return {
    ...optimization,
    summary: null,
    result: null,
    selectedResultRunId: null,
  };
}

export function completeOptimizationRequest(optimization, requestId, summary, result) {
  if (optimization.activeRequestId !== requestId) return optimization;

  const selectedRunStillExists = result?.runs?.some(
    run => run.id === optimization.selectedResultRunId,
  );
  const bestRunExists = result?.runs?.some(
    run => run.id === result?.best_run?.id,
  );

  return {
    ...optimization,
    status: summary.status === "cancelled" ? "cancelled" : "completed",
    activeRequestId: null,
    summary,
    result,
    selectedResultRunId: selectedRunStillExists
      ? optimization.selectedResultRunId
      : bestRunExists
        ? result.best_run.id
        : null,
    error: null,
    command: null,
  };
}
