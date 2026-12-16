"""Run or resume the predeclared 30-seed Phase 3 optimal-design main study.

This is the predeclared confirmatory main study. It uses all 30 frozen matched seeds.
It uses the frozen first 10 seeds from the 30-seed schedule and the approved
network-specific SADE budgets. Results are checkpointed after each complete
matched seed across both networks. If interrupted inside a seed, that seed is
re-run on resume; previously checkpointed seeds are integrity-verified.

Examples:
    python scripts/run_optimal_design_sensitivity_main.py
    python scripts/run_optimal_design_sensitivity_main.py --resume --study-id main_study_20261216T120000Z
    python scripts/run_optimal_design_sensitivity_main.py --resume --retry-failed --study-id pilot_20261216T120000Z
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import tempfile
import os
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import wntr

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from wds_optimizer.api import build_problem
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
from wds_optimizer.experiments.optimal_design_sensitivity.schema import (
    ArtifactLayout,
    RunKey,
    RunStage,
    RunStatus,
    StudyManifest,
    StudyStatus,
    json_safe,
)
from wds_optimizer.experiments.optimal_design_sensitivity.scenarios import (
    build_physical_scenarios,
)

MASTER_SEED = 42
TOTAL_SEEDS = 30
MAIN_STUDY_SEEDS = 30
PROTOCOL_VERSION = "phase3-optimal-design-main-v1"

BENCHMARKS = {
    "hanoi": {
        "inp": ROOT / "benchmarks" / "hanoi" / "hanoi.inp",
        "diameters": ROOT / "benchmarks" / "hanoi" / "D.txt",
        "cost": ROOT / "benchmarks" / "hanoi" / "Cost.txt",
        "diam_unit": "in",
        "reservoir_head_m": 100.0,
        "population_size": 200,
        "max_generations": 500,
    },
    "twoloop": {
        "inp": ROOT / "benchmarks" / "twoloop" / "twoloop.inp",
        "diameters": ROOT / "benchmarks" / "twoloop" / "D.txt",
        "cost": ROOT / "benchmarks" / "twoloop" / "Cost.txt",
        "diam_unit": "in",
        "reservoir_head_m": 210.0,
        "population_size": 100,
        "max_generations": 300,
    },
}
NETWORK_IDS = tuple(BENCHMARKS)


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


def _git_worktree_is_clean() -> bool:
    try:
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        return not status.strip()
    except Exception as exc:
        raise RuntimeError("Unable to verify Git worktree cleanliness.") from exc


def _constraints() -> dict[str, dict[str, Any]]:
    return {
        "Pmin": {"enabled": True, "value": 30.0},
        "Pmax": {"enabled": False, "value": 100.0},
        "Vmin": {"enabled": False, "value": 0.0},
        "Vmax": {"enabled": False, "value": 2.5},
    }


def _expected_keys(study_id: str, seeds: tuple[int, ...]) -> tuple[str, ...]:
    keys: list[str] = []
    scenario_ids = (
        "demand_low",
        "demand_high",
        "roughness_low",
        "roughness_high",
        "reservoir_head_low",
        "reservoir_head_high",
    )
    for network_id in NETWORK_IDS:
        for seed in seeds:
            keys.append(RunKey(
                study_id, network_id, RunStage.BASELINE_OPTIMIZATION,
                "baseline", seed,
            ).value)
            keys.append(RunKey(
                study_id, network_id, RunStage.FIXED_DESIGN,
                "baseline", seed,
            ).value)
            for scenario_id in scenario_ids:
                keys.append(RunKey(
                    study_id, network_id, RunStage.FIXED_DESIGN,
                    scenario_id, seed,
                ).value)
            for scenario_id in scenario_ids:
                keys.append(RunKey(
                    study_id, network_id, RunStage.REOPTIMIZATION,
                    scenario_id, seed,
                ).value)
    return tuple(keys)


def _expected_keys_for_seed(study_id: str, seed: int) -> tuple[str, ...]:
    return tuple(
        value for value in _expected_keys(study_id, (seed,))
    )


def _scenario_metadata(network_id: str, scenarios: dict) -> list[dict[str, Any]]:
    output = [{
        "network_id": network_id,
        "scenario_id": "baseline",
        "family": "baseline",
        "target_ids": [],
        "effective_values": {
            "demand_multiplier": 1.0,
            "hazen_williams_C": 130.0,
            "reservoir_head_m": BENCHMARKS[network_id]["reservoir_head_m"],
        },
    }]
    for scenario in scenarios.values():
        output.append({
            "network_id": network_id,
            "scenario_id": scenario.scenario_id,
            **dict(scenario.metadata),
        })
    return output


def _build_study_inputs():
    constraints = _constraints()
    specs: dict[str, NetworkStudySpec] = {}
    scenario_rows: list[dict[str, Any]] = []
    input_hashes: dict[str, str] = {}
    element_ids: dict[str, dict[str, tuple[str, ...]]] = {}

    for network_id, config in BENCHMARKS.items():
        for field in ("inp", "diameters", "cost"):
            path = config[field]
            if not path.is_file():
                raise FileNotFoundError(f"Required benchmark input is missing: {path}")
            input_hashes[f"{network_id}.{field}"] = _sha256(path)

        baseline_problem, _units, baseline_network = build_problem(
            inp_path=config["inp"],
            d_path=config["diameters"],
            cost_path=config["cost"],
            diam_unit=config["diam_unit"],
            constraints=constraints,
        )
        physical_scenarios = build_physical_scenarios(
            baseline_network, network_id
        )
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
        scenario_rows.extend(
            _scenario_metadata(network_id, physical_scenarios)
        )
        element_ids[network_id] = {
            "junction_ids": tuple(str(x) for x in baseline_problem["junction_names"]),
            "pipe_ids": tuple(str(x) for x in baseline_problem["pipe_names"]),
        }

    return specs, scenario_rows, input_hashes, element_ids


def _configuration() -> dict[str, Any]:
    return {
        "study_kind": "predeclared_30_seed_main_confirmatory",
        "protocol_version": PROTOCOL_VERSION,
        "optimizer": "SADE",
        "backend": "fast_epanet_strict",
        "constraint_policy": "deb_prefers",
        "constraints_si": _constraints(),
        "master_seed": MASTER_SEED,
        "total_seed_schedule_count": TOTAL_SEEDS,
        "main_study_seed_count": MAIN_STUDY_SEEDS,
        "seed_schedule": (
            "generate_run_seeds(master_seed=42,count=30); use first 10 "
            "in the returned sorted unique sequence"
        ),
        "network_configuration": {
            name: {
                "population_size": BENCHMARKS[name]["population_size"],
                "max_generations": BENCHMARKS[name]["max_generations"],
                "sade": asdict(SADEConfig()),
            }
            for name in NETWORK_IDS
        },
        "restart_enabled": False,
        "parallel_enabled": False,
        "scenario_matrix": (
            "baseline plus demand 0.90/1.10, Hazen-Williams C 117/143, "
            "reservoir head network-specific lower/upper levels"
        ),
        "stage_graph": {
            "stage_a": "one baseline optimization per network and seed",
            "stage_b": "fixed Stage A design on baseline and six physical scenarios; baseline aliases Stage A",
            "stage_c": "six independent scenario re-optimizations per network and seed",
        },
        "progress_capture": (
            "every generation for Stage A/C; initial population feasibility "
            "is generation 0; otherwise first feasible generation is exact"
        ),
        "checkpoint_policy": (
            "persist complete two-network matched-seed matrix after each seed; "
            "if interrupted mid-seed, rerun that seed on resume"
        ),
        "main_study_interpretation": (
            "confirmatory 30-seed matched study; inferential analysis is "
            "performed only after all 840 logical run artifacts verify"
        ),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "numpy": np.__version__,
        "wntr": getattr(wntr, "__version__", "unknown"),
        "epanet_engine": "strict Fast EPANET solver; WNTR used only for startup parity validation",
        "epanet_toolkit_version": "not exposed by the current Fast Solver public metadata",
    }


def _make_manifest(
    study_id: str,
    run_seeds: tuple[int, ...],
    scenario_rows: list[dict[str, Any]],
    input_hashes: dict[str, str],
    config: dict[str, Any],
    commit: str | None,
) -> StudyManifest:
    return StudyManifest(
        study_id=study_id,
        created_at_utc=datetime.now(timezone.utc).isoformat(),
        protocol_version=PROTOCOL_VERSION,
        master_seed=MASTER_SEED,
        run_seeds=run_seeds,
        main_study_seed_count=MAIN_STUDY_SEEDS,
        network_ids=NETWORK_IDS,
        scenarios=tuple(scenario_rows),
        configuration=config,
        input_sha256=input_hashes,
        repository_commit=commit,
        status=StudyStatus.PLANNED,
        expected_run_keys=_expected_keys(study_id, run_seeds[:MAIN_STUDY_SEEDS]),
    )


def _validate_resume(
    store: StudyArtifactStore,
    manifest: StudyManifest,
) -> None:
    existing = store.manifest
    if existing.protocol_version != manifest.protocol_version:
        raise RuntimeError("Resume refused: protocol_version differs from the saved study.")
    if existing.run_seeds != manifest.run_seeds:
        raise RuntimeError("Resume refused: frozen seed schedule differs.")
    if existing.expected_run_keys != manifest.expected_run_keys:
        raise RuntimeError("Resume refused: expected run-key matrix differs.")
    if dict(existing.input_sha256) != dict(manifest.input_sha256):
        raise RuntimeError("Resume refused: one or more benchmark input files changed.")
    if json.dumps(json_safe(existing.configuration), sort_keys=True) != json.dumps(
        json_safe(manifest.configuration), sort_keys=True
    ):
        raise RuntimeError("Resume refused: software/configuration identity differs.")
    if existing.repository_commit != manifest.repository_commit:
        raise RuntimeError(
            "Resume refused: repository commit differs from the commit recorded "
            "at study creation. Restore that commit before resuming."
        )


def _seed_checkpoint_state(
    store: StudyArtifactStore,
    seed: int,
) -> tuple[bool, bool]:
    """Return (fully_checkpointed, has_failed_run) for both networks."""
    values = _expected_keys_for_seed(store.manifest.study_id, seed)
    if not all(value in store.manifest.runs for value in values):
        return False, False

    has_failed = False
    for value in values:
        key = RunKey(
            store.manifest.study_id,
            value.split("/")[1],
            RunStage(value.split("/")[2]),
            value.split("/")[3],
            seed,
        )
        record = store.manifest.runs[value]
        if not store.verify_run(key):
            return False, has_failed
        if record.status in {RunStatus.PLANNED, RunStatus.RUNNING, RunStatus.CANCELLED}:
            return False, has_failed
        if record.status is RunStatus.FAILED:
            has_failed = True
        if record.status is RunStatus.NOT_STARTED:
            metadata = json.loads(
                (store.layout.root / record.metadata_path).read_text(encoding="utf-8")
            )
            reason = metadata.get("diagnostics", {}).get("not_started_reason", "")
            if "cancelled" in str(reason):
                return False, has_failed
    return True, has_failed


def _progress_factory(progress_by_key: dict[str, dict[str, Any]]):
    def factory(key: RunKey):
        record = {
            "first_feasible_generation": None,
            "progress_callback_events": 0,
            "last_generation": None,
            "last_best_cost": None,
            "last_feasible": None,
            "last_cv": None,
            "last_nfe": None,
        }
        progress_by_key[key.value] = record

        def callback(event: dict[str, Any]) -> None:
            generation = int(event["Generation"])
            record["progress_callback_events"] += 1
            if record["first_feasible_generation"] is None:
                if bool(event.get("InitialFeasible", False)):
                    record["first_feasible_generation"] = 0
                    print(
                        f"[FIRST FEASIBLE] {key.network_id} "
                        f"{key.stage.value}/{key.scenario_id} seed={key.seed} "
                        "generation=0 (initial population)",
                        flush=True,
                    )
                elif bool(event.get("Feasible", False)):
                    record["first_feasible_generation"] = generation
                    print(
                        f"[FIRST FEASIBLE] {key.network_id} "
                        f"{key.stage.value}/{key.scenario_id} seed={key.seed} "
                        f"generation={generation}",
                        flush=True,
                    )
            record["last_generation"] = generation
            record["last_best_cost"] = float(event["BestCost"])
            record["last_feasible"] = bool(event["Feasible"])
            cv = event.get("Cv")
            record["last_cv"] = None if cv is None or not np.isfinite(cv) else float(cv)
            record["last_nfe"] = int(event["NFE"])
            if generation % 50 == 0:
                print(
                    f"[PROGRESS] {key.network_id} {key.stage.value}/"
                    f"{key.scenario_id} seed={key.seed} "
                    f"generation={generation}/{event['MaxGenerations']} "
                    f"feasible={event['Feasible']} "
                    f"best={event['BestCost']:.6g}",
                    flush=True,
                )

        return callback
    return factory


def _attach_progress(execution, progress_by_key: dict[str, dict[str, Any]]) -> None:
    for key, result in tuple(execution.runs.items()):
        progress = progress_by_key.get(key.value)
        if progress is None:
            continue
        execution.runs[key] = replace(
            result,
            diagnostics={
                **dict(result.diagnostics),
                "main_study_progress": dict(progress),
            },
        )


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(
        json_safe(payload),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        indent=2,
    ).encode("utf-8")
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _build_summary(store: StudyArtifactStore) -> dict[str, Any]:
    status_counts: dict[str, int] = {}
    run_rows: list[dict[str, Any]] = []
    for value, record in sorted(store.manifest.runs.items()):
        status_counts[record.status.value] = status_counts.get(record.status.value, 0) + 1
        if record.metadata_path is None:
            continue
        path = store.layout.root / record.metadata_path
        if not path.is_file():
            continue
        metadata = json.loads(path.read_text(encoding="utf-8"))
        diagnostics = metadata.get("diagnostics", {})
        progress = diagnostics.get("main_study_progress", {})
        run_rows.append({
            "run_key": value,
            "network_id": metadata.get("network_id"),
            "stage": metadata.get("stage"),
            "scenario_id": metadata.get("scenario_id"),
            "seed": metadata.get("seed"),
            "status": metadata.get("status"),
            "feasible": metadata.get("feasible"),
            "score": metadata.get("score"),
            "execution_time_seconds": metadata.get("execution_time_seconds"),
            "nfe": diagnostics.get("nfe"),
            "n_sim": diagnostics.get("n_sim"),
            "nfe_to_best": diagnostics.get("nfe_to_best"),
            "first_feasible_generation": progress.get("first_feasible_generation"),
            "last_generation": progress.get("last_generation"),
            "last_best_cost": progress.get("last_best_cost"),
            "last_feasible": progress.get("last_feasible"),
            "last_cv": progress.get("last_cv"),
            "progress_callback_events": progress.get("progress_callback_events"),
            "error": metadata.get("error"),
        })

    checkpointed_seeds = []
    for seed in store.manifest.run_seeds[:MAIN_STUDY_SEEDS]:
        complete, _failed = _seed_checkpoint_state(store, seed)
        if complete:
            checkpointed_seeds.append(seed)

    return {
        "study_id": store.manifest.study_id,
        "classification": "30-seed confirmatory main study",
        "protocol_version": store.manifest.protocol_version,
        "master_seed": store.manifest.master_seed,
        "main_study_seeds": list(store.manifest.run_seeds[:MAIN_STUDY_SEEDS]),
        "checkpointed_seed_count": len(checkpointed_seeds),
        "checkpointed_seeds": checkpointed_seeds,
        "expected_logical_run_count": len(store.manifest.expected_run_keys),
        "persisted_logical_run_count": len(store.manifest.runs),
        "status_counts": status_counts,
        "run_count_by_stage": {
            stage.value: sum(1 for row in run_rows if row["stage"] == stage.value)
            for stage in RunStage
        },
        "runs": run_rows,
        "study_status": store.manifest.status.value,
        "artifact_directory": str(store.layout.root),
    }


def run_main_study(
    *,
    output_root: Path,
    study_id: str,
    resume: bool,
    retry_failed: bool,
) -> int:
    run_seeds = tuple(generate_run_seeds(MASTER_SEED, TOTAL_SEEDS))
    main_seeds = run_seeds[:MAIN_STUDY_SEEDS]
    specs, scenario_rows, input_hashes, element_ids = _build_study_inputs()
    config = _configuration()
    commit = _git_commit()
    if not commit:
        raise RuntimeError("Unable to identify the current Git commit; refusing an untracked pilot.")
    if not _git_worktree_is_clean():
        raise RuntimeError(
            "Git worktree is not clean. Commit or stash all source changes before "
            "starting/resuming the pilot so the recorded commit identifies the code."
        )

    manifest = _make_manifest(
        study_id, run_seeds, scenario_rows, input_hashes, config, commit
    )
    layout = ArtifactLayout(output_root / study_id, study_id)

    if resume:
        store = StudyArtifactStore.open(layout)
        _validate_resume(store, manifest)
    else:
        if layout.manifest_path.exists():
            raise FileExistsError(
                f"Study already exists: {layout.manifest_path}. Use --resume with its study ID."
            )
        store = StudyArtifactStore.create(layout, manifest)

    print(f"Study: {study_id}")
    print(f"Commit: {commit}")
    print(f"Seeds: {main_seeds}")
    print("Budget: 420 SADE runs + 360 additional Stage B fixed-design evaluations")
    print("Checkpointing: after each complete matched seed across both networks")
    print(f"Artifacts: {layout.root}", flush=True)

    store.set_study_status(StudyStatus.RUNNING)
    for seed_index, seed in enumerate(main_seeds, start=1):
        checkpointed, has_failed = _seed_checkpoint_state(store, seed)
        if checkpointed and not (retry_failed and has_failed):
            print(
                f"[SKIP] seed {seed} already checkpointed "
                f"({seed_index}/{MAIN_STUDY_SEEDS})",
                flush=True,
            )
            continue

        retry_existing = bool(resume and (not checkpointed or (retry_failed and has_failed)))
        print(
            f"[SEED START] {seed} ({seed_index}/{MAIN_STUDY_SEEDS}) "
            f"retry_existing={retry_existing}",
            flush=True,
        )
        progress_by_key: dict[str, dict[str, Any]] = {}
        try:
            execution = run_study_matrix(
                study_id,
                specs,
                (seed,),
                progress_callback_factory=_progress_factory(progress_by_key),
            )
            _attach_progress(execution, progress_by_key)
            store.save_execution(
                execution,
                element_ids_by_network=element_ids,
                retry_invalid=retry_existing,
            )
        except KeyboardInterrupt:
            store.mark_interrupted()
            _atomic_json(layout.root / "main_study_summary.json", _build_summary(store))
            print(
                "\n[INTERRUPTED] Current seed was not checkpointed and will be "
                "re-run in full on resume. Earlier seed checkpoints are preserved.",
                flush=True,
            )
            return 130
        except Exception:
            store.mark_interrupted()
            _atomic_json(layout.root / "main_study_summary.json", _build_summary(store))
            raise

        _atomic_json(layout.root / "main_study_summary.json", _build_summary(store))
        print(
            f"[SEED CHECKPOINTED] {seed} "
            f"({seed_index}/{MAIN_STUDY_SEEDS})",
            flush=True,
        )

    all_expected = set(store.manifest.expected_run_keys)
    if all_expected.issubset(store.manifest.runs):
        store.set_study_status(StudyStatus.COMPLETED)
        summary = _build_summary(store)
        _atomic_json(layout.root / "main_study_summary.json", summary)
        print(json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False))
        return 0

    store.mark_interrupted()
    summary = _build_summary(store)
    _atomic_json(layout.root / "main_study_summary.json", summary)
    print(json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False))
    return 2


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-root",
        type=Path,
        default=ROOT / "artifacts" / "optimal_design_sensitivity",
    )
    parser.add_argument("--study-id", help="Existing study ID for --resume; otherwise a new ID is generated.")
    parser.add_argument(
        "--plan-only",
        action="store_true",
        help="Validate benchmark inputs/scenario adapters and print the frozen run plan without creating artifacts or running SADE.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume an existing study directory after verifying its frozen identity.",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="On resume, explicitly create new attempts for failed runs.",
    )
    args = parser.parse_args()
    if args.plan_only and (args.resume or args.retry_failed):
        parser.error("--plan-only cannot be combined with --resume or --retry-failed.")
    if args.retry_failed and not args.resume:
        parser.error("--retry-failed requires --resume.")
    if args.resume and not args.study_id:
        parser.error("--resume requires the exact saved --study-id.")
    if args.plan_only:
        seeds = tuple(generate_run_seeds(MASTER_SEED, TOTAL_SEEDS))
        _specs, scenarios, input_hashes, _element_ids = _build_study_inputs()
        plan = {
            "classification": "plan only; no optimization runs started",
            "protocol_version": PROTOCOL_VERSION,
            "master_seed": MASTER_SEED,
            "all_30_seeds": list(seeds),
            "main_study_30_seeds": list(seeds[:MAIN_STUDY_SEEDS]),
            "networks": {
                name: {
                    "population_size": BENCHMARKS[name]["population_size"],
                    "max_generations": BENCHMARKS[name]["max_generations"],
                }
                for name in NETWORK_IDS
            },
            "scenario_count_including_baseline": 7,
            "expected_logical_run_count": 2 * 14 * MAIN_STUDY_SEEDS,
            "expected_sade_run_count": 2 * 7 * MAIN_STUDY_SEEDS,
            "expected_additional_stage_b_evaluations": 2 * 6 * MAIN_STUDY_SEEDS,
            "scenario_definitions": scenarios,
            "input_sha256": input_hashes,
            "configuration": _configuration(),
        }
        print(json.dumps(json_safe(plan), indent=2, ensure_ascii=False, allow_nan=False))
        return 0
    study_id = args.study_id or f"main_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    try:
        return run_main_study(
            output_root=args.output_root.resolve(),
            study_id=study_id,
            resume=args.resume,
            retry_failed=args.retry_failed,
        )
    except KeyboardInterrupt:
        print("\n[INTERRUPTED] No active seed checkpoint was written.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
