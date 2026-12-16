# Network Map Frontend Component — Architecture and Prototype Plan

**Status:** Stage 1 payload contract verified on Windows. Stage 2 standalone SVG interaction is manually accepted by the user (selection, inspector, pan/zoom, fit/reset); real WNTR-payload verification remains open. Stage 3 hydraulic color encodings and legend are implemented in the browser prototype and await local validation.  
**Work branch:** `feature/ui-map`  
**Scope:** Replace the current rerun-driven Streamlit/Plotly network-map interaction with a browser-owned interactive map component, while retaining Streamlit as the application shell.

## 1. Decision and rationale

The network map is a primary engineering workspace in WDS Optimizer, not a decorative chart. Users must be able to select nodes and pipes repeatedly, inspect their properties, navigate the network, and change visual variables without waiting for the entire Streamlit application to rerun.

The current selection path is unsuitable for that interaction pattern:

1. `st.plotly_chart(..., on_select="rerun")` sends a selection event to Streamlit.
2. Streamlit reruns the application script, including the main page composition and tab rendering.
3. `_render_map_tab()` processes the event and calls `st.rerun()` when the semantic identity changes.
4. The map and surrounding UI are reconstructed again.

The user has now reported long white loading states after selecting elements. This is a blocking usability failure, even though the automated regression tests pass. The tests currently verify code contracts; they do not establish acceptable browser interaction latency.

**Architectural decision:** retain Streamlit for application navigation, forms, job orchestration, result selection, and dashboards. Treat the network map as a dedicated browser-side component with its own interaction state and renderer. Do not continue polishing the current Plotly selection overlays or adding more `st.rerun()` logic.

Plotly remains appropriate for ordinary charts and reporting. This decision is specific to the network map and does not require a wholesale frontend rewrite.

## 2. Goals

- Node and pipe selection, highlighting, and inspector updates happen locally in the browser.
- A click does not trigger a Streamlit rerun or a Python round trip.
- Pan, zoom, fit-to-network, and reset remain responsive and preserve viewport state through local selection changes.
- Use WNTR model-space XY coordinates as supplied; never assume they are longitude/latitude.
- Display junctions, reservoirs, tanks, and pipes with stable semantic identities.
- Preserve existing preview, pressure, velocity, diameter, fixed-pipe, and missing-data semantics.
- Keep the core schematic map usable offline; bundle frontend assets locally.
- Keep hydraulic, optimization, sensitivity, and sandbox computations outside the renderer.
- Retain a Python fallback during the prototype and rollout.

## 3. Non-goals for this prototype

- GIS, basemaps, CRS conversion, or geographic routing.
- Editing network topology or model attributes from the map.
- Running hydraulic simulations or optimization from a click.
- Replacing Streamlit pages, job orchestration, or non-map charts.
- Adding pumps/valves to the first prototype unless the current data contract already exposes them safely.
- Rewriting the hydraulic or optimization core.
- Premature performance optimization before profiling representative and synthetic networks.

## 4. Proposed component boundary

```text
Python / WNTR / application state
        |
        | validated, JSON-compatible map payload
        v
Streamlit application shell
        |
        | model/run/mode payload updates only
        v
Dedicated Network Map component (browser)
   |              |                 |
   |              |                 +-- local inspector
   |              +-------------------- local selection state
   +----------------------------------- pan / zoom / fit / rendering
```

The component receives a complete, validated display snapshot when the loaded model, selected run, display mode, units, or relevant constraints change. After that, pointer interaction is browser-local.

The component must not call Python for ordinary selection, hover, highlighting, or inspector updates. The inspector data required for currently supported element types is included in the payload. This avoids simply moving the same rerun bottleneck behind a different charting library.

A future, separately justified integration may send a semantic selection to Python for cross-page workflows. Such a message must be explicit and low-frequency; it must not be part of the ordinary click/hover path.

## 5. Renderer candidate and technology decision

### Primary prototype candidate: native SVG

