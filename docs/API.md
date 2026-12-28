# OpenDory API guide

Use `DoryClient` as the application entry point. Importing the package or creating
a client opens no sockets. Optional dependencies load when needed.
Applications should use public APIs and must not add competing transport writers.

## Lifecycle and initialization

For an explicit disarm-only session, see [restricted recovery](PILOT_CONNECTION.md).
`initialize_recovery(authorize_disarm=True)` is separate from normal readiness;
`client.recovery.disarm()` requests once with bounded protocol confirmation.
It never grants motor authority or enables arm, movement, pitch or lighting.
`connection_details` distinguishes requested/native/MAVLink bindings; video remains
SDP-wildcard rather than interface-restricted.

```python
from open_dory import DoryClient

with DoryClient(video=True) as dory:
    frame = dory.video.read(timeout=1.0)
    dory.initialize_control(authorize_control=True, authorize_led=True)
    version = dory.request_version()
    parameters = dory.read_parameters()
    dory.configure_telemetry()
    print(version, parameters.complete, dory.telemetry)
    print(dory.set_led(True))
    print(dory.set_led(False))
print(dory.close_report)
```

This example uses memory transport and requires the `[video]` extra.
For real hardware the constructor requires both
`transport="udp"` and `authorize_connect=True`; those arguments are operator
intent, not network authentication. Initialization separately permits one HTTP
control-acquisition transaction and supported request initialization. It does not
arm. LED and propulsion permission are separate. No automatic retries,
reconnection, reacquisition, replay or rearming are provided.

One client owns one session. `connect(timeout=10.0)` is idempotent while connected;
closed/failed clients must be replaced deliberately, not reconnected. Context exit
closes on exceptions too. Lifecycle states are NEW, CONNECTING, CONNECTED, CLOSING,
CLOSED and FAILED. Initialization is separately tracked. Observation-only
connection sends native session traffic but no outbound MAVLink or HTTP grant.

Initialization waits up to `readiness_timeout` (default 5 s) for a fresh expected
disarmed heartbeat before acquisition. It does not wait away an unsafe identity
or state. Physical initialization includes conservative settling/GCS timing;
allow approximately 45 s, not merely request-response latency. Ambiguity or
failure consumes the session. Runtime state/heartbeat loss revokes control.

## Supported operations

| Method | Result and qualifications |
|---|---|
| `request_version(timeout=5.0)` | Request-associated ACK/version; not authoritative overall firmware identity |
| `read_parameters(timeout=10.0)` | Indexed `ParameterInventory`; inspect completeness, missing indices, duplicate names and counts |
| `configure_telemetry(profile="rich")` | Bounded supported request schedule, not a promised message rate; physical execution approximately 30 s |
| `set_led(enabled)` | Boolean, bounded local transmission accounting; no physical ACK; shared RC writer when motors selected |
| `close()` | Cancels local work, closes resources and joins workers; does not actuate or release remote ownership |

Only supported request forms exist; there is no public arbitrary command,
parameter-write or mode-change interface. Parameter names can collide/truncate:
do not replace the indexed inventory with an authoritative name-only dictionary.
Read values remain raw; no unverified scale or calibration interpretation.

## Continuous manual control

Types are in `open_dory.motors` and exported at package level:
`AxisConfig`, `ControlConfig`, `MovementIntent`, `PitchUpdate`, `ControlToken`,
`MotorStatus`, `TransitionStatus`, `CancellationResult`, `MotorControl`.

After initialization, `motors.start(ControlConfig(), authorize_propulsion=True)`
selects the runtime but does not arm. Acquire a token with
`acquire_authority("manual")`; submit fresh neutral intent before explicit
`arm()`. Inspect ACK **and** matching observed state separately. After transition,
fresh neutral recovery is required before movement. The compact
[memory-only motor walkthrough](../examples/motor_api_memory.py) demonstrates
these calls without sockets. For supervised device control, use the reference
pilot rather than converting that walkthrough into a one-shot hardware script.

