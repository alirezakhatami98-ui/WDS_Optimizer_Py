import {
  createContext,
  useContext,
  useMemo,
  useReducer,
  type Dispatch,
  type PropsWithChildren,
} from "react";

export type EngineStatus = "disconnected" | "connecting" | "connected" | "disconnecting" | "error";
export type NetworkStatus = "empty" | "loading" | "clearing" | "loaded" | "error";
export type OptimizationStatus =
  | "idle"
  | "accepted"
  | "running"
  | "cancelling"
  | "completed"
  | "cancelled"
  | "error";

export type OptimizationConfig = {
  inpPath: string;
  diameterPath: string;
  costPath: string;
  algorithm: string;
  selectedAlgorithms: string[];
  diameterUnit: "mm" | "in";
  population: string;
  generations: string;
  seed: string;
  runs: string;
  pminEnabled: boolean;
  pmin: string;
  pmaxEnabled: boolean;
  pmax: string;
  vminEnabled: boolean;
  vmin: string;
  vmaxEnabled: boolean;
  vmax: string;
  fixedPipeIds: string[];
  constraintPolicy: string;
};

export type AlgorithmParameterMetadata = {
  key: string;
  display_name: string;
  description: string;
  type: "int" | "float" | "bool" | "str" | "choice";
  default: string | number | boolean;
  min?: number;
  max?: number;
  step?: number;
  choices?: Array<string | number | boolean>;
};

export type AlgorithmManagerStatus =
  | "builtin"
  | "trusted"
  | "pending_trust"
  | "changed"
  | "missing"
  | "unavailable"
  | "invalid";

export type AlgorithmManagerEntry = {
  id: string;
  kind: "builtin" | "custom";
  display_name: string;
  description: string;
  api_version: number;
  status: AlgorithmManagerStatus;
  source_path: string | null;
  sha256: string | null;
  current_sha256?: string | null;
  trusted: boolean;
  selectable: boolean;
  error: string;
};

export type AlgorithmMetadata = {
  id: string;
  api_version: number;
  display_name: string;
  category: string;
  description: string;
  constraint_policy: string;
  params: AlgorithmParameterMetadata[];
};

export type OptimizationSummary = {
  best_algorithm?: string;
  best_run_index?: number;
  best_cost?: number;
  feasible?: boolean;
  elapsed_seconds?: number;
  status?: string;
};

export type ResultMeasurement = {
  id: string;
  value: number | null;
  status: "available" | "missing" | "invalid";
};

export type OptimizationRunResult = {
  id: string;
  algorithm: string;
  run_index: number;
  seed: number;
  status: string;
  feasible: boolean | null;
  cost: number | null;
  elapsed_seconds: number | null;
  nfe: number;
  simulations: number;
  nfe_to_best: number;
  error: string;
  design: {
    status: "available" | "unavailable";
    pipes: Array<ResultMeasurement & { unit: string; design_status: "fixed" | "variable" }>;
  };
  convergence: {
    status: "available" | "unavailable" | "empty";
    x_axis: string;
    values: Array<number | null>;
  };
};

export type HistoricalResultView = {
  archive: {
    id: string;
    name: string;
    created_at: string;
    status: string;
    network_name: string;
    input_fingerprints: Record<string, string | null>;
  };
  result: DesktopOptimizationResult;
  networkMatches: boolean | null;
  selectedRunId: string | null;
};

export type DesktopOptimizationResult = {
  result_schema_version: 1;
  experiment: {
    id: string;
    timestamp: string;
    algorithms: string[];
    requested_runs_per_algorithm: number;
    requested_run_count: number;
    experiment_seed: number;
    population: number;
    max_generations: number;
    constraint_policy: string;
    constraints: Record<string, { enabled: boolean; value: number | null; unit: string }>;
    cancelled: boolean;
    elapsed_seconds: number | null;
  };
  best_run: {
    id: string;
    algorithm: string;
    run_index: number;
    cost: number | null;
    feasible: boolean;
    hydraulics_converged: boolean;
  };
  runs: OptimizationRunResult[];
  hydraulics: {
    status: "available" | "unavailable";
    run_id: string;
    converged: boolean;
    pressure: { status: "available" | "unavailable"; unit: string; values: ResultMeasurement[] };
    velocity: { status: "available" | "unavailable"; unit: string; values: ResultMeasurement[] };
  };
};

import type { NetworkElementSelection } from "../network/networkTypes";
import { clearOptimizationResult, completeOptimizationRequest } from "./optimizationResultLifecycle.mjs";

