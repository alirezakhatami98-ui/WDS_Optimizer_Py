type OptimizationResultState<TResult, TSummary> = {
  status: string;
  activeRequestId: string | null;
  summary: TSummary | null;
  result: TResult | null;
  selectedResultRunId: string | null;
  [key: string]: unknown;
};

export function clearOptimizationResult<
  T extends {
    summary: unknown;
    result: unknown;
    selectedResultRunId: string | null;
    [key: string]: unknown;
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
