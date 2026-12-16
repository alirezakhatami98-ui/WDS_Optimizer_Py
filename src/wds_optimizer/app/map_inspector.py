"""Pure read-only view-model construction for selected network elements."""

from __future__ import annotations

import math

from wds_optimizer.app.network_map import validate_map_selection
from wds_optimizer.hydraulics.units import diameter_to_display


_LENGTH_TO_M = {"m": 1.0, "ft": 0.3048}


def _finite(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _number(value, digits=3):
    number = _finite(value)
    return f"{number:,.{digits}f}" if number is not None else "Not available"


def _length(value, units, digits=3):
    unit = (units or {}).get("LengthUnit", "m")
    number = _finite(value)
    if number is None:
        return "Not available"
    converted = number / _LENGTH_TO_M.get(unit, 1.0)
    return f"{converted:,.{digits}f} {unit}"


def _pattern_name(timeseries):
    if timeseries is None:
        return "None"
    name = getattr(timeseries, "pattern_name", None)
    if name:
        return str(name)
    pattern = getattr(timeseries, "pattern", None)
    if pattern is not None:
        return str(getattr(pattern, "name", None) or "Configured")
    return "Not available"


def _section(title, fields):
    return {"title": title, "fields": fields}


def _field(label, value):
    return {"label": label, "value": str(value)}


def _run_value(values, name, unit, digits=3):
    if values is None or name not in values:
        return "Not available"
    rendered = _number(values[name], digits)
    return f"{rendered} {unit}" if rendered != "Not available" else rendered


def build_element_inspector(
    wn,
    identity,
    *,
    units=None,
    pressures=None,
    velocities=None,
    diameters=None,
    fixed_pipe_names=None,
    pmin=None,
    pmax=None,
    run_label=None,
):
    """Build a display-ready inspector model for one currently visible entity.

    Result mappings must already be keyed by semantic element name and use
    the network's display units. No hydraulic simulation or model mutation
    occurs here. Invalid or stale identities return None.
    """
    normalized = validate_map_selection(identity, wn)
    if normalized is None:
        return None

    kind, name = normalized
    units = units or {}
    pressure_unit = units.get("PressureUnit", "m")
    velocity_unit = units.get("VelocityUnit", "m/s")
    diameter_unit = units.get("DiameterUnit", "mm")
    model_fields = []

    def add(label, value):
        model_fields.append(_field(label, value))

    if kind == "node":
        node = wn.get_node(name)
        node_type = type(node).__name__
        add("Element type", node_type)
        x, y = node.coordinates
        length_unit = units.get("LengthUnit", "m")
        add("Model-space coordinates", f"({_number(x)}, {_number(y)}) {length_unit}")

        if name in wn.junction_name_list:
            add("Elevation", _length(getattr(node, "elevation", None), units))
            demands = list(getattr(node, "demand_timeseries_list", []) or [])
            if len(demands) == 1:
                demand_value = _number(getattr(demands[0], "base_value", None), 6)
                add("Base demand", f"{demand_value} m³/s" if demand_value != "Not available" else demand_value)
            elif len(demands) > 1:
                add("Base demand", f"Multiple demand categories ({len(demands)})")
            else:
                add("Base demand", "Not available")
            pressure = _run_value(pressures, name, pressure_unit)
            run_fields = [_field("Simulated pressure", pressure)]
            if pressure != "Not available":
                p_value = _finite(pressures[name])
                below = pmin is not None and p_value < pmin
                above = pmax is not None and p_value > pmax
                if below:
                    status = "Below Pmin"
                elif above:
                    status = "Above Pmax"
                elif pmin is not None or pmax is not None:
                    status = "Within enabled pressure limits"
                else:
                    status = "No pressure limits enabled"
                run_fields.append(_field("Pressure constraint status", status))
            else:
                run_fields.append(_field("Pressure constraint status", "Not available"))
            return {
                "kind": kind, "name": name, "title": f"Junction · {name}",
                "sections": [
                    _section("Model attributes", model_fields),
                    _section(run_label or "Selected run", run_fields),
                ],
            }

        if name in wn.reservoir_name_list:
            add("Base head", _length(getattr(node, "base_head", None), units))
            add("Head pattern", _pattern_name(getattr(node, "head_timeseries", None)))
            return {
                "kind": kind, "name": name, "title": f"Reservoir · {name}",
                "sections": [_section("Model attributes", model_fields)],
            }

        if name in wn.tank_name_list:
            for label, attr in (
                ("Elevation", "elevation"),
                ("Initial level", "init_level"),
                ("Minimum level", "min_level"),
                ("Maximum level", "max_level"),
            ):
                add(label, _length(getattr(node, attr, None), units))
            tank_diameter = getattr(node, "diameter", None)
            add(
                "Diameter",
                f"{_number(diameter_to_display(tank_diameter, units))} {diameter_unit}"
                if _finite(tank_diameter) is not None else "Not available",
            )
            min_volume = _number(getattr(node, "min_vol", None))
            add("Minimum volume", f"{min_volume} m³" if min_volume != "Not available" else min_volume)
            return {
                "kind": kind, "name": name, "title": f"Tank · {name}",
                "sections": [_section("Model attributes", model_fields)],
            }

    else:
        link = wn.get_link(name)
        add("Element type", type(link).__name__)
        add("Start node", getattr(link, "start_node_name", "Not available"))
        add("End node", getattr(link, "end_node_name", "Not available"))
        add("Length", _length(getattr(link, "length", None), units))
        model_diameter = getattr(link, "diameter", None)
        add(
            "Configured diameter",
            f"{_number(diameter_to_display(model_diameter, units))} {diameter_unit}"
            if _finite(model_diameter) is not None else "Not available",
        )
        add("Roughness", _number(getattr(link, "roughness", None), 6))
        add("Minor-loss coefficient", _number(getattr(link, "minor_loss", None), 6))
        status = getattr(link, "initial_status", None)
        add("Initial status", getattr(status, "name", status) if status is not None else "Not available")
        design_status = (
            "Not available (no optimization snapshot)"
            if fixed_pipe_names is None
            else ("Fixed" if name in set(fixed_pipe_names) else "Variable")
        )
        add("Design status", design_status)

        run_fields = [
            _field("Simulated velocity", _run_value(velocities, name, velocity_unit)),
            _field("Optimized solution diameter", _run_value(diameters, name, diameter_unit)),
        ]
        return {
            "kind": kind, "name": name, "title": f"Pipe · {name}",
            "sections": [
                _section("Model attributes", model_fields),
                _section(run_label or "Selected run", run_fields),
            ],
        }

    return None