The first bounded prototype uses native browser SVG with no frontend framework or runtime dependency. This is the simplest way to render the existing WNTR polyline geometry exactly, retain semantic IDs, and test browser-local interaction without adding a package manager, CDN, or framework. This is an explicit prototype choice, not a claim that SVG will meet every large-network performance target.

The standalone implementation is in `src/wds_optimizer/app/static/network_map_renderer.js` and its stylesheet. It currently provides schema-v1 validation, model-space node/pipe rendering, semantic single selection, a local read-only inspector, clear selection, pan, wheel zoom, fit/reset, and a small offline browser harness. Hydraulic color modes and legends are now implemented from the validated payload metadata. Viewport-preserving payload replacement, keyboard navigation, and Streamlit integration remain deferred.

Verify before accepting the renderer:
- Accurate placement and polyline geometry using model-space coordinates.
- Reliable node and pipe hit-testing, including close/parallel links.
- Selection changes clear the previous highlight and do not alter the viewport.
- Readable labels and inspector values at multiple zoom levels.
- Pan/zoom does not accidentally select an element.
- Responsiveness and memory on representative and synthetic network sizes.
- Bundled/offline operation and compatibility with supported Windows browsers.

### Escalation candidates: Canvas or graph libraries

If SVG misses measured performance or interaction targets, profile Canvas and then a graph library such as Cytoscape.js. Do not add a renderer dependency before prototype measurements identify a concrete limitation.

### Existing Plotly map

Keep the current Plotly implementation available as a temporary fallback and comparison baseline. Do not invest further in its selection overlays or rerun-driven selection state while the component prototype is being evaluated.

## 6. Python-to-browser data contract

Create a pure Python adapter that converts the loaded WNTR model and the currently selected display/run data into a JSON-compatible payload. Do not serialize WNTR objects, pandas objects, solver objects, file handles, or arbitrary Python instances.

The initial schema should be versioned and conceptually contain:

| Field | Meaning |
|---|---|
| `schema_version` | Explicit payload schema version |
| `model_revision` | Stable identity for the loaded network snapshot |
| `view_revision` | Identity for the selected run, mode, units, and visualization inputs |
| `coordinate_space` | Explicitly `model_xy`; never imply geographic coordinates |
| `units` | Units for all displayed hydraulic and geometric values |
| `nodes[]` | Node ID, type, x/y, label, inspector model fields, and optional run fields |
| `links[]` | Pipe ID, start/end node IDs, display geometry, inspector model fields, and optional run fields |
| `visualization` | Mode, variable, display unit, color domain/scale, enabled constraints, and missing-value style |
| `diagnostics[]` | Omitted elements and coordinate/data validation warnings |

### Identity rules

- Node identity: `{kind: "node", id: "<WNTR node name>"}`.
- Pipe identity: `{kind: "link", id: "<WNTR link name>"}`.
- Names are opaque identifiers; do not derive identity from trace order, array position, or display label.
- The adapter must validate uniqueness and endpoint references before emitting the payload.

### Value and styling rules

- Include only values that have passed the existing result-alignment and finite-value validation.
- Preserve unavailable, missing, and invalid states distinctly; never replace them with zero.
- Keep configured/model diameter distinct from optimized solution diameter.
- Keep fixed/variable design status explicit when an optimization snapshot provides it; otherwise report unavailable.
- Python remains authoritative for unit conversion, constraint interpretation, and engineering status. The browser performs presentation mapping only.
- The payload must state the active variable, unit, domain, and constraint context so colors and legends are reproducible and interpretable.
- The browser must not independently recompute hydraulic or optimization quantities.

### Revision and state rules

- `model_revision` changes when the actual network content/topology/coordinates change. A content digest is preferred over the current path + modification-time + file-size token.
- `view_revision` changes when selected run/result data, display mode, units, or active visualization constraints change.
- A local selection must survive a `view_revision` update if its semantic identity still exists in the new payload.
- A model revision change clears selection and resets the viewport to the new network fit.
- Selection and viewport changes must not mutate the payload or WNTR model.

### 6.1 Stage 1 adapter implementation

The first adapter is implemented in `src/wds_optimizer/app/map_payload.py`:

- Public entry point: `build_network_map_payload(...)`.
- Schema version: `1`.
- Output is plain JSON-compatible dictionaries, lists, strings, finite numbers, booleans, and nulls.
- Node and link identities are semantic names, never renderer indices.
- Pipe records include source/target identities and the ordered model-space polyline geometry (start point, valid intermediate WNTR vertices, end point).
- Supported visible nodes are junctions, reservoirs, and tanks; supported links are pipes.
- Coordinates are explicitly model-space XY. Invalid-coordinate nodes and incident pipes are omitted with diagnostics.
- Numeric model/run values carry `value`, `unit`, and a status of `available`, `missing`, or `invalid`. Multi-category junction demand is represented explicitly rather than collapsed to an arbitrary scalar.
- Pipe model diameter and optimized solution diameter are separate fields.
- Fixed/variable design status is explicit when a fixed-pipe set is supplied; otherwise it remains null.
- Hydraulic mappings are expected to be keyed by WNTR element name and expressed in display units. The caller must first validate positional vector alignment with `validate_map_result_alignment`.
- Unknown result/fixed-pipe names, unsupported display modes/units, and invalid constraints fail closed with `ValueError`.
- Non-finite result values are represented as invalid and reported in diagnostics; they are never serialized as NaN or silently converted to zero.
- `model_revision` is a SHA-256 digest of the raw model-space network definition and is independent of display mode, run values, and display units.
- `view_revision` changes with display units, visualization mode/constraints, run values, run label, and fixed/variable design state.

Contract tests are in `tests/test_map_payload.py`. They cover schema/JSON serialization, semantic identities/endpoints, pipe intermediate vertices, model attributes, run values, missing/invalid values, partial coordinates, revision behavior, unknown identities, and unit/constraint validation. These tests have been authored but still require execution in the user's Windows environment before Stage 1 is marked verified.

## 7. Browser-side interaction contract

The component owns:
- Current selected semantic identity (single selection in the first prototype).
- Selected node/pipe highlight.
- Inspector visibility and content.
- Hover target and tooltip.
- Zoom, pan, fit, and reset state.
- Keyboard-accessible selection where supported by the chosen renderer.

On selection:
1. Resolve the clicked element's semantic identity from its data.
2. Update the selected identity in local component state.
3. Update only the affected element's visual style.
4. Render the inspector from the payload already in memory.
5. Do not call Streamlit's component-value setter for ordinary selection and do not request a Python rerun.

On payload update:
1. Validate `schema_version` and required fields.
2. Replace or update renderer data.
3. Preserve selection if the same identity remains valid.
4. Refresh inspector values from the new payload.
5. Preserve viewport for same-model updates; fit/reset only for a new model or explicit user request.

Clear selection is local and must not remount the entire Streamlit chart or reset the viewport.

## 8. Streamlit integration and packaging

- Implement the map as a separately packaged Streamlit custom component with bundled frontend assets.
- Keep the initial implementation compatible with the repository's supported Streamlit floor (`streamlit>=1.35`) unless a concrete component API requirement proves otherwise. If a higher floor is necessary, document the reason and assess the upgrade separately.
- Prefer the simplest stable custom-component integration. Do not introduce a full React application framework unless the renderer requires it.
- No runtime CDN dependency, remote font, tile server, or external network request is permitted for the core map.
- Python integration should be a thin adapter: build payload, pass payload to component, handle model/run updates.
- Keep the component isolated from `streamlit_app.py`; the page should not contain renderer-specific event plumbing.
- Keep the existing Plotly map available behind a temporary fallback switch until acceptance criteria are met.

## 9. Prototype stages

### Stage 0 — Baseline measurement and current-path freeze

- Record the current branch revision and existing map test results.
- Profile the current map's initial render and click-to-inspector interaction in the browser.
- Record network size, browser, hardware, and observed latency/loading behavior.
- Freeze further visual changes to the old Streamlit selection path.

### Stage 1 — Payload adapter and contract tests

- Define typed Python structures or a clearly validated schema for the payload.
- Build a pure adapter from WNTR + validated display values to JSON-compatible data.
- Test identity uniqueness, coordinate validation, endpoint integrity, result-vector alignment, units, missing values, fixed-pipe state, and schema version.
- Add fixture-based tests using the existing Hanoi, NYTP, and TwoLoop networks where available.

