"""Multi-run experiment orchestration (mirror of runExperiment.m)."""

import copy
import math
from dataclasses import dataclass, field, replace
from datetime import datetime
from numbers import Integral, Real
from typing import Callable, Optional

import numpy as np

from ..algorithm_api.context import OptimizationCancelled
from ..algorithm_api.models import AlgorithmConfig as APIv2Config

from ..algorithms.config import AlgorithmConfig, build_algorithm_config
from ..algorithms.ga import GACancelled
from ..algorithms.pso import PSOCancelled
from ..algorithms.de import DECancelled
from ..algorithms.sade import SADECancelled
from ..plugin_sandbox import SandboxCancelled
from ..algorithms.registry import ALGORITHM_REGISTRY


@dataclass
class RunRecord:
    algorithm: str
    run_index: int
    seed: int
    score: float = float("nan")
    position: Optional[np.ndarray] = None
    feasible: bool = False
    execution_time: float = float("nan")
    convergence: Optional[np.ndarray] = None
    # Success | Partial (stopped, best-so-far kept) | Failed | Cancelled | NotStarted
    status: str = "NotStarted"
    error_message: str = ""
    restart_gens: list = field(default_factory=list)   # 1-based generations
    epoch_bests: list = field(default_factory=list)    # best cost per epoch
    nfe: int = 0            # candidate evaluations requested (pop x gens ...)
    n_sim: int = 0          # hydraulic simulations actually run (cache misses)
    nfe_to_best: int = 0    # NFE when the final best was first found
    extra: dict = field(default_factory=dict)   # algorithm diagnostics


@dataclass
class ExperimentResult:
    experiment_id: str
    timestamp: datetime
    number_of_runs: int
    algorithms: list
    experiment_seed: int
    NS: int
    MaxGen: int
    Pmin: float
    Vmax: float
    NP: int
    variable_pipes: np.ndarray
    fixed_pipes: np.ndarray
    runs: dict = field(default_factory=dict)   # {algo: [RunRecord, ...]}
    cancelled: bool = False                    # True if stopped by the user
    restart: dict = field(default_factory=dict)
    constraint_policy: str = "deb_prefers"  # ← NEW
    # Extended constraint set (added alongside Pmax/Vmin support).  The
    # pre-Pmax/Vmin behaviour is preserved by the defaults: Pmin and
    # Vmax on, Pmax and Vmin off.  These fields exist so experiment
    # snapshots and README reports record *which* constraints were
    # enforced, not just their values (a value can be present and yet
    # disabled).
    Pmax: float = 100.0
    Vmin: float = 0.0
    use_pmin: bool = True
    use_pmax: bool = False
    use_vmin: bool = False
    use_vmax: bool = True


def _build_api_v2_config(meta: dict, legacy_config, seed: int) -> APIv2Config:
    """Resolve and validate plugin parameter values for the public API v2."""
    supplied = legacy_config.extra.get(meta["short_id"], {})
    if not isinstance(supplied, dict):
        raise ValueError(
            f"Plugin parameters for {meta['short_id']} must be a mapping"
        )
    specs = meta["params"]
    known = {item["key"] for item in specs}
    unknown = set(supplied) - known
    if unknown:
        raise ValueError(
            f"Unknown API v2 parameters for {meta['short_id']}: "
            f"{sorted(unknown)}"
        )

    params = {}
    for spec in specs:
        key = spec["key"]
        if key in supplied:
            value = supplied[key]
        elif spec.get("maps_to"):
            value = legacy_config
            for attribute in spec["maps_to"].split("."):
                value = getattr(value, attribute)
        else:
            value = spec["default"]
        kind = spec["type"]
        if kind == "int":
            if isinstance(value, bool) or not isinstance(value, Integral):
                raise TypeError(f"Plugin parameter {key!r} must be an integer")
            value = int(value)
        elif kind == "float":
            if (
                isinstance(value, bool)
                or not isinstance(value, Real)
                or not math.isfinite(float(value))
            ):
                raise TypeError(f"Plugin parameter {key!r} must be finite numeric")
            value = float(value)
        elif kind == "bool":
            if not isinstance(value, bool):
                raise TypeError(f"Plugin parameter {key!r} must be boolean")
        elif kind == "str":
            if not isinstance(value, str):
                raise TypeError(f"Plugin parameter {key!r} must be a string")
        elif kind == "choice":
            if not any(
                type(value) is type(choice) and value == choice
                for choice in spec["choices"]
            ):
                raise ValueError(
                    f"Plugin parameter {key!r} must be one of "
                    f"{spec['choices']!r}"
                )
        else:
            raise ValueError(f"Unsupported API v2 parameter type {kind!r}")

        if kind in ("int", "float"):
            if "min" in spec and value < spec["min"]:
                raise ValueError(f"Plugin parameter {key!r} is below its minimum")
            if "max" in spec and value > spec["max"]:
                raise ValueError(f"Plugin parameter {key!r} exceeds its maximum")
        params[key] = value

    return APIv2Config(
        seed=int(seed),
        population_size=int(legacy_config.NS),
        max_generations=int(legacy_config.MaxGen),
        params=params,
    )


