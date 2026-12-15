"""Run a deliberately small, non-pilot Phase 3 real-network smoke matrix.

Example:
    python scripts/smoke_optimal_design_sensitivity.py

The smoke uses the first seed from the frozen 30-seed schedule and a reduced
SADE budget (NS=8, MaxGen=5). It is only an integration/resource/determinism
check. Its outcomes must never be merged into the 10-seed pilot or main study.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import platform
import subprocess
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import wntr

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from wds_optimizer.api import build_problem, load_network_isolated
from wds_optimizer.algorithms.config import SADEConfig
from wds_optimizer.experiments.optimal_design_sensitivity.construction import (
    generate_run_seeds,
)
from wds_optimizer.experiments.optimal_design_sensitivity.orchestration import (
    NetworkStudySpec,
    run_study_matrix,
)
from wds_optimizer.experiments.optimal_design_sensitivity.persistence import (
    StudyArtifactStore,
)
from wds_optimizer.experiments.optimal_design_sensitivity.runner import run_sade_once
from wds_optimizer.experiments.optimal_design_sensitivity.scenarios import (
    build_physical_scenarios,
)
from wds_optimizer.experiments.optimal_design_sensitivity.schema import (
    ArtifactLayout,
    RunKey,
    RunStage,
    RunStatus,
    StudyManifest,
    StudyStatus,
    utc_now_iso,
)


BENCHMARKS = {
    "hanoi": {
        "inp": ROOT / "benchmarks" / "hanoi" / "hanoi.inp",
        "diameters": ROOT / "benchmarks" / "hanoi" / "D.txt",
        "cost": ROOT / "benchmarks" / "hanoi" / "Cost.txt",
        "diam_unit": "in",
        "reservoir_head_m": 100.0,
        "population_size": 8,
        "max_generations": 5,
    },
    "twoloop": {
        "inp": ROOT / "benchmarks" / "twoloop" / "twoloop.inp",
        "diameters": ROOT / "benchmarks" / "twoloop" / "D.txt",
        "cost": ROOT / "benchmarks" / "twoloop" / "Cost.txt",
        "diam_unit": "in",
        "reservoir_head_m": 210.0,
        "population_size": 8,
        "max_generations": 5,
    },
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_commit() -> str | None:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except Exception:
        return None


def _constraints() -> dict:
    return {
        "Pmin": {"enabled": True, "value": 30.0},
        "Pmax": {"enabled": False, "value": 100.0},
        "Vmin": {"enabled": False, "value": 0.0},
        "Vmax": {"enabled": False, "value": 2.5},
    }


def _expected_keys(study_id: str, network_ids: tuple[str, ...], scenario_ids: tuple[str, ...], seed: int):
    keys = []
    for network_id in network_ids:
        keys.append(RunKey(study_id, network_id, RunStage.BASELINE_OPTIMIZATION, "baseline", seed))
        keys.append(RunKey(study_id, network_id, RunStage.FIXED_DESIGN, "baseline", seed))
        for scenario_id in scenario_ids:
            keys.append(RunKey(study_id, network_id, RunStage.FIXED_DESIGN, scenario_id, seed))
        for scenario_id in scenario_ids:
            keys.append(RunKey(study_id, network_id, RunStage.REOPTIMIZATION, scenario_id, seed))
    return tuple(key.value for key in keys)


def _assert_repeatable(first, second, *, network_id: str) -> None:
    if first.status is not RunStatus.SUCCESS or second.status is not RunStatus.SUCCESS:
        raise RuntimeError(
            f"{network_id} baseline repeatability check requires two SUCCESS runs; "
            f"got {first.status.value} and {second.status.value}."
        )
    if first.feasible != second.feasible:
        raise RuntimeError(f"{network_id} repeatability mismatch: feasibility differs.")
    if first.position is None or second.position is None or not np.allclose(
        first.position, second.position, rtol=0.0, atol=1e-12
    ):
        raise RuntimeError(f"{network_id} repeatability mismatch: design position differs.")
    if not np.isclose(first.score, second.score, rtol=1e-12, atol=1e-8):
        raise RuntimeError(f"{network_id} repeatability mismatch: objective differs.")
    if first.hydraulic is None or second.hydraulic is None:
        raise RuntimeError(f"{network_id} repeatability check is missing hydraulic output.")
    for name in ("pressures", "flows", "velocities"):
        a = getattr(first.hydraulic, name)
        b = getattr(second.hydraulic, name)
        if a is None or b is None or not np.allclose(
            a, b, rtol=1e-9, atol=1e-9
        ):
            raise RuntimeError(
                f"{network_id} repeatability mismatch: hydraulic {name} differs."
            )


def run_smoke(network_ids: tuple[str, ...], output_root: Path, study_id: str) -> int:
    seed = generate_run_seeds(master_seed=42, count=30)[0]
    constraints = _constraints()
    specs = {}
    scenario_metadata = []
    input_hashes = {}
    element_ids = {}

    for network_id in network_ids:
        config = BENCHMARKS[network_id]
        for field in ("inp", "diameters", "cost"):
            path = config[field]
            if not path.is_file():
                raise FileNotFoundError(f"Required benchmark input is missing: {path}")
            input_hashes[f"{network_id}.{field}"] = _sha256(path)

        baseline_problem, units, baseline_network = build_problem(
            inp_path=config["inp"],
            d_path=config["diameters"],
            cost_path=config["cost"],
            diam_unit=config["diam_unit"],
            constraints=constraints,
        )
        physical_scenarios = build_physical_scenarios(baseline_network, network_id)
        specs[network_id] = NetworkStudySpec(
            baseline_problem=baseline_problem,
            perturbed_networks={
                scenario_id: scenario.network
                for scenario_id, scenario in physical_scenarios.items()
            },
            population_size=config["population_size"],
            max_generations=config["max_generations"],
            sade_config=SADEConfig(),
        )
        scenario_metadata.append({
            "network_id": network_id,
            "scenario_id": "baseline",
            "family": "baseline",
            "target_ids": [],
            "effective_values": {},
        })
        for scenario in physical_scenarios.values():
            scenario_metadata.append({
                "network_id": network_id,
                "scenario_id": scenario.scenario_id,
                **scenario.metadata,
            })
        element_ids[network_id] = {
            "junction_ids": tuple(baseline_problem["junction_names"]),
            "pipe_ids": tuple(baseline_problem["pipe_names"]),
        }

    scenario_ids = tuple(next(iter(specs.values())).perturbed_networks)
    expected = _expected_keys(study_id, network_ids, scenario_ids, seed)
    config_manifest = {
        "study_kind": "technical_smoke_only_not_pilot",
        "backend": "fast_epanet_strict",
        "constraint_policy": "deb_prefers",
        "constraints_si": constraints,
        "master_seed": 42,
        "seed_schedule": "first seed from generate_run_seeds(42, 30)",
        "seed": seed,
        "population_size": {name: BENCHMARKS[name]["population_size"] for name in network_ids},
        "max_generations": {name: BENCHMARKS[name]["max_generations"] for name in network_ids},
        "sade": asdict(SADEConfig()),
        "parallel_enabled": False,
        "restart_enabled": False,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "numpy": np.__version__,
        "wntr": getattr(wntr, "__version__", "unknown"),
        "scenario_matrix": "baseline + six OAT physical scenarios",
        "repeatability_check": "repeat Stage A baseline once per network with same seed/config",
    }
    manifest = StudyManifest(
        study_id=study_id,
        created_at_utc=datetime.now(timezone.utc).isoformat(),
        protocol_version="phase3-smoke-v1",
        master_seed=42,
        run_seeds=(seed,),
        pilot_seed_count=0,
        network_ids=network_ids,
        scenarios=tuple(scenario_metadata),
        configuration=config_manifest,
        input_sha256=input_hashes,
        repository_commit=_git_commit(),
        status=StudyStatus.PLANNED,
        expected_run_keys=expected,
    )
    layout = ArtifactLayout(output_root / study_id, study_id)
    store = StudyArtifactStore.create(layout, manifest)

    try:
        execution = run_study_matrix(study_id, specs, (seed,))
        records = store.save_execution(
            execution,
            element_ids_by_network=element_ids,
        )
        failures = [
            (key.value, result.status.value, result.error_type, result.error_message)
            for key, result in execution.runs.items()
            if result.status is not RunStatus.SUCCESS
        ]
        artifact_integrity_failures = [
            key.value for key in execution.runs if not store.verify_run(key)
        ]
        reopened_store = StudyArtifactStore.open(layout)
        resumable_keys = reopened_store.resumable_keys()
        if artifact_integrity_failures:
            failures.append((
                "artifact_integrity",
                "failed",
                "ArtifactIntegrityError",
                ", ".join(artifact_integrity_failures),
            ))

        repeat_results = {}
        repeatability_errors = []
        for network_id in network_ids:
            config = BENCHMARKS[network_id]
            baseline_problem, _, fresh_baseline_network = build_problem(
                inp_path=config["inp"],
                d_path=config["diameters"],
                cost_path=config["cost"],
                diam_unit=config["diam_unit"],
                constraints=constraints,
            )
            repeated = run_sade_once(
                baseline_problem,
                fresh_baseline_network,
                seed,
                population_size=config["population_size"],
                max_generations=config["max_generations"],
                sade_config=SADEConfig(),
            )
            first = execution.get(
                network_id, RunStage.BASELINE_OPTIMIZATION, "baseline", seed
            )
            try:
                _assert_repeatable(first, repeated, network_id=network_id)
                repeatability = "passed"
            except Exception as exc:
                repeatability = "failed"
                repeatability_errors.append({
                    "network_id": network_id,
                    "error_type": type(exc).__name__,
                    "error_message": str(exc),
                })
            repeat_results[network_id] = {
                "status": repeated.status.value,
                "score": repeated.score,
                "feasible": repeated.feasible,
                "repeatability": repeatability,
            }

        summary = {
            "study_id": study_id,
            "classification": "technical smoke only; not pilot data",
            "seed": seed,
            "run_count": len(records),
            "status_counts": dict(store.manifest.aggregate_counts),
            "verified_artifact_count": len(records) - len(artifact_integrity_failures),
            "resumable_success_or_partial_count": len(resumable_keys),
            "baseline_repeatability": repeat_results,
            "failures": failures,
            "repeatability_errors": repeatability_errors,
            "artifact_directory": str(layout.root),
        }
        summary_path = layout.root / "smoke_summary.json"
        summary_path.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False),
            encoding="utf-8",
        )
        print(json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False))
        return 1 if failures or repeatability_errors else 0
    except BaseException:
        store.mark_interrupted()
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--networks",
        nargs="+",
        choices=tuple(BENCHMARKS),
        default=("hanoi", "twoloop"),
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=ROOT / "artifacts" / "optimal_design_sensitivity",
    )
    parser.add_argument(
        "--study-id",
        default=f"smoke_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}",
    )
    args = parser.parse_args()
    return run_smoke(tuple(args.networks), args.output_root.resolve(), args.study_id)


if __name__ == "__main__":
    raise SystemExit(main())
