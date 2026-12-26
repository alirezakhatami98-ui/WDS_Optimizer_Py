type OptimizationResultState<TResult, TSummary> = {
  status: string;
  activeRequestId: string | null;
  progress: unknown;
  summary: TSummary | null;
  result: TResult | null;
  selectedResultRunId: string | null;
  error: string | null;
  command: unknown;
};

export function clearOptimizationResult<
  T extends {
    summary: unknown;
    result: unknown;
    selectedResultRunId: string | null;
  },
>(optimization: T): T;

export function completeOptimizationRequest<
  TResult extends {
    runs: Array<{ id: string }>;
    best_run?: { id: string } | null;
  } | null,
  TSummary extends { status?: string },
  TOptimization extends OptimizationResultState<TResult, TSummary>,
>(
  optimization: TOptimization,
  requestId: string,
  summary: TSummary,
  result: TResult,
): TOptimization;
