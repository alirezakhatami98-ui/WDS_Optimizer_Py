# Network Map Technical Audit

**Status:** Review complete; no application code changed.  
**Work branch:** `feature/ui-map`  
**Audited branch HEAD:** `abec173104e72fcc4def89de9acab4c231c3576b`  
**Audit date:** 15 December 2026  
**Scope:** `network_map.py`, its Streamlit display path, hydraulic-result ordering, and the dedicated map tests.

## 1. Executive summary

The current network view is a useful offline schematic baseline. It uses WNTR model-space XY coordinates and Plotly, keeps pressure/velocity/diameter values keyed by element names at the map-builder boundary, and already handles missing/non-finite pipe values with a neutral color.

The main limitations are not evidence of a general failure on valid, fully-coordinate networks. They are gaps in input robustness, element coverage, interaction, and large-network scalability:

1. Coordinate availability is assumed rather than validated.
2. The renderer draws pipes, junctions, reservoirs, and tanks, but not pumps or valves.
3. Element inspection is hover-only; there is no click/selection-to-inspector workflow.
4. Fixed-pipe styling replaces the normal hydraulic hover content.
5. Result-array length mismatches can be silently truncated while dictionaries are built with `zip`.
6. The renderer creates one Plotly line trace per pipe; large-network performance has not been benchmarked.

No production code was changed during this audit.

## 2. Current behavior and architecture

### 2.1 Rendering pipeline

- `_render_map_tab()` loads a fresh WNTR model, presents the run selector, obtains hydraulic results for the selected run, converts values to display units, builds name-keyed dictionaries, and calls `build_network_figure()`.
- `_get_run_hydraulics()` reconstructs the full diameter vector and calls `run_hydraulic_simulation()`.
- `run_hydraulic_simulation()` extracts pressures using the supplied ordered `junction_names` and velocities using the supplied ordered `pipe_names`.
- `build_network_figure()` iterates `wn.pipe_name_list` for pipe traces and the WNTR junction/reservoir/tank lists for node markers.

This is a sound separation for the current limited schematic: calculation results are converted at the UI boundary, while the map builder consumes element-name keyed values.

### 2.2 Coordinate model

The current map is a schematic XY plot. It does not interpret WNTR coordinates as longitude/latitude and has no GIS/CRS transformation. This is correct for an offline-first baseline. Geographic rendering must remain a separate capability gated by explicit CRS metadata and a verified transformation.

### 2.3 Existing interactions

- Plotly provides ordinary hover, pan, zoom, and its built-in modebar behavior.
- Junction labels can be toggled.
- Pipe and junction names are present in hover content.
- There is no Streamlit Plotly selection callback or selected-element inspector in the current map path.

## 3. Findings

### A. Coordinate validation and partial-coordinate behavior

**Severity: High robustness gap**

Evidence:
- `network_map.py` builds a coordinate dictionary directly from `get_node(n).coordinates` (around line 49).
- Pipe rendering indexes both endpoint coordinate tuples (around lines 130–133).
- Junction and reservoir/tank rendering unpack coordinates directly (around lines 174–180).
- The current dedicated fixture supplies explicit coordinates for every node.

There is no preflight validation for missing, malformed, or non-finite coordinates. A missing coordinate object can raise during indexing/unpacking; non-finite coordinate values can be passed into Plotly. The current tests establish behavior only for a fully located fixture.

**Recommendation:** Add a pure coordinate-audit/preparation step before rendering. It should classify valid, missing, malformed, and non-finite coordinates; preserve valid elements; and produce an explicit diagnostic for omitted/unrenderable elements. Do not silently invent coordinates. A deterministic offline layout fallback can be considered separately, with an explicit “generated layout” indication.

### B. Fit-to-network, zoom, and scale

**Severity: Medium UX/performance concern**

Evidence:
- Layout fixes the figure height at 550 pixels.
- Axes are hidden and `xaxis.scaleanchor = "y"` with `scaleratio = 1`.
- No explicit range, `uirevision`, or application-level fit/reset state is configured.

