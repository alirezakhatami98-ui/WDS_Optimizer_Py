"""Versioned JSON payload construction for the browser-owned network map."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
import math

from wds_optimizer.hydraulics.units import diameter_to_display


SCHEMA_VERSION = 1
SUPPORTED_MODES = ("preview", "pressure", "velocity", "diameter")
_LENGTH_TO_M = {"m": 1.0, "ft": 0.3048}


def _finite_number(value):
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _measure(value, unit=None, converter=None):
    if value is None:
        return {"value": None, "unit": unit, "status": "missing"}
    try:
        number = float(converter(value) if converter else value)
    except (TypeError, ValueError, OverflowError):
        return {"value": None, "unit": unit, "status": "invalid"}
    if not math.isfinite(number):
        return {"value": None, "unit": unit, "status": "invalid"}
    return {"value": number, "unit": unit, "status": "available"}


def _display_length(value, units):
    unit = units["LengthUnit"]
    factor = _LENGTH_TO_M.get(unit)
    if factor is None:
        raise ValueError(f"Unsupported display length unit: {unit!r}")
    return _measure(value, unit, lambda number: float(number) / factor)


def _display_diameter(value, units):
    return _measure(
        value, units["DiameterUnit"],
        lambda number: diameter_to_display(number, units),
    )


def _pattern_name(timeseries):
    if timeseries is None:
        return None
    name = getattr(timeseries, "pattern_name", None)
    if name:
        return str(name)
    pattern = getattr(timeseries, "pattern", None)
    if pattern is not None:
        return str(getattr(pattern, "name", None) or "Configured")
    return None


def _digest(value):
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _clean_units(units):
    source = {} if units is None else units
    if not isinstance(source, Mapping):
        raise TypeError("units must be a mapping")
    defaults = {
        "FlowUnit": "LPS", "LengthUnit": "m", "DiameterUnit": "mm",
        "PressureUnit": "m", "VelocityUnit": "m/s",
    }
    result = {}
    for key, default in defaults.items():
        value = source.get(key, default)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"units[{key!r}] must be a non-empty string")
        result[key] = value.strip()
    supported_units = {
        "LengthUnit": {"m", "ft"},
        "DiameterUnit": {"m", "mm", "in", "ft"},
        "PressureUnit": {"m", "ft", "psi", "kPa", "bar"},
        "VelocityUnit": {"m/s", "ft/s", "mph"},
    }
    for key, allowed in supported_units.items():
        if result[key] not in allowed:
            raise ValueError(f"Unsupported display unit for {key}: {result[key]!r}")
    return result


def _clean_constraints(pmin, pmax, vmin, vmax, units):
    result = {}
    for key, value, unit in (
        ("pmin", pmin, units["PressureUnit"]),
        ("pmax", pmax, units["PressureUnit"]),
        ("vmin", vmin, units["VelocityUnit"]),
        ("vmax", vmax, units["VelocityUnit"]),
    ):
        if value is None:
            result[key] = None
            continue
        number = _finite_number(value)
        if number is None:
            raise ValueError(f"{key} must be a finite number or None")
        result[key] = {"value": number, "unit": unit}
    return result


def _clean_result_mapping(values, allowed_names, label, diagnostics):
    if values is None:
        return {}
    if not isinstance(values, Mapping):
        raise TypeError(f"{label} must be a mapping keyed by element name")
    unknown = sorted(str(name) for name in values if name not in allowed_names)
    if unknown:
        raise ValueError(
            f"{label} contains unknown element names: {', '.join(unknown[:8])}"
        )
    result = {}
    for name, value in values.items():
        number = _finite_number(value)
        if value is None:
            result[name] = {"value": None, "status": "missing"}
        elif number is None:
            result[name] = {"value": None, "status": "invalid"}
            diagnostics.append({
                "code": "invalid_result_value",
                "message": f"{label} for {name!r} is not finite numeric data.",
                "elements": [str(name)],
            })
        else:
            result[name] = {"value": number, "status": "available"}
    return result


def _node_kind(name, junctions, reservoirs, tanks):
    if name in junctions:
        return "junction"
    if name in reservoirs:
        return "reservoir"
    if name in tanks:
        return "tank"
    return None


def _node_model(node, kind, units):
    if kind == "junction":
        demands = list(getattr(node, "demand_timeseries_list", []) or [])
        if len(demands) == 1:
            demand = _measure(getattr(demands[0], "base_value", None), "m^3/s")
        elif len(demands) > 1:
            demand = {
                "value": None, "unit": "m^3/s",
                "status": "multiple_categories", "category_count": len(demands),
            }
        else:
            demand = _measure(None, "m^3/s")
        return {
            "elevation": _display_length(getattr(node, "elevation", None), units),
            "base_demand": demand,
        }
    if kind == "reservoir":
        return {
            "base_head": _display_length(getattr(node, "base_head", None), units),
            "head_pattern": _pattern_name(getattr(node, "head_timeseries", None)),
        }
    return {
        "elevation": _display_length(getattr(node, "elevation", None), units),
        "initial_level": _display_length(getattr(node, "init_level", None), units),
        "minimum_level": _display_length(getattr(node, "min_level", None), units),
        "maximum_level": _display_length(getattr(node, "max_level", None), units),
        "diameter": _display_diameter(getattr(node, "diameter", None), units),
        "minimum_volume": _measure(getattr(node, "min_vol", None), "m^3"),
    }


def _pipe_model(pipe, name, units, fixed_names):
    if fixed_names is None:
        design_status = None
    else:
        design_status = "fixed" if name in fixed_names else "variable"
    status = getattr(pipe, "initial_status", None)
    status = getattr(status, "name", status) if status is not None else None
    return {
        "length": _display_length(getattr(pipe, "length", None), units),
        "configured_diameter": _display_diameter(
            getattr(pipe, "diameter", None), units
        ),
        "roughness": _measure(getattr(pipe, "roughness", None)),
        "minor_loss": _measure(getattr(pipe, "minor_loss", None)),
        "initial_status": str(status) if status is not None else None,
        "design_status": design_status,
    }


def _validated_pipe_geometry(pipe, source_xy, target_xy, name, diagnostics):
    points = [list(source_xy)]
    invalid_indices = []
    for index, vertex in enumerate(getattr(pipe, "vertices", []) or []):
        try:
            if vertex is None or len(vertex) != 2:
                raise ValueError("expected an XY pair")
            x, y = float(vertex[0]), float(vertex[1])
            if not (math.isfinite(x) and math.isfinite(y)):
                raise ValueError("coordinates must be finite")
        except (TypeError, ValueError, IndexError, OverflowError):
            invalid_indices.append(index)
            continue
        points.append([x, y])
    points.append(list(target_xy))
    if invalid_indices:
        diagnostics.append({
            "code": "invalid_pipe_vertex_coordinates",
            "message": (
                f"Pipe {name!r} has invalid intermediate vertex coordinates; "
                "those vertices were omitted from its display geometry."
            ),
            "elements": [str(name)],
            "vertex_indices": invalid_indices,
        })
    return points


def _raw_pipe_vertices(pipe):
    result = []
    for vertex in (getattr(pipe, "vertices", []) or []):
        try:
            if vertex is None or len(vertex) != 2:
                raise ValueError("expected an XY pair")
            result.append([
                _finite_number(vertex[0]), _finite_number(vertex[1])
            ])
        except (TypeError, ValueError, IndexError, OverflowError):
            result.append(None)
    return result


def _raw_model_projection(wn, coords, node_kinds):
    nodes = []
    for name in wn.node_name_list:
        kind = node_kinds.get(name)
        if kind is None:
            continue
        node = wn.get_node(name)
        record = {"id": str(name), "kind": kind, "coordinates": coords[name]}
        if kind == "junction":
            demands = list(getattr(node, "demand_timeseries_list", []) or [])
            record.update({
                "elevation": _finite_number(getattr(node, "elevation", None)),
                "demands": [
                    _finite_number(getattr(item, "base_value", None))
                    for item in demands
                ],
            })
        elif kind == "reservoir":
            record.update({
                "base_head": _finite_number(getattr(node, "base_head", None)),
                "head_pattern": _pattern_name(getattr(node, "head_timeseries", None)),
            })
        else:
            record.update({
                key: _finite_number(getattr(node, attr, None))
                for key, attr in (
                    ("elevation", "elevation"), ("initial_level", "init_level"),
                    ("minimum_level", "min_level"), ("maximum_level", "max_level"),
                    ("diameter", "diameter"), ("minimum_volume", "min_vol"),
                )
            })
        nodes.append(record)

    links = []
    for name in wn.pipe_name_list:
        pipe = wn.get_link(name)
        status = getattr(pipe, "initial_status", None)
        links.append({
            "id": str(name),
            "source": str(pipe.start_node_name),
            "target": str(pipe.end_node_name),
            "length": _finite_number(getattr(pipe, "length", None)),
            "diameter": _finite_number(getattr(pipe, "diameter", None)),
            "roughness": _finite_number(getattr(pipe, "roughness", None)),
            "minor_loss": _finite_number(getattr(pipe, "minor_loss", None)),
            "initial_status": str(getattr(status, "name", status)),
            "vertices": _raw_pipe_vertices(pipe),
        })
    return {"nodes": nodes, "links": links, "coordinate_space": "model_xy"}


def _finite_domain(values, fallback=(0.0, 1.0)):
    finite = [
        item["value"] for item in values.values()
        if item["status"] == "available"
    ]
    if not finite:
        return [float(fallback[0]), float(fallback[1])]
    low, high = min(finite), max(finite)
    if high <= low:
        high = low + 1.0
    return [float(low), float(high)]


def _visualization(mode, pressures, velocities, diameters, constraints, units):
    if mode == "pressure":
        variable, unit, values = "pressure", units["PressureUnit"], pressures
        lower, upper = constraints["pmin"], constraints["pmax"]
    elif mode == "velocity":
        variable, unit, values = "velocity", units["VelocityUnit"], velocities
        lower, upper = constraints["vmin"], constraints["vmax"]
    elif mode == "diameter":
        variable, unit, values = "diameter", units["DiameterUnit"], diameters
        lower = upper = None
    else:
        variable = unit = None
        values = {}
        lower = upper = None

    if mode == "diameter":
        scale, domain = "Viridis", _finite_domain(values)
    elif lower is not None and upper is not None:
        scale, domain = "RdYlGn_r", [0.0, 1.0]
    elif lower is not None:
        scale = "RdYlGn"
        fallback_high = max(lower["value"] * 2, lower["value"] + 1.0)
        domain = _finite_domain(values, (lower["value"], fallback_high))
        domain[0] = min(domain[0], lower["value"])
    elif upper is not None:
        scale = "RdYlGn_r"
        domain = _finite_domain(values)
        domain[0] = 0.0 if mode == "velocity" else min(0.0, domain[0])
        domain[1] = max(domain[1], upper["value"])
    else:
        scale = None
        domain = _finite_domain(values) if mode != "preview" else None

    return {
        "mode": mode,
        "variable": variable,
        "unit": unit,
        "color_scale": scale,
        "color_domain": domain,
        "constraints": constraints,
        "missing_value_style": "neutral",
    }


def build_network_map_payload(
    wn, *, mode="preview", units=None, pressures=None, velocities=None,
    diameters=None, pmin=None, pmax=None, vmin=None, vmax=None,
    fixed_pipe_names=None, run_label=None, coordinate_node_names=None,
):
    """Build a JSON-safe map snapshot from WNTR and validated result mappings.

    Result mappings must be keyed by WNTR element names and already use the
    display units in units. Validate positional result-vector alignment
    before calling this adapter with validate_map_result_alignment.

    When coordinate_node_names is supplied, it identifies nodes with explicit,
    complete [COORDINATES] records in the source INP. This prevents WNTR's
    default (0, 0) for absent records from being mistaken for model geometry.
    """
    if mode not in SUPPORTED_MODES:
        raise ValueError(f"Unsupported map mode {mode!r}; expected {SUPPORTED_MODES}")
    if run_label is not None and not isinstance(run_label, str):
        raise TypeError("run_label must be a string or None")
    units = _clean_units(units)
    diagnostics = []

    node_names = list(wn.node_name_list)
    pipe_names = list(wn.pipe_name_list)
    if len(node_names) != len(set(node_names)):
        raise ValueError("WNTR node names must be unique")
    if len(pipe_names) != len(set(pipe_names)):
        raise ValueError("WNTR pipe names must be unique")

    junctions = set(wn.junction_name_list)
    reservoirs = set(wn.reservoir_name_list)
    tanks = set(wn.tank_name_list)
    node_kinds = {
        name: _node_kind(name, junctions, reservoirs, tanks)
        for name in node_names
    }
    fixed_names = None if fixed_pipe_names is None else set(fixed_pipe_names)
    if fixed_names is not None:
        unknown_fixed = sorted(str(name) for name in fixed_names if name not in set(pipe_names))
        if unknown_fixed:
            raise ValueError(f"fixed_pipe_names contains unknown pipes: {unknown_fixed[:8]}")

    pressure_values = _clean_result_mapping(
        pressures, junctions, "pressures", diagnostics
    )
    velocity_values = _clean_result_mapping(
        velocities, set(pipe_names), "velocities", diagnostics
    )
    diameter_values = _clean_result_mapping(
        diameters, set(pipe_names), "diameters", diagnostics
    )
    constraints = _clean_constraints(pmin, pmax, vmin, vmax, units)

    coords = {}
    invalid_nodes = []
    explicit_coordinate_names = (
        None if coordinate_node_names is None
        else {str(name).casefold() for name in coordinate_node_names}
    )
    for name in node_names:
        raw = wn.get_node(name).coordinates
        try:
            if (
                explicit_coordinate_names is not None
                and str(name).casefold() not in explicit_coordinate_names
            ):
                raise ValueError("no explicit [COORDINATES] record")
            if raw is None or len(raw) != 2:
                raise ValueError("expected an XY pair")
            x, y = float(raw[0]), float(raw[1])
            if not (math.isfinite(x) and math.isfinite(y)):
                raise ValueError("coordinates must be finite")
        except (TypeError, ValueError, IndexError, OverflowError):
            coords[name] = None
            invalid_nodes.append(name)
        else:
            coords[name] = [x, y]

    nodes = []
    inventory_nodes = []
    for name in node_names:
        kind = node_kinds[name]
        if kind is None:
            continue
        node = wn.get_node(name)
        run = {}
        if kind == "junction":
            result = pressure_values.get(name, {"value": None, "status": "missing"})
            run["pressure"] = {**result, "unit": units["PressureUnit"]}
        inventory_item = {
            "id": str(name), "kind": kind, "label": str(name),
            "coordinates": coords[name],
            "model": _node_model(node, kind, units), "run": run,
        }
        inventory_nodes.append(inventory_item)
        if coords[name] is not None:
            nodes.append({
                **inventory_item,
                "x": coords[name][0], "y": coords[name][1],
            })

    links = []
    inventory_links = []
    omitted_pipes = []
    for name in pipe_names:
        pipe = wn.get_link(name)
        source, target = pipe.start_node_name, pipe.end_node_name
        if source not in coords or target not in coords:
            raise ValueError(
                f"Pipe {name!r} references an unknown endpoint ({source!r}, {target!r})"
            )
        if coords[source] is None or coords[target] is None:
            omitted_pipes.append(name)
            geometry = None
        else:
            geometry = _validated_pipe_geometry(
                pipe, coords[source], coords[target], name, diagnostics
            )
        velocity = velocity_values.get(name, {"value": None, "status": "missing"})
        solution_diameter = diameter_values.get(name, {"value": None, "status": "missing"})
        inventory_item = {
            "id": str(name), "kind": "pipe", "label": str(name),
            "source": str(source), "target": str(target),
            "geometry": geometry,
            "model": _pipe_model(pipe, name, units, fixed_names),
            "run": {
                "velocity": {**velocity, "unit": units["VelocityUnit"]},
                "solution_diameter": {
                    **solution_diameter, "unit": units["DiameterUnit"]
                },
            },
        }
        inventory_links.append(inventory_item)
        if geometry is not None:
            links.append(inventory_item)

    if invalid_nodes:
        diagnostics.append({
            "code": "invalid_node_coordinates",
            "message": (
                f"{len(invalid_nodes)} node(s) omitted because model-space "
                "XY coordinates are missing or invalid."
            ),
            "elements": invalid_nodes,
        })
    if omitted_pipes:
        diagnostics.append({
            "code": "pipe_endpoint_coordinates_unavailable",
            "message": (
                f"{len(omitted_pipes)} pipe(s) omitted because an endpoint "
                "has invalid model-space coordinates."
            ),
            "elements": omitted_pipes,
        })

    visualization = _visualization(
        mode, pressure_values, velocity_values, diameter_values,
        constraints, units,
    )
    model_revision = _digest(_raw_model_projection(wn, coords, node_kinds))
    view_projection = {
        "model_revision": model_revision,
        "units": units,
        "visualization": visualization,
        "node_run": [{"id": item["id"], "run": item["run"]} for item in nodes],
        "link_run": [{"id": item["id"], "run": item["run"]} for item in links],
        "design_status": [
            {"id": item["id"], "value": item["model"]["design_status"]}
            for item in links
        ],
        "run_label": run_label,
    }
    payload = {
        "schema_version": SCHEMA_VERSION,
        "model_revision": model_revision,
        "view_revision": _digest(view_projection),
        "coordinate_space": "model_xy",
        "units": units,
        "nodes": nodes,
        "links": links,
        "inventory": {"nodes": inventory_nodes, "links": inventory_links},
        "visualization": visualization,
        "run_label": str(run_label) if run_label is not None else None,
        "diagnostics": diagnostics,
    }
    json.dumps(payload, ensure_ascii=False, allow_nan=False)
    return payload
