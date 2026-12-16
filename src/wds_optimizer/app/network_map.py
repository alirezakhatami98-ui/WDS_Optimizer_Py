"""Interactive network map using Plotly."""

import numpy as np
import plotly.graph_objects as go
import wntr

from wds_optimizer.optimization.severity import two_sided_severity


def validate_map_selection(identity, wn):
    """Return a normalized (kind, name) identity if it targets a visible entity.

    Client-provided Plotly customdata is untrusted. Resolve only known
    junction/reservoir/tank nodes and pipes whose required coordinates are
    valid for the current model.
    """
    if not isinstance(identity, (list, tuple)) or len(identity) < 2:
        return None
    kind, name = identity[0], identity[1]
    if kind not in ("node", "link") or not isinstance(name, str) or not name:
        return None

    def _valid_xy(node_name):
        raw = wn.get_node(node_name).coordinates
        try:
            if raw is None or len(raw) != 2:
                return False
            return bool(np.isfinite(float(raw[0])) and np.isfinite(float(raw[1])))
        except (TypeError, ValueError, IndexError, OverflowError):
            return False

    if kind == "node":
        if name not in wn.node_name_list or not _valid_xy(name):
            return None
        return kind, name

    if name not in wn.pipe_name_list:
        return None
    link = wn.get_link(name)
    if not (_valid_xy(link.start_node_name) and _valid_xy(link.end_node_name)):
        return None
    return kind, name


def map_selection_event_state(event, wn):
    """Return (received, identity) for a Plotly selection event.

    An empty points list is an explicit clear-selection event. A missing
    event/selection payload is not an instruction to change persisted state.
    """
    def _get(value, key):
        return value.get(key) if isinstance(value, dict) else getattr(value, key, None)

    if event is None:
        return False, None
    selection = _get(event, "selection")
    if selection is None:
        return False, None
    points = _get(selection, "points")
    if points is None:
        return False, None
    if not points:
        return True, None
    point = points[-1]
    return True, validate_map_selection(_get(point, "customdata"), wn)


def selection_from_plotly_event(event, wn):
    """Extract and validate one semantic identity from a Plotly selection event."""
    received, identity = map_selection_event_state(event, wn)
    return identity if received else None



def add_map_selection_overlay(fig, wn, identity):
    """Add a non-interactive visual highlight for one validated map entity.

    The overlay uses layout shapes rather than data traces, so it cannot
    intercept Plotly point-selection events or alter hydraulic trace data.
    """
    normalized = validate_map_selection(identity, wn)
    if normalized is None:
        return fig

    kind, name = normalized
    coords = []
    for node_name in wn.node_name_list:
        raw = wn.get_node(node_name).coordinates
        try:
            if raw is not None and len(raw) == 2:
                x, y = float(raw[0]), float(raw[1])
                if np.isfinite(x) and np.isfinite(y):
                    coords.append((x, y))
        except (TypeError, ValueError, IndexError, OverflowError):
            continue

    if not coords:
        return fig
    span = max(
        max(x for x, _ in coords) - min(x for x, _ in coords),
        max(y for _, y in coords) - min(y for _, y in coords),
        1.0,
    )
    radius = span * 0.012
    accent = "#00A6C7"

    if kind == "node":
        x, y = wn.get_node(name).coordinates
        fig.add_shape(
            type="circle",
            x0=float(x) - radius, x1=float(x) + radius,
            y0=float(y) - radius, y1=float(y) + radius,
            line=dict(color=accent, width=3),
            fillcolor="rgba(0,166,199,0.10)",
            layer="above",
        )
        return fig

    link = wn.get_link(name)
    x0, y0 = wn.get_node(link.start_node_name).coordinates
    x1, y1 = wn.get_node(link.end_node_name).coordinates
    fig.add_shape(
        type="line",
        x0=float(x0), y0=float(y0), x1=float(x1), y1=float(y1),
        line=dict(color="rgba(0,166,199,0.88)", width=7, dash="dot"),
        layer="above",
    )
    mid_x, mid_y = (float(x0) + float(x1)) / 2, (float(y0) + float(y1)) / 2
    fig.add_shape(
        type="circle",
        x0=mid_x - radius, x1=mid_x + radius,
        y0=mid_y - radius, y1=mid_y + radius,
        line=dict(color=accent, width=3),
        fillcolor="rgba(255,255,255,0.92)",
        layer="above",
    )
    return fig


