"""Compare paired SADE legacy and API-v2 migration benchmark JSON files."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

FIELDS = (
    "seed",
    "status",
    "cost",
    "feasible",
    "nfe",
    "n_sim",
    "nfe_to_best",
    "diameters_m",
    "convergence",
    "sade_diagnostics",
    "hydraulic_check",
)


def load(path: Path):
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("benchmark") != "sade-api-migration":
        raise ValueError(f"{path} is not a SADE migration benchmark file")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("legacy", type=Path)
    parser.add_argument("api_v2", type=Path)
    args = parser.parse_args()

    legacy = load(args.legacy)
    api_v2 = load(args.api_v2)
    for key in ("network", "experiment_seed", "runs",
                "population_size", "max_generations", "parameters",
                "constraints"):
        if legacy.get(key) != api_v2.get(key):
            raise SystemExit(
                f"Protocol mismatch for {key}: "
                f"{legacy.get(key)!r} != {api_v2.get(key)!r}"
            )

    left = legacy["records"]
    right = api_v2["records"]
    mismatches = []
    if len(left) != len(right):
        mismatches.append(
            f"record count: legacy={len(left)} API-v2={len(right)}"
        )
    for index, (old, new) in enumerate(zip(left, right), start=1):
        for field in FIELDS:
            if old.get(field) != new.get(field):
                mismatches.append(
                    f"run {index} field {field}: "
                    f"legacy={old.get(field)!r} API-v2={new.get(field)!r}"
                )

    print(f"Network: {legacy['network']}")
    print(f"Legacy commit: {legacy['commit']}")
    print(f"API-v2 commit: {api_v2['commit']}")
    print(f"Paired records: {len(left)} vs {len(right)}")
    print(f"Compared fields: {', '.join(FIELDS)}")
    if mismatches:
        print(f"Behavioral mismatches: {len(mismatches)}")
        for item in mismatches:
            print(f"- {item}")
        return 1

    print("Exact behavioral equivalence: PASS")
    print(
        "Runtime is intentionally excluded from exact equivalence; "
        "it is environment-sensitive."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
