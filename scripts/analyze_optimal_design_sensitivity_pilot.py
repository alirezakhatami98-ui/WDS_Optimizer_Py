"""Analyze a completed Phase 3 optimal-design sensitivity pilot.

Example:
    python scripts/analyze_optimal_design_sensitivity_pilot.py --study-id pilot_...
"""
from __future__ import annotations

import argparse
from pathlib import Path

from wds_optimizer.experiments.optimal_design_sensitivity.analysis import (
    analyze_study,
    write_analysis_outputs,
)
from wds_optimizer.experiments.optimal_design_sensitivity.schema import ArtifactLayout


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = ROOT / "artifacts" / "optimal_design_sensitivity"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study-id", required=True, help="Exact completed pilot study ID.")
    parser.add_argument("--output-dir", type=Path, help="Optional output directory; defaults to <study>/analysis.")
    parser.add_argument("--artifact-root", type=Path, default=DEFAULT_ROOT)
    args = parser.parse_args()

    layout = ArtifactLayout(args.artifact_root / args.study_id, args.study_id)
    report = analyze_study(layout)
    output_dir = args.output_dir or (layout.root / "analysis")
    paths = write_analysis_outputs(report, output_dir)

    print(f"Study: {report['study_id']}")
    print(f"Verified runs: {report['verified_run_count']}")
    print(f"Classification: {report['classification']}")
    print("Outputs:")
    for path in paths:
        print(f"  {path}")
    print("No optimizer or hydraulic solver was executed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
