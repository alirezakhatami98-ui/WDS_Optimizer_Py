# WDS Optimizer — Product and Security Architecture v1

**Status:** Proposed product baseline; requires owner review before implementation re-planning  
**Date:** 2026-12-20  
**Branch:** `work/p2-windows-sandbox`  
**Purpose:** Align desktop execution security, future algorithm registry, and research reproducibility with the intended product rather than assuming a centralized enterprise service.

## 1. Product vision

WDS Optimizer is a desktop application for water-distribution-network (WDN) analysis and optimization. Users can run their own metaheuristic algorithms and, in a later phase, algorithms published by other researchers.

The longer-term product may include:
1. A curated algorithm registry and marketplace with author profiles, affiliations, publications, versioned source packages, licenses, optional prices, ratings, and reviews.
2. Technical validation and separately labeled scientific reproducibility checks.
3. AI-assisted code review, paper reading, algorithm discovery, and experiment setup.
4. Reproducible experiment records that help authors, reviewers, and readers inspect how reported results were produced.

These future services are product directions, not current capabilities or release commitments.

## 2. Initial deployment and responsibility model

- Initial distribution is a standalone desktop application installed and run independently on each user's computer.
- Initial expected use is predominantly user-authored algorithms; third-party distribution is a later scenario.
- There is no required central runtime service and no required upload of source code, network models, or experiment data to a cloud service.
- Before execution, the application presents a clear warning: only run code from sources the user trusts; code execution can affect the user's computer; AI review is advisory and cannot guarantee safety.
- The user can decline, approve the exact code version for future runs, or enable a persistent global approval preference.
- Approval is informed consent, not a security control and not a waiver of WDS's responsibility to preserve its own trusted execution and evaluation boundaries.
- The product does not promise to protect every personal file or OS resource from code the user explicitly chooses to run. This limitation must be visible and must not be hidden in legal terms.

## 3. Security objectives and non-objectives

### 3.1 In-scope objectives for the desktop product

1. User algorithm code must not execute inside the WDS Host process.
2. User code must not receive direct references to Host-owned WNTR models, hydraulic solver objects, evaluator internals, GUI objects, trusted stores, or other runs' private state.
3. The Host owns the authoritative hydraulic evaluation and final acceptance of algorithm results.
4. Host/Worker communication uses a narrow, versioned, bounded, validated protocol.
5. The Host validates every Worker response and treats all Worker output as untrusted.
6. Worker termination, cancellation, timeout, and failure must not silently corrupt Host state or be mistaken for successful completion.
7. Exact-code approval is bound to a cryptographic digest of the complete approved source snapshot and relevant execution package identity; changing the source or package invalidates that approval.
8. A persistent global approval preference suppresses repeated prompts only; it does not disable process separation, protocol validation, Host-side result evaluation, or other mandatory integrity controls.
9. The application accurately communicates any limits in filesystem, network, CPU, memory, and disk isolation.

### 3.2 Explicitly not promised by the initial desktop product

Unless separately added as a product requirement, the initial release does not claim:
- protection of the user's personal files or the entire operating system against code the user deliberately runs;
- guaranteed network isolation;
- a hostile same-user security boundary against a determined local attacker;
- protection against a user with administrative control over the machine;
- cloud execution, remote code hosting, or centralized identity;
- TPM-backed anti-rollback, a privileged Windows Service, or a production trust registry.

These are not claims that such controls are useless. They are exclusions from the initial product promise and must be reflected in the threat register and release documentation.

## 4. Trust boundaries and component responsibilities

### 4.1 Desktop Host (trusted)

Owns the GUI, project state, WNTR/EPANET model, solver lifecycle, evaluator, authoritative result validation, approval UI, and trusted application resources. It does not import or execute user plugin source.

### 4.2 Algorithm Worker (untrusted)

A separate OS process created before loading user-controlled modules. It receives only the documented problem/configuration data and the minimum API needed by an algorithm. It returns candidate decisions and run telemetry through the protocol. Its output is never authoritative merely because it is well-formed.

