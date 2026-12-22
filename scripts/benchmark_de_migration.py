"""Controlled DE migration benchmark for Twoloop and Hanoi.

Run this script at the pre-migration commit and at the API-v2 commit.
Keep network, run count, experiment seed, population, and generations equal.
Restart is explicitly disabled on the legacy implementation so this measures
the API migration rather than the separately planned Restart removal.

The default budgets are intentionally compact equivalence checks, not
publication-grade scientific budgets. See docs/parameters.md for the larger
standard benchmark settings.
"""

from __future__ import annotations

import argparse
import copy
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import wntr

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from wds_optimizer.algorithms.config import build_algorithm_config
from wds_optimizer.data.loaders import load_optimization_data
from wds_optimizer.experiments.runner import run_experiment
from wds_optimizer.hydraulics.simulation import run_hydraulic_simulation
from wds_optimizer.hydraulics.units import detect_network_units
from wds_optimizer.optimization.problem import build_optimization_problem


BUDGETS = {
    "twoloop": {"ns": 30, "max_gen": 60},
    "hanoi": {"ns": 50, "max_gen": 100},
}


def _git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
    except Exception:
        return "unknown"


def _build_problem(network: str):
    folder = ROOT / "benchmarks" / network
    inp = folder / f"{network}.inp"
    if network == "twoloop":
        inp = folder / "twoloop.inp"

    wn = wntr.network.WaterNetworkModel(str(inp))
    units = detect_network_units(wn)
    initial_diameters, costs, diameters_m = load_optimization_data(
        str(folder / "D.txt"),
        str(folder / "Cost.txt"),
        diam_file_unit="in",
    )

    pipe_names = list(wn.pipe_name_list)
    junction_names = list(wn.junction_name_list)
    lengths = np.asarray(
        [wn.get_link(name).length for name in pipe_names], dtype=float
    )
    initial_d = np.asarray(
        [wn.get_link(name).diameter for name in pipe_names], dtype=float
    )

    # Canonical benchmark formulation: Pmin only. Hanoi has no Vmax
    # constraint in the reference formulation.
    constraints = {
        "Pmin": {"enabled": True, "value": 30.0},
        "Pmax": {"enabled": False, "value": 100.0},
        "Vmin": {"enabled": False, "value": 0.0},
        "Vmax": {"enabled": False, "value": 2.5},
    }
    problem = build_optimization_problem(
        wn=wn,
        Din=initial_diameters,
        Cost=costs,
        D_m=diameters_m,
        full_lengths=lengths,
        initial_D=initial_d,
        fixed_pipes=[],
        variable_pipes=list(range(len(pipe_names))),
        constraints=constraints,
        pipe_names=pipe_names,
        junction_names=junction_names,
        units=units,
    )
    return problem, wn, pipe_names, junction_names


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--network", choices=sorted(BUDGETS), required=True)
    parser.add_argument("--label", choices=("legacy", "api-v2"), required=True)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--ns", type=int)
    parser.add_argument("--max-gen", type=int)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--strategy", choices=(
        "rand/1/bin", "best/1/bin", "current-to-best/1/bin",
    ), default="rand/1/bin")
    parser.add_argument("--f", type=float, default=0.5)
    parser.add_argument("--cr", type=float, default=0.3)
    args = parser.parse_args()

    if args.runs < 1:
        parser.error("--runs must be >= 1")
    if args.ns is not None and args.ns < 4:
        parser.error("--ns must be >= 4 for DE")
    if not 0.0 <= args.cr <= 1.0:
        parser.error("--cr must be in [0, 1]")
    budget = BUDGETS[args.network]
    ns = args.ns if args.ns is not None else budget["ns"]
    max_gen = args.max_gen if args.max_gen is not None else budget["max_gen"]

    problem, wn, pipe_names, junction_names = _build_problem(args.network)
    config = build_algorithm_config(NS=ns, MaxGen=max_gen)
    config.Restart.Enabled = False
    config.constraint_policy = "deb_prefers"
    config.DE.F = args.f
    config.DE.CR = args.cr
    config.DE.Strategy = args.strategy

    print(
        f"DE migration benchmark | {args.network} | {args.label}\n"
        f"commit={_git_commit()} runs={args.runs} experiment_seed={args.seed} "
        f"NS={ns} MaxGen={max_gen} Restart=OFF Pmin=30m only "
        f"F={args.f} CR={args.cr} strategy={args.strategy}",
        flush=True,
    )

    started = time.perf_counter()
    experiment = run_experiment(
        problem,
        config,
        number_of_runs=args.runs,
        algorithms=["DE"],
        experiment_seed=args.seed,
    )
    elapsed = time.perf_counter() - started

    records = []
    for run in experiment.runs["DE"]:
        hydraulic = {
            "converged": False,
            "min_pressure_m": None,
            "max_velocity_m_s": None,
            "pmin_satisfied": False,
        }
        if run.position is not None and run.status in ("Success", "Partial"):
            pressures, velocities, converged = run_hydraulic_simulation(
                copy.deepcopy(wn),
                run.position,
                pipe_names,
                junction_names,
            )
            if pressures is not None and velocities is not None:
                minimum = float(np.min(pressures))
                hydraulic = {
                    "converged": bool(converged),
                    "min_pressure_m": minimum,
                    "max_velocity_m_s": float(np.max(velocities)),
                    "pmin_satisfied": bool(minimum >= 30.0),
                }

        record = {
            "run_index": int(run.run_index),
            "seed": int(run.seed),
            "status": run.status,
            "cost": float(run.score) if np.isfinite(run.score) else None,
            "feasible": bool(run.feasible),
            "nfe": int(run.nfe),
            "n_sim": int(run.n_sim),
            "nfe_to_best": int(run.nfe_to_best),
            "runtime_seconds": (
                float(run.execution_time)
                if np.isfinite(run.execution_time) else None
            ),
            "diameters_m": (
                np.asarray(run.position, dtype=float).tolist()
                if run.position is not None else None
            ),
            "hydraulic_check": hydraulic,
            "error": run.error_message,
        }
        records.append(record)
        print(
            f"run={record['run_index']} seed={record['seed']} "
            f"status={record['status']} cost={record['cost']} "
            f"feasible={record['feasible']} NFE={record['nfe']} "
            f"N_SIM={record['n_sim']} "
            f"nfe_to_best={record['nfe_to_best']} "
            f"time_s={record['runtime_seconds']} "
            f"hydraulic={record['hydraulic_check']}",
            flush=True,
        )

    valid_costs = [
        item["cost"] for item in records if item["cost"] is not None
    ]
    feasible_count = sum(
        item["feasible"]
        and item["hydraulic_check"]["converged"]
        and item["hydraulic_check"]["pmin_satisfied"]
        for item in records
    )
    summary = {
        "run_count": len(records),
        "success_count": sum(item["status"] == "Success" for item in records),
        "feasible_and_hydraulically_valid_count": feasible_count,
        "feasible_rate": feasible_count / len(records),
        "best_cost": min(valid_costs) if valid_costs else None,
        "median_cost": float(np.median(valid_costs)) if valid_costs else None,
        "median_runtime_seconds": (
            float(np.median([
                item["runtime_seconds"] for item in records
                if item["runtime_seconds"] is not None
            ]))
            if any(item["runtime_seconds"] is not None for item in records)
            else None
        ),
        "total_nfe": sum(item["nfe"] for item in records),
        "total_n_sim": sum(item["n_sim"] for item in records),
        "elapsed_seconds": elapsed,
    }
    payload = {
        "benchmark": "de-api-migration",
        "network": args.network,
        "label": args.label,
        "commit": _git_commit(),
        "experiment_seed": args.seed,
        "runs": args.runs,
        "population_size": ns,
        "max_generations": max_gen,
        "restart_enabled": False,
        "strategy": args.strategy,
        "F": args.f,
        "CR": args.cr,
        "constraints": {"Pmin": {"enabled": True, "value": 30.0}},
        "summary": summary,
        "records": records,
    }

    output = args.output or (
        ROOT / "artifacts" /
        f"de_migration_{args.network}_{args.label}.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print("\nSUMMARY")
    print(json.dumps(summary, indent=2))
    print(f"\nSaved: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
