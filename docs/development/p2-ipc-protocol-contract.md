# P2 A2 IPC Protocol Contract

**Status:** Initial run-scoped handshake implemented; complete application protocol not yet implemented or verified  
**Branch:** `work/p2-windows-sandbox`  
**Scope:** Stage A trusted-code subprocess prototype only. This contract does not authorize user-plugin dispatch or claim native isolation.

## 1. Transport

The Stage A transport uses two unidirectional anonymous byte pipes:

- Host → Worker: Host owns the write endpoint; Worker inherits the read endpoint.
- Worker → Host: Worker inherits the write endpoint; Host owns the read endpoint.

The only inherited handles are the two child endpoints, supplied through the explicit process handle allowlist. Standard input, standard output, standard error, and environment variables are not IPC channels.

Each pipe is byte-oriented. The receiver must handle partial reads and writes. Frames are serialized by one writer per direction; concurrent writers are not supported.

## 2. Run preamble

The Host sends exactly 22 bytes before any framed message:

| Offset | Length | Encoding | Value |
|---:|---:|---|---|
| 0 | 4 | ASCII | `WDSW` |
| 4 | 2 | unsigned big-endian | bootstrap protocol version; currently `1` |
| 6 | 16 | raw bytes | UUIDv4 run ID |

The run ID is generated once for each pipe pair by the Host and passed as a canonical lowercase UUID string to the fixed trusted bootstrap. The Worker validates that the preamble UUIDv4 equals the command-line run ID. Every subsequent envelope repeats the same run ID.

The run ID correlates messages to a run. It is not authentication and does not establish that the Worker is trusted.

## 3. Framing and envelope

Each normal message is encoded as:

1. Four-byte unsigned big-endian body length.
2. Exactly that many bytes of strict UTF-8 JSON.

The current default maximum frame body is 1 MiB. This is a provisional transport default, not yet an approved final profile. The profile must separately set limits for frame bytes, candidate count, dimensions, metadata, diagnostics, strings, nesting, and integer magnitude before the protocol is frozen.

The envelope has exactly these fields:

| Field | Type | Rule |
|---|---|---|
| `protocol_version` | integer | Exactly `1`; booleans are not integers for this check |
| `run_id` | string | Canonical lowercase UUIDv4; must equal the preamble |
| `sequence` | integer | Positive, per-direction sequence beginning at 1 |
| `message_id` | string | Canonical lowercase UUIDv4 |
| `correlation_id` | string or null | UUIDv4; null only where the message schema permits it |
| `type` | string | Registered message type, permitted only in its declared direction |
| `payload` | object | Exact message-specific schema; unknown and missing keys are rejected |

JSON parsing rejects duplicate object keys, non-finite numeric constants, invalid UTF-8, invalid JSON, and frames outside the configured size bound. JSON values must be finite and serializable.

## 4. Initial handshake

The handshake order is deliberately Worker-first after the Host preamble:

1. Host writes the 22-byte run preamble.
2. Worker reads and validates the preamble against its fixed bootstrap argument.
3. Worker sends `hello` with Worker→Host sequence 1, a fresh message ID, null correlation, and payload exactly:
   - `role: "worker"`
   - `bootstrap_version: 1`
4. Host validates the envelope, run ID, direction, sequence, and exact payload.
5. Host sends `ready` with Host→Worker sequence 1, a fresh message ID, correlation equal to the Worker hello message ID, and payload exactly:
   - `role: "host"`
6. Worker validates the Host direction, sequence, run ID, exact payload, and correlation before returning successfully from the bootstrap self-check.

The Host applies a bounded timeout while waiting for the complete Worker hello frame. A timeout, EOF, broken pipe, invalid preamble, wrong run ID, invalid schema, wrong direction, wrong sequence, or correlation mismatch fails the handshake closed.

## 5. Current implementation boundary

Implemented in the initial slice:

- Exact 22-byte preamble encode/decode and UUIDv4 validation.
- Run ID propagation from Host pipe-pair creation through the fixed bootstrap command line.
- Strict run-scoped envelope encode/decode for `hello` and `ready`.
- Exact handshake payload schemas and direction checks.
- Sequence 1 checks for both handshake directions.
- Worker hello message ID and Host ready correlation.
- Existing bounded four-byte length-prefixed UTF-8/JSON framing.
- Real Windows subprocess test updated to exercise the preamble and run-scoped handshake.

Not yet implemented in the complete A2 contract:

- Application message schemas for initialization, source transfer, execution, evaluation RPC, cancellation, terminal completion, and failure.
- General per-direction sequence tracking beyond the first handshake message.
- Session-wide duplicate/replay message-ID detection.
- Outstanding-request correlation registry and response matching for RPC.
- Complete Host/Worker state machine and legal-transition enforcement.
- Full payload caps and the approved transport profile.
- Real subprocess negative tests for malformed/replayed application messages, EOF at each protocol phase, and broken-pipe behavior.

No plugin source is imported or dispatched by this handshake. Plugin dispatch remains disabled.

## 6. Required next implementation slice

A2.2 must define and implement:

1. A session object that owns run identity, send/receive sequence counters, seen message IDs, outstanding correlations, and protocol state.
2. A closed message registry with exact direction and payload schema for every supported message.
3. A Host/Worker state machine with fail-closed transitions.
4. Request/response correlation and one-in-flight-batch enforcement.
5. Deterministic handling of duplicate IDs, replay, out-of-order frames, unknown message types, invalid payloads, EOF, and broken pipes.
6. Unit and real-subprocess positive/negative tests.

The message schemas must remain aligned with the API v2 models and the accepted Host/Worker ownership, evaluation, source-snapshot, and cancellation contracts in `p2-sandbox-master-plan.md`. Do not invent looser payloads merely to make the transport tests pass.

## 7. Security and verification limits

Passing this protocol test establishes only the tested transport mechanics and validation behavior. The run ID is not an authentication secret. The protocol does not prove AppContainer, Job Object, ACL, network, filesystem, or hard-storage isolation. It does not authorize arbitrary user code execution.
