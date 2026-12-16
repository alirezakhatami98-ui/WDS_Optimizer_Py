# Network Map Selection and Element Inspector — Technical Design

**Status:** Historical design for the legacy Streamlit/Plotly implementation. The semantic node/link identity rules and read-only inspector field requirements remain valid inputs to the new browser-owned component. The user rejected the Slice C interaction experience after long white loading states. Do not extend the `st.plotly_chart(on_select="rerun")` / `st.rerun()` selection path. The replacement architecture is documented in `docs/development/network-map-frontend-component-architecture.md`.  
**Work branch:** `feature/ui-map`  
**Scope:** Select one currently rendered network element from the schematic map and inspect its model attributes and, when available, values from the selected experiment run.

> **Superseded implementation note:** Sections describing Plotly event plumbing, Streamlit session-state selection, and layout-shape overlays describe the legacy implementation, not the approved target architecture. Reuse the semantic identity and inspector data requirements; implement browser-local selection and inspection in the dedicated map component.

## 1. Current-state findings

The current map is built by `build_network_figure()` in `src/wds_optimizer/app/network_map.py` and rendered by `_render_map_tab()` in `streamlit_app.py`.

- Pipe geometry remains one Plotly line trace per pipe. A separate 16 px midpoint marker provides semantic pipe selection.
- Junctions, reservoirs, and tanks expose normalized `customdata` identities; pipe targets use the same `["link", name]` contract.
- The Streamlit chart uses `on_select="rerun"` and point selection. The app persists only the validated semantic identity.
- A pure read-only inspector in `app/map_inspector.py` renders model attributes and selected-run values below the map.
- Selected nodes/pipes receive non-interactive Plotly layout-shape overlays; hydraulic data traces are not rewritten.
- Plotly `uirevision` is stable across same-chart updates. Clearing selection remounts the chart to reset Streamlit's read-only selection state and may reset the viewport.
- Pumps and valves remain outside the current map because they are not rendered.
- The GUI optional dependency floor is Streamlit 1.35+, required for chart-selection events; headless dependencies remain Streamlit-free.

## 2. Proposed user experience

1. The user selects one visible junction, reservoir, tank, or pipe on the map.
2. The selected element is visually highlighted without removing the existing hydraulic coloring or fixed-pipe styling.
3. A compact **Selected element** inspector appears below the map (or in a dedicated adjacent panel if the existing tab layout supports it cleanly).
4. The inspector shows model-definition attributes and clearly separated selected-run values.
5. A clear-selection control returns the inspector to its empty state.
6. If no experiment/run is selected, model attributes remain inspectable and hydraulic result fields display an explicit unavailable state.

This is read-only inspection. It does not edit the WNTR model, change constraints, or trigger a hydraulic simulation.

## 3. Selection contract

### 3.1 Stable identity

Selection must be based on semantic identity, not Plotly trace order or point index.

Use normalized per-point `customdata` with a minimum identity tuple:

- `["node", "<element_name>"]` for junctions, reservoirs, and tanks.
- `["link", "<element_name>"]` for pipes.

Any additional values (for example pressure for hover) must follow the identity fields consistently. Existing hover templates must be updated to match the normalized shape without changing their visible meaning.

The Streamlit event adapter must validate the returned kind/name against the current WNTR model before accepting it. Never trust a client-returned name as an unchecked object lookup.

### 3.2 Selectable pipe target

A pipe is currently represented by a two-vertex line trace. Streamlit's Plotly selection API reports selected points; relying on line-segment hit testing or endpoint indices would make link identity ambiguous.

Proposed approach: add a dedicated selectable hit-target at each valid pipe's geometric midpoint. The target carries `["link", pipe_name]` in `customdata`, has no visible legend entry, and must not replace or alter the existing pipe line, color, hover, or fixed styling. Use a clearly discoverable, fixed-pixel marker (currently 16 px with a softened teal fill/outline) and a hover hint; do not make the hit target nearly transparent or suppress its hover.

This browser interaction is a release gate: verify that the hit-target can be selected with a normal point-selection click at practical zoom levels. Browser testing showed the initial near-transparent 9 px marker was not reliably clickable. The implementation uses a 16 px marker with a softened teal fill/outline and a click-to-select hover hint; the user confirmed that this target is selectable.

### 3.3 Node targets

Junction, reservoir, and tank markers remain the visible selection targets. Their custom data must carry the same normalized identity contract in every display mode. Pressure values, when present, remain additional hover/inspection data and must not displace the identity fields.

### 3.4 Streamlit event handling

Use the supported chart-selection interface:

- Stable chart key, e.g. `network_map_chart`.
- `on_select="rerun"`.
- `selection_mode="points"` for the initial single-element interaction.
- Read the returned event's `selection.points` and extract the semantic identity from `customdata`.

Initially support one selected element. If an event contains multiple selected points, resolve it deterministically (for example, the most recently returned point) or explicitly constrain the UI to single-point selection; do not silently show an arbitrary element. Box/lasso multi-selection and comparison are future scope.

Plotly selections reset when the figure changes, even when a key is provided. The app should persist only the normalized selected identity in Streamlit session state, not the full event object or WNTR objects. Revalidate it against the current network on every rerun. Clear it when a different network is loaded or when the selected identity no longer exists.

### 3.5 Dependency compatibility

