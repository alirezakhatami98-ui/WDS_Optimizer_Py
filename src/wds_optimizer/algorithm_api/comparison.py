"""Pure comparison policies shared by Host and isolated API v2 workers."""
from __future__ import annotations

from .models import EvaluationResult

_FIXED_PENALTY = 1e9
_SUPPORTED_POLICIES = frozenset({
    "deb_prefers",
    "fixed_penalty_prefers",
    "simple_cost_only_prefers",
})


def validate_constraint_policy(policy: str) -> str:
    if not isinstance(policy, str):
        raise TypeError("constraint_policy must be a string.")
    if policy not in _SUPPORTED_POLICIES:
        raise ValueError(
            f"Unknown constraint policy {policy!r}. "
            f"Supported policies: {sorted(_SUPPORTED_POLICIES)}"
        )
    return policy


def prefers(
    result_a: EvaluationResult,
    result_b: EvaluationResult,
    policy: str,
) -> bool:
    """Return True when result_a is strictly preferred to result_b."""
    if not isinstance(result_a, EvaluationResult):
        raise TypeError("result_a must be an EvaluationResult.")
    if not isinstance(result_b, EvaluationResult):
        raise TypeError("result_b must be an EvaluationResult.")
    policy = validate_constraint_policy(policy)

    if policy == "deb_prefers":
        if result_a.feasible != result_b.feasible:
            return bool(result_a.feasible)
        if result_a.feasible:
            return result_a.cost < result_b.cost
        return result_a.violation < result_b.violation

    if policy == "fixed_penalty_prefers":
        effective_a = (
            result_a.cost if result_a.feasible
            else result_a.cost + _FIXED_PENALTY
        )
        effective_b = (
            result_b.cost if result_b.feasible
            else result_b.cost + _FIXED_PENALTY
        )
        return effective_a < effective_b

    return result_a.cost < result_b.cost