def _fit_axis_ranges(coords, padding_fraction=0.08):
    """Return padded XY ranges for valid model coordinates.

    A minimum span keeps single-point or collinear networks visible without
    introducing geographic assumptions or changing the model coordinates.
    """
    points = [xy for xy in coords.values() if xy is not None]
    if not points:
        return None, None

    xs = [xy[0] for xy in points]
    ys = [xy[1] for xy in points]

    def _range(values):
        low, high = min(values), max(values)
        span = high - low
        effective_span = max(span, 1.0)
        padding = effective_span * padding_fraction
        return [low - padding, high + padding]

    return _range(xs), _range(ys)


def build_network_figure(wn, mode="preview",
                         pressures=None, velocities=None,
                         diameters=None,
                         pmin=None, pmax=None, vmin=None, vmax=None,
                         fixed_pipe_indices=None, show_labels=False,
                         units=None):
    """Return a Plotly Figure.

    Parameters
    ----------
    wn : WaterNetworkModel
    mode : {'preview', 'velocity', 'pressure', 'diameter'}
    pressures : dict[node_name -> value], optional
    velocities : dict[link_name -> value], optional
    diameters : dict[link_name -> value_meters], optional
    pmin, pmax, vmin, vmax : float, optional
        Constraint values (SI, pressure in m, velocity in m/s).
        Pass ``None`` for a constraint that is disabled — it will not
        influence colouring, hover or the colour bar.  Pass a value
        to enable it.
    fixed_pipe_indices : list[int], optional
        1-based indices into ``wn.pipe_name_list``.

    Nodes with missing, malformed, or non-finite XY coordinates and pipes
    attached to them are omitted. Their identifiers are reported in the
    figure layout metadata under coordinate_diagnostics.

    Colouring semantics
    -------------------
    * No relevant constraint enabled  → gray (preview style).
    * Exactly one pressure/velocity constraint enabled → value-based
      colouring with the colormap chosen so red = the "bad" side:
        - Pmin only: RdYlGn   (red at low pressure)
        - Pmax only: RdYlGn_r (red at high pressure)
        - Vmin only: RdYlGn   (red at low velocity)
        - Vmax only: RdYlGn_r (red at high velocity)
    * Both constraints of one family enabled → severity colouring
      (green = OK, red = violation), scaled by how far the value is
      from the boundary.

    Hover shows every supplied constraint (including disabled ones with
    an ``off`` marker) so the user can tell what is being enforced.
    """
    # Coordinates are model-space XY values. Validate before indexing so
    # partially located networks degrade gracefully.
    coords = {}
    invalid_coordinate_nodes = []
    for node_name in wn.node_name_list:
        raw = wn.get_node(node_name).coordinates
        try:
            if raw is None or len(raw) != 2:
                raise ValueError("expected an XY pair")
            x, y = float(raw[0]), float(raw[1])
            if not (np.isfinite(x) and np.isfinite(y)):
                raise ValueError("coordinates must be finite")
        except (TypeError, ValueError, IndexError, OverflowError):
            coords[node_name] = None
            invalid_coordinate_nodes.append(node_name)
        else:
            coords[node_name] = (x, y)

    omitted_pipes = []
    pipe_mid_x, pipe_mid_y, pipe_mid_customdata = [], [], []
    pipe_names = list(wn.pipe_name_list)
    fixed_set = set(fixed_pipe_indices or [])
    u = units or {}
    p_unit = u.get("PressureUnit", "m")
    v_unit = u.get("VelocityUnit", "m/s")
    d_unit = u.get("DiameterUnit", "mm")

    def _pressure_hint():
        parts = []
        if pmin is not None:
            parts.append(f"Pmin={pmin:.2f}")
        if pmax is not None:
            parts.append(f"Pmax={pmax:.2f}")
        return f" ({', '.join(parts)} {p_unit})" if parts else ""

    def _velocity_hint():
        parts = []
        if vmin is not None:
            parts.append(f"Vmin={vmin:.2f}")
        if vmax is not None:
            parts.append(f"Vmax={vmax:.2f}")
        return f" ({', '.join(parts)} {v_unit})" if parts else ""

    # ---- Decide pipe coloring (velocity / diameter / preview) ----
    # color_vals[i]      -- value fed to the colormap for pipe i
    # hover_val[i]       -- actual physical value shown in hover
    # colorscale / cmin / cmax / cbar_title describe the coloring
    if mode == "velocity" and velocities is not None:
        hover_val = [velocities.get(p, np.nan) for p in pipe_names]
        vals_finite = [v for v in hover_val if np.isfinite(v)]

        if vmin is not None and vmax is not None:
            # Two-sided: severity colouring (green=OK, red=violation).
            # NaN inputs stay NaN; _val_to_color renders them gray.
            color_vals = two_sided_severity(hover_val, vmin, vmax)
            colorscale = "RdYlGn_r"
            cmin, cmax = 0.0, 1.0
            cbar_title = (f"Velocity severity ({v_unit}) — "
                          f"green=OK, red=violation")
        elif vmin is not None:
            # Vmin only: red at low velocity
            color_vals = hover_val
            colorscale = "RdYlGn"
            cmin = min([vmin] + vals_finite) if vals_finite else vmin
            cmax = max(vals_finite) if vals_finite else vmin * 2
            if cmax <= cmin:
                cmax = cmin + 1.0
            cbar_title = f"Velocity ({v_unit})"
        elif vmax is not None:
            # Vmax only: red at high velocity (current behaviour)
            color_vals = hover_val
            colorscale = "RdYlGn_r"
            cmin = 0.0
            cmax = max(vmax, (max(vals_finite) * 1.05)
                       if vals_finite else vmax)
            cbar_title = f"Velocity ({v_unit})"
        else:
            color_vals = [1.0] * len(pipe_names)
            colorscale = None
            cmin, cmax = 0, 1
            cbar_title = ""

    elif mode == "diameter" and diameters is not None:
        hover_val = [diameters.get(p, np.nan) for p in pipe_names]
        vals_finite = [v for v in hover_val if np.isfinite(v)]
        color_vals = hover_val
        colorscale = "Viridis"
        cmin = min(vals_finite) if vals_finite else 0
        cmax = max(vals_finite) if vals_finite else 1
        cbar_title = f"Diameter ({d_unit})"

    else:
        hover_val = [np.nan] * len(pipe_names)
        color_vals = [1.0] * len(pipe_names)
        colorscale = None
        cmin, cmax = 0, 1
        cbar_title = ""

    # ---- Pipe traces ----
    fig = go.Figure()
    fixed_legend_added = False
    for i, pname in enumerate(pipe_names):
        link = wn.get_link(pname)
        n0, n1 = link.start_node_name, link.end_node_name
        start_xy, end_xy = coords.get(n0), coords.get(n1)
        if start_xy is None or end_xy is None:
            omitted_pipes.append(pname)
            continue
        x = [start_xy[0], end_xy[0]]
        y = [start_xy[1], end_xy[1]]
        pipe_mid_x.append((start_xy[0] + end_xy[0]) / 2.0)
        pipe_mid_y.append((start_xy[1] + end_xy[1]) / 2.0)
        pipe_mid_customdata.append(["link", pname])

        if (i + 1) in fixed_set:
            # Fixed-pipe styling must not hide the hydraulic value being
            # inspected. Keep the value and units consistent with normal
            # pipes while retaining the fixed-state annotation.
            if mode == "velocity" and velocities is not None:
                value = velocities.get(pname, np.nan)
                value_text = (
                    f"Velocity: {value:.3f} {v_unit}{_velocity_hint()}"
                    if np.isfinite(value) else f"Velocity: n/a ({v_unit})"
                )
            elif mode == "diameter" and diameters is not None:
                value = diameters.get(pname, np.nan)
                value_text = (
                    f"Diameter: {value:.3f} {d_unit}"
                    if np.isfinite(value) else f"Diameter: n/a ({d_unit})"
                )
            else:
                value_text = None

            hover_lines = [f"<b>Pipe {pname}</b>", "FIXED"]
            if value_text:
                hover_lines.append(value_text)
            fig.add_trace(go.Scatter(
                x=x, y=y, mode="lines",
                line=dict(color="rgba(230, 126, 34, 1.0)",
                          width=4, dash="dash"),
                hovertemplate="<br>".join(hover_lines) + "<extra></extra>",
                name="Fixed pipe",
                legendgroup="fixed-pipes",
                showlegend=not fixed_legend_added,
            ))
            fixed_legend_added = True
        else:
            line_color = (_val_to_color(color_vals[i], cmin, cmax,
                                        colorscale)
                          if colorscale else "rgba(120,120,120,0.85)")
            if mode == "velocity":
                hv = (f"{hover_val[i]:.3f} {v_unit}{_velocity_hint()}"
                      if np.isfinite(hover_val[i]) else "n/a")
                hovertmpl = (f"<b>Pipe {pname}</b><br>"
                             f"Velocity: {hv}<extra></extra>")
            elif mode == "diameter":
                hv = (f"{hover_val[i]:.3f} {d_unit}"
                      if np.isfinite(hover_val[i]) else "n/a")
                hovertmpl = (f"<b>Pipe {pname}</b><br>"
                             f"Diameter: {hv}<extra></extra>")
            else:
                hovertmpl = f"<b>Pipe {pname}</b><extra></extra>"

            fig.add_trace(go.Scatter(
                x=x, y=y, mode="lines",
                line=dict(color=line_color, width=3),
                hovertemplate=hovertmpl,
                showlegend=False,
            ))

    # ---- Decide node coloring (pressure) ----
    color_by_pressure = (mode == "pressure" and pressures is not None)
    junc_x, junc_y, junc_names, junc_vals = [], [], [], []
    res_x, res_y, res_names = [], [], []

    for n in wn.junction_name_list:
        xy = coords.get(n)
        if xy is None:
            continue
        x, y = xy
        junc_x.append(x); junc_y.append(y); junc_names.append(n)
        junc_vals.append(pressures.get(n, np.nan)
                         if color_by_pressure else np.nan)
    for n in wn.reservoir_name_list + wn.tank_name_list:
        xy = coords.get(n)
        if xy is None:
            continue
        x, y = xy
        res_x.append(x); res_y.append(y); res_names.append(n)

    if color_by_pressure:
        vals_finite = [v for v in junc_vals if np.isfinite(v)]

        if pmin is not None and pmax is not None:
            # Two-sided: severity colouring.  NaN stays NaN; the
            # rendering path below already returns gray for it.
            node_color_vals = two_sided_severity(junc_vals, pmin, pmax)
            node_colorscale = "RdYlGn_r"
            cmin_p, cmax_p = 0.0, 1.0
            cbar_title_p = (f"Pressure severity ({p_unit}) — "
                            f"green=OK, red=violation")
        elif pmin is not None:
            # Pmin only (current behaviour): red at low pressure
            node_color_vals = junc_vals
            node_colorscale = "RdYlGn"
            cmin_p = min([pmin] + vals_finite) if vals_finite else pmin
            cmax_p = max(vals_finite) if vals_finite else pmin * 2
            if cmax_p <= cmin_p:
                cmax_p = cmin_p + 1.0
            cbar_title_p = f"Pressure ({p_unit})"
        elif pmax is not None:
            # Pmax only: red at high pressure
            node_color_vals = junc_vals
            node_colorscale = "RdYlGn_r"
            cmin_p = min(vals_finite) if vals_finite else 0.0
            cmax_p = max([pmax] + vals_finite) if vals_finite else pmax
            if cmax_p <= cmin_p:
                cmax_p = cmin_p + 1.0
            cbar_title_p = f"Pressure ({p_unit})"
        else:
            node_colorscale = None
            cmin_p, cmax_p = 0, 1
            cbar_title_p = ""
            node_color_vals = junc_vals

        hint = _pressure_hint()
        customdata = [
            ["node", n, v] if np.isfinite(v) else ["node", n, None]
            for n, v in zip(junc_names, junc_vals)
        ]
        fig.add_trace(go.Scatter(
            x=junc_x, y=junc_y,
            mode="markers+text" if show_labels else "markers",
            marker=dict(
                size=12, color=node_color_vals,
                colorscale=node_colorscale if node_colorscale else "Greys",
                cmin=cmin_p, cmax=cmax_p,
                showscale=bool(node_colorscale),
                colorbar=dict(title=cbar_title_p) if node_colorscale else None,
                line=dict(width=1, color="black"),
            ),
            text=junc_names if show_labels else None,
            textposition="top center",
            textfont=dict(size=8),
            customdata=customdata,
            hovertemplate=(
                f"<b>Junction %{{customdata[1]}}</b><br>"
                f"Pressure: %{{customdata[2]:.2f}} {p_unit}"
                f"{hint}<extra></extra>"
            ),
            name="Junctions",
        ))
    else:
        fig.add_trace(go.Scatter(
            x=junc_x, y=junc_y,
            mode="markers+text" if show_labels else "markers",
            marker=dict(size=11, color="lightgray",
                        line=dict(width=1, color="black")),
            text=junc_names if show_labels else None,
            textposition="top center", textfont=dict(size=8),
            customdata=[["node", n] for n in junc_names],
            hovertemplate="<b>Junction %{customdata[1]}</b><extra></extra>",
            name="Junctions",
        ))

    fig.add_trace(go.Scatter(
        x=res_x, y=res_y, mode="markers",
        marker=dict(size=16, symbol="square", color="green",
                    line=dict(width=1, color="black")),
        customdata=[["node", n] for n in res_names],
        hovertemplate="<b>%{customdata[1]}</b><extra></extra>",
        name="Reservoir/Tank",
    ))

    # Dedicated, unobtrusive point targets make pipe identity selectable
    # without depending on line-segment point-index behavior.
    fig.add_trace(go.Scatter(
        x=pipe_mid_x, y=pipe_mid_y, mode="markers",
        # Keep a visible, fixed-pixel hit target: nearly transparent
        # markers were rendered but proved difficult to select in the browser.
        marker=dict(
            size=16, color="rgba(0, 105, 125, 0.16)",
            line=dict(width=2, color="rgba(0, 90, 110, 0.68)"),
        ),
        customdata=pipe_mid_customdata,
        hovertemplate="<b>Pipe %{customdata[1]}</b><br>Click to select<extra></extra>",
        showlegend=False,
        name="Pipe selection targets",
    ))

    # ---- Colorbar for pipe-based colorings (velocity, diameter) ----
    if colorscale is not None and mode in ("velocity", "diameter"):
        ref_x = res_x[0] if res_x else (junc_x[0] if junc_x else 0.0)
        ref_y = res_y[0] if res_y else (junc_y[0] if junc_y else 0.0)
        fig.add_trace(go.Scatter(
            x=[ref_x, ref_x], y=[ref_y, ref_y],
            mode="markers",
            marker=dict(
                colorscale=colorscale, cmin=cmin, cmax=cmax,
                color=[cmin, cmax], showscale=True,
                colorbar=dict(title=cbar_title),
                size=1, opacity=0, line=dict(width=0),
            ),
            showlegend=False, hoverinfo="skip",
        ))

    # ---- Layout ----
    coordinate_diagnostics = []
    if invalid_coordinate_nodes:
        shown = ", ".join(invalid_coordinate_nodes[:8])
        suffix = " …" if len(invalid_coordinate_nodes) > 8 else ""
        coordinate_diagnostics.append(
            f"{len(invalid_coordinate_nodes)} node(s) omitted because "
            f"their coordinates are missing or invalid: {shown}{suffix}"
        )
    if omitted_pipes:
        shown = ", ".join(omitted_pipes[:8])
        suffix = " …" if len(omitted_pipes) > 8 else ""
        coordinate_diagnostics.append(
            f"{len(omitted_pipes)} pipe(s) omitted because an endpoint "
            f"has missing or invalid coordinates: {shown}{suffix}"
        )

    x_range, y_range = _fit_axis_ranges(coords)
    xaxis = dict(visible=False, scaleanchor="y", scaleratio=1)
    yaxis = dict(visible=False)
    if x_range is not None and y_range is not None:
        xaxis["range"] = x_range
        yaxis["range"] = y_range
        xaxis["autorange"] = False
        yaxis["autorange"] = False

    fig.update_layout(
        meta={"coordinate_diagnostics": coordinate_diagnostics},
        uirevision="network-map-viewport-v1",
        height=550,
        margin=dict(l=10, r=10, t=40, b=10),
        xaxis=xaxis,
        yaxis=yaxis,
        hovermode="closest",
        showlegend=True,
        legend=dict(x=0, y=1, bgcolor="rgba(255,255,255,0.7)"),
        title=f"Network ({mode})",
    )
    return fig


