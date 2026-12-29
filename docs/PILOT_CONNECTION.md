# Pilot connection lifecycle and restricted recovery

**Release blocker [#54](https://github.com/joey-salisbury/open-dory/issues/54)
remains open. Recovery interoperability is not physically validated.** This work
does not establish the initiating cause of the recurrent communications failure.

## Ordinary operation

`opendory-pilot` launches the PySide6 desktop Pilot (`open-dory[video,piloting,gui]`),
with `opendory-pilot-qt` retained as a compatibility alias. The earlier SDL
application remains available as `opendory-pilot-legacy` (`open-dory[video,piloting]`)
for troubleshooting and regression testing.

The desktop Pilot opens in a clean disconnected state and keeps its window open
when a Dory is unavailable, initialization fails, or an established session is
lost. Each connection attempt is explicitly initiated by the operator (or via
explicit CLI override flags). There is no automatic retry or reconnection.
Expected connection errors are shown with context; unexpected application errors
still receive bounded shutdown and an error exit. SDK exceptions remain
meaningful to other applications.

**Known timing note:** `initialize_control()` currently includes 25 seconds of
unconditional fixed waits (a 15 s settle wait and a 10 s GCS-heartbeat wait)
within roughly 28 s total physical control initialization. These waits are
preserved unchanged in this release and tracked as a separate future SDK
optimization opportunity. Optional rich telemetry streaming does not replace
current-session control-authority establishment.

- **Retry Connection / F5:** request one new normal session after old teardown.
- **Cancel / Disconnect / F6:** cancel an attempt, or request bounded normal
  disarm and disconnect a healthy session. Local cleanup is not physical stop.
- **Recovery: connect + disarm / F7:** explicitly authorize a new restricted
  connection and one disarm request. Not a normal-control reconnect.

Status distinguishes Not connected, Connecting, Initializing, Ready/disarmed,
Armed, Connection lost, Recovery/disarm and Connection failed. Unavailable state
is never displayed as confirmed disarmed. Retained video on a failed session is
marked STALE and is not live. Video-only demux/read failure does not itself
terminate a healthy control session; missing video must be treated as unavailable
visual feedback, not proof of a communications root cause.

All connection/initialization and cleanup work runs outside SDL input/rendering.
An attempt must finish teardown before another session can be created. If local
cleanup cannot be confirmed, restart Pilot rather than overlap sessions. Attempts
retain existing native, readiness and HTTP budgets; no protocol timeout or
keepalive changes are introduced. Closing the window cancels startup; healthy
runtime exit attempts bounded disarm. Failed sessions cannot send new commands.

UDP still requires explicit operator intent (`--authorize-connect`,
`--authorize-control`, and `--authorize-propulsion` for normal piloting). Without
these flags the UDP window can remain open, but no connection is attempted.
No automatic arm, replay or restoration of previous-session pitch/movement occurs.

## Interface selection

Pilot defaults to `--bind-address auto`. On each explicit attempt, a local UDP
route lookup to 192.168.1.1 selects a local address without transmitting a probe
datagram. An address outside the known Dory subnet is rejected rather than using
an unrelated internet default route. This is route inference, not vehicle
discovery or reachability confirmation. It works with either Wi-Fi adapter.

`--bind-address LOCAL_IPV4` takes precedence, including explicit `0.0.0.0` for
legacy OS-selected wildcard behavior. An unavailable explicit address fails the
attempt and can be retried after correcting network availability. Nothing changes
Wi-Fi association, adapter settings, routes or Windows configuration.

Diagnostics distinguish requested address, route-inferred selection and actual
native/MAVLink socket bindings. HTTP records its actual local endpoint separately.
**Video uses the existing SDP wildcard and is not restricted to that interface.**

## Disarm-only SDK capability

Use a new `DoryClient`, connect, call
`initialize_recovery(authorize_disarm=True)`, then explicitly call
`client.recovery.disarm(timeout=3.0)`. Initialization requires a valid native
session, a fresh heartbeat from the expected endpoint/identity, supported state
with either armed or disarmed flag, and the existing bounded HTTP grant. It does
not run the ordinary version/warm-up sequence or create a motor runtime.

Recovery sends no normal RC stream and grants no movement authority. Normal arm,
movement, pitch, lighting and read/configuration operations remain unavailable.
Disarm is attempted once per session, with no automatic retries. Success requires
an accepted command ACK and subsequent fresh observed disarmed heartbeat. ACK
association remains protocol-limited; reported disarm is not a physical-stop
measurement. Rejection, loss and timeout are unconfirmed outcomes.

Close the recovery client and explicitly request a new normal session/readiness
before piloting. Recovery never promotes itself to normal authority or arms.
HTTP grant exclusivity, ownership release and recovery interoperability remain
qualified unknowns. No force takeover, ownership renewal or calibration is added.

## Incident assessment and revalidation

December 28 records heartbeat failure, a managed Pilot exit and unconfirmed disarm.
Three relaunches failed before HTTP acquisition; normal armed-state initialization
is a separate structural recovery limitation, not the demonstrated cause of those
three failures. WLAN events correlate with disruption but their earliest retrieved
timestamp follows heartbeat failure. Do not infer video timeout as initiating
cause or treat a later successful relaunch after OEM disarm as isolated proof of
an armed-state dependency. Private evidence is preserved outside this repository.

Offline tests precede separately authorized hardware work. Use practical normal
operation with either functioning adapter, explicit readiness/arm, ordinary graded
movement, normal disarm, independent physical observation and preserved logs.
Do not deliberately induce armed communications loss or an armed recovery handoff
without a separate scoped safety review. No TP-Link comparison is a prerequisite.

Related: [#9](https://github.com/joey-salisbury/open-dory/issues/9),
[#10](https://github.com/joey-salisbury/open-dory/issues/10),
[#11](https://github.com/joey-salisbury/open-dory/issues/11),
[#13](https://github.com/joey-salisbury/open-dory/issues/13),
[#14](https://github.com/joey-salisbury/open-dory/issues/14),
[#38](https://github.com/joey-salisbury/open-dory/issues/38).