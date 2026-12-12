# P2 T8 Native Quota Feasibility Experiment

**Status:** Experiment tooling and portable tests implemented; native preflight,
provisioning, and execution NOT RUN. This contract does not authorize
privileged operations or production Worker activation.

## 1. Scope and safety boundary

The experiment asks whether distinct run identities, NTFS owner-SID accounting,
per-SID hard quotas, independent concurrent use, aggregate storage capacity,
host reserve, and recovery can be demonstrated on a dedicated disposable
fixture. It tests only fixed repository-authored probes. It must not load a
plugin or execute a user algorithm.

The current checkout is on `copilot/p2-sandbox-audit` at
`6a986d645c5ab45be9bc88fa6ea064a618338655`. The known machine facts supplied
for planning are Windows 10 Pro build 19045 x64, approximately 7.91 GiB RAM,
one approximately 480 GB physical SATA disk, and C:/F: on that same disk.
F: has personal files and is not an experiment volume. Its reported roughly
64 GiB free space is not approval to use it. A non-elevated quota query denied
access; that is INACCESSIBLE/UNKNOWN, not evidence that quotas are disabled.
Hyper-V VHD cmdlets and optional-feature visibility are not verified.

Files added for this experiment:

- `tests/native/windows_t8_read_only_preflight.ps1` gathers OS, volume, disk
  relationship, command/module, optional-feature, token/elevation, and quota
  query visibility. It does not enumerate directory contents. Quota query
  output is classified and discarded rather than persisting unrelated user
  quota entries or names.
- `tests/native/windows_t8_experiment.py` invokes the preflight without
  elevation, builds a non-provisioning machine-readable plan, renders a
  human-readable summary, evaluates independently collected quota evidence,
  and writes reports only to a pre-existing, marked evidence directory.
- `tests/test_algorithm_api_sandbox_windows_t8_experiment.py` tests portable
  parsing/classification, plan guards, evidence validation, and threat mapping.

The existing single-identity write helper remains
`tests/native/windows_ntfs_quota_probe.py`. It does not independently read NTFS
quota settings and therefore cannot establish quota enforcement. Its reported
quota limit remains caller-supplied.

## 2. Preflight result semantics

The preflight distinguishes `AVAILABLE`, `AVAILABLE_OUTPUT_REDACTED`,
`INACCESSIBLE`, `UNAVAILABLE`, `INCONCLUSIVE`, and
`INCONCLUSIVE_EMPTY_OUTPUT`. Empty output is never proof of absence.
Access-denied feature/quota queries remain inaccessible and are not retried
with elevation. A successful `fsutil quota query` classification is only
command visibility; output is discarded and does not prove a specific SID's
hard limit, usage, or enforcement state.

Example, for a later separately reviewed **read-only** run:

```powershell
& ".\.venv\Scripts\python.exe" tests\native\windows_t8_experiment.py `
  --drive-letters C,F --candidate-drive C --format json
