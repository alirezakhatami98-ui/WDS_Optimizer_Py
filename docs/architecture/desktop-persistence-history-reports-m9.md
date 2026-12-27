# Desktop Persistence, History & Reports — M9

**Status:** M9.1–M9.4.2 are implemented and locally validated. M9.5 metadata-only execution-failure history is implemented and regression-tested; the final manual application/OS restart acceptance check remains open.
**Base:** `feature/tauri-python-m8-results-stabilization`
**Implementation branch:** `feature/tauri-python-m9-persistence`

## Objective

Make desktop experiments durable across application restarts, browsable as a history, reopenable without rerunning optimization, and exportable as reproducible artifacts.

M9 is a persistence and presentation milestone. It must not change optimizer algorithms, hydraulic calculations, feasibility rules, or best-run selection.

## Existing capabilities to reuse

The Python codebase already contains substantial persistence/reporting primitives:

- `OptimizationResult.to_json(include_inputs=True)` builds a versioned, self-contained JSON snapshot and can embed the exact INP, diameter, and cost input contents.
- `wds_optimizer.persistence.snapshot` provides snapshot construction, JSON save/load, and `restore_experiment`.
- `wds_optimizer.history` provides `HistoryEntry`, stable entry IDs, automatic naming, JSON serialization, and single-entry/history load-save functions.
- `OptimizationResult.to_csv()` and `to_excel()` produce run-level exports.
- `OptimizationResult.to_report_zip()` produces the full report bundle, but report generation requires the optional Matplotlib dependency (`wds-optimizer[report]`).

These are the compatibility baseline, not a reason to duplicate the Python data model in TypeScript. Before implementing a desktop persistence operation, extend or adapt these primitives where possible and add contract tests around any new behavior.

## Architecture decisions

1. **Python owns scientific serialization and restoration.** React must not reconstruct an optimizer result from presentation DTO fields. The desktop adapter translates versioned IPC requests and responses; it does not recalculate scientific data.
2. **Use SQLite from Python's standard library for the local history catalog.** This avoids a new native/Rust database dependency and gives atomic transactions, indexed history queries, and schema migrations. SQLite stores immutable experiment snapshot JSON plus indexed metadata; it is not a second scientific source of truth.
3. **Keep portable snapshots as JSON.** The existing snapshot format remains the interchange format for explicit save/open and future sharing. The local SQLite catalog is the desktop's searchable history, not a proprietary replacement for portable snapshots.
4. **Use the Tauri application-data directory.** The Rust host resolves the platform app-data directory and passes it to the Python adapter through a dedicated environment variable. The adapter must not infer the persistent location from the process working directory. Development and packaged modes must use the same path contract.
5. **Archive the exact input provenance.** A stored experiment must preserve input contents (or clearly record that embedding was declined/unavailable), original display paths, and SHA-256 fingerprints. Reopening must never silently substitute a different file found at the old path.
6. **Validate on write and read.** Enforce snapshot schema/version, bounded payload sizes, safe JSON, valid IDs, and input digest consistency. Unknown future versions must fail with an actionable diagnostic; never partially load them.
7. **Make writes crash-safe.** SQLite writes use transactions. Snapshot export to a user-selected path uses a temporary sibling file, flush/close, then atomic replacement where supported. Never report success before the write completes.
8. **Do not silently delete history.** Delete is an explicit user action with confirmation. Rename changes display metadata only; stored scientific data remains immutable.
9. **Reports remain optional.** CSV and XLSX use existing Python export methods. ZIP report generation is exposed only when the optional reporting dependency is available; missing Matplotlib yields a clear install/build diagnostic and must not break the rest of the app.
10. **No automatic cloud sync or telemetry.** M9 data remains local unless the user explicitly exports a portable file.

## Data model baseline

The local catalog should use a small, versioned schema. Initial logical entities:

- `experiments`: stable experiment ID, display name, creation timestamp, terminal status, network name, input fingerprints, algorithms, requested/completed run counts, best-run summary, snapshot schema version, and immutable snapshot JSON.
- `app_metadata`: database schema version and migration metadata.