The current implementation relies on Plotly's default autoranging and modebar behavior. Equal axis scaling preserves geometric proportions, which is desirable, but extreme coordinate outliers or very elongated networks may make the useful topology occupy a small portion of the viewport. There is no tested fit-to-network behavior across different network sizes/aspect ratios.

**Recommendation:** Keep equal scaling; add deterministic bounds with sensible padding and a visible fit/reset interaction. Test compact, elongated, widely separated, and outlier-coordinate networks. Preserve user zoom during ordinary reruns where practical.

### C. Node/link selection and element identity

**Severity: Medium capability gap**

Evidence:
- Hover templates identify pipes and junctions by WNTR element name.
- `st.plotly_chart()` in `_render_map_tab()` is called without a selection callback.
- No selected-element state or inspector is wired to the map.

Names are available for basic identification, but users cannot click a node or link and inspect its properties/results in a synchronized panel. Reservoir/tank markers use their names in hover, but their type is not separately exposed in a structured inspector.

**Recommendation:** Introduce a stable selection payload containing at least `element_type`, `element_id`, and the selected run/time context. Add an inspector that reads validated model/result data; do not make the plot itself a second source of hydraulic calculations. Keep selection optional and test stale selections when the network or run changes.

### D. Topology coverage

**Severity: Medium feature gap**

Evidence:
- Pipe geometry is built from `wn.pipe_name_list`.
- Junctions and reservoirs/tanks are rendered as node markers.
- Pumps and valves are not traversed or rendered as links.

The current view is therefore a pipe-and-node schematic rather than a complete WNTR link-topology view. This may be acceptable for the first map iteration, but the UI should not imply that every hydraulic link type is visible.

**Recommendation:** Extend link rendering through explicit type-aware adapters for pipes, pumps, and valves. Preserve element identity and distinguish link types visually. Add tests for each supported link class before changing the user-facing claim to “complete network”.

### E. Fixed-pipe hover content

**Severity: Medium correctness-of-inspection gap**

Evidence:
- When a pipe index is in `fixed_pipe_indices`, the builder emits a dashed orange trace with hover text containing only `FIXED`.
- This branch bypasses the normal velocity/diameter hover-template construction.

In velocity or diameter mode, fixed pipes are visually highlighted but their actual result value is hidden on hover. The fixed styling also has no explicit legend entry.

**Recommendation:** Preserve the fixed styling while including the relevant value and unit in the hover content. Add a legend key for fixed pipes and regression tests for fixed pipes in velocity and diameter modes.

### F. Hydraulic data alignment and validation

**Severity: Medium defensive-integrity gap; current ordering is coherent**

Evidence:
- `run_hydraulic_simulation()` indexes result tables by the ordered `junction_names` and `pipe_names` passed by the caller.
- The problem builder creates those names from `wn.junction_name_list` and `wn.pipe_name_list`.
- The map UI constructs dictionaries from the same snapshot name lists and the corresponding result arrays.
- `build_network_figure()` then looks up values by element name, not by an unrelated display index.

This gives the normal path a consistent identity/order contract. However, the UI dictionary comprehensions use `zip(names, values)`; if an array length is unexpectedly shorter, trailing elements are silently omitted and later appear as missing values. If longer, extra values are silently discarded. No explicit length or identity-set assertion is made at the visualization boundary.

Fixed-pipe indices are converted from the snapshot's zero-based indices to the map builder's documented one-based pipe-list indices. Both are based on the same pipe ordering established during problem construction; this is internally consistent for the current pipeline.

**Recommendation:** Before creating display dictionaries, assert expected array lengths and report a clear data-integrity error on mismatch. Keep name-keyed mapping as the canonical boundary. Add tests for short/long arrays and for a nontrivial fixed/variable pipe arrangement.

### G. Large-network rendering cost

**Severity: Medium unmeasured scalability risk**

Evidence:
- The builder adds an individual Plotly trace for each pipe.
- Color sampling is performed per pipe for value-colored modes.
- There is no benchmark in the current map test suite.