### 4.3 Host-owned evaluation

The Host independently validates candidate decisions and performs or controls authoritative hydraulic/cost evaluation. Worker-reported objective values, feasibility flags, and summaries are treated as claims to verify, not facts to trust.

### 4.4 Future web platform

The registry stores immutable/versioned algorithm packages and metadata. The desktop client downloads a selected package only after showing its origin, version, license, validation status, and cryptographic digest. Downloading or marketplace reputation does not itself make code trusted.

### 4.5 Future AI services

AI may explain code, identify suspicious patterns, extract methods from papers, and assist with reproducibility. AI output is advisory, source-linked where possible, and never a security authorization decision or scientific proof.

## 5. Execution consent and approval semantics

The three user choices are:

- **Decline:** do not load or execute the selected source.
- **Always approve this code:** persist approval for the exact immutable source/package digest, not merely a filename, display name, or author.
- **Always approve all code:** persist a global preference to suppress future confirmation prompts. Display a clear settings control to revoke the preference. This preference does not alter the mandatory Host/Worker boundary or Host validation.

The warning must explain that AI-assisted review can miss malicious or unsafe behavior. It must not say or imply that WDS has verified the code unless a separate, scoped validation badge is present.

## 6. Algorithm registry: provenance and trust labels

Every published release should have an immutable version identifier and digest, author-controlled metadata, license/usage terms, dependency/environment declaration, and links to claimed publications.

Keep the following labels separate:
- **Author supplied:** identity, affiliation, paper claims, source, and description are assertions by the uploader.
- **Automated checks passed:** package structure, API compatibility, import/build checks, and declared test suite passed.
- **WDS technical validation:** specified technical tests passed under a published test profile.
- **Scientific reproduction:** specified claims/results were independently reproduced under a documented environment and dataset.
- **Community rating:** user experience and opinion, not proof of correctness or scientific validity.

No label should imply a stronger level of verification than its published test scope. Ratings and reviews can help discovery but cannot replace validation or moderation. Paid listings must disclose price, license, refund/support terms, and conflicts of interest.

## 7. Reproducible experiment record

A future experiment package may include:
- immutable algorithm package digest and version;
- WDS version, API version, Python/runtime and dependency manifest;
- WNTR/EPANET and solver versions;
- network model and input-data digests, subject to data rights and privacy;
- objective/constraint definitions, algorithm parameters, seeds, and stopping criteria;
- execution timestamps, run identifier, exit status, and structured logs;
- Host-generated authoritative evaluation and raw result artifacts;
- a signed manifest or attestation binding these items together.

A signature can establish package integrity and provenance from the signing system; it does not by itself prove who physically ran the experiment, that the source author is truthful, or that a scientific claim is valid. Stronger reviewer assurance may require an independently controlled rerun.

## 8. Security control policy for the initial desktop release

| Control | Initial policy | Rationale |
|---|---|---|
| Separate Worker process before plugin import | Mandatory | Protect Host availability and trusted in-process objects. |
| Narrow bounded IPC and strict schemas | Mandatory | Protect Host protocol and resource handling. |
| Host-owned WNTR/solver/evaluator | Mandatory | Preserve authoritative result integrity. |
| Host-side validation of Worker output | Mandatory | Worker output is untrusted. |
| Worker lifecycle, cancellation and timeout | Mandatory | Prevent orphaned or falsely completed runs. |
| Job Object CPU/memory/process limits | Required where supported and verified | Bound resource impact on WDS and system availability. |
| AppContainer / filesystem ACL restrictions | Risk-based; evaluate against the revised threat model | Stronger local containment may be valuable but must be proportionate and tested. |
| Hard per-run and aggregate disk quota | Reassess; not automatically a release gate if the product explicitly accepts disk-exhaustion risk | Previous design treated this as mandatory; product owner must explicitly accept or retain the risk. |
| TPM rollback anchor and privileged Service | Out of initial scope unless a concrete trust/provisioning requirement justifies them | Not required by the stated decentralized desktop use case. |
| Cloud sandbox | Optional future execution mode only | Adds privacy, cost, connectivity, and operational obligations. |

