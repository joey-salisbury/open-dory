# Changelog

## 0.1.0 — unreleased (pending publication)

Initial public release candidate preparation for `open-dory` (import namespace
`open_dory`). The actual release date will be recorded when the release tag and
package publication are completed.

### Highlights

- **Desktop Pilot MVP (`opendory-pilot`):** PySide6 graphical reference
  application (`open-dory[video,piloting,gui]`) with clean disconnected startup,
  explicit connection modes (Manual Piloting and Observation Only; Restricted
  Recovery is disabled pending safety validation), windowed/fullscreen live
  video, progressive video display during initialization, collapsible
  raw/unvalidated telemetry overlay, battery status with provenance tooltips,
  and expandable Diagnostics drawer.
  `opendory-pilot-qt` is retained as a compatibility alias and the earlier SDL
  interface remains available as `opendory-pilot-legacy`
  (`open-dory[video,piloting]`).
- **Local photo and video capture (`open_dory.video.capture`):** Qt-independent
  local PNG snapshot and MP4 recording (`libx264` with `mpeg4` fallback) over
  decoded live or simulated frames, with non-blocking bounded queuing, monotonic
  time-base handling (`1/1000`), and `dory_sim_` filename prefixing for
  simulation. Local capture does not invoke onboard Dory camera or storage
  commands.
- **Unified progressive connection, physical armed-state reconnection, and simplified UI:**
  Separates native connectivity, video/telemetry observation, explicit control
  acquisition (`DoryClient.acquire_control()` distinguishing explicit
  `"denied"` rejection from `"ambiguous"` outcomes while preserving observation
  and inhibiting control without auto-retry), evidence-based readiness
  (`DoryClient.readiness` / `SessionReadiness`), isolated
  `InitializationTimingPolicy` (enforcing `15.0 s` / `10.0 s` `legacy_fixed`
  UDP defaults in `v0.1.0`; experimental accelerated timing is unavailable on
  physical UDP sessions and retained for offline research only), and
  `ARMED_INHIBITED` reconnection (`DoryClient.attach_armed_inhibited()` +
  `resume_disarmed_initialization()`). Reconnecting to a freshly observed armed
  vehicle with granted control acquisition emits zero periodic
  `RC_CHANNELS_OVERRIDE` (including neutral vectors), inhibits movement, pitch,
  lighting, and arming, allows explicit manual disarm with sustained protocol
  confirmation (`>= 3` consecutive distinct, fresh, consistent disarmed
  heartbeats and `>= 1.0 s` post-ACK), and reuses the existing HTTP grant to
  return to `Ready/disarmed`. Connection-loss UI is simplified to one primary
  **Reconnect (F5)** action while retaining **Observation only** inside the
  connection dialog and preserving the live viewport during `Arming`,
  `Disarming`, and `Transition pending`. Operator-reported repeated Windows
  physical acceptance passed (firmware unknown); automatic connect-and-disarm
  recovery remains disabled, and guaranteed physical stopping, firmware
  fail-safe behavior, ownership exclusivity/release, and universal recovery
  remain unestablished.
- **Connection lifecycle and recovery containment:** Persistent Pilot window on
  unavailable vehicles, startup/initialization failure, and established-session
  loss; explicit **Retry Connection (F5)**, **Cancel / Disconnect (F6)**, and
  read-only **Observe Vehicle State (F7)** actions (zero HTTP control
  acquisition or propulsion commands); serialized teardown independent of
  rendering; route-derived local IPv4 selection (`192.168.1.0/24`) with explicit
  override and binding diagnostics; `INFO`-level heartbeat state transition
  logging; fail-closed containment of `initialize_recovery()`,
  `client.recovery.disarm()`, and `--recovery-only`; and hardened motor disarm
  guards withholding redundant `COMMAND_LONG(400, param1=0)` unless the vehicle
  is freshly observed armed.
- **In-session movement profiles:** Fine Control (`120/120/60`) startup default
  with Y/M switching to Cruise (`400/400/200`) over a fixed runtime ceiling,
  requiring fresh neutral input before sensitivity increases and preserving
  retained pitch and lighting. Commissioning (`acceptance`, `precision`),
  `normal`, `high`, and `custom` profiles remain available.
- **Core SDK and protocol interfaces:** Memory-default `DoryClient` and explicit
  UDP sessions, MAVLink parsing/requests, version and indexed parameter reads,
  bounded rich-telemetry initialization (with optional `skip_if_active=True` warm
  reconnect optimization), typed provenance-aware telemetry observations,
  shared retained lighting, explicit arm/disarm, combined proportional
  surge/heave/yaw control, retained commanded pitch, expiring movement intents,
  and local authority handoffs.
- **Diagnostics, examples, and offline verification:** Per-user rotating pilot
  diagnostics, headless client and memory-only motor API walkthroughs,
  reproducible synthetic fixtures, cross-platform GitHub Actions verification
  (Ubuntu CPython 3.12–3.14 and Windows CPython 3.14), wheel/sdist payload
  checks, and isolated install checks covering core, video/piloting, and GUI
  extras.

### Known limitations

- OpenDory is an independent, unofficial SDK; not affiliated with or endorsed by
  CHASING.
- OpenDory is experimental software. During testing, thrusters remained engaged
  during Wi-Fi loss and an earlier application failure. In subsequent testing,
  disarmed `F7` recovery unexpectedly engaged physical thrusters while reporting
  `"Protocol disarm confirmed."` Automatic connect-and-disarm recovery is now
  **disabled** across all SDK, CLI, and UI entry points; containment alone does
  not resolve the live-propulsion release gate. In one earlier termination test
  (R5), thrusters stopped automatically after Pilot exited; and official
  CHASING app fallback was demonstrated in earlier testing (R6). None of these
  observations guarantee stopping or recovery, and the initiating cause of the
  earlier connection loss and HTTP grant exclusivity/release remain unresolved.
  Do not retrieve, handle, or disconnect the buoy-side tether on an actively
  propelling Dory to stop it. See
  [operating limitations](docs/VALIDATION.md#operating-limitations).
- Local cancellation, centered commands, protocol disarm ACKs, and application
  closure do not guarantee physical stopping or zero thrust.
- Battery, attitude, depth, pressure, and heading readings remain raw and
  physically unvalidated. Target Pitch is a retained normalized command, not a
  measured angle; physical polarity, range, asymmetry, and reset remain
  qualified. Armed/moving LED toggling is not separately established.
- Video SDP binds to `0.0.0.0` regardless of `--bind-address`; use network
  isolation and firewall policy for video exposure.
- Control initialization retains 25 s of unconditional fixed waits (15 s settle
  + 10 s GCS heartbeat wait) within roughly 28 s total physical initialization.
- Onboard Dory photo/video/media management, device discovery, mode changes,
  parameter writes, and autonomous operation are not implemented.

See [compatibility, validation and limitations](docs/VALIDATION.md) for tested
configurations and qualified hardware acceptance evidence.