The chart-selection API was introduced in Streamlit 1.35.0. Before implementation, update the GUI/dev/all optional dependency lower bounds from 1.30 to at least 1.35, or design and test an explicit compatibility fallback. Do not use `on_select` unconditionally while continuing to claim Streamlit 1.30 support.

The base/headless dependency set must remain Streamlit-free.

## 4. Inspector data contract

The inspector should be a small, pure view-model builder, tested independently from Streamlit rendering. Exact helper/module placement will be chosen after checking the WNTR object attributes used by the supported WNTR version.

### Junction

- Element name and type.
- Model-space X/Y coordinates, if valid.
- Elevation.
- Base demand where the WNTR model exposes it unambiguously.
- Selected-run pressure, only when the current run provides an aligned value.
- Pressure constraint status only when the relevant constraint is enabled and the comparison uses compatible units.

### Reservoir

- Element name and type.
- Model-space X/Y coordinates.
- Base head and configured head pattern, when present.
- Do not label reservoir head as simulated pressure.

### Tank

- Element name and type.
- Model-space X/Y coordinates.
- Elevation, initial/minimum/maximum level, diameter, and minimum volume where exposed by the WNTR model.
- Do not imply a current tank level unless the selected run result contract supplies it.

### Pipe

- Element name and type.
- Start-node and end-node names.
- Length, model diameter, roughness, minor-loss coefficient, and configured initial status where available.
- Fixed/variable status from the same snapshot used by the map.
- Selected-run velocity and selected solution diameter only when the selected run and snapshot arrays are aligned.
- Clearly distinguish model/configured diameter from optimized solution diameter.

Missing or unsupported attributes must be shown as unavailable, not guessed or silently replaced with zero. Display units must follow the same conversion helpers and unit metadata already used by the map.

## 5. Data integrity and state rules

- Reuse the already selected run's hydraulic arrays and solution vector. Do not rerun EPANET or recalculate hydraulics to populate the inspector.
- Call the existing alignment validation before associating positional result arrays with element names.
- Keep semantic IDs (kind/name) as the only persisted selected-element state; the chart-generation counter is UI plumbing used only to reset Plotly's read-only selection state.
- Do not persist WNTR objects, Plotly event objects, or positional indices in session state.
- A model change invalidates the selected element and remounts the chart to discard stale Plotly selection. A run change may retain the selected element but must refresh its run-derived values.
- If the selected element is absent from the current map because its coordinates are invalid, do not allow it to remain selected.
- Selection highlighting must be an overlay/style change only; it must not change hydraulic color scales or fixed-pipe semantics.

## 6. Implementation slices

### Slice A — Selection metadata and event adapter

- Normalize node custom data.
- Add pipe midpoint hit-targets.
- Enable Streamlit point selection with a stable chart key.
- Parse and validate semantic selection identity.
- Add focused unit tests for custom-data contracts and event parsing.
- Manually verify node and pipe selection in the browser.

### Slice B — Read-only inspector

- [x] Add pure element-inspection view-model construction in `app/map_inspector.py`.
- [x] Populate static model attributes for junctions, reservoirs, tanks, and pipes.
- [x] Add selected-run pressure/velocity/solution-diameter values using the already aligned, display-unit mappings; no hydraulic rerun is performed.
- [x] Render selected-state sections and explicit unavailable values below the map.
- [x] Add model-change invalidation and a clear-selection control. Clearing remounts the Plotly chart to reset its read-only selection state; viewport preservation is deferred to Slice C.
- [x] Verify automated tests and browser behavior locally (46 map, 12 inspector, 49 UI regression; user manual check successful).

### Slice C — Selection polish and regression

- [x] Add non-interactive layout-shape highlights for selected nodes and pipes; the pipe highlight is dotted/translucent so the configured pipe styling remains visible beneath it.
- [x] Soften the pipe midpoint target fill/outline while retaining its 16 px hit area and hover hint.
- [x] Add a stable Plotly `uirevision` for same-chart reruns and display-mode changes.
- [ ] Verify viewport preservation during selection and mode/run changes in the browser; Clear currently remounts the chart and may reset the viewport.
- Test switching display mode, selected run, and loaded network.
- Manually test normal click selection, hover, scroll zoom, pan, and reset in the supported browser.
- Run the focused map tests and the established UI regression suite.

## 7. Out of scope

- Rendering or selecting pumps and valves (they are not currently drawn).
- Multi-select, box/lasso workflows, selection-based filtering, or element comparison.
- Editing network attributes from the inspector.
- GIS/CRS conversion or geographic basemaps.
- Changes to hydraulic, optimization, sensitivity, or sandbox execution logic.
- Large-network rendering optimization; profile separately before changing trace architecture.

## 8. Acceptance criteria

- Every selectable map entity resolves to the correct semantic kind and name, independent of trace order.
- Pipe selection works from its line vicinity through the dedicated midpoint target, not by guessing from endpoint indices.
- The inspector never displays a result value from a misaligned vector or a different run.
- Static model attributes remain available in preview mode.
- Missing values and unsupported attributes are explicit.
- Switching network/run/mode cannot leave a stale or misidentified selection.
- Existing map coloring, hover content, fixed-pipe styling, and offline operation remain intact; viewport persistence across same-key updates and chart remounts must be manually verified.
- All focused tests pass and manual browser interaction is recorded separately from automated test results.