export type NetworkSummary = {
  name: string;
  path: string;
  nodeCount: number;
  pipeCount: number;
  mapPayload: Record<string, unknown> | null;
  units: Record<string, string>;
  pipeIds: string[];
};

export type SensitivityJobStatus = "idle" | "accepted" | "running" | "cancelling" | "completed" | "cancelled" | "failed";

export type AppState = {
  engine: {
    status: EngineStatus;
    message: string;
  };
  network: {
    status: NetworkStatus;
    summary: NetworkSummary | null;
    selection: NetworkElementSelection | null;
    error: string | null;
  };
  historicalResult: HistoricalResultView | null;
  optimization: {
    status: OptimizationStatus;
    activeRequestId: string | null;
    progress: Record<string, unknown> | null;
    summary: OptimizationSummary | null;
    result: DesktopOptimizationResult | null;
    selectedResultRunId: string | null;
    error: string | null;
    command: { id: string; action: "run" | "cancel" } | null;
  };
  sensitivity: { status: SensitivityJobStatus; activeJobId: string | null; pointsDone: number; totalPoints: number; progress: Record<string, unknown> | null; error: string | null };
  config: OptimizationConfig;
  algorithmCatalog: AlgorithmMetadata[];
  algorithmManagerCatalog: AlgorithmManagerEntry[];
  algorithmManagerCatalogStatus: "idle" | "loading" | "ready" | "error";
  algorithmManagerCatalogWarnings: string[];
  algorithmManagerCatalogError: string | null;
  algorithmCatalogStatus: "idle" | "loading" | "ready" | "error";
  algorithmCatalogWarnings: string[];
  algorithmCatalogError: string | null;
  algorithmParams: Record<string, Record<string, string | number | boolean>>;
};

type ConfigUpdatedAction = {
  [K in keyof OptimizationConfig]: {
    type: "config/updated";
    field: K;
    value: OptimizationConfig[K];
  };
}[keyof OptimizationConfig];

export type AppAction =
  | ConfigUpdatedAction
  | { type: "algorithm-catalog/loading" }
  | { type: "algorithm-catalog/loaded"; algorithms: AlgorithmMetadata[]; warnings: string[] }
  | { type: "algorithm-catalog/failed"; message: string }
  | { type: "algorithm-manager-catalog/loading" }
  | { type: "algorithm-manager-catalog/loaded"; algorithms: AlgorithmManagerEntry[]; warnings: string[] }
  | { type: "algorithm-manager-catalog/failed"; message: string }
  | { type: "algorithm-param/updated"; algorithmId: string; key: string; value: string | number | boolean }
  | { type: "engine/connecting" }
  | { type: "engine/connected"; message: string }
  | { type: "engine/disconnecting" }
  | { type: "engine/disconnected"; message: string }
  | { type: "engine/failed"; message: string }
  | { type: "engine/faulted"; message: string }
  | { type: "network/loading" }
  | { type: "network/clearing" }
  | { type: "network/cleared" }
  | { type: "network/loaded"; summary: NetworkSummary }
  | { type: "network/failed"; message: string }
  | { type: "network/map-updated"; mapPayload: Record<string, unknown> }
  | { type: "network/selection-changed"; selection: NetworkElementSelection | null }
  | { type: "optimization/result-run-selected"; runId: string | null }
  | { type: "history/result-opened"; archive: HistoricalResultView["archive"]; result: DesktopOptimizationResult; networkMatches: boolean | null }
  | { type: "history/result-closed" }
  | { type: "history/result-run-selected"; runId: string | null }
  | { type: "optimization/command-requested"; command: { id: string; action: "run" | "cancel" } }
  | { type: "optimization/command-cleared"; id: string }
  | { type: "optimization/started"; requestId: string }
  | { type: "optimization/accepted"; requestId: string }
  | { type: "optimization/progress"; requestId: string; progress: Record<string, unknown> }
  | { type: "optimization/cancelling"; requestId: string }
  | { type: "optimization/cancel-failed"; requestId: string; message: string }
  | { type: "optimization/completed"; requestId: string; summary: OptimizationSummary; result: DesktopOptimizationResult | null }
  | { type: "optimization/cancelled"; requestId: string }
  | { type: "optimization/failed"; requestId?: string; message: string }
  | { type: "optimization/clear" }
  | { type: "sensitivity/accepted"; jobId: string; totalPoints: number }
  | { type: "sensitivity/progress"; jobId: string; pointsDone: number; totalPoints: number; progress: Record<string, unknown> }
  | { type: "sensitivity/cancelling"; jobId: string }
  | { type: "sensitivity/completed"; jobId: string; status: "completed" | "cancelled" | "failed"; pointsDone: number; totalPoints: number; error?: string };

