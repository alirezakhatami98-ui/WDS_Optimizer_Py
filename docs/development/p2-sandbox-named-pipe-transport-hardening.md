# P4.2 Named Pipe Transport — Dispatch Hardening

## Scope of this checkpoint

This change hardens the existing pure-Python server-side connection lifecycle and dispatcher. It does **not** create a Windows Named Pipe, accept a native client, authenticate a Windows token, or establish production readiness.

## Existing architecture retained

- `ServerNamedPipeConnection` owns a server-generated UUID connection identity, request sequence, replay set, injected close callback, and terminal reuse state. It is a Python lifecycle model, not an OS handle/thread owner; the callback runs on whichever thread wins the close operation.
- `ServerNamedPipeDispatcher` reads one bounded protocol frame, validates it against the connection identity and sequence, invokes the injected authenticated dispatcher with the server-owned handle, validates response correlation, and writes one bounded response frame.
- The Ctypes caller-token provider remains unavailable. No native accept/read/write adapter is wired into production.

## Corrected failure semantics

1. EOF or a truncated frame before a complete request closes the connection and propagates a protocol/transport failure; the server does not fabricate a protocol response when no complete request exists. Low-level broken-pipe/reset exceptions return `response=None`.
2. An exception from the authenticated provider, after a complete request has been accepted, is logged to trusted diagnostics and converted to a bounded `INTERNAL_ERROR` response correlated to the accepted request.
3. That error response is written at most once, then the connection is retired.
4. A response validation failure retires the connection and propagates as a protocol failure.
5. A partial/failed response write retires the connection and returns no replacement response. A second frame must never be attempted after a potentially partial write.
6. Native handle close uncertainty is terminal and raises; the connection is never reusable. Protocol-violation paths must surface that uncertainty rather than replacing it with only the original protocol error.

## Security boundary still open

The injected callbacks remain interfaces only. A future native backend must implement a real local-only Windows Named Pipe lifecycle, restrictive DACL creation, remote-client rejection, server-owned handle binding, bounded ReadFile/WriteFile operations, and deterministic handle cleanup. Token impersonation/inspection must run on a real dedicated OS-thread owner, with revert failure making that thread permanently unavailable. Until these are independently implemented and verified, the native adapter remains disabled and this code is not an authenticated Service transport.

## Verification classification

- Python tests: added for correlated exception response, clean EOF without fabricated response, and no retry after failed write. Execution pending.
- Mocked Win32: none added by this checkpoint.
- Direct Windows native: not performed.
- Actual Named Pipe accept/dispatch: not implemented.
- Service deployment: not performed.


## Additional lifecycle correction

A protocol identity/sequence/replay violation now invokes the checked terminal-retirement path. If the injected close operation fails, the caller receives a stable cleanup-uncertain transport error rather than only the original protocol violation. The connection remains closed and non-reusable. The convenience `terminal_retire()` and dispatcher close helper use the same checked path.

This still does not enforce OS-thread affinity: the close callback executes on the calling thread. The class documentation states this explicitly so the Python lifecycle abstraction cannot be mistaken for a dedicated native handle owner.
