"""Desktop-facing, versioned sensitivity plan contract.

This module is deliberately limited to catalogue discovery and plan preflight.
Batch execution and its job lifecycle are introduced separately in M11.4.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY, list_algorithms
from wds_optimizer.sensitivity.batch import PlanRow, validate_plan
from wds_optimizer.sensitivity.config import (
    build_sensitivity_parameters,
    normalize_param_name,
)

SENSITIVITY_CONTRACT_VERSION = 1
MAX_PLAN_ROWS = 100
MAX_VALUES_PER_ROW = 100
MAX_SELECTED_ALGORITHMS = 50
MAX_ROW_ID_CHARS = 64
MAX_PARAMETER_KEY_CHARS = 256
MAX_ALGORITHM_ID_CHARS = 128
MAX_CHOICE_VALUE_CHARS = 128


def _json_value(value: Any) -> Any:
    """Return a strict JSON-compatible metadata value."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Sensitivity metadata contains a non-finite number.")
        return value
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    raise ValueError(f"Unsupported sensitivity metadata type: {type(value).__name__}.")


def _catalogue_snapshot() -> tuple[dict[str, dict], list[dict], str]:
    """Build the current dynamic catalogue and a stable revision fingerprint."""
    catalogue = build_sensitivity_parameters()
    parameters: list[dict] = []
    for key in sorted(catalogue):
        raw = catalogue[key]
        item = {
            "key": key,
            "label": str(raw.get("label", key))[:256],
            "kind": raw.get("kind"),
            "algorithm": raw.get("algorithm"),
            "param_key": raw.get("param_key"),
            "default_values": _json_value(raw.get("default_values", [])),
        }
        for field in ("min", "max", "step", "unit", "choices"):
            if field in raw:
                item[field] = _json_value(raw[field])
        parameters.append(item)

    algorithms: list[dict] = []
    for algorithm_id in sorted(ALGORITHM_REGISTRY):
        entry = ALGORITHM_REGISTRY[algorithm_id]
        meta = entry.get("meta", {}) if isinstance(entry, dict) else {}
        algorithms.append({
            "id": algorithm_id,
            "display_name": str(meta.get("display_name", algorithm_id))[:160],
            "api_version": meta.get("api_version", 1),
        })

    revision_source = json.dumps(
        {"parameters": parameters, "algorithms": algorithms},
        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    revision = hashlib.sha256(revision_source).hexdigest()
    return catalogue, parameters, revision


def build_sensitivity_catalogue_payload() -> dict:
    """Return the authoritative dynamic catalogue and contract limits."""
    _catalogue, parameters, revision = _catalogue_snapshot()
    algorithms = []
    for algorithm_id in sorted(ALGORITHM_REGISTRY):
        entry = ALGORITHM_REGISTRY[algorithm_id]
        meta = entry.get("meta", {}) if isinstance(entry, dict) else {}
        algorithms.append({
            "id": algorithm_id,
            "display_name": str(meta.get("display_name", algorithm_id))[:160],
            "api_version": meta.get("api_version", 1),
        })
    return {
        "contract_version": SENSITIVITY_CONTRACT_VERSION,
        "catalogue_revision": revision,
        "algorithms": algorithms,
        "parameters": parameters,
        "limits": {
            "max_plan_rows": MAX_PLAN_ROWS,
            "max_values_per_row": MAX_VALUES_PER_ROW,
            "max_selected_algorithms": MAX_SELECTED_ALGORITHMS,
            "runs_per_point": {"min": 1, "max": 50},
            "experiment_seed": {"min": 0, "max": 2**31 - 1},
        },
    }


def _is_exact_choice(value: Any, choices: list) -> bool:
    return any(type(value) is type(option) and value == option for option in choices)


def _validate_value(parameter: str, info: dict, value: Any) -> Any:
    kind = info.get("kind")
    if kind == "int":
        if type(value) is not int:
            raise ValueError(f"{parameter}: each value must be an integer.")
        normalized: Any = value
    elif kind == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{parameter}: each value must be a number.")
        normalized = float(value)
        if not math.isfinite(normalized):
            raise ValueError(f"{parameter}: values must be finite numbers.")
    elif kind == "bool":
        if type(value) is not bool:
            raise ValueError(f"{parameter}: each value must be true or false.")
        normalized = value
    elif kind == "choice":
        choices = list(info.get("choices", []))
        if not _is_exact_choice(value, choices):
            raise ValueError(f"{parameter}: value {value!r} is not a declared choice.")
        normalized = value
    elif kind == "str":
        if not isinstance(value, str) or len(value) > MAX_CHOICE_VALUE_CHARS:
            raise ValueError(
                f"{parameter}: each value must be a string of at most "
                f"{MAX_CHOICE_VALUE_CHARS} characters."
            )
        choices = info.get("choices")
        if choices and not _is_exact_choice(value, list(choices)):
            raise ValueError(f"{parameter}: value {value!r} is not a declared choice.")
        normalized = value
    else:
        raise ValueError(f"{parameter}: unsupported parameter type {kind!r}.")

    minimum = info.get("min")
    maximum = info.get("max")
    if minimum is not None and normalized < minimum:
        raise ValueError(f"{parameter}: value {normalized!r} is below minimum {minimum!r}.")
    if maximum is not None and normalized > maximum:
        raise ValueError(f"{parameter}: value {normalized!r} exceeds maximum {maximum!r}.")
    return normalized


def validate_sensitivity_plan_payload(payload: dict) -> dict:
    """Validate an untrusted JSON plan against the current Python catalogue."""
    if type(payload.get("contract_version")) is not int or payload["contract_version"] != SENSITIVITY_CONTRACT_VERSION:
        raise ValueError(
            f"Unsupported sensitivity contract version: {payload.get('contract_version')!r}."
        )

    catalogue, _parameters, current_revision = _catalogue_snapshot()
    supplied_revision = payload.get("catalogue_revision")
    if supplied_revision != current_revision:
        raise ValueError(
            "The sensitivity parameter catalogue has changed. Refresh it and validate the plan again."
        )

    selected = payload.get("selected_algorithms")
    if (
        not isinstance(selected, list) or not selected
        or len(selected) > MAX_SELECTED_ALGORITHMS
        or any(
            not isinstance(item, str) or not item
            or len(item) > MAX_ALGORITHM_ID_CHARS for item in selected
        )
    ):
        raise ValueError("selected_algorithms must contain 1–50 valid algorithm IDs.")
    if len(set(selected)) != len(selected):
        raise ValueError("selected_algorithms must not contain duplicates.")
    valid_algorithms = set(list_algorithms())
    unknown_algorithms = [item for item in selected if item not in valid_algorithms]
    if unknown_algorithms:
        raise ValueError(
            "Unknown or unavailable algorithm ID(s): "
            + ", ".join(unknown_algorithms[:8])
        )

    rows = payload.get("rows")
    if not isinstance(rows, list) or not rows or len(rows) > MAX_PLAN_ROWS:
        raise ValueError(f"rows must contain 1–{MAX_PLAN_ROWS} plan rows.")

    n_runs = payload.get("n_runs")
    if type(n_runs) is not int or not 1 <= n_runs <= 50:
        raise ValueError("n_runs must be an integer between 1 and 50.")
    seed = payload.get("experiment_seed")
    if type(seed) is not int or not 0 <= seed <= 2**31 - 1:
        raise ValueError(f"experiment_seed must be an integer between 0 and {2**31 - 1}.")

    row_ids: set[str] = set()
    seen_params: set[str] = set()
    plan_rows: list[PlanRow] = []
    total_points = 0
    estimated_runs = 0

    for index, raw in enumerate(rows):
        if not isinstance(raw, dict):
            raise ValueError(f"rows[{index}] must be an object.")
        row_id = raw.get("row_id")
        if (
            not isinstance(row_id, str) or not row_id.strip()
            or len(row_id) > MAX_ROW_ID_CHARS
            or any(ord(char) < 32 for char in row_id)
        ):
            raise ValueError(f"rows[{index}].row_id must be a non-empty stable string of at most {MAX_ROW_ID_CHARS} characters.")
        if row_id in row_ids:
            raise ValueError(f"Duplicate sensitivity row_id: {row_id!r}.")
        row_ids.add(row_id)

        parameter = raw.get("parameter")
        algorithm = raw.get("algorithm")
        values = raw.get("values")
        enabled = raw.get("enabled")
        if not isinstance(parameter, str) or not parameter or len(parameter) > MAX_PARAMETER_KEY_CHARS:
            raise ValueError(f"rows[{index}].parameter must be a valid parameter key.")
        if not isinstance(algorithm, str) or not algorithm or len(algorithm) > MAX_ALGORITHM_ID_CHARS:
            raise ValueError(f"rows[{index}].algorithm must be a valid algorithm ID.")
        if type(enabled) is not bool:
            raise ValueError(f"rows[{index}].enabled must be a Boolean.")
        if not isinstance(values, list) or len(values) > MAX_VALUES_PER_ROW:
            raise ValueError(
                f"rows[{index}].values must be an array of at most "
                f"{MAX_VALUES_PER_ROW} values."
            )

        canonical = normalize_param_name(parameter)
        if canonical not in catalogue:
            raise ValueError(f"Unknown sensitivity parameter {parameter!r}.")
        if canonical in seen_params:
            raise ValueError(f"Parameter {canonical!r} appears more than once in the plan.")
        seen_params.add(canonical)
        if not enabled:
            continue
        if algorithm not in selected:
            raise ValueError(
                f"Enabled row {row_id!r} uses {algorithm!r}, which is not selected."
            )
        info = catalogue[canonical]
        owner = info.get("algorithm")
        if owner is not None and owner != algorithm:
            raise ValueError(
                f"Parameter {canonical!r} belongs to {owner!r}, not {algorithm!r}."
            )
        if not values:
            raise ValueError(f"Enabled row {row_id!r} must contain at least one value.")

        normalized_values = [
            _validate_value(canonical, info, value) for value in values
        ]
        total_points += len(normalized_values)
        if canonical == "n_runs":
            estimated_runs += sum(normalized_values)
        else:
            estimated_runs += len(normalized_values) * n_runs
        plan_rows.append(PlanRow(
            param=canonical,
            algorithm=algorithm,
            values=normalized_values,
            enabled=True,
        ))

    if not plan_rows:
        raise ValueError("The sensitivity plan has no enabled rows.")

    try:
        validate_plan(plan_rows)
    except ValueError as exc:
        raise ValueError(str(exc)) from exc

    return {
        "contract_version": SENSITIVITY_CONTRACT_VERSION,
        "catalogue_revision": current_revision,
        "selected_algorithms": selected,
        "enabled_row_count": len(plan_rows),
        "total_points": total_points,
        "n_runs": n_runs,
        "experiment_seed": seed,
        "estimated_optimizer_runs": estimated_runs,
        "plan_rows": [
            {
                "row_id": raw["row_id"],
                "parameter": row.param,
                "algorithm": row.algorithm,
                "values": list(row.values),
            }
            for raw, row in zip(
                (item for item in rows if item.get("enabled") is True),
                plan_rows,
            )
        ],
        "validated": True,
    }