def run_experiment(
    problem,
    base_config: AlgorithmConfig,
    *,
    number_of_runs: int,
    algorithms: list,
    experiment_seed: int,
    progress_callback: Callable = None,
    cancel_callback: Callable = None,
) -> ExperimentResult:
    """Execute each requested algorithm ``number_of_runs`` times.

    Parameters
    ----------
    problem : dict
    base_config : AlgorithmConfig
        NS, MaxGen, GA/PSO parameters.
    number_of_runs : int
    algorithms : list[str]
        Algorithm registry keys (see algorithms.registry).  Built-in
        keys include GA, PSO, DE, SADE, DE_suribabu_2010.
    experiment_seed : int
    progress_callback : callable(info), optional
        Forwarded to each algorithm. ``info`` gains ``RunIndex``,
        ``NumberOfRuns``, ``RunLabel``, ``Algorithm``.
    cancel_callback : callable() -> bool, optional
    """
    # Normalize and order per registry insertion order (stable).
    selected = [a for a in ALGORITHM_REGISTRY if a in algorithms]
    if not selected:
        raise ValueError(
            f"At least one algorithm must be selected.  "
            f"Available: {sorted(ALGORITHM_REGISTRY)}"
        )

    # Generate per-run seeds (unique)
    rng = np.random.default_rng(experiment_seed)
    run_seeds = rng.integers(0, 2**32 - 1, size=number_of_runs, dtype=np.int64)
    run_seeds = np.unique(run_seeds)
    while len(run_seeds) < number_of_runs:
        extra = rng.integers(0, 2**32 - 1, size=number_of_runs - len(run_seeds))
        run_seeds = np.unique(np.concatenate([run_seeds, extra]))
    run_seeds = run_seeds[:number_of_runs]

    # Constraints live in problem["Constraints"] since the Pmax/Vmin
    # commit.  ExperimentResult.Pmin and .Vmax are legacy informational
    # fields (they appear in README.txt and are read by
    # snapshot.restore_experiment); keep them populated from the
    # constraint values so existing reports keep working.
    _constraints = problem["Constraints"]
    result = ExperimentResult(
        experiment_id=datetime.now().strftime("%Y%m%d_%H%M%S"),
        timestamp=datetime.now(),
        number_of_runs=number_of_runs,
        algorithms=selected,
        experiment_seed=experiment_seed,
        NS=base_config.NS,
        MaxGen=base_config.MaxGen,
        Pmin=float(_constraints["Pmin"]["value"]),
        Vmax=float(_constraints["Vmax"]["value"]),
        NP=problem["NP"],
        variable_pipes=np.asarray(problem["VariablePipes"]),
        fixed_pipes=np.asarray(problem["FixedPipes"]),
        restart=_restart_dict(base_config),
        constraint_policy=str(base_config.constraint_policy),
        Pmax=float(_constraints["Pmax"]["value"]),
        Vmin=float(_constraints["Vmin"]["value"]),
        use_pmin=bool(_constraints["Pmin"]["enabled"]),
        use_pmax=bool(_constraints["Pmax"]["enabled"]),
        use_vmin=bool(_constraints["Vmin"]["enabled"]),
        use_vmax=bool(_constraints["Vmax"]["enabled"]),
    )

    for algo in selected:
        runs = []

        for r in range(number_of_runs):
            # Cancellation between runs
            if cancel_callback is not None and cancel_callback():
                runs.append(RunRecord(
                    algorithm=algo, run_index=r + 1, seed=int(run_seeds[r]),
                    status="Cancelled",
                    error_message="Stopped before this run started.",
                ))
                continue

            cfg = build_algorithm_config(base_config.NS, base_config.MaxGen)
            cfg.GA.Pc = base_config.GA.Pc
            cfg.GA.Pm = base_config.GA.Pm
            cfg.GA.Selection = base_config.GA.Selection
            cfg.GA.TournamentSize = base_config.GA.TournamentSize
            cfg.PSO.w = base_config.PSO.w
            cfg.PSO.c1 = base_config.PSO.c1
            cfg.PSO.c2 = base_config.PSO.c2
            if getattr(base_config, "DE", None) is not None:
                cfg.DE = replace(base_config.DE)
            if getattr(base_config, "SADE", None) is not None:
                cfg.SADE = replace(base_config.SADE)
            if getattr(base_config, "Restart", None) is not None:
                cfg.Restart = replace(base_config.Restart)
            cfg.Seed = int(run_seeds[r])
            cfg.constraint_policy = base_config.constraint_policy
            # Cache and extra are non-family fields that must be
            # propagated from base_config.  Cache enables fast re-use
            # across runs (sweep, multi-algorithm experiments);
            # extra carries plugin params (added in v0.3.0, but the
            # propagation was missed until now).
            cfg.Cache = base_config.Cache
            cfg.extra = copy.deepcopy(base_config.extra)
            # Wrap the per-gen callback to add run-level context
            per_run_cb = None
            if progress_callback is not None:
                def per_run_cb(info, _r=r, _a=algo):
                    info = dict(info)
                    # Adapt the public API v2 progress envelope to the
                    # established application/CLI progress fields. Keep the
                    # original lowercase fields for API v2 consumers.
                    if "generation" in info:
                        metrics = info.get("metrics", {})
                        if not isinstance(metrics, dict):
                            metrics = {}
                        best_cost = float(metrics.get("best_cost", np.inf))
                        info.setdefault("Algorithm", _a)
                        info.setdefault("Generation", int(info["generation"]))
                        info.setdefault(
                            "MaxGenerations", int(info["max_generations"])
                        )
                        info.setdefault("BestCost", best_cost)
                        info.setdefault(
                            "Feasible", bool(metrics.get("feasible", False))
                        )
                        info.setdefault("NFE", int(metrics.get("nfe", 0)))
                        info.setdefault(
                            "Convergence",
                            list(metrics.get("convergence", [best_cost])),
                        )
                    info["RunIndex"] = _r + 1
                    info["NumberOfRuns"] = number_of_runs
                    info["RunLabel"] = f"{_a} run {_r+1}/{number_of_runs}"
                    progress_callback(info)

            import time
            meta = {}                      # filled by the algorithm
            t0 = time.perf_counter()
            try:
                entry = ALGORITHM_REGISTRY[algo]
                algo_fn = entry["run"]
                api_version = getattr(
                    algo_fn, "_wds_api_version",
                    entry.get("meta", {}).get("api_version", 1),
                )
                if api_version == 2:
                    api_v2_config = _build_api_v2_config(
                        entry["meta"], cfg, int(run_seeds[r])
                    )
                    # Imported lazily to avoid the api -> experiment runner
                    # module cycle during application startup.
                    from ..api import _build_evaluator
                    from ..algorithm_api.runner import run_algorithm

                    def _make_v2_evaluator(*, cancellation_check):
                        evaluator_kwargs = {
                            "constraint_policy": cfg.constraint_policy,
                            "cancellation_check": cancellation_check,
                        }
                        # Preserve compatibility with injected evaluator
                        # factories that implement the pre-cache signature.
                        # The cache argument is needed only when a cache exists.
                        if cfg.Cache is not None:
                            evaluator_kwargs["result_cache"] = cfg.Cache
                        return _build_evaluator(problem, **evaluator_kwargs)

                    v2_result = run_algorithm(
                        algo_fn,
                        api_v2_config,
                        evaluator_factory=_make_v2_evaluator,
                        progress_callback=per_run_cb,
                        cancellation_check=cancel_callback,
                    )
                    if v2_result.best_candidate is None:
                        raise RuntimeError(
                            "API v2 algorithm returned no best candidate"
                        )
                    full_position = np.asarray(
                        problem["InitialD"], dtype=float
                    ).copy()
                    full_position[problem["VariablePipes"]] = problem["D"][
                        v2_result.best_candidate
                    ]
                    score = float(v2_result.best_evaluation.cost)
                    pos = full_position
                    feas = bool(v2_result.best_evaluation.feasible)
                    conv = np.asarray(
                        v2_result.convergence.best_cost, dtype=float
                    ).copy()
                    specific = dict(
                        v2_result.diagnostics.get("algorithm_specific", {})
                    )
                    meta = {
                        "nfe": int(v2_result.diagnostics["nfe"]),
                        "n_sim": int(v2_result.diagnostics["n_sim"]),
                        "nfe_to_best": int(specific.get("nfe_to_best", 0)),
                        "restart_gens": list(specific.get("restart_gens", [])),
                        "epoch_bests": list(specific.get("epoch_bests", [])),
                        "extra": specific,
                    }
                else:
                    score, pos, conv, feas = algo_fn(
                        problem, cfg,
                        progress_callback=per_run_cb,
                        cancel_callback=cancel_callback,
                        meta=meta,
                    )
                dt = time.perf_counter() - t0
                runs.append(RunRecord(
                    algorithm=algo, run_index=r + 1, seed=int(run_seeds[r]),
                    score=float(score), position=pos, feasible=bool(feas),
                    execution_time=dt, convergence=conv, status="Success",
                    restart_gens=list(meta.get("restart_gens", [])),
                    epoch_bests=list(meta.get("epoch_bests", [])),
                    nfe=int(meta.get("nfe", 0)),
                    n_sim=int(meta.get("n_sim", 0)),
                    nfe_to_best=int(meta.get("nfe_to_best", 0)),
                    extra=dict(meta.get("extra", {})),
                ))
            except (GACancelled, PSOCancelled, DECancelled,
                    SADECancelled, SandboxCancelled,
                    OptimizationCancelled) as e:
                # Legacy algorithms attach a tuple; API v2 algorithms
                # attach an immutable AlgorithmResult as partial_result.
                partial = getattr(e, "partial", None)
                partial_result = getattr(e, "partial_result", None)
                if partial_result is not None:
                    candidate = partial_result.best_candidate
                    evaluation = partial_result.best_evaluation
                    if candidate is not None and evaluation is not None:
                        full_position = np.asarray(
                            problem["InitialD"], dtype=float
                        ).copy()
                        full_position[problem["VariablePipes"]] = problem["D"][
                            candidate
                        ]
                        specific = dict(
                            partial_result.diagnostics.get(
                                "algorithm_specific", {}
                            )
                        )
                        runs.append(RunRecord(
                            algorithm=algo, run_index=r + 1,
                            seed=int(run_seeds[r]),
                            score=float(evaluation.cost),
                            position=full_position,
                            feasible=bool(evaluation.feasible),
                            execution_time=float(
                                getattr(e, "runtime_seconds",
                                        time.perf_counter() - t0)
                            ),
                            convergence=np.asarray(
                                partial_result.convergence.best_cost,
                                dtype=float,
                            ).copy(),
                            status="Partial",
                            error_message="Stopped by user; best-so-far kept.",
                            nfe=int(getattr(e, "nfe", 0)),
                            n_sim=int(getattr(e, "n_sim", 0)),
                            nfe_to_best=int(specific.get("nfe_to_best", 0)),
                            extra=specific,
                        ))
                    else:
                        partial = None
                if partial is not None:
                    p_score, p_pos, p_conv, p_feas = partial
                    runs.append(RunRecord(
                        algorithm=algo, run_index=r + 1,
                        seed=int(run_seeds[r]),
                        score=float(p_score), position=p_pos,
                        feasible=bool(p_feas),
                        execution_time=time.perf_counter() - t0,
                        convergence=p_conv, status="Partial",
                        error_message="Stopped by user; best-so-far kept.",
                        restart_gens=list(meta.get("restart_gens", [])),
                        epoch_bests=list(meta.get("epoch_bests", [])),
                        nfe=int(meta.get("nfe", 0)),
                        n_sim=int(meta.get("n_sim", 0)),
                        nfe_to_best=int(meta.get("nfe_to_best", 0)),
                        extra=dict(meta.get("extra", {})),
                    ))
                elif partial_result is None:
                    runs.append(RunRecord(
                        algorithm=algo, run_index=r + 1,
                        seed=int(run_seeds[r]),
                        status="Cancelled", error_message=str(e),
                    ))
                break
            except Exception as e:
                runs.append(RunRecord(
                    algorithm=algo, run_index=r + 1, seed=int(run_seeds[r]),
                    status="Failed", error_message=f"{type(e).__name__}: {e}",
                ))
                print(f"[run_experiment] {algo} run {r+1} failed: {e}")

        # Complete NotStarted runs after a cancellation
        while len(runs) < number_of_runs:
            idx = len(runs)
            runs.append(RunRecord(
                algorithm=algo, run_index=idx + 1, seed=int(run_seeds[idx]),
                status="NotStarted", error_message="Experiment stopped.",
            ))

        result.runs[algo] = runs

    result.cancelled = any(
        r.status in ("Cancelled", "NotStarted", "Partial")
        for runs in result.runs.values() for r in runs
    )
    return result