export const initialAppState: AppState = {
  historicalResult: null,
  engine: { status: "disconnected", message: "Python adapter is not connected." },
  network: { status: "empty", summary: null, selection: null, error: null },
  sensitivity: { status: "idle", activeJobId: null, pointsDone: 0, totalPoints: 0, progress: null, error: null },
  optimization: {
    status: "idle",
    activeRequestId: null,
    progress: null,
    summary: null,
    result: null,
    selectedResultRunId: null,
    error: null,
    command: null,
  },
  config: {
    inpPath: "",
    diameterPath: "",
    costPath: "",
    algorithm: "GA",
    selectedAlgorithms: ["GA"],
    diameterUnit: "mm",
    population: "20",
    generations: "20",
    seed: "1",
    runs: "1",
    pminEnabled: true,
    pmin: "30",
    pmaxEnabled: false,
    pmax: "100",
    vminEnabled: false,
    vmin: "0",
    vmaxEnabled: true,
    vmax: "2.5",
    fixedPipeIds: [],
    constraintPolicy: "deb_prefers",
  },
  algorithmCatalog: [],
  algorithmManagerCatalog: [],
  algorithmManagerCatalogStatus: "idle",
  algorithmManagerCatalogWarnings: [],
  algorithmManagerCatalogError: null,
  algorithmCatalogStatus: "idle",
  algorithmCatalogWarnings: [],
  algorithmCatalogError: null,
  algorithmParams: {},
};

