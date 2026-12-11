# P2 — NATIVE-JOB-04-HANDLE-AUDIT-01: Native Execution Results

**Status:** The one authorized native execution completed. All seven executed cases produced their expected classifications. Evidence is retained; no cleanup was performed.
**Branch:** `work/p2-windows-sandbox`
**Execution date:** 2026-12-11
**Reference host:** Windows 10 Pro 22H2, build 19045, x64; non-administrator execution
**Evidence root:** `C:\Users\bank jame\AppData\Local\Temp\WDS-P2-HANDLE-AUDIT-8aa4d72e34284282b4d677f9aed96660`

## 1. Authorization and provenance

Native execution was separately approved for the fixed helper and exact hashes below. The corrected Controller was invoked once with its required executable/source arguments. The earlier invocation that omitted required arguments failed before the Controller started and did not launch a helper.

- Controller SHA-256: `0A7307D6C79CB4695F10062E8D63E6BBA8FB3AC2628843A09F3EC7238846B5ED`
- Helper source SHA-256: `2EC3563A2D6B27A76850AA9FE86A3144A62C97617DFAC088B1ED75A8B4515EAB`
- Helper executable SHA-256: `0921E650773FF51502C5E416903E44A7BB4552469B602223EC8D6ACC364E4946`
- Executable build/link commit: `27541496505d0feb1ea4bc3fbae69f865733ce6a`
- Controller bounded-wait/retention correction commit: `8844008eae495232f45621f503924567ad55f59a`
- Targeted source/test validation recorded for the Controller correction: 42 passed. The full test suite was not rerun after that correction.

The Controller summary reported exit code 0 for each case and overall Controller exit code 0. Every case sidecar was checked for the expected test ID and case ID, executable/source paths and hashes, process-signaled state, observed exit code, OS build, architecture, and expected result marker. The report hashes below matched the Controller summary. No helper process remained after the run.

## 2. Case results

| Case | Observed classification | Evidence conclusion |
|---|---|---|
| HAT-01 | `PASS` | Stable baseline; exact ten-handle fixture accepted; identity/type checks passed; both snapshots stable; handle-count cross-check passed. |
| HAT-02 | `EXPECTED_REJECTION_OBSERVED` | One unlisted handle was detected in both snapshots; fixture rejected. |
| HAT-03 | `EXPECTED_REJECTION_OBSERVED` | Deliberate Event granted-access mismatch was detected; fixture rejected. |
| HAT-04 | `EXPECTED_REJECTION_OBSERVED` | Deliberate Event-slot object replacement was detected by identity/type checks; fixture rejected. |
| HAT-05 | `EXPECTED_REJECTION_OBSERVED` | Deliberate inherit attribute/flag was detected; fixture rejected. |
| HAT-06 | `EXPECTED_REJECTION_OBSERVED` | One expected Thread handle was missing in both snapshots; fixture rejected. |
| HAT-10 | `EXPECTED_REJECTION_OBSERVED` | Snapshot A accepted the fixture; Snapshot B detected one additional unlisted handle and the snapshots were inconsistent; fixture rejected. |

All seven cases had planned exit code 0, and the Controller observed exit code 0 for each exact helper process. For negative cases, `EXPECTED_REJECTION_OBSERVED` is the intended successful test outcome, not a helper failure.

## 3. Report hashes

| Case | SHA-256 of helper report |
|---|---|
| HAT-01 | `C1613E4366884BD970AE22A9667F9360E6A267488BF20CB2975FDE37E93D38B1` |
| HAT-02 | `7CD7EE280960DCDEC48E982DD332ED4DBA887246FBA2809F1A7DF05B2F749414` |
| HAT-03 | `4F3C711F71F7964A70CEDC6B0AF8E642DA5B3D4E94FD571EFB3A72C1DFB3E411` |
| HAT-04 | `8429448E8817A03D0636188E3E145C1D513BAE27A0E36A397794AA5E81840E93` |
| HAT-05 | `EDD75CF7AE10C52AF303ABE6932B88C96A60E18389A625F5D4334F06953F6141` |
| HAT-06 | `4AEAAD963C3160C6A58625F1DCA7BBB4E849BAA57A0A2AA7F3C62CCEF4EC91FF` |
| HAT-10 | `79BA49450F7F3AF906930F644C20F048899303EEADF115746280608A981969FE` |

