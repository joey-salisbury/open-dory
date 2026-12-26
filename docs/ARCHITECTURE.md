# Architecture and implementation rationale

The reusable package is only `src/open_dory/`. Examples consume public APIs;
tests use memory transports and mocks. Developer tools are not SDK dependencies.

`DoryClient` owns a native session, MAVLink receive/parser pipeline, snapshot
state, optional video worker and a single session writer. Immutable observations
separate freshness/presence/validity from values. Public queues are deliberately
lossy/latest-oriented, not evidence archives.

The control facade composes movement, retained pitch and LED into one RC stream.
Short locks protect state/reservations; transport I/O is outside those locks.
Cancellation before reservation centers movement; in-flight sends cannot be
recalled. Scheduling skips delayed catch-up frames and is not hard real time.

Authority tokens are local generation-bound capabilities, not authentication,
remote locks or serialized ownership. Explicit handoff cancels old intent and
requires new neutral input. Original input timestamps prevent background workers
from keeping stale motion alive. Retained pitch/lighting remain visible across
handoff/disarm, avoiding silent changes in command state.

Memory simulation traverses the normal parser/session/control interfaces with
synthetic observations. It opens no sockets and supplies no physics model.
Physical UDP is a separate explicit path requiring operator authorization.
Connection, initialization, LED permission, motor selection and arming are
separate actions. No automatic reconnect/rearm/replay follows failure.

Research applications should consume frames/snapshots externally and use the
public authority API. Ground-station UI, computer vision and autonomy do not
belong inside protocol or transport code. Applications can evolve independently
without adding competing transport writers or embedding UI policy in the SDK.