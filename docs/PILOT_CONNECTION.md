# Pilot connection, networking, and recovery

`opendory-pilot` launches the PySide6 desktop Pilot (`open-dory[video,piloting,gui]`),
with `opendory-pilot-qt` retained as a compatibility alias. The earlier SDL
application remains available as `opendory-pilot-legacy` (`open-dory[video,piloting]`)
for troubleshooting and regression testing.

> **Qualification status:** During testing, thrusters remained engaged when
> Wi-Fi was disconnected during armed operation and following an earlier
> application failure. In one tested Wi-Fi-loss scenario (R4), OpenDory's
> restricted recovery (`initialize_recovery()` / **Recovery (F7)**) successfully
> disarmed the vehicle with operator-confirmed physical stopping after Wi-Fi
> returned; in a separate test (R5), thrusters stopped automatically after
> Pilot termination without claiming universal crash-stop behavior. Official
> CHASING app fallback was demonstrated in earlier testing. Recovery is **not**
> guaranteed, HTTP control-grant exclusivity and remote ownership release
> remain unestablished, and the initiating cause of the earlier connection loss
> remains unresolved. See
> [operating limitations](VALIDATION.md#operating-limitations).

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
| **Observation only** | Live video and raw telemetry; all control actions disabled |
| **Recovery / disarm only** | One bounded disarm request; no video, movement, pitch, or lighting |

Expand **Advanced** in the dialog to override the local bind address or toggle
enhanced telemetry initialization for manual piloting. UDP authorizations, armed
state, authority, movement, commanded pitch, lighting, and active recording
state are never saved or restored between sessions.

### CLI authorization (overrides and legacy Pilot)

When launching with explicit `--transport udp`, supply the matching flags:

- **Observation only:** `--authorize-connect`
- **Recovery / disarm only:** `--authorize-connect --authorize-control --recovery-only`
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
| **Retry Connection** | `F5` | Start one new explicit session after prior teardown finishes; does not silently escalate a recovery session into manual piloting |
| **Cancel / Disconnect** | `F6` | Cancel an in-flight attempt, disconnect a healthy session (attempting bounded normal disarm when healthy), or close a completed recovery summary back to `Not connected` |
| **Recovery: connect + disarm** | `F7` | Start a restricted disarm-only recovery session using the current bind address |

Key lifecycle states include `Not connected`, `Connecting`, `Initializing`,
`Requesting telemetry`, `Observing`, `Ready/disarmed`, `Armed`, `Connection lost`,
`Recovery/disarm`, and `Connection failed`.

- When a restricted recovery session completes with `CONFIRMED_DISARMED`, Pilot
  displays **Protocol disarm confirmed** along with **Connect to Dory** (to
  explicitly authorize a fresh normal session with the loss-of-communications
  warning), **Start Simulation**, and **Close Recovery (F6)** (which returns to
  `Not connected` while retaining the last recovery result). No restart is
  required.
- If recovery fails before disarm is sent (`NOT_STARTED`) or fails to confirm
  disarm (`UNCONFIRMED`), Pilot reports the outcome honestly and warns that
  physical vehicle state is **UNKNOWN**. **Retry (F5)** never silently promotes
  a recovery session into manual piloting.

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

`initialize_control()` currently includes 25 seconds of unconditional fixed
waits (a 15 s settle wait and a 10 s GCS-heartbeat wait) within roughly 28 s
total physical control initialization on UDP. When enhanced telemetry
initialization is enabled, `configure_telemetry(profile="rich", skip_if_active=True)`
can add roughly 30 s if the seven core telemetry types are not already actively
streaming. Optional telemetry configuration failures do not block piloting while
the session remains connected and control-initialized.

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

## Disarm-only recovery API (SDK)

Applications can request a restricted disarm-only session using a new
`DoryClient`:

```python
client.connect()
client.initialize_recovery(authorize_disarm=True, readiness_timeout=5.0)
status = client.recovery.disarm(timeout=3.0)
```

`initialize_recovery()` requires a valid native session, a fresh heartbeat from
the expected endpoint/identity with supported state (`base_mode` `0` or `128`,
`custom_mode == 2`, `system_status == 4`), and the existing bounded HTTP grant.
It does not run the normal version/warm-up sequence or create a motor runtime.

- Recovery sends no normal RC stream and grants no movement authority. Arm,
  movement, pitch, lighting, and read/configuration calls raise
  `SessionStateError`.
- `client.recovery.disarm()` sends at most one disarm request per session with
  no automatic retry. `CONFIRMED_DISARMED` requires an accepted `COMMAND_ACK`
  (command `400`, result `0`) followed by a fresh disarmed heartbeat
  (`base_mode == 0`).
- Rejection, timeout, or connection loss leaves the outcome unconfirmed and the
  physical state unknown.
- Close the recovery client and start a new normal session before piloting.
  Recovery never promotes itself to normal authority or arms the vehicle.

## Limitations and safety qualifications

See [operating limitations](VALIDATION.md#operating-limitations) for the
authoritative summary. Key session-level qualifications:

- **Recovery is not guaranteed:** OpenDory's restricted recovery
  (`Recovery (F7)` / `initialize_recovery()`) successfully disarmed and stopped
  the vehicle in one tested Wi-Fi-loss scenario (R4) after connectivity
  returned, and official CHASING app fallback was demonstrated in earlier
  testing (R6). Neither guarantees recovery under future failure conditions. Do
  not rely exclusively on either OpenDory or the official CHASING application
  as an emergency stopping mechanism.
- **Disarm and cleanup are not physical stopping:** Protocol disarm ACKs,
  `CONFIRMED_DISARMED`, centered commands, and local closure do not prove zero
  thrust or physical cessation. Although thrusters automatically stopped in one
  Pilot termination test (R5), that single observation does not establish
  universal crash-stop behavior.
- **Ownership is unestablished:** HTTP grant exclusivity, remote ownership
  release, and competing-controller behavior remain unresolved. No force
  takeover, ownership renewal, or calibration is implemented.
- **Connection loss:** The initiating cause of connection loss remains
  unresolved. Do not deliberately interrupt armed communications or attempt an
  armed recovery handoff outside a separately reviewed safety procedure.