Avoid storing duplicate per-run scientific columns unless required for indexed filtering. The snapshot JSON remains canonical; metadata columns are a query index and must be derivable/checked against the snapshot.

The exact schema, indexes, retention behavior, and migration policy must be finalized in M9.1 tests before UI work begins.

## M9.1 — Persistence contract and storage foundation

**Goal:** Establish a durable, testable storage boundary before wiring UI.

- [x] Inspect and document the existing snapshot/history formats and backward-compatibility constraints.
- [x] Define a versioned desktop archive envelope that carries the full Python snapshot, source-input fingerprints, and desktop metadata without modifying scientific values.
- [x] Implement the standard-library SQLite repository foundation with schema versioning, transactional insert/rename/delete, indexed list/search, and bounded snapshot reads.
- [x] Resolve the persistent data directory from the Tauri host and pass it to the adapter in both development and packaged modes.
- [x] Add atomic portable snapshot save and validated snapshot open primitives (native file-dialog IPC wiring remains pending).
- [x] Add initial IPC operations for bounded history listing, item retrieval, rename, and explicit deletion.
- [ ] Complete local validation for first-run DB creation, reopen after process restart, duplicate IDs, rename, delete, corrupt/truncated rows, unknown schema versions, migration, and failed-write rollback.
- [ ] Add tests proving embedded inputs are byte/content-identical to the files used for the experiment and that missing/changed external paths are never silently substituted.

Acceptance: storage can create, close, reopen, query, and validate experiment archives without a live optimization process; failed operations leave the previous durable state intact.

## M9.2 — Automatic experiment history

**Goal:** Preserve each terminal experiment and make prior results inspectable.

- [x] Archive completed and user-cancelled experiments automatically after the terminal result has passed DTO validation.
- [x] Record execution failures with request/config metadata and bounded diagnostics even when no usable result snapshot exists; distinguish these from result-bearing experiments.
- [x] Add an initial History panel with text search, status filter, metadata details, and pagination. Sorting and dedicated date/algorithm/network filters remain pending.
- [x] Support rename and explicit delete with confirmation.
- [x] Open a historical experiment into Results Analysis without rerunning optimization through Python snapshot restoration and the existing versioned desktop DTO builder.
- [x] Preserve the current live experiment when opening a historical result; historical selection is held in a separate AppState slot, has an explicit return-to-live action, and a newly started optimization returns the Results panel to live mode.
- [ ] Show source-input availability and fingerprint status; never imply an archived result is reproducible if required inputs are absent.
- [ ] Test restart persistence, empty history, large history, corrupt record isolation, and historical/live selection boundaries in the full Windows desktop workflow.

Acceptance: after closing and reopening the desktop app, the user can find and inspect a prior result with the same run records, convergence, design, hydraulic values, units, and provenance.

## M9.3 — Portable snapshots and project handoff

**Goal:** Allow users to save, reopen, and transfer experiments independently of the local history database.

- [x] Save the selected experiment as a portable versioned JSON snapshot using the established Python snapshot contract; archive provenance and input fingerprints are embedded in the reserved desktop metadata extension.
- [x] Open supported snapshot versions 0.3.0 and 0.4.0; reject unknown versions and inconsistent archive provenance before import.
- [x] Use Tauri native open/save dialogs and actionable validation errors for open/save.
- [x] Preserve embedded input contents and archive SHA-256 fingerprints through export/import; snapshots without embedded input content retain unavailable fingerprints rather than substituting files.
- [ ] If a snapshot has no embedded inputs, ask the user to locate each missing input explicitly; verify fingerprints before treating them as the original source.
- [x] Never overwrite an existing export file; atomic no-overwrite write fails safely and asks the user to choose another filename.
- [x] Add portable provenance round-trip, legacy metadata derivation, mismatch rejection, and adapter import/export contract tests. Full scientific DTO round-trip remains part of local validation.