```

The tool only emits JSON/text to stdout. It does not save preflight output
automatically, provision storage, or change system state. The preflight was
not executed during this implementation task.

## 3. Capacity plan and current decision

The plan uses 16 GiB only as an **unapproved capacity hypothesis**. It is not a
recommendation. The feasibility arithmetic is:

1. A fixed-size VHDX consumes its full backing capacity on its host volume.
2. The remaining host free space must be at least an explicitly approved
   host reserve: `backing-volume-free-before - VHDX-capacity >= host-reserve`.
3. Aggregate run quotas must fit below the NTFS test-volume capacity minus a
   measured filesystem/metadata reserve.
4. The physical-disk relationship must be known. A VHDX on F: does not isolate
   the physical disk from C:, and F: is excluded because it contains personal
   data.

No host reserve or metadata reserve has been approved or measured. The current
machine has one physical disk shared by C: and F:. Therefore the generated
plan never recommends provisioning. A candidate is blocked if its volume is
missing, non-NTFS, not fixed, unhealthy/unknown, on a boot/system disk, on F:,
has unknown physical-disk mapping, or cannot preserve the declared reserve.

The plan reports technical feasibility separately from capacity arithmetic,
capacity verification, and authorization. A `POTENTIALLY_FEASIBLE` technical
assessment is not provisioning readiness: `storage_capacity_verified`,
`provisioning_authorized`, `native_tests_authorized`, and
`provisioning_execution_ready` remain false. Capacity arithmetic can only be
reported as sufficient under the explicitly unapproved 16 GiB hypothesis;
the hypothesis is not approved and no dedicated volume exists. No plan grants
authorization or recommends provisioning.

The read-only preflight records a complete `Get-Disk` inventory and preserves
unknown boot/system flag values. The test-volume validator requires valid,
consistent target disk numbers and records, explicit boolean boot/system facts,
and an identified boot/system disk in that inventory. Missing, malformed, or
contradictory inventory is rejected; the target must not share any identified
boot/system disk. The selected volume must still pass the F: exclusion.

### Dedicated T8 test-volume identity

Before any target-volume write, the native quota probe requires a pre-existing
`WDS-T8-DEDICATED-VOLUME.json` file at the volume root. Its JSON object must
contain exactly these fields and values:

- `schema`: `wds-p2-t8-dedicated-volume-v1`
- `purpose`: `WDS-P2-T8-DEDICATED-TEST-VOLUME`
- `volume_serial_number`: a non-negative JSON integer equal to the serial
  number independently read from the workspace path's Windows file handle

The probe obtains the volume root and filesystem information through the
existing read-only volume API, then compares the marker serial to
`inspect_trusted_windows_path()`'s handle-derived volume serial. The marker is
read as a bounded, regular, non-reparse file. Missing, malformed, inaccessible,
or mismatched marker data aborts the probe. The marker is never created,
repaired, or overwritten by the tooling. If the workspace is the volume root,
the marker is the sole allowed pre-existing entry; otherwise the disposable
workspace remains empty before the probe.

The marker is an explicit designation and wrong-volume safety check, not a
cryptographic credential or proof that quota settings, ACLs, capacity, or
other preparation are correct. Volume serials and marker contents may be
copied or altered by someone with sufficient access. Identity validation does
not authorize provisioning or native execution; both still require separate
authorization. F: remains prohibited regardless of marker contents.

All native cases initially have result `NOT RUN`. The evidence result vocabulary
is `PASS`, `FAIL`, `INCONCLUSIVE`, `ABORTED`, `NOT RUN`, and `NOT APPLICABLE`.
`FAIL` means sufficient evidence shows the tested behavior failed;
`INCONCLUSIVE` means the evidence cannot establish success or failure; and
`ABORTED` means a safety precondition was violated or unavailable. Missing
owner or physical-free-space evidence is not a proven failure. A completed
overflow write is a test failure only when the expected write, target owner,
and physical-space context are established. The current evidence writer
rejects `PASS`; no current T8 native controller can issue one.

## 4. Quota result evidence and Windows errors

A Win32 write error alone never proves quota exhaustion:

- Error 112 (`ERROR_DISK_FULL`) is ambiguous between NTFS per-user quota
  exhaustion and physical volume exhaustion.
- Error 1816 (`ERROR_NOT_ENOUGH_QUOTA`) is generic and is not accepted as
  NTFS disk-quota proof.
- Error 1295 (`ERROR_DISK_QUOTA_EXCEEDED`) is not treated as definitive proof
  of the intended per-SID NTFS quota.

The current `classify_quota_evidence()` refuses PASS unconditionally because
there is no implemented native reader for the per-SID quota entry. A future
readback adapter must capture the quota interface, run/quota/file-owner SIDs,
tracking and enforcement state, hard limit, usage before and after,
below-limit and overflow write results, exact error code, and before/after
physical free space against a declared reserve. Even error 112 or 1295 must
be corroborated by all of those facts; 1816 and other errors remain
inconclusive. Synthetic unit-test fields do not constitute OS evidence.

The currently available `fsutil quota query` preflight deliberately discards
account rows and does not furnish the required per-SID data. The old
single-identity helper also sets `quota_configuration_independently_queried`
to false. A documented, validated read-only source for target-SID limit,
usage, tracking, and enforcement is still required before a native PASS can be
reported.

## 5. Native case and threat traceability

The identifiers below are experiment case IDs, not new threat IDs. T8 remains
the primary threat. T4/T15/T17/T12/T18 are included only where shared paths,
interference, or recovery are directly relevant.

| Case | Existing threat IDs | Required evidence | Current status |
|---|---|---|---|
| NATIVE-T8-IDENTITY-01 | T8 | A/B token SIDs are distinct | NOT RUN |
| NATIVE-T8-OWNER-01 | T8, T17 | Independently observed owner SID for each file matches the creating run SID | NOT RUN |
| NATIVE-T8-QUOTA-01 | T8 | Independent tracking/enforcement/limit/usage readback, successful in-limit write, rejected overflow, owner SID, physical free space | NOT RUN |
| NATIVE-T8-INDEPENDENCE-01 | T8, T17 | Concurrent A/B writes and per-SID usage show A cannot consume B's remaining quota | NOT RUN |
| NATIVE-T8-HOST-RESERVE-01 | T8 | Physical-disk relationship and before/after free-space values preserve the approved host reserve | NOT RUN |
| NATIVE-T8-AGGREGATE-01 | T8, T17 | Sum of concurrent reservations, volume capacity, metadata reserve, observed free space | NOT RUN |
| NATIVE-T8-RECOVERY-01 | T8, T12 | Interrupted test leaves identifiable resources and no ambiguous auto-release | NOT RUN |
| NATIVE-T8-WRITABLE-PATHS-01 | T8, T4, T15 | Workspace, TEMP, TMP, LOCALAPPDATA, profile/runtime paths resolve to the quota volume | NOT RUN |
| NATIVE-T8-RECOVERY-RESTART-01 | T8, T12, T18 | Quota and resource readback before/after approved termination/restart boundaries | NOT RUN |

Only the existing single-identity write probe is currently executable. The
other eight cases are fixed-code test specifications, not implemented native
controllers. They do not prove production Worker wiring, AppContainer
behavior, resistance to malicious same-user processes, or that all future
runtime writable paths have been enumerated.

## 6. Provisioning and native execution gates

No provisioning script is supplied in this revision. Creating/attaching a
fixed VHDX, creating accounts, changing quota tracking/enforcement, setting
ACLs, or changing privileges needs elevation and persistent machine changes.
The host's VHD tooling and exact quota readback/provisioning interfaces have
not been verified. A script that guesses at those commands would risk
modifying the shared system disk and personal data. After a read-only
capability review, a separately authorized implementation should be reviewed
against the exact target path, volume identity, initial state, and rollback
plan before any mutating command is written or run.

Native execution requires separate authorization for each stage:

1. Review the read-only preflight and select a dedicated host volume that is
   not F:, is not a boot/system target, and has justified free-space reserve.
2. Separately designate and prepare the test volume through an authorized
   process, then independently verify its marker and actual volume serial.
   The feasibility tooling never creates the marker.
3. Review exact VHDX/storage, account, quota APIs, target paths, and initial
   state; authorize provisioning separately.
4. Independently read back tracking/enforcement state, A/B SID entries,
   hard limits, and usage before any write probe.
5. Approve bounded fixed-code identity/write tests and the evidence directory.
6. Review the retained evidence; approve recovery/cleanup separately.

Abort on any mismatch, access denial, unknown identity/volume mapping, reserve
breach, unexpected existing resource, unconfirmed process exit, or ambiguous
resource ownership. Do not retry with elevation or substitute file scans,
soft accounting, or cleanup for OS-enforced quota evidence.

## 7. Evidence, recovery, and cleanup

Evidence reports must be stored outside the repository and not on F:, inside
an existing directory containing the exact marker:

```json
{"purpose":"WDS-P2-T8-NATIVE-EVIDENCE"}
```

The evidence writer creates a new unique JSON file with exclusive creation,
includes a UTC timestamp and result, and returns a SHA-256 digest. It does not
create the directory, overwrite prior evidence, or remove files. It rejects
credential-like field names and serial-number keys. Test payload hashes,
when a future native runner provides them, must be recorded separately from
the report hash.

No automatic cleanup is implemented. Preserve evidence and all resources on
failure or uncertainty. Manual cleanup needs separate authorization and must:

1. Identify exact experiment-owned processes and confirm all are exited.
2. Confirm no open handles or mounts use the VHDX; do not infer this only from
   a missing process name.
3. Verify the VHDX path/identity against the reviewed manifest before detaching.
4. Remove only experiment-created accounts and quota entries after confirming
   their SIDs and ownership; never remove a pre-existing identity.
5. Detach/delete only the exact reviewed VHDX/lab resources, after independent
   backup/recovery review.
6. Re-check the host volume identities, free space, and the original personal
   files/ACLs without enumerating or changing F: contents.

Any failed verification means preserve the resources and stop. Cleanup is not
triggered by a test exception.

## 8. Verification boundary

Portable tests and `compileall` establish only Python logic and source syntax.
They do not establish Windows API availability, actual NTFS quota semantics,
VHDX support, user SID ownership, physical disk reserves, or successful
recovery. No preflight, provisioning, native test, WDS Worker, or algorithm
was run during implementation. T8 remains **NOT VERIFIED / OPEN**.
