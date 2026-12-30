# M11.6 — Sensitivity Batch Reports & Export

## Objective

Export durable Desktop sensitivity batches from History as human-readable Markdown
or spreadsheet-friendly CSV. Reports are generated from the persisted batch
archive, not from transient React state or an in-memory execution object.

## Scope and invariants

- Reuse the authoritative Python report functions in
  `wds_optimizer.reporting.sensitivity`; do not reimplement scientific
  statistics, recommendations, or report formatting in TypeScript or Rust.
- Export works for completed, cancelled, and failed terminal batches.
- Include every planned point, including `NotStarted`, `Cancelled`,
  `Failed`, `Partial`, and `AllInfeasible`. Infeasibility is not an
  execution error.
- Explicitly disclose batch status, completed/total point counts, run count,
  seed, network name, and elapsed time. Markdown also includes point-level
  errors and a clear incomplete-run note where applicable.
- Export reads the batch header and all point records from SQLite by batch ID.
  It must not depend on the selected History page, the loaded network, or a
  still-running in-memory result.
- Keep the existing optimization export requests and output formats unchanged.
- No PDF/ZIP dependency, cloud service, telemetry, or new Python package.
- Use the existing native Tauri save dialog and Python atomic-save helper.
  Python validates the extension and the explicit overwrite confirmation.

## IPC contract

Request: `export_sensitivity_batch`

Required JSON payload:
- `batch_id`: non-empty archived batch identifier (maximum 128 characters).
- `format`: exactly `markdown` or `csv`.
- `path`: non-empty destination path selected through the native save dialog.
- `overwrite_confirmed`: boolean supplied only after the native save dialog
  accepts replacement of an existing destination.

Success event: `sensitivity_report_exported`

Payload:
- `batch_id`
- `format`
- `file_name`
- `point_count`

Invalid IDs, unsupported formats, malformed archives, missing destinations,
and unconfirmed overwrite requests fail closed through the existing structured
IPC error path. The adapter loads all point pages using the archive store's
bounded pagination API and verifies the number of loaded records equals the
archived `total_points` before writing.

## Report content

### Markdown

- Batch name, status, network, creation time, elapsed time, run count, seed.
- Completed and planned point counts.
- Selected algorithms and submitted plan rows.
- Existing parameter sections, point metrics, and advisory recommendations.
- Explicit cancellation/failure/incomplete-run disclosure.
- Point-level errors and statuses for points that did not produce metrics.
- State clearly that recommendations are heuristic and not formal statistical
  significance or global sensitivity indices.

### CSV

One row per planned point, preserving original typed values and point status.
Include batch-level metadata columns on each row so the file remains
self-describing when filtered or detached from its source archive:
batch ID/name/status, network, created time, points done/total, runs per point,
seed, parameter, algorithm, value, point status, best/mean/std score,
feasibility percentage, elapsed seconds, and error. Use UTF-8 with BOM for
Excel compatibility. Missing/non-finite metrics are empty cells, never
fabricated zeros.

## UI behavior

Sensitivity batch History details expose two actions:
- Export report (Markdown)
- Export data (CSV)

Use safe default filenames derived from the batch display name. Cancelled
save dialogs do not send IPC requests. Busy/error/success feedback follows
the existing History export lifecycle. Optimization History actions remain
unchanged.

## Acceptance tests

- Archive-to-report reconstruction preserves typed values and point ordering.
- Markdown includes batch metadata and incomplete-run disclosure.
- CSV contains exactly one row for every planned point, including
  `NotStarted`, with correct metadata and empty missing metrics.
- Completed, cancelled, and failed batch exports succeed.
- Missing/corrupt batch, unsupported format, invalid path, and unconfirmed
  overwrite fail without creating or replacing a file.
- Export is independent of loaded network and current in-memory sensitivity UI.
- Existing Markdown/CSV report tests and all optimization export tests remain
  unchanged and pass.
- Manual Windows Tauri acceptance verifies both formats, Unicode names,
  replacement confirmation, cancellation of the save dialog, and exported
  content after reopening the file.

## Non-goals

M11.6 does not add charts, PDF, ZIP bundles, per-run optimization snapshots,
new statistical methods, or report editing. These require separate contracts.


## Acceptance record

Accepted on 2026-12-30 after local Windows validation.

- Python regression group: 121 passed (`tests/test_desktop_sensitivity_reports.py`, `tests/test_desktop_sensitivity_archive.py`, `tests/test_desktop_adapter_protocol.py`, and `tests/test_sensitivity_batch.py`).
- Desktop Results frontend tests: 24 passed.
- Desktop Sensitivity frontend tests: 4 passed.
- TypeScript project check and Vite production build: successful.
- Tauri development application launch: successful.
- Manual Windows acceptance: user-confirmed successful for the M11.6 report/export workflow.
- GitHub Actions for implementation commit `ebdf8fe`: `lint` and `tests` both successful.

The Vite build continues to report large JavaScript chunks (the main bundle is
above 500 kB minified). This is a non-blocking frontend optimization item and
does not invalidate the successful build or M11.6 acceptance.

M11.6 is complete. M11.7 integration and stabilization remains a separate
milestone; acceptance here does not imply that cross-milestone integration,
full-suite regression, packaged-installer validation, or release readiness has
already been established.