Acceptance: save → close app → open snapshot restores the same inspectable scientific result without rerunning the optimizer or relying on stale absolute paths.

## M9.4 — Exports and reproducibility reports

**Goal:** Expose the existing Python export formats from the desktop.

- [x] Export all recorded runs to UTF-8-with-BOM CSV, including fixed headers for empty experiments and explicit missing/non-finite values.
- [x] Export a Summary sheet and one safely named, collision-resistant worksheet per algorithm to XLSX.
- [x] Generate the existing ZIP report with figures and data for live and historical experiments when the reporting extra is installed.
- [x] Make report availability discoverable in Results Analysis and History; provide an actionable Matplotlib installation diagnostic when unavailable.
- [x] Ensure CSV/XLSX exports can target either the current live result or a historical experiment restored from its Python snapshot.
- [x] Use native save dialogs, safe filenames, temporary sibling files, and atomic no-overwrite creation.
- [ ] Test exported files for expected sheets/columns, Unicode paths, and failure cleanup on Windows.

Acceptance: users can export CSV, XLSX, portable JSON, and (when enabled) the full ZIP report for a selected historical or current experiment.

## M9.5 — Integration and stabilization

- [x] Verify automatic history insertion for success, partial completion, and cancellation (archive-builder regression coverage; existing History workflow manually exercised).
- [x] Verify execution failures are represented without fabricating a result (automated coverage and Windows manual validation passed; failed record and absence of Restore/Export were confirmed).
- [ ] Verify history survives a full application close/reopen and operating-system restart. SQLite repository reopen/round-trip is covered by `test_archive_survives_store_reopen_and_roundtrips`; the user has not explicitly confirmed the full Windows desktop restart workflow yet.
- [x] Verify opening a historical result does not mutate the live network or trigger a new optimization (historical/live isolation was manually accepted in the M8/M9 desktop workflow).
- [x] Verify current and historical experiment selection cannot become cross-attributed (M8.3/M8.4 attribution safeguards and desktop acceptance were validated).
- [x] Verify portable snapshot round-trip and backward compatibility (M9.3 manual workflow and automated legacy/provenance round-trip tests passed).
- [x] Verify CSV, XLSX, and optional ZIP exports for both current and historical results (M9.4.1/M9.4.2 desktop workflows were manually accepted).
- [x] Run focused Python persistence/adapter tests, full Python suite, frontend tests/build, Rust cargo check, and Windows Tauri manual acceptance. Latest confirmed results: focused Python persistence/export tests 85 passed; full Python suite 1234 passed, 1 skipped, 8 deselected; frontend Results tests 24 passed; Vite/TypeScript build and `cargo check` passed; Tauri app launched successfully; `git diff --check` clean.
- [x] Update architecture docs and acceptance checklist to reflect confirmed implementation and validation evidence.

## Explicitly out of scope

- Cloud synchronization, accounts, remote databases, collaboration, and telemetry.
- Automatic discovery or relocation of source files.
- Re-execution of historical experiments from the history panel (loading configuration for a new run may be considered later).
- Scientific algorithm, solver, objective, constraint, or result-selection changes.
- Full project workspace/session layout persistence unless separately approved; M9 archives experiments and portable snapshots, not arbitrary Dockview layouts.
- Advanced cross-experiment statistical comparison (M11).
- Plugin import/trust management (M10).

## Validation principles

- The persisted snapshot, not the UI summary, is the source of truth.
- A historical result must be read-only; editing a configuration and running again creates a new experiment.
- Best-run hydraulic arrays retain their explicit run attribution from M8.
- Missing, invalid, unavailable, or non-converged values remain explicit after save/load.
- Any schema migration must be deterministic, tested, and non-destructive.
- No silent data loss, silent input substitution, or silent scientific-value normalization is permitted.