`MovementIntent(sequence, created_at, expires_at, surge=0, yaw=0, heave=0)` uses
normalized [-1, 1] axes. Sequences increase per authority; original monotonic
creation/expiry must remain fresh, with lifetime at most 250 ms. A worker must
not repeatedly renew an old input sample. `AxisConfig` sets signed bounds/gain;
the defaults are surge/heave ±60 and yaw ±40 RC command units.

- `submit(token, intent)` replaces momentary work with the latest fresh input.
- `cancel_movement(token)` invalidates movement, retaining pitch and LED; its
  result qualifies in-flight work that cannot be recalled.
- `set_pitch`, `adjust_pitch`, `reset_pitch` take fresh sequenced `PitchUpdate`s.
  Pitch is retained commanded offset, not measured angle. Disarm does not reset it.
- `request_led(bool)` updates retained lighting nonblockingly for the next shared
  RC frame. It does not renew movement or create another writer.
- `transfer_authority`, `preempt_authority`, `release_authority` explicitly cancel
  or hand off local authority. Old generation tokens cannot affect a new owner.
  New owners require fresh neutral; there is no automatic restoration.
- `disarm()` explicitly requests a state transition; inspect its outcome before
  treating it as successful. `close()` alone is not disarm.

Configure version/parameters/rich telemetry before selecting motors: blocking
request operations are excluded afterward. Video/status/telemetry remain usable.
`motors.status` separates commanded/last locally transmitted values, freshness,
authority, inhibition, transitions, ACKs, uncertainty and observed state. None is
proof of physical delivery, zero thrust or remote exclusivity.

## Observation APIs

`telemetry` is an immutable snapshot of optional observations: heartbeat,
attitude, raw IMU, battery, system status, pressure, VFR HUD, status text,
magnetometer-calibration progress and periodic/request-associated versions.
Each observation exposes value, age, freshness, receive time, simulation,
present/invalid fields and `physically_validated` (currently false).

Missing observation, absent field, unavailable sentinel, stale data and raw zero
are different. `invalid_fields` is nonexhaustive. Never infer usable attitude,
depth, charge or calibration completion simply from a message's presence.

`mavlink.receive_message(timeout=1.0)` returns a decoded envelope or `None`.
Public FIFO drops oldest on overflow; internal matching happens before public
delivery. Multiple readers compete. It is not lossless archival storage.

`video.start()`, `read(timeout=1.0)`, `stop()` manage video independently. A frame
contains BGR24 NumPy `image`, width, height, sequence and local decode timestamp,
not exposure time. `video.health` reports local counters/errors; queue replacement
is not network packet loss. Start does not guarantee first-frame availability.
Treat image arrays as application-owned and synchronize sharing yourself.

### Video interface limitation

The current generated SDP contains `c=IN IP4 0.0.0.0` regardless of
`VideoStream(host=...)` or `DoryClient(bind_address=...)`. The host is retained
for video diagnostics but does not select or restrict the video interface.
The port is used. `bind_address` still applies to native-session/MAVLink sockets;
it is not a video isolation/security boundary. Use an isolated network and
appropriate firewall policy. Interface-specific video selection is not supported.

## Concurrency, errors and shutdown

Use application worker threads for blocking initialization/requests/closure;
never block a GUI event loop. No user callback runs on SDK workers. The session
worker is sole transport writer, and client operations serialize. Response
timeouts do not include arbitrary time queued behind another operation.

Errors derive from `DorySDKError`: authorization, state, connection loss, timeout
and shutdown exceptions. Parameter timeout can return partial inventory; version
timeout raises; observation reads return `None`. Optional dependencies may raise
`ImportError`; bad configuration raises `ValueError`.

Inspect `close_report.complete`, errors and remote ownership. Incomplete shutdown
raises `ShutdownError`. Context exit preserves an existing application exception
and logs secondary cleanup failures. No shutdown path establishes physical stop,
remote grant release, pitch center or LED-off. [Validation limits](VALIDATION.md).