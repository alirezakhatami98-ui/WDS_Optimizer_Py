"""Read coordinate-record provenance from an EPANET INP file."""

from __future__ import annotations

import math
from pathlib import Path


def read_inp_coordinate_names(inp_path: str | Path) -> frozenset[str]:
    """Return case-insensitive node IDs with complete finite [COORDINATES] rows.

    WNTR normalizes nodes without a coordinate row to (0, 0). This small
    provenance scan distinguishes that default from an explicit origin while
    leaving all network parsing and numeric model construction to WNTR.
    """
    path = Path(inp_path)
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except UnicodeDecodeError as exc:
        raise ValueError(
            f"Cannot read [COORDINATES] records in {path}: the INP file is not valid UTF-8."
        ) from exc

    section = None
    names: set[str] = set()
    for line_number, raw_line in enumerate(lines, start=1):
        content = raw_line.split(";", 1)[0].strip()
        if not content:
            continue
        if content.startswith("[") and content.endswith("]"):
            section = content[1:-1].strip().upper()
            continue
        if section != "COORDINATES":
            continue

        fields = content.split()
        node_name = fields[0]
        if len(fields) < 3:
            raise ValueError(
                f"Invalid [COORDINATES] record on line {line_number} for node "
                f"{node_name!r}: expected node ID, X, and Y."
            )
        try:
            x, y = float(fields[1]), float(fields[2])
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                f"Invalid [COORDINATES] record on line {line_number} for node "
                f"{node_name!r}: X and Y must be finite numbers."
            ) from exc
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError(
                f"Invalid [COORDINATES] record on line {line_number} for node "
                f"{node_name!r}: X and Y must be finite numbers."
            )
        names.add(node_name.casefold())

    return frozenset(names)