No control may be called implemented or verified solely because a helper, design document, or unit test exists. Evidence must distinguish pure unit, mock/adapter, subprocess, native Windows, and production integration.

## 9. Initial release gates

Before enabling arbitrary user-source execution in a distributable desktop build:
1. All actual plugin discovery/import and execution routes must be redirected through the separate Worker; no in-process fallback.
2. A real Windows Worker subprocess must survive hostile test plugins that raise exceptions, block, or terminate themselves without terminating the Host.
3. The Worker receives no Host-owned Python object or privileged handle beyond the reviewed protocol.
4. IPC framing, schemas, bounds, sequencing, cancellation, and failure handling are tested end-to-end.
5. The Host independently validates and evaluates candidate results.
6. Supported Windows/Python/runtime packaging is tested.
7. Resource limits and filesystem/network behavior are documented accurately; any unimplemented hard limits are explicit user-visible residual risks.
8. The warning and approval choices are implemented and exact-code approval is digest-bound.
9. The release undergoes focused adversarial testing and independent review appropriate to the stated threat model.

A Windows Service, TPM trust registry, marketplace, AI feature, and reviewer attestation are not prerequisites for the first desktop release under this proposal.

## 10. Proposed product sequence

### D1 — Desktop foundation and safe execution
Finish the current desktop application, establish the Worker boundary before plugin import, Host-owned evaluation, protocol validation, consent/approval UX, packaging, and documented residual risks.

### D2 — Algorithm registry
Build accounts/profiles, algorithm package/version records, source and license metadata, publication links, download integrity, moderation, ratings, and reviews.

### D3 — Validation and marketplace
Add automated technical checks, WDS validation profiles, distinct validation badges, optional paid listings, payments, licensing, and dispute/moderation workflows.

### D4 — Research reproducibility
Add immutable experiment manifests, exportable evidence bundles, independent reruns, reviewer-facing reports, and carefully scoped signatures/attestations.

### D5 — AI and literature
Add PDF ingestion with copyright-aware storage/processing, source-linked paper extraction, algorithm/code comparison, advisory code review, and experiment assistance.

These are product work packages, not a commitment to build all features before validating demand.

## 11. Commercial hypotheses and validation

Potential revenue streams to test, not assume:
- paid desktop tiers or institutional licenses;
- paid algorithm packages and a disclosed marketplace commission;
- institutional/team workspaces and managed benchmark campaigns;
- paid technical validation/reproduction reports;
- premium AI-assisted research and compute features.

The initial market is a specialist research/engineering niche. Validate demand before investing in a large marketplace: interview water-network researchers, consultants, utilities, and academic labs; recruit pilot users; measure repeated use, willingness to pay, and whether they contribute algorithms or papers.

The first commercial milestone should be a useful desktop product with a small set of reproducible benchmarks, not a large marketplace with no supply or demand.

## 12. Re-baselining the existing sandbox roadmap

This proposal changes the assumptions behind the current P0-P6 enterprise-style sandbox roadmap. Do not delete historical work or relabel unverified controls as complete.

Before changing the Master Plan:
1. Map each existing component and test to the objectives in Sections 3, 8, and 9.
2. Identify code that can be reused directly, code that needs integration, and code that is optional under this product scope.
3. Reclassify every existing release blocker as mandatory, risk-based, or out of initial scope, with an explicit product-owner decision.
4. Preserve P3 migration work only if the corresponding state/service architecture remains in the selected desktop release path; otherwise document its disposition and avoid completing an unused subsystem.
5. Keep disk quota unresolved until the revised threat model explicitly accepts the risk or a verified hard limit is implemented.
6. Do not perform TPM writes, provision keys, install/activate a Service, or enable arbitrary user-code execution during this re-baselining.

**Current recommendation:** pause new P4.1 TPM and P4.2 authentication implementation. First complete this product/security mapping and approve a lean desktop threat model. Continue only the components that directly satisfy the approved initial-release gates.