export function appReducer(state: AppState, action: AppAction): AppState {
  switch (action.type) {
    case "algorithm-catalog/loading":
      return { ...state, algorithmCatalogStatus: "loading", algorithmCatalogError: null };
    case "algorithm-catalog/loaded": {
      const params = { ...state.algorithmParams };
      for (const algorithm of action.algorithms) {
        const previous = params[algorithm.id] ?? {};
        const current: Record<string, string | number | boolean> = {};
        for (const spec of algorithm.params) {
          current[spec.key] = spec.key in previous ? previous[spec.key] : spec.default;
        }
        params[algorithm.id] = current;
      }
      const availableIds = new Set(action.algorithms.map(item => item.id));
      const selectedAlgorithms = state.config.selectedAlgorithms.filter(id => availableIds.has(id));
      const normalizedSelection = selectedAlgorithms.length
        ? selectedAlgorithms
        : action.algorithms[0] ? [action.algorithms[0].id] : [];
      const activeAlgorithm = normalizedSelection.includes(state.config.algorithm)
        ? state.config.algorithm
        : normalizedSelection[0] ?? "";
      return {
        ...state,
        algorithmCatalog: action.algorithms,
        algorithmCatalogStatus: "ready",
        algorithmCatalogWarnings: action.warnings,
        algorithmCatalogError: null,
        algorithmParams: params,
        config: {
          ...state.config,
          selectedAlgorithms: normalizedSelection,
          algorithm: activeAlgorithm,
          constraintPolicy: state.config.constraintPolicy ||
            action.algorithms.find(item => item.id === activeAlgorithm)?.constraint_policy ||
            "deb_prefers",
        },
      };
    }
    case "algorithm-catalog/failed":
      return { ...state, algorithmCatalogStatus: "error", algorithmCatalogError: action.message };
    case "algorithm-manager-catalog/loading":
      return { ...state, algorithmManagerCatalogStatus: "loading", algorithmManagerCatalogError: null };
    case "algorithm-manager-catalog/loaded":
      return {
        ...state,
        algorithmManagerCatalog: action.algorithms,
        algorithmManagerCatalogStatus: "ready",
        algorithmManagerCatalogWarnings: action.warnings,
        algorithmManagerCatalogError: null,
      };
    case "algorithm-manager-catalog/failed":
      return { ...state, algorithmManagerCatalogStatus: "error", algorithmManagerCatalogError: action.message };
    case "algorithm-param/updated":
      return {
        ...state,
        algorithmParams: {
          ...state.algorithmParams,
          [action.algorithmId]: {
            ...(state.algorithmParams[action.algorithmId] ?? {}),
            [action.key]: action.value,
          },
        },
      };
    case "config/updated":
      return {
        ...state,
        config: { ...state.config, [action.field]: action.value },
      };
    case "engine/connecting":
      return { ...state, engine: { status: "connecting", message: "Starting Python adapter…" } };
    case "engine/connected":
      return { ...state, engine: { status: "connected", message: action.message } };
    case "engine/disconnecting":
      return { ...state, engine: { status: "disconnecting", message: "Stopping Python adapter…" } };
    case "engine/disconnected":
      return {
        ...state,
        engine: { status: "disconnected", message: action.message },
        network: { status: "empty", summary: null, selection: null, error: null },
        sensitivity: state.sensitivity.activeJobId ? { ...state.sensitivity, status: "failed", activeJobId: null, error: "Python adapter disconnected during sensitivity analysis." } : state.sensitivity,
        optimization: state.optimization.status === "accepted" || state.optimization.status === "running" || state.optimization.status === "cancelling"
          ? { status: "error", activeRequestId: null, progress: null, summary: null, result: null, selectedResultRunId: null, error: "Python adapter disconnected during optimization.", command: null }
          : clearOptimizationResult(state.optimization),
      };
    case "engine/failed":
      return { ...state, engine: { status: "error", message: action.message } };
    case "engine/faulted":
      return {
        ...state,
        engine: { status: "error", message: action.message },
        network: { status: "empty", summary: null, selection: null, error: null },
        sensitivity: state.sensitivity.activeJobId ? { ...state.sensitivity, status: "failed", activeJobId: null, error: action.message } : state.sensitivity,
        optimization:
          state.optimization.status === "accepted" || state.optimization.status === "running" || state.optimization.status === "cancelling"
            ? {
                status: "error",
                activeRequestId: null,
                progress: state.optimization.progress,
                summary: null,
                result: null,
                selectedResultRunId: null,
                error: action.message,
                command: null,
              }
            : clearOptimizationResult(state.optimization),
      };
    case "network/loading":
      return {
        ...state,
        historicalResult: state.historicalResult ? { ...state.historicalResult, networkMatches: null } : null,
        network: { ...state.network, status: "loading", error: null },
        optimization: clearOptimizationResult(state.optimization),
      };
    case "network/clearing":
      return {
        ...state,
        historicalResult: state.historicalResult ? { ...state.historicalResult, networkMatches: null } : null,
        network: { ...state.network, status: "clearing", error: null },
        optimization: clearOptimizationResult(state.optimization),
      };
    case "network/cleared":
      return {
        ...state,
        historicalResult: state.historicalResult ? { ...state.historicalResult, networkMatches: null } : null,
        network: { status: "empty", summary: null, selection: null, error: null },
        optimization: clearOptimizationResult(state.optimization),
      };
    case "network/loaded":
      return {
        ...state,
        historicalResult: state.historicalResult ? { ...state.historicalResult, networkMatches: null } : null,
        network: { status: "loaded", summary: action.summary, selection: null, error: null },
        optimization: clearOptimizationResult(state.optimization),
        config: state.network.summary?.path === action.summary.path
          ? state.config
          : { ...state.config, fixedPipeIds: [] },
      };
    case "network/failed":
      return {
        ...state,
        network: {
          status: state.network.summary ? "loaded" : "error",
          summary: state.network.summary,
          selection: state.network.selection,
          error: action.message,
        },
      };
    case "network/map-updated":
      if (!state.network.summary) return state;
      return {
        ...state,
        network: {
          ...state.network,
          summary: { ...state.network.summary, mapPayload: action.mapPayload },
        },
      };
    case "network/selection-changed":
      if (!state.network.summary ||
          (state.network.selection?.kind === action.selection?.kind &&
           state.network.selection?.id === action.selection?.id)) return state;
      return { ...state, network: { ...state.network, selection: action.selection } };
    case "history/result-opened":
      return {
        ...state,
        historicalResult: {
          archive: action.archive,
          result: action.result,
          networkMatches: action.networkMatches,
          selectedRunId: action.result.runs.some(run => run.id === action.result.best_run.id)
            ? action.result.best_run.id : action.result.runs[0]?.id ?? null,
        },
      };
    case "history/result-closed":
      return { ...state, historicalResult: null };
    case "history/result-run-selected":
      return state.historicalResult?.result.runs.some(run => run.id === action.runId)
        ? { ...state, historicalResult: { ...state.historicalResult, selectedRunId: action.runId } }
        : action.runId === null && state.historicalResult
          ? { ...state, historicalResult: { ...state.historicalResult, selectedRunId: null } }
          : state;
    case "sensitivity/accepted":
      return { ...state, sensitivity: { status: "accepted", activeJobId: action.jobId, pointsDone: 0, totalPoints: action.totalPoints, progress: null, error: null } };
    case "sensitivity/progress":
      if (state.sensitivity.activeJobId !== action.jobId) return state;
      return { ...state, sensitivity: { ...state.sensitivity, status: state.sensitivity.status === "cancelling" ? "cancelling" : "running", pointsDone: action.pointsDone, totalPoints: action.totalPoints, progress: action.progress } };
    case "sensitivity/cancelling":
      if (state.sensitivity.activeJobId !== action.jobId) return state;
      return { ...state, sensitivity: { ...state.sensitivity, status: "cancelling" } };
    case "sensitivity/completed":
      if (state.sensitivity.activeJobId !== action.jobId) return state;
      return { ...state, sensitivity: { ...state.sensitivity, status: action.status, activeJobId: null, pointsDone: action.pointsDone, totalPoints: action.totalPoints, error: action.error ?? null } };
    case "optimization/result-run-selected":
      return state.optimization.result?.runs.some(run => run.id === action.runId)
        ? { ...state, optimization: { ...state.optimization, selectedResultRunId: action.runId } }
        : action.runId === null
          ? { ...state, optimization: { ...state.optimization, selectedResultRunId: null } }
          : state;
    case "optimization/command-requested":
      return { ...state, optimization: { ...state.optimization, command: action.command } };
    case "optimization/command-cleared":
      return state.optimization.command?.id === action.id
        ? { ...state, optimization: { ...state.optimization, command: null } }
        : state;
    case "optimization/started":
      return {
        ...state,
        historicalResult: null,
        optimization: {
          status: "accepted",
          activeRequestId: action.requestId,
          progress: null,
          summary: null,
          result: null,
          selectedResultRunId: null,
          error: null,
          command: null,
        },
      };
    case "optimization/accepted":
      return state.optimization.activeRequestId === action.requestId && state.optimization.status === "accepted"
        ? { ...state, optimization: { ...state.optimization, status: "running" } }
        : state;
    case "optimization/progress":
      return state.optimization.activeRequestId === action.requestId
        ? { ...state, optimization: { ...state.optimization, progress: action.progress } }
        : state;
    case "optimization/cancelling":
      return state.optimization.activeRequestId === action.requestId
        ? { ...state, optimization: { ...state.optimization, status: "cancelling", error: null } }
        : state;
    case "optimization/cancel-failed":
      if (state.optimization.activeRequestId !== action.requestId) return state;
      return {
        ...state,
        optimization: {
          ...state.optimization,
          status: "running",
          error: action.message,
        },
      };
    case "optimization/completed": {
      const optimization = completeOptimizationRequest(
        state.optimization,
        action.requestId,
        action.summary,
        action.result,
      );
      return optimization === state.optimization ? state : { ...state, optimization };
    }
    case "optimization/cancelled":
      if (state.optimization.activeRequestId !== action.requestId) return state;
      return {
        ...state,
        optimization: {
          status: "cancelled",
          activeRequestId: null,
          progress: state.optimization.progress,
          summary: null,
          result: null,
          selectedResultRunId: null,
          error: null,
          command: null,
        },
      };
    case "optimization/failed":
      if (action.requestId
        ? state.optimization.activeRequestId !== action.requestId
        : state.optimization.activeRequestId !== null) return state;
      return {
        ...state,
        optimization: {
          status: "error",
          activeRequestId: null,
          progress: state.optimization.progress,
          summary: null,
          result: null,
          selectedResultRunId: null,
          error: action.message,
          command: null,
        },
      };
    case "optimization/clear":
      return {
        ...state,
        optimization: {
          status: "idle",
          activeRequestId: null,
          progress: null,
          summary: null,
          result: null,
          selectedResultRunId: null,
          error: null,
          command: null,
        },
      };
    default:
      return state;
  }
}

type AppStateContextValue = {
  state: AppState;
  dispatch: Dispatch<AppAction>;
};

const AppStateContext = createContext<AppStateContextValue | null>(null);

export function AppStateProvider({ children }: PropsWithChildren) {
  const [state, dispatch] = useReducer(appReducer, initialAppState);
  const value = useMemo(() => ({ state, dispatch }), [state]);
  return <AppStateContext.Provider value={value}>{children}</AppStateContext.Provider>;
}

export function useAppState(): AppStateContextValue {
  const context = useContext(AppStateContext);
  if (!context) {
    throw new Error("useAppState must be used within AppStateProvider.");
  }
  return context;
}
