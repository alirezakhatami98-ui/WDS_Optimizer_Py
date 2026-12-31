"""What the Host itself evaluated during one API v2 run.

API v2 algorithms choose how many convergence rows to report, in what order,
and which incumbent each row shows. The values in a row (cost, violation,
feasibility) are not theirs to choose: per the contract they describe one
evaluated candidate, so they must match an evaluation the Host returned.
"""
from __future__ import annotations

import math

import numpy as np

# Wide enough for a history kept in float32 arrays.
REL_TOL = 1e-6
ABS_TOL = 1e-9


class HostRecord:
    """Searchable store of Host evaluations.

    Rows are kept in a few blocks sorted by cost, merged as they grow, so
    adding and searching stay cheap however often progress is reported.
    """

    def __init__(self) -> None:
        self._pending: list[tuple[float, float, bool]] = []
        self._blocks: list[np.ndarray] = []  # columns: cost, violation, feasible

    def add(self, cost: float, violation: float, feasible: bool) -> None:
        self._pending.append((float(cost), float(violation), bool(feasible)))

    def _flush(self) -> None:
        if not self._pending:
            return
        block = np.array(self._pending, dtype=float)
        self._pending = []
        while self._blocks and len(self._blocks[-1]) <= 2 * len(block):
            block = np.concatenate((self._blocks.pop(), block))
        block = block[np.argsort(block[:, 0], kind="stable")]
        self._blocks.append(block)

    def supports(self, cost=None, violation=None, feasible=None) -> bool:
        """Whether one Host evaluation has all the supplied values.

        ``None`` means "not claimed". An infinite cost with no claim of
        feasibility means "no incumbent yet" and is always allowed.
        """
        if cost is not None:
            cost = float(cost)
            if cost == math.inf and not feasible:
                return True  # built-ins use this before the first design
        if violation is not None:
            violation = float(violation)
        flag = None if feasible is None else float(bool(feasible))
        self._flush()
        return any(self._in_block(block, cost, violation, flag)
                   for block in self._blocks)

    @staticmethod
    def _in_block(block, cost, violation, flag) -> bool:
        if cost is not None:
            if math.isfinite(cost):
                slack = max(ABS_TOL, REL_TOL * abs(cost)) * 2
                low = np.searchsorted(block[:, 0], cost - slack, "left")
                high = np.searchsorted(block[:, 0], cost + slack, "right")
            else:
                low = np.searchsorted(block[:, 0], cost, "left")
                high = np.searchsorted(block[:, 0], cost, "right")
            block = block[low:high]
        match = np.ones(len(block), dtype=bool)
        if flag is not None:
            match &= block[:, 2] == flag
        for claimed, column in ((cost, 0), (violation, 1)):
            if claimed is not None:
                match &= _close(block[:, column], claimed)
        return bool(match.any())

    def _supports_costs(self, values: np.ndarray) -> bool:
        """Whether every value is +inf or the cost of some evaluation."""
        self._flush()
        found = values == math.inf
        for block in self._blocks:
            costs = block[:, 0]
            position = np.searchsorted(costs, values)
            for offset in (-2, -1, 0, 1):
                near = costs[np.clip(position + offset, 0, len(costs) - 1)]
                found |= _close(near, values)
        return bool(found.all())

    def first_unsupported_row(self, history) -> int | None:
        rows = zip(history.best_cost, history.best_violation,
                   history.best_feasible)
        previous = None
        for index, row in enumerate(rows):
            if row != previous and not self.supports(*row):
                return index
            previous = row
        return None

    def filter_progress(self, metrics: dict, nfe: int) -> dict:
        """Drop live values the Host cannot back; ``nfe`` is always its own."""
        result = dict(metrics)
        if "nfe" in result:
            result["nfe"] = int(nfe)
        keys = ("best_cost", "best_violation", "feasible")
        claim = [result.get(key) for key in keys]
        if any(value is not None for value in claim):
            try:
                backed = self.supports(*claim)
            except (TypeError, ValueError, OverflowError):
                backed = False
            if not backed:
                for key in (*keys, "convergence"):
                    result.pop(key, None)
        if "convergence" in result:
            try:
                backed = self._supports_costs(
                    np.asarray(result["convergence"], dtype=float).ravel())
            except (TypeError, ValueError, OverflowError):
                backed = False
            if not backed:
                result.pop("convergence")
        return result


def _close(actual: np.ndarray, claimed) -> np.ndarray:
    """Element-wise ``math.isclose`` with the record's tolerances."""
    with np.errstate(invalid="ignore"):
        slack = np.maximum(ABS_TOL, REL_TOL * np.maximum(
            np.abs(actual), np.abs(claimed)))
        near = np.abs(actual - claimed) <= slack
    finite = np.isfinite(actual) & np.isfinite(claimed)
    return (actual == claimed) | (finite & near)
