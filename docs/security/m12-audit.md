# M12 security findings

Baseline `f08a1ab47e166d426b2ef38a4929df306cfecc4a`. "Fixed" means fixed with
a regression test on Linux. Windows-only behaviour awaits Windows results.

| ID | Severity | Finding | Status |
|---|---|---|---|
| F1 | High | `WDS_PLUGIN_SANDBOX=0` ran unapproved plugins in the Host (CLI, Streamlit) | Fixed: path removed |
| F2 | Medium | Forged API v2 convergence accepted | Fixed |
| F3 | Medium | Blocked write outlasted the wall limit and cancel | Fixed |
| F4 | Medium | Worker ran without limits if the Job Object failed | Fixed; Windows check pending |
| F5 | Low | Deeply nested JSON crashed the adapter | Fixed (now a protocol error) |
| G1 | Medium | Adapter was in no Job Object | Implemented; Windows check pending |
| G2 | Medium | Live API v2 metrics were unverified | Fixed |
| G3 | Low-medium | Stop and blocked writes could freeze the UI | Implemented; Windows check pending |
| G4 | Low | Abandoned run folders | Fixed |
| G5 | Medium | No desktop CI | Workflow added; not yet run |
| G6 | Low | Wrong Rust MSRV | Fixed: 1.94 |
| G7 | Medium | No Python lock | Fixed |
| D4 | Design | Inspection ran top-level code before approval | Fixed: static by default, consent otherwise |
| V1 | Medium (DoS) | Pillow CVE-2026-137940, no fixed release | Accepted until 2027-01-31 |

Not reviewed in M12: React state growth and memory retention, SQLite schema and
migrations, snapshot import parsing, sensitivity job internals, and sensitive
paths in log output.