### Stage 2 — Minimal browser component

- [x] Add a dependency-free SVG renderer under `app/static/`.
- [x] Add a standalone browser harness with a representative schema-v1 network fixture.
- [x] Implement schema validation, model-space pipe polylines, node glyphs, semantic single selection, local inspector, clear, pan, wheel zoom, fit, and reset.
- [ ] Run JavaScript syntax validation on Windows.
- [ ] Manually verify node/pipe selection, previous-highlight removal, inspector accuracy, pan/zoom, and fit/reset in the browser.
- [ ] Confirm ordinary selection stays entirely inside the renderer (no Streamlit integration exists in this stage).
- [ ] Evaluate geometry and hit-testing on a real WNTR-generated payload before adding integration.
- [ ] Keep all assets bundled for offline use.

### Stage 3 — Hydraulic visual encodings

- Add preview, pressure, velocity, and diameter modes.
- Preserve fixed-pipe styling and actual hydraulic values.
- Add legends, units, constraint context, and missing-data styling.
- Verify that mode/run updates preserve semantic selection and viewport where appropriate.

### Stage 4 — Comparative performance and acceptance

Benchmark:
- Existing Plotly map baseline.
- Native SVG prototype.
- Canvas or Cytoscape.js only if SVG misses the measured performance or interaction requirements.

Use existing benchmark networks plus deterministic synthetic networks at approximately 1k, 5k, and 10k node/link scale. Record browser, hardware, payload size, initial render time, selection latency, pan/zoom behavior, and memory observations. Do not report a performance improvement without measurements from the same environment and dataset.

Initial product targets (to be confirmed against the user's machine and actual networks):
- Selection highlight + inspector update: p95 at or below 100 ms on a 5k-element test network.
- Initial rendering: at or below 2 seconds on that same test network.
- No full-page white loading state or Python rerun on ordinary selection.
- Pan/zoom remains usable during normal interaction.
- Correctness and display parity take precedence over a raw speed score.

### Stage 5 — Controlled integration

- Add a feature switch to select the new component or the legacy Plotly map.
- Run the existing network-map, inspector, GUI regression, and upload tests.
- Manually verify representative small and large networks.
- Promote the component only after the user accepts the interaction and the measured performance targets are met.
- Retain the fallback until the new component is stable.

## 10. Acceptance checklist

- [ ] A click on a junction selects it immediately and updates the inspector locally.
- [ ] A click on a pipe selects it immediately and updates the inspector locally.
- [ ] Switching from a pipe to a node removes the old highlight.
- [ ] Switching from a node to another pipe removes the old highlight.
- [ ] Clear selection removes the highlight without resetting the viewport.
- [ ] Ordinary selection does not rerun Python or rebuild the Streamlit page.
- [ ] Zoom, pan, fit, and reset work with no unintended selection.
- [ ] Selection persists across run/mode updates when the model identity is unchanged.
- [ ] A changed model invalidates stale selection.
- [ ] Pressure, velocity, diameter, fixed-pipe, units, and missing-value semantics match the validated Python payload.
- [ ] Offline operation works with no CDN or remote tile requests.
- [ ] Automated tests and browser checks pass on the supported Windows environment.

## 11. Explicitly deferred

- GIS and CRS-aware basemaps.
- Pumps and valves, until their display and inspector contracts are designed.
- Multi-selection, editing, and topology mutation.
- Cross-page selection synchronization.
- Full migration away from Streamlit.
- Production renderer choice before prototype measurements.

## 12. Change control

This architecture supersedes the prior assumption that Streamlit Plotly selection plus `st.rerun()` is the long-term map interaction design. The previous Slice A/B work remains useful as a source of semantic identity and inspector field requirements. The Slice C overlay approach is not accepted as the final interaction architecture.

No hydraulic, optimization, sensitivity, or sandbox code is in scope. Keep the renderer isolated from the Streamlit entry point until its standalone browser behavior is verified.