### Snapshot numeric fidelity follow-up
- Python snapshots can contain IEEE-754 NaN, positive infinity, or negative infinity (the standard Python JSON encoder may emit these non-standard JSON tokens).
- Desktop archives encode these values as explicit tagged JSON objects under the reserved __wds_optimizer_nonfinite_float_v1__ key and mark the snapshot with __wds_optimizer_snapshot_encoding__ = tagged-nonfinite-v1.
- decode_snapshot_nonfinite_floats restores the exact non-finite float category for a future snapshot activation path. Finite values are unchanged; no non-finite value is silently converted to zero or null.
- Reserved-key collisions and malformed tags are rejected. The archive itself remains strict finite JSON (allow_nan=False).


### Historical result restoration follow-up
- The History panel now offers **Open in Results Analysis** for archives that contain a scientific snapshot.
- Python decodes the archive's tagged non-finite values, restores the existing `ExperimentResult` model through `restore_experiment`, and builds the same versioned desktop DTO used by live optimization. React never reconstructs scientific results from snapshot fields.
- The archived result is stored separately from `optimization.result`; browsing or opening history does not overwrite the live result. The Results panel identifies historical mode, supports a separate selected-run ID, and offers an explicit return-to-live action. Starting a new optimization exits historical display mode.
- Historical engineering tables are read-only and cannot change the active network selection. The current network/map is not replaced by historical data.
- The archive's INP SHA-256 fingerprint is compared with the currently loaded INP digest and the result view reports match, mismatch, or unverified status. Compatibility is invalidated if the network changes after opening. A match does not make the historical view editable or trigger any network mutation.
- Historical experiment elapsed time is retained in a reserved desktop metadata extension inside newly created archive snapshots. Older archive entries without that extension display the value as unavailable.
- The adapter sends only bounded result DTO and archive metadata to the frontend; the full snapshot remains in Python/SQLite.
- Added focused tests for DTO fidelity, original timestamp, elapsed time, non-finite convergence gaps, missing best-run rejection, and INP fingerprint matching/mismatch. Local execution is still required.

### Portable snapshot implementation notes
- The History panel provides **Import snapshot** and **Export portable snapshot** actions backed by Tauri's native file dialogs.
- Export writes the existing Python snapshot root (`version`, `problem`, `experiment`, `best`, `hydraulics`, and embedded `inputs`) rather than serializing the React DTO. The reserved `__wds_optimizer_desktop_metadata_v1__` extension carries the local archive identity, display metadata, status, and original input fingerprints.
- IEEE-754 non-finite values remain represented by the existing reversible tagged encoding, so portable files remain strict finite JSON.
- Import accepts supported Python snapshot versions 0.3.0 and 0.4.0. It validates metadata consistency and runs the same Python restoration/DTO validation used by History before committing the archive to SQLite. Duplicate experiment IDs are rejected; imports never overwrite an existing history entry.
- Export uses an atomic no-overwrite write. If the chosen destination already exists, the operation fails without changing that file; choose a new filename to export.
- When importing a legacy snapshot without the desktop provenance extension, archive metadata is derived from its Python experiment/result sections. Missing embedded inputs remain unavailable; the application does not search old absolute paths or substitute local files.

### M9.4.1 — Tabular export implementation notes
- Results Analysis exposes CSV and XLSX export for the live experiment and for the currently opened historical experiment. History details also exposes CSV/XLSX export for any archived snapshot.
- The Python adapter remains the export boundary. Live exports use the in-memory authoritative `OptimizationResult`; historical exports validate and restore the versioned Python snapshot and pass its `ExperimentResult` to the existing Python exporters. The frontend DTO is never used to reconstruct tabular scientific data.
- CSV includes every recorded run, a stable header even when there are no run records, UTF-8 with BOM for Excel Unicode compatibility, status, feasibility, cost, NFE, hydraulic simulation count, elapsed time, NFE-to-best, seed, and error text. Missing/non-finite cost and time values remain empty rather than becoming zero.
- XLSX includes a Summary sheet plus a per-algorithm run sheet. Worksheet names are sanitized to Excel's character/length constraints and made unique after sanitization.
- Export files are written through a temporary file in the selected destination folder. If the native save dialog returns a destination after its overwrite confirmation, Python atomically replaces the old file with os.replace; without explicit confirmation, existing files are preserved. This keeps the Windows prompt and backend behavior consistent.
- ZIP report generation is implemented in M9.4.2. Historical ZIP reports use only embedded input content staged in a private temporary directory; stale absolute paths are never followed.


