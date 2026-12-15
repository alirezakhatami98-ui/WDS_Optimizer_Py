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
from .runner import SingleRunResult, run_sade_once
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
    "StudyStatus",
    "SingleRunResult",
    "build_scenario_problem",
    "calculate_constraint_margins",
    "generate_run_seeds",
    "manifest_to_json",
    "run_sade_once",
    "utc_now_iso",
]
