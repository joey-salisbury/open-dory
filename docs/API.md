# OpenDory API guide

Use `DoryClient` as the application entry point. Importing the package or creating
a client opens no sockets. Optional dependencies load when needed.
Applications should use public APIs and must not add competing transport writers.

## Lifecycle and initialization

> **Safety limitation:** OpenDory is experimental software; thrusters remained
> engaged during Wi-Fi loss and an earlier application failure. In subsequent
> testing, restricted connect-and-disarm recovery (`initialize_recovery()` /
> `F7`) unexpectedly engaged the physical thrusters on a disarmed vehicle while
> reporting `"Protocol disarm confirmed."` Automatic recovery is **disabled**
> and fails closed pending safety validation. Protocol disarm ACKs and `close()`
> do not confirm physical stopping. Although automatic stopping was observed
> once after application termination, neither stopping nor recovery is
> guaranteed. Do not retrieve, handle, or disconnect the buoy-side tether on an
> actively propelling Dory to stop it. See
> [operating limitations](VALIDATION.md#operating-limitations).

`initialize_recovery()` and `client.recovery.disarm()` are disabled and raise
`SessionStateError` before any HTTP control acquisition or MAVLink transmission.
See [Pilot connection and observation](PILOT_CONNECTION.md).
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
or state. Physical initialization includes conservative settling/GCS timing
isolated in `InitializationTimingPolicy` (retaining the 15 s settle and 10 s
GCS-heartbeat defaults on UDP pending separate hardware validation); allow
approximately 45 s, not merely request-response latency. Ambiguity or failure in
`initialize_control()` consumes the session. Runtime state/heartbeat loss
revokes control.

### Progressive connection stages

`DoryClient` also separates connection stages so observation can be preserved
when control acquisition is denied or ambiguous:

1. **Native connectivity:** `connect()` opens the native session without HTTP or
   outbound MAVLink.
2. **Video and telemetry observation:** `video.start()`, `telemetry`, and
   `readiness` (`SessionReadiness`) remain independently usable.
3. **Explicit control acquisition:** `acquire_control(authorize_control=True)`
   attempts HTTP acquisition once and returns `ControlAcquisitionResult` with
   `outcome` in `("granted", "denied", "ambiguous")` (`remote_ownership` stays
   `"unknown"`). Only explicit rejection produces `"denied"`; uncertain,
   malformed, cancelled, or timed-out outcomes produce `"ambiguous"`. When
   denied or ambiguous, the client stays `CONNECTED` in read-only observation
   without retrying acquisition or assuming ownership release.
4. **Evidence-based readiness and timing:** `client.readiness` reports the
   current heartbeat tuple, age, freshness, consecutive consistent heartbeat
   count, acquisition outcome, and `InitializationTimingPolicy`.
5. **Motor-runtime attachment and manual disarm:** `attach_armed_inhibited()`
   supports authorized `memory` and `udp` sessions when HTTP control
   acquisition is `"granted"` and a fresh supported armed heartbeat
   `(128, 2, 4)` is observed, entering `ARMED_INHIBITED` (zero periodic
   `RC_CHANNELS_OVERRIDE`, including neutral vectors; movement, pitch, lighting,
   and arming inhibited; explicit manual `disarm()` enabled). After sustained
   protocol disarm confirmation completes with a fresh `(0, 2, 4)` heartbeat,
   `resume_disarmed_initialization()` reuses the existing HTTP grant to finish
   normal disarmed initialization without auto-arming or replaying commands.
   Repeated Windows physical acceptance has been operator-reported for this
   workflow; it does not establish guaranteed physical stopping, firmware
   fail-safe behavior, or universal recovery.

## Supported operations

| Method | Result and qualifications |
|---|---|
| `request_version(timeout=5.0)` | Request-associated ACK/version; not authoritative overall firmware identity |
| `read_parameters(timeout=10.0)` | Indexed `ParameterInventory`; inspect completeness, missing indices, duplicate names and counts |
| `configure_telemetry(profile="rich", *, skip_if_active=False)` | Bounded supported request schedule, not a promised message rate; physical execution approximately 30 s when requesting streams. With `skip_if_active=True`, skips the parameter read and stream requests (returning `requests_sent=0`) when all seven core rich telemetry types (`heartbeat`, `attitude`, `raw_imu`, `pressure`, `vfr_hud`, `battery`, `system_status`) have each been freshly observed at least twice during the current session |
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
- `disarm()` withholds `COMMAND_LONG(400, param1=0)` unless the vehicle is
  freshly observed armed. If already observed disarmed, it cancels local motion
  without transmitting disarm and records `disarm_outcome="already_observed_disarmed"`.
  If the vehicle state is unknown, stale, or uncertain while reporting disarmed,
  it raises `SessionStateError` and records the refusal reason. Protocol disarm
  confirmation conservatively requires a correlated successful `COMMAND_ACK`,
  at least **3** consecutive distinct, fresh, consistent disarmed heartbeats,
  and a minimum **1.0 s** observation window post-ACK (provisional defaults that
  cannot be weakened via public configuration). Inspect
  `motors.status.transition.disarm_outcome`; withholding or confirming protocol
  disarm never proves physical stopping. `close()` alone is not disarm.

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

## Local photo and video capture

`open_dory.video.capture` provides reusable, Qt-independent local capture over
decoded BGR24 `VideoFrame` objects using PyAV (`[video]` extra; no Pillow or
OpenCV required). Local capture never opens a second vehicle connection or
sends native onboard camera or storage commands.

- `default_capture_dir()` returns `~/OpenDory/captures` (outside source control).
- `build_capture_path(directory, *, kind, extension, simulated=False, now=None)`
  builds unique timestamped filenames (`dory_` for live, `dory_sim_` for
  simulation).
- `save_snapshot_png(frame, directory, *, simulated=False, now=None)` encodes a
  native-resolution PNG and writes it atomically via temp file + `os.replace`.
- `VideoRecorder(directory, *, simulated=False, max_queue_size=8, preferred_codec="libx264")`
  encodes MP4 (`libx264` with `mpeg4` fallback, `movflags=faststart`) on a
  bounded background worker thread. `submit(frame)` is strictly non-blocking and
  drops frames when full so disk or encoder stalls cannot delay preview or
  control loops. `stop(timeout=5.0)` drains queued frames, finalizes the MP4,
  and returns an immutable `RecordingStatus` (`active`, `path`,
  `elapsed_seconds`, `frames_written`, `frames_dropped`, `error`, `simulated`,
  `codec`). Encoder and muxer time bases both use `1/1000` with monotonic
  DTS/PTS guards to handle irregular real-world frame arrival rates. Abrupt
  process termination (e.g., `SIGKILL` or power loss) is not guaranteed to leave
  a playable MP4.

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