This approach is straightforward and supports per-pipe styling/hover, but trace count grows linearly with the number of pipes and can increase serialization, browser rendering, and interaction overhead.

**Recommendation:** Establish benchmark fixtures at representative small, medium, and large network sizes before optimizing. If needed, batch compatible line segments into fewer traces while retaining per-element hover identity and fixed-pipe styling. Do not trade away element-level identity merely to reduce trace count.

### H. Mode/data-state clarity and minor contract hygiene

**Severity: Low**

- The map selector allows pressure, velocity, and diameter modes even before an experiment exists. The caption says preview is topology-only, but the selected mode title can still suggest a result mode.
- If a value mode is called without its corresponding data dictionary, the builder falls back to neutral styling rather than raising a clear “data unavailable” state.
- The builder docstring says disabled constraints may appear in hover with an “off” marker, while the current UI intentionally passes disabled constraints as `None` and omits them. The implementation comment and current behavior agree; the docstring should be reconciled.

**Recommendation:** Make unavailable result modes visibly unavailable before a run, and align the docstring with the actual disabled-constraint contract.

## 4. Test coverage assessment

Current dedicated map tests cover:
- Fully coordinated fixture and expected topology.
- All four declared modes.
- Pressure, velocity, and diameter values/units/hover.
- Single-sided colormap direction.
- Missing and non-finite pipe result values.
- Fixed-pipe dashed styling and one-based index semantics.
- Junction labels and color-helper edge cases.
- Preview not claiming hydraulic values.

Missing map-specific coverage:
- Missing, malformed, and non-finite node coordinates.
- Disconnected/isolated nodes and zero/degenerate coordinate extents.
- Pumps and valves.
- Fixed-pipe hover preserving result values.
- Short/long hydraulic arrays at the UI-to-map boundary.
- Selection event and inspector state.
- Fit behavior across varied aspect ratios and coordinate outliers.
- Rendering/serialization benchmarks on large networks.

The latest user-reported test baseline on this branch is:
- `pytest tests/test_network_map.py -q`: **15 passed**.
- Existing focused UI tests (`test_gui_plugins.py`, `test_streamlit_meta_integration.py`, `test_ux_polish.py`, `test_upload_roundtrip.py`): **45 passed**.
- Combined focused baseline: **60 passed, 0 failed**.

These test results were reported by the user before this audit; no tests were rerun as part of this read-only review.

## 5. Prioritized implementation sequence

1. **Map data-integrity boundary:** coordinate validation/diagnostics and explicit result-array length checks. This prevents invalid input from turning into opaque plotting errors or silently incomplete overlays.
2. **Inspection correctness:** preserve velocity/diameter values in fixed-pipe hover; add fixed-pipe legend semantics.
3. **Map interaction:** selection payload and element inspector with stale-selection handling.
4. **Topology completeness:** type-aware pump/valve rendering.
5. **Viewport and performance:** fit/reset behavior, zoom persistence, then representative benchmarks and trace batching only if measured necessary.

## 6. Proposed first implementation slice (for approval)

Implement only **coordinate validation and graceful degradation** in the schematic-map path:

- Define the accepted coordinate contract (finite numeric XY pair in model space).
- Detect missing/malformed/non-finite coordinates before constructing traces.
- Do not invent coordinates or imply geographic meaning.
- Keep renderable nodes/links visible where possible and show a concise diagnostic describing omitted elements.
- Add unit tests for complete, partial, missing, malformed, and non-finite coordinate cases.
- Keep hydraulic, optimization, and sandbox code untouched.

The separate result-array length guard can follow as a small companion slice or be handled immediately after this one. No application changes are authorized by this audit document; implementation should begin only after the user approves the proposed slice.

## 7. Files reviewed

- `src/wds_optimizer/app/network_map.py`
- `src/wds_optimizer/app/streamlit_app.py`
- `src/wds_optimizer/hydraulics/simulation.py`
- `src/wds_optimizer/api.py`
- `tests/test_network_map.py`
- `tests/test_prepare_problem_roundtrip.py`
- `docs/development/ui-visualization-mapping-roadmap.md`
