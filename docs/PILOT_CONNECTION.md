# Pilot connection, networking, and recovery

`opendory-pilot` launches the PySide6 desktop Pilot (`open-dory[video,piloting,gui]`),
with `opendory-pilot-qt` retained as a compatibility alias. The earlier SDL
application remains available as `opendory-pilot-legacy` (`open-dory[video,piloting]`)
for troubleshooting and regression testing.

> **Qualification status — automatic recovery disabled:** During testing,
> thrusters remained engaged when Wi-Fi was disconnected during armed operation
> and following an earlier application failure. In subsequent physical testing
> after Wi-Fi loss while **disarmed**, restricted recovery
> (`initialize_recovery()` / `F7`) unexpectedly engaged the physical thrusters
> while reporting **"Protocol disarm confirmed."** That critical finding
> supersedes earlier single-scenario R4 recovery acceptance. Automatic
> connect-and-disarm recovery is now **disabled** and fails closed across the
> SDK, Qt Pilot, legacy Pilot, `--recovery-only` CLI flag, and `F7` shortcut;
> `F7` performs read-only **Observe Vehicle State** with no HTTP control
> acquisition or outbound propulsion commands. Containment alone does not
> resolve the live-propulsion release gate. In a separate earlier test (R5),
> thrusters stopped automatically after Pilot termination without claiming
> universal crash-stop behavior; official CHASING app fallback was
> demonstrated in earlier testing (R6). HTTP control-grant exclusivity, remote
> ownership release, and the initiating cause of connection loss remain
> unresolved. See [operating limitations](VALIDATION.md#operating-limitations).

## Starting and authorizing a session

By default, `opendory-pilot` opens in a clean disconnected state and opens no
sockets. It keeps the window open when a vehicle is unavailable, initialization
fails, or an established session is lost. Every connection attempt must be
explicitly initiated; there is no automatic retry or reconnection.

Authorizations express operator intent, not network authentication. Connecting
never arms the motors.

### Graphical authorization (`opendory-pilot`)

Click **Connect to Dory** to open the connection dialog, select one session mode,
and click **Authorize & Connect**:

| Mode | Capabilities |
|---|---|
| **Manual piloting** | Video, telemetry, movement, pitch, and lighting; starts disarmed |
| **Observation only** | Live video and raw telemetry; all control actions disabled (no HTTP or propulsion commands) |
| **Recovery / disarm only** | **Disabled** — fails closed pending safety validation |

Expand **Advanced** in the dialog to override the local bind address or toggle
enhanced telemetry initialization for manual piloting. UDP authorizations, armed
state, authority, movement, commanded pitch, lighting, and active recording
state are never saved or restored between sessions.

### CLI authorization (overrides and legacy Pilot)

When launching with explicit `--transport udp`, supply the matching flags:

- **Observation only:** `--authorize-connect`
- **Recovery / disarm only:** `--recovery-only` is **disabled** and exits
  non-zero before opening sockets or launching the GUI
- **Manual piloting:** `--authorize-connect --authorize-control --authorize-propulsion`
  (add `--authorize-led` to enable lighting commands)

Launching with `--transport udp` without sufficient authorization flags keeps
the window disconnected without opening sockets. Passing `--transport memory`
runs synthetic simulation data with no sockets and requires no hardware
authorization. Run `opendory-pilot --help` for the full CLI reference.

## Connection lifecycle and controls

Connection, initialization, telemetry configuration, and teardown run in a
background worker outside the GUI/SDL event loop.

| Action | Shortcut | Behavior |
|---|---|---|
| **Retry Connection** | `F5` | Start one new explicit session after prior teardown finishes; does not silently escalate observation into manual piloting |
| **Cancel / Disconnect** | `F6` | Cancel an in-flight attempt or disconnect a healthy session (attempting bounded normal disarm only when freshly observed armed) |
| **Observe Vehicle State** | `F7` | Start a read-only observation reconnect using the current bind address (zero HTTP control acquisition, zero propulsion commands) |

Key lifecycle states include `Not connected`, `Connecting`, `Initializing`,
`Requesting telemetry`, `Observing`, `Ready/disarmed`, `Armed`, `Connection lost`,
and `Connection failed`.

- **Observation-only reconnection (`F7`):** Reconnects without acquiring HTTP
  control or sending outbound MAVLink commands. Displays the fresh raw
  heartbeat tuple `(base_mode, custom_mode, system_status)`, heartbeat age, and
  freshness while explicitly stating that **physical thruster state is unknown
  from telemetry alone**. Normal piloting controls remain disabled until the
  operator explicitly authorizes a fresh normal session that passes the tested
  disarmed initialization checks `(0, 2, 4)`.
- **No automatic disarm recovery:** Any call to `initialize_recovery()`,
  `client.recovery.disarm()`, `PilotConnection.start(recovery=True)`,
  `SessionCoordinator.start_recovery()`, or `--recovery-only` fails closed
  without opening sockets or transmitting frames.

- Unavailable or stale vehicle state is never displayed as confirmed disarmed.
- If video stops updating for more than 3 seconds or a session fails, retained
  imagery is flagged as `STALE VIDEO — NOT LIVE`. Video-only demux or read
  errors do not themselves terminate a healthy control session.
- Only one session attempt runs at a time. Wait for teardown to complete before
  retrying. If local cleanup cannot be confirmed, restart Pilot rather than
  overlapping sessions.
- Each fresh session discards prior authority tokens, pending mode selections,
  movement, commanded pitch, and lighting, and resets to the launch profile.
  No automatic arming, replay, or restoration of previous-session commands occurs.
- Closing the window cancels an in-flight startup or attempts a bounded disarm
  on a healthy session. Failed sessions cannot send new commands.

### Initialization timing

`initialize_control()` isolates its waits inside `InitializationTimingPolicy`
while retaining the existing defaults: 25 seconds of unconditional fixed waits
(a 15 s settle wait and a 10 s GCS-heartbeat wait) within roughly 28 s total
physical control initialization on UDP (accelerated to 0.03 s / 0.03 s on
`memory`). These waits originated as experimental observation windows, not
proven firmware prerequisites, and will remain unchanged until separately
validated on hardware. When enhanced telemetry initialization is enabled,
`configure_telemetry(profile="rich", skip_if_active=True)` can add roughly 30 s
if the seven core telemetry types are not already actively streaming. Optional
telemetry configuration failures do not block piloting while the session
remains connected and control-initialized.

### Progressive connection and Connect / Reconnect workflow

Pilot presents a unified **Connect to Dory** / **Reconnect to Dory** flow that
separates native connectivity, video/telemetry observation, explicit control
acquisition, evidence-based readiness, and motor-runtime attachment:

- If a physical UDP vehicle reports an armed or non-`(0, 2, 4)` heartbeat, or if
  HTTP control acquisition is **denied** (explicit rejection) or **ambiguous**
  (timeout, cancel, malformed response, or socket error), Pilot preserves
  read-only video and telemetry observation with controls inhibited rather than
  closing the session or automatically retrying acquisition.
- **Denied** and **ambiguous** ownership outcomes are reported distinctly, and
  remote ownership always remains `unknown`.
- Armed-state control reacquisition remains **unconditionally unavailable on
  physical UDP sessions** pending separate hardware safety validation. Offline
  `memory`-transport tests exercise armed-inhibited attachment (zero periodic
  `RC_CHANNELS_OVERRIDE`, including neutral vectors) and explicit manual disarm
  using provisional sustained protocol-confirmation criteria (3 consecutive
  distinct, fresh, consistent disarmed heartbeats and >= 1.0 s observation
  window following a correlated successful `COMMAND_ACK`).

## Network configuration

Pilot defaults to `--bind-address auto`. On each explicit attempt, it performs a
local UDP route lookup toward `192.168.1.1:40000` without transmitting a probe
datagram. Addresses outside `192.168.1.0/24` are rejected instead of falling back
to an unrelated default route. Route inference is not vehicle discovery or proof
that the Dory is reachable.

- `--bind-address <local-ipv4>` overrides auto-selection. Multicast, loopback,
  and link-local addresses are rejected.
- `--bind-address 0.0.0.0` retains legacy OS-selected wildcard routing.
- An unavailable explicit address fails the attempt; correct network availability
  and retry manually. Nothing modifies Wi-Fi association, adapter settings, OS
  routes, or firewall rules.

`client.connection_details` and Pilot diagnostics separate the requested address,
route-inferred selection, and actual native/MAVLink/HTTP bindings.

**Video interface limitation:** Video SDP always specifies `c=IN IP4 0.0.0.0`
regardless of `--bind-address` or `VideoStream(host=...)`. Do not rely on
`--bind-address` to isolate video traffic; use an isolated network and firewall
policy.

## Troubleshooting

If a connection attempt fails or drops:

1. Confirm your computer is joined to the buoy Wi-Fi and has an IPv4 address on
   `192.168.1.0/24` (or an appropriate explicit `--bind-address`).
2. Close the official app and any competing control sessions or lingering Pilot
   processes that may hold local ports or remote control state.
3. Verify local firewall rules allow UDP only on the isolated Dory network.
4. Check the diagnostic log path printed at startup (see [Support](SUPPORT.md)
   for log locations and `--log-level DEBUG` / `--report PATH` options).
5. Confirm actual vehicle state before starting a fresh session. Normal control
   initialization expects a fresh disarmed heartbeat (`base_mode == 0`,
   `custom_mode == 2`, `system_status == 4`).

## Restricted recovery API (disabled)

`DoryClient.initialize_recovery()` and `client.recovery.disarm()` are
**disabled** and unconditionally raise `SessionStateError` before any HTTP
control acquisition or MAVLink transmission. Defense-in-depth guards in the
client transport also reject `recovery_disarm` frames.

To inspect vehicle state after communications loss without sending
propulsion-affecting commands, use observation-only `client.connect()` and
inspect `client.telemetry.heartbeat` (`base_mode`, `custom_mode`,
`system_status`, `age`, and `fresh`). Any future pre-initialization disarm
mechanism requires separate safety validation before being enabled.

Normal `client.motors.disarm()` and shutdown disarm paths withhold
`COMMAND_LONG(400, param1=0)` unless the vehicle is freshly observed armed, and
explicitly distinguish `already_disarmed`, `cancelled_unsent_arm`, `refused`
(unknown, stale, or uncertain state), `unconfirmed`, `session_unavailable`, and
`confirmed_disarmed` in `TransitionStatus.disarm_outcome` and shutdown reports.
Withholding a disarm command does **not** establish physical stopping.

## Limitations and safety qualifications

See [operating limitations](VALIDATION.md#operating-limitations) for the
authoritative summary. Key session-level qualifications:

- **Automatic recovery is disabled:** Disarmed `F7` recovery unexpectedly
  engaged physical thrusters while reporting `"Protocol disarm confirmed."`
  Neither OpenDory nor the official CHASING application should be relied upon
  exclusively as an emergency stopping mechanism.
- **No tether-disconnect emergency procedure:** Do not retrieve, handle, or
  disconnect the buoy-side tether on an actively propelling Dory to stop it.
  Wet electrical disconnection suitability is unverified, and handling a
  propelling vehicle is hazardous.
- **Disarm and cleanup are not physical stopping:** Protocol disarm ACKs,
  `CONFIRMED_DISARMED`, `already_disarmed`, centered commands, and local closure
  do not prove zero thrust or physical cessation. Although thrusters
  automatically stopped in one Pilot termination test (R5), that single
  observation does not establish universal crash-stop behavior.
- **Ownership is unestablished:** HTTP grant exclusivity, remote ownership
  release, and competing-controller behavior remain unresolved. No force
  takeover, ownership renewal, or calibration is implemented.
- **Connection loss:** The initiating cause of connection loss remains
  unresolved. Do not deliberately interrupt armed communications or attempt an
  armed recovery handoff outside a separately reviewed safety procedure.