def validate_map_result_alignment(
    junction_names, pipe_names, pressures, velocities, diameters
):
    """Raise if positional result vectors do not align with snapshot IDs.

    Validate lengths before converting vectors to name-keyed dictionaries;
    ordinary zip would silently truncate mismatched data.
    """
    expected = (
        ("junction pressure", junction_names, pressures),
        ("pipe velocity", pipe_names, velocities),
        ("pipe diameter", pipe_names, diameters),
    )
    for label, names, values in expected:
        expected_length = len(names)
        try:
            actual_length = len(values)
        except TypeError as exc:
            raise ValueError(
                f"{label} data must contain {expected_length} value(s); "
                "received a non-sized value."
            ) from exc
        if actual_length != expected_length:
            raise ValueError(
                f"{label} data is misaligned: expected "
                f"{expected_length} value(s) for network elements, "
                f"received {actual_length}."
            )


def _val_to_color(v, cmin, cmax, colorscale):
    """Map a scalar to an approximate RGBA color from a Plotly colorscale."""
    if not np.isfinite(v):
        return "rgba(180,180,180,0.8)"
    if cmax <= cmin:
        t = 0.5
    else:
        t = max(0.0, min(1.0, (v - cmin) / (cmax - cmin)))

    # Sample from Plotly colorscale via simple interpolation
    import plotly.colors as pc
    try:
        rgb = pc.sample_colorscale(colorscale, t)[0]
    except Exception:
        rgb = "rgb(120,120,120)"
    # sample_colorscale returns 'rgb(r, g, b)' string
    r, g, b = [int(x) for x in rgb.split("(")[1].rstrip(")").split(",")]
    return f"rgba({r},{g},{b},0.9)"