def _restart_dict(base_config) -> dict:
    rs = getattr(base_config, "Restart", None)
    if rs is None:
        return {"enabled": False}
    return {
        "enabled": bool(rs.Enabled),
        "patience": int(rs.Patience),
        "max_restarts": int(rs.MaxRestarts),
        "mode": str(rs.Mode),
        "keep_best": bool(rs.KeepBest),
        "perturb_rate": float(rs.PerturbRate),
    }


def summarize_experiment(result: ExperimentResult) -> dict:
    """Return {algo: {'n_ok': int, 'n_feasible': int,
                     'mean': float, 'std': float, 'best': float}}."""
    summary = {}
    for algo, runs in result.runs.items():
        ok = [r for r in runs if r.status == "Success"]
        feas = [r for r in ok if r.feasible]
        costs = np.array([r.score for r in feas]) if feas else np.array([])
        costs_all = np.array([r.score for r in ok]) if ok else np.array([])
        summary[algo] = {
            "n_success": len(ok),
            "n_feasible": len(feas),
            "mean": float(costs.mean()) if costs.size else float("nan"),
            "std":  float(costs.std(ddof=1)) if costs.size > 1 else 0.0,
            "best": float(costs.min()) if costs.size else float("nan"),
            "best_overall": float(costs_all.min()) if costs_all.size else float("nan"),
            "nfe_mean": (float(np.mean([r.nfe for r in ok if r.nfe > 0]))
                         if any(r.nfe > 0 for r in ok) else float("nan")),
        }
    return summary