### M9.4.2 — Reproducibility ZIP report implementation notes
- Results Analysis exposes ZIP report export for the live experiment and the currently opened historical experiment. History details also exposes ZIP report export for any archived record with a scientific snapshot.
- ZIP generation runs in Python and reuses the existing report builder: REPORT.md, README.txt, experiment.json, summary/run/statistics/engineering CSV files, and generated PNG figures. React never assembles report contents from display DTO fields.
- The desktop adapter captures a live experiment through its authoritative Python snapshot or restores a validated historical snapshot. Historical report generation uses only the three embedded input contents in that snapshot, staged in a private temporary directory for the existing path-based report builder. It never follows old absolute input paths or substitutes files from the current workspace.
- If embedded network, diameter, or cost input content is absent, ZIP generation fails with an explicit diagnostic rather than producing a misleading or incomplete reproducibility package. Missing hydraulic vectors remain unavailable (not zero); report tables label unavailable junction pressures explicitly.
- The adapter reports whether Matplotlib is installed. When unavailable, ZIP export is disabled and the UI displays `pip install wds-optimizer[report]`; runtime import failures return the same actionable guidance.
- Focused ZIP/report tests and the Windows live/historical export workflow were completed successfully; the full Python suite, frontend build, Rust check, and Tauri launch were also confirmed by the user.
- ZIP files use the same native Save dialog overwrite confirmation and atomic sibling-temporary-file replacement as CSV/XLSX exports. Report-generation diagnostics are written to stderr, never to the JSONL IPC stdout stream. Snapshot and required-input packaging failures abort report generation instead of silently emitting an empty snapshot or omitting an input.
- Focused tests cover embedded-input-only historical generation, missing-input rejection, ZIP overwrite safety, adapter export, and report dependency discovery. Windows local validation remains required.

### M9.4.1 follow-up — overwrite confirmation and network browsing
- The native Save dialog's Windows Replace confirmation is now honored. A returned path is treated as explicit approval; Python writes to a sibling temporary file and uses atomic os.replace. A request without the explicit confirmation flag cannot overwrite an existing destination.
- The Python Engine panel now provides a native Browse button for .inp network files, using the same Tauri file-dialog plugin as the diameter and cost file pickers. The selected path updates the existing inpPath configuration field; loading remains an explicit separate action.


### M9.5 — Metadata-only execution failure records
- A valid optimization request that reaches OptimizationRequest construction and then raises before returning an OptimizationResult is inserted into local history as failed, or cancelled when the cancellation signal is set.
- These records have snapshot = null; they do not contain a fabricated Python experiment, run record, cost, feasibility value, or scientific result.
- The archive retains the bounded diagnostic, input paths and SHA-256 fingerprints, algorithms, runs per algorithm, requested run count, seed, population size, maximum generations, diameter unit, constraints, fixed-pipe indices, constraint policy, and algorithm-specific parameters.
- Initial request/preflight validation failures are not archived. Exceptions after an OptimizationResult exists are not converted into metadata-only failure records; the original result path remains authoritative.
- SQLite schema v2 adds a failure_json column through a transactional, additive v1→v2 migration. Existing rows receive a JSON null failure value and retain their original snapshots and metadata.
- History details show the diagnostic and captured request configuration. The History list refreshes when an optimization terminal error is received. Result restoration and all scientific exports remain unavailable for metadata-only records.
- Automated tests cover failed/cancelled classification, no-snapshot persistence, diagnostic/configuration round-trip, diagnostic bounds, adapter exception-path gating, and non-destructive schema migration. The user manually confirmed that a malformed diameter input creates a `failed` History entry with diagnostic/configuration details and no Restore/Export actions. Focused tests, the full Python suite, frontend build/tests, Rust check, and Tauri launch passed.