## 4. Case-specific qualifications and observed counts

### HAT-01

- Stable baseline target handle count: 52.
- Snapshot A and Snapshot B each contained 62 target handles: baseline plus the exact ten-handle fixture.
- Unexpected and missing fixture handles: 0 in both snapshots.
- Ten audit duplicates were created and all ten were closed.
- Identity, type, snapshot stability, and handle-count cross-checks passed.

### HAT-02

- Snapshot A and Snapshot B each contained 57 target handles.
- Each snapshot reported one unexpected handle and zero missing handles.
- The deliberately added unlisted handle was rejected in both snapshots.

### HAT-03

- Snapshot A and Snapshot B each contained 56 target handles.
- Unexpected and missing handles: 0.
- The Event primary handle's observed granted-access mask differed from the frozen expected mask; the negative fixture was rejected.

### HAT-04

- Snapshot A and Snapshot B each contained 56 target handles.
- Unexpected and missing handles: 0.
- The Event primary slot referred to a different object/type; pair identity and type checks for Event failed as intended. Other fixture-pair checks passed.

### HAT-05

- Snapshot A and Snapshot B each contained 56 target handles.
- Unexpected and missing handles: 0.
- The Event primary handle had the deliberate inherit attribute/flag while the reference did not; the negative fixture was rejected.

### HAT-06 — reporting limitation

- Snapshot A and Snapshot B each contained 55 target handles.
- Each snapshot reported zero unexpected handles and one missing fixture handle.
- The missing handle was the Thread primary handle, which the fixture deliberately closed.
- The implementation's `inspect_fixture()` returns immediately when it encounters a missing primary/reference slot. Therefore, after detecting the missing Thread slot, it does not inspect the later Job slot. The report's `PAIR_IDENTITY_JOB=FAIL` and `TYPE_JOB=FAIL` values are zero-initialized/unexecuted indicators, not observed Job identity/type failures. Job was **not tested by HAT-06**. This reporting limitation must remain explicit; do not describe the Job checks as failed or passed for this case.

### HAT-10

The report's final classification showed Snapshot A accepted, Snapshot B rejected, snapshots inconsistent, and the handle-count cross-check passed. The numeric report section independently showed:

- Snapshot A target handles: 56.
- Snapshot B target handles: 57.
- Unexpected handles: 0 in Snapshot A; 1 in Snapshot B.
- Missing handles: 0 in both snapshots.
- Process handle count before audit: 56.
- Process handle count after audit: 57.

This confirms that one unaccounted handle appeared by Snapshot B, consistent with the deliberate retained audit-duplicate negative control. The specific `AUDIT_DUPLICATES_CREATED` and `AUDIT_DUPLICATES_CLOSED` report fields were not independently captured in the inspected output; do not record numeric values for those fields as directly observed.

## 5. Overall conclusion and limits

The native run demonstrates that this fixed helper detected the specified positive/negative fixture conditions on the one tested Windows 10 Pro 22H2 build 19045 x64 host. HAT-01 passed; HAT-02 through HAT-06 and HAT-10 produced their expected rejection classifications, subject to the HAT-06 Job-inspection limitation above.

This result is a host-specific feasibility observation only. It is not a general Windows security proof, does not establish behavior on other Windows versions or architectures, and does not prove resistance to arbitrary hostile code or external races. It does not validate Service/Worker deployment, production integration, SQLite/recovery behavior, quotas, ACL/security-descriptor policy, or cleanup procedures. It does not authorize any of those activities.

**Evidence preservation:** The evidence root, helper reports, sidecars, executable, source, and Controller artifacts remain retained. No cleanup or deletion was performed. No helper rerun, source change, compile/link, elevation, ACL/system change, Service/Worker deployment, or production deployment is authorized by this results record.
