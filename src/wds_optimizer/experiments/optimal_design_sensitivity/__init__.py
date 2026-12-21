"""Private infrastructure for the Phase 3 optimal-design sensitivity study.

This package is intentionally separate from the public optimization API and
from fixed-design hydraulic OAT utilities.
"""

from .construction import (
    ConstraintMargin,
    build_scenario_problem,
    calculate_constraint_margins,
    generate_run_seeds,
)
from .runner import SingleRunResult, evaluate_fixed_design_once, run_sade_once
from .orchestration import NetworkStudySpec, StudyExecution, run_study_matrix
from .persistence import (
    ArtifactIntegrityError,
    ExistingRunError,
    StudyArtifactStore,
)
from .scenarios import PhysicalScenario, build_physical_scenarios
from .schema import (
    ARTIFACT_SCHEMA_NAME,
    ARTIFACT_SCHEMA_VERSION,
    ArtifactLayout,
    RunArtifactPaths,
    RunArtifactRecord,
    RunKey,
    RunStage,
    RunStatus,
    StudyManifest,
    StudyStatus,
    manifest_to_json,
    utc_now_iso,
)

__all__ = [
    "ARTIFACT_SCHEMA_NAME",
    "ARTIFACT_SCHEMA_VERSION",
    "ArtifactLayout",
    "ConstraintMargin",
    "RunArtifactPaths",
    "RunArtifactRecord",
    "RunKey",
    "RunStage",
    "RunStatus",
    "StudyManifest",
    "StudyArtifactStore",
    "ArtifactIntegrityError",
    "ExistingRunError",
    "PhysicalScenario",
    "build_physical_scenarios",
    "StudyStatus",
    "SingleRunResult",
    "NetworkStudySpec",
    "StudyExecution",
    "build_scenario_problem",
    "calculate_constraint_margins",
    "generate_run_seeds",
    "evaluate_fixed_design_once",
    "run_study_matrix",
    "manifest_to_json",
    "run_sade_once",
    "utc_now_iso",
]
