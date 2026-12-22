"""Phase 1 smoke test: run GA and PSO on the 2Loops network."""

import sys
from pathlib import Path

import numpy as np
import wntr

sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent / "src")
)

from wds_optimizer.algorithms.config import build_algorithm_config
from wds_optimizer.experiments.runner import run_experiment
from wds_optimizer.data.loaders import load_optimization_data
from wds_optimizer.hydraulics.simulation import run_hydraulic_simulation
from wds_optimizer.hydraulics.units import detect_network_units
from wds_optimizer.optimization.problem import build_optimization_problem


def main():
    net_dir = Path(__file__).resolve().parent.parent / "benchmarks" / "twoloop"
    inp = str(net_dir / "twoloop.inp")
    d_file = str(net_dir / "D.txt")
    cost_file = str(net_dir / "Cost.txt")

    # ---- 1. Load network ----
    wn = wntr.network.WaterNetworkModel(inp)

    units = detect_network_units(wn)
    print("Units:", units)

    Din, Cost, D_m = load_optimization_data(
        d_file, cost_file, diam_file_unit="in"
    )
    print(f"Diameters (in) : {Din.tolist()}")
    print(f"Diameters (m)  : {D_m.round(4).tolist()}")
    print(f"Costs          : {Cost.tolist()}")

    # ---- 2. Extract static network info ----
    pipe_names = list(wn.pipe_name_list)
    junction_names = list(wn.junction_name_list)
    lengths = np.array([wn.get_link(n).length for n in pipe_names])
    initial_D = np.array([wn.get_link(n).diameter for n in pipe_names])

    # ---- 3. Sanity: evaluate initial .inp ----
    Pj, Vp, ok = run_hydraulic_simulation(
        wn, initial_D, pipe_names, junction_names
    )
    if Pj is None:
        print("ERROR: initial hydraulic simulation failed (see message above).")
        return
    print("\nInitial state:")
    print(f"  pressures (m)   : "
          f"{dict(zip(junction_names, Pj.round(3)))}")
    print(f"  velocities (m/s): "
          f"{dict(zip(pipe_names, Vp.round(3)))}")
    print(f"  Converged       : {ok}")

    # ---- 4. Problem ----
    problem = build_optimization_problem(
        wn=wn, Din=Din, Cost=Cost, D_m=D_m,
        full_lengths=lengths, initial_D=initial_D,
        fixed_pipes=[],
        variable_pipes=list(range(len(pipe_names))),
        constraints={
            "Pmin": {"enabled": True, "value": 30.0},
            "Pmax": {"enabled": False, "value": 100.0},
            "Vmin": {"enabled": False, "value": 0.0},
            "Vmax": {"enabled": True, "value": 2.5},
        },
        pipe_names=pipe_names, junction_names=junction_names,
        units=units,
    )

    # ---- 5. GA + PSO through the shared experiment dispatcher ----
    # Built-in API v2 algorithms require a Host-owned Evaluator and
    # AlgorithmContext. Calling run_ga/run_pso directly would bypass that
    # contract; run_experiment performs the supported registry dispatch.
    print("\n=== GA + PSO (NS=30, MaxGen=60) ===")
    cfg = build_algorithm_config(NS=30, MaxGen=60)
    cfg.GA.Selection = "tournament"
    cfg.Seed = 42

    experiment = run_experiment(
        problem,
        cfg,
        number_of_runs=1,
        algorithms=["GA", "PSO"],
        experiment_seed=42,
    )
    ga_run = experiment.runs["GA"][0]
    pso_run = experiment.runs["PSO"][0]
    for label, run in (("GA", ga_run), ("PSO", pso_run)):
        if run.status != "Success":
            raise RuntimeError(
                f"{label} smoke run failed: {run.status}: {run.error_message}"
            )
        print(f"\n{label}:")
        print(f"  best cost : {run.score:.2f}")
        print(f"  feasible  : {run.feasible}")
        print(f"  diameters : "
              f"{(run.position[problem['VariablePipes']] / 0.0254).round(1).tolist()} in")

    # ---- 6. Verify final hydraulics ----
    print("\nFinal hydraulic check (GA solution):")
    Pj2, Vp2, ok2 = run_hydraulic_simulation(
        wn, ga_run.position, pipe_names, junction_names
    )
    if Pj2 is None:
        print("ERROR: final hydraulic simulation failed.")
        return
    print(f"  pressures (m)   : "
          f"{dict(zip(junction_names, Pj2.round(3)))}")
    print(f"  min pressure    : {Pj2.min():.3f} m  (Pmin = 30)")
    print(f"  max velocity    : {Vp2.max():.3f} m/s (Vmax = 2.5)")
    print(f"  Converged       : {ok2}")


if __name__ == "__main__":
    main()