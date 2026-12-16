"""Analyze the completed 30-seed Phase 3 optimal-design main study."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from wds_optimizer.experiments.optimal_design_sensitivity.main_analysis import (
    ANALYSIS_SEED,
    BOOTSTRAP_RESAMPLES,
    analyze_main_study,
    write_main_analysis_outputs,
)
from wds_optimizer.experiments.optimal_design_sensitivity.schema import ArtifactLayout


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study-id", required=True, help="Exact completed main-study ID.")
    parser.add_argument(
        "--output-root", type=Path,
        default=ROOT / "artifacts" / "optimal_design_sensitivity",
    )
    parser.add_argument("--resamples", type=int, default=BOOTSTRAP_RESAMPLES)
    parser.add_argument("--analysis-seed", type=int, default=ANALYSIS_SEED)
    args = parser.parse_args()
    if args.resamples < 1:
        parser.error("--resamples must be positive.")
    layout = ArtifactLayout(args.output_root.resolve() / args.study_id, args.study_id)
    report = analyze_main_study(
        layout, resamples=args.resamples, analysis_seed=args.analysis_seed
    )
    output_dir = layout.root / "main_analysis"
    paths = write_main_analysis_outputs(report, output_dir)
    print(json.dumps({
        "study_id": args.study_id,
        "classification": report["classification"],
        "verified_run_count": report["verified_run_count"],
        "paired_comparison_count": len(report["paired_comparisons"]),
        "outputs": [str(path) for path in paths],
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
