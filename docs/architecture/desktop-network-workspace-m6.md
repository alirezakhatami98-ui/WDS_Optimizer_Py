# Desktop Network Workspace — M6

## Objective

Deliver a coordinated, read-only network workspace for the desktop application. Python/WNTR remains the authority for network loading, model interpretation and hydraulic calculations. React owns presentation and interaction state; the local SVG renderer owns map drawing and viewport interaction.

## Data contract

The versioned schema-v1 map payload is produced by `wds_optimizer.app.map_payload.build_network_map_payload`.

It exposes two projections:

- `nodes` and `links`: elements with valid drawable coordinates/geometry, consumed by the map renderer.
- `inventory.nodes` and `inventory.links`: the complete supported model inventory, including elements whose coordinates or geometry are unavailable.

The inventory projection is the source for Explorer and Inspector. The drawable projection is the source for the SVG map. Missing coordinates must never cause an otherwise supported model element to disappear from the inventory. Coordinate provenance is checked against the source INP file so WNTR's default coordinate values are not mistaken for explicit model coordinates.

The workspace does not issue duplicate network-load requests, parse the INP independently in React, or alter the scientific engine.

## M6.1 — Coordinated network explorer and inspector

- Add a Network Explorer grouped by junctions, reservoirs, tanks and pipes.
- Add a standalone Inspector for identity, model attributes and run values.
- Keep one selected-element identity in central application state.
- Synchronize selection among Explorer, SVG map and Inspector.
- Extend the renderer API with selection callbacks and programmatic selection.
- Keep map rendering and all bundled assets local.

## M6.2 — Complete model inventory

- Preserve all supported nodes and pipes independently of drawable map geometry.
- Keep invalid/missing coordinate elements visible in Explorer and Inspector.
- Distinguish absent coordinate records from explicit coordinates at the origin.
- Reject incomplete coordinate records with actionable INP line context.
- Document the separation between complete inventory and drawable map projection.

## M6.3 — Network interaction and usability

- Support free-text search across element identity, labels, type and pipe endpoints.
- Support field-qualified search: `id:`, `name:`, `type:`, `from:` and `to:`. Multiple terms are combined with AND semantics.
- Defer filtering work while the user is typing.
- Bound initial Explorer DOM rendering to 100 items per group and expose progressive “Show more” navigation.
- Report matching counts and a clear no-results state.
- Keep the selected Explorer item visible when it is present in the current result set, pinning it within the group page limit.
- When an Explorer selection is drawable but outside the current map viewport, pan the map to reveal it without resetting the user's zoom level. Do not pan for inventory-only elements.
- Preserve selection across map-mode remounts and clear stale map highlights for inventory-only selections.
- Calculate map viewport bounds iteratively rather than spreading large coordinate arrays into function arguments.

## M6.4 — Integration and stabilization

- Validate the full Python test suite, desktop TypeScript/Vite build and Rust checks.
- Verify Explorer search semantics, progressive rendering, selection synchronization and map navigation.
- Verify inventory-only selection, map-mode changes, network replacement, clearing and disconnect.
- Verify map pan/zoom/fit behavior and standalone renderer compatibility.
- Confirm that no scientific calculations, optimization behavior, plugin execution or INP contents are changed by the workspace.

## Acceptance checks

1. A loaded INP populates Explorer from the complete inventory, including elements without valid map coordinates.
2. Free-text and field-qualified searches return the expected node/pipe results; multiple terms use AND semantics.
3. Large result groups initially render no more than 100 rows and can be expanded incrementally.
4. Selecting an Explorer result updates Inspector and highlights the corresponding drawable map element.
5. Selecting an element outside the map viewport pans it into view without changing the current zoom scale.
6. Selecting an inventory-only element updates Inspector without leaving an unrelated map highlight.
7. Selecting on the map updates Explorer and Inspector; clearing selection clears all three views.
8. Map visualization-mode changes preserve the selected identity.
9. Replacing, clearing or disconnecting a network cannot leave a stale selected element.
10. The standalone map demo and local renderer continue to work without a runtime CDN.
11. No changes are made to WNTR/EPANET calculations, optimization behavior, algorithm APIs, plugin execution or INP files.
