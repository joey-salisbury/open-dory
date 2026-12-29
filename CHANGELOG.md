# Changelog

## 0.1.0 — unreleased (pending publication)

Initial public release candidate preparation for `open-dory` (import namespace
`open_dory`). The actual release date will be recorded when the release tag and
package publication are completed.

### Highlights

- **Desktop Pilot MVP (`opendory-pilot`):** PySide6 graphical reference
  application (`open-dory[video,piloting,gui]`) with clean disconnected startup,
  explicit connection modes (Manual Piloting, Observation Only, Restricted
  Recovery), windowed/fullscreen live video, progressive video display during
  initialization, collapsible raw/unvalidated telemetry overlay, battery status
  with provenance tooltips, and expandable Diagnostics drawer.
  `opendory-pilot-qt` is retained as a compatibility alias and the earlier SDL
  interface remains available as `opendory-pilot-legacy`
  (`open-dory[video,piloting]`).
- **Local photo and video capture (`open_dory.video.capture`):** Qt-independent
  local PNG snapshot and MP4 recording (`libx264` with `mpeg4` fallback) over
  decoded live or simulated frames, with non-blocking bounded queuing, monotonic
  time-base handling (`1/1000`), and `dory_sim_` filename prefixing for
  simulation. Local capture does not invoke onboard Dory camera or storage
  commands.
- **Connection lifecycle and restricted recovery:** Persistent Pilot window on
  unavailable vehicles, startup/initialization failure, and established-session
  loss; explicit **Retry Connection (F5)**, **Cancel / Disconnect (F6)**, and
  **Recovery: connect + disarm (F7)** actions; serialized teardown independent of
  rendering; route-derived local IPv4 selection (`192.168.1.0/24`) with explicit
  override and binding diagnostics; and disarm-only `initialize_recovery()` with
  no movement, pitch, lighting, or normal control authority.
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
  during Wi-Fi loss and an earlier application failure. In one tested Wi-Fi-loss
  scenario (R4), restricted OpenDory recovery disarmed and stopped the vehicle
  after connectivity returned; in one termination test (R5), thrusters stopped
  automatically after Pilot exited; and official CHASING app fallback was
  demonstrated in earlier testing (R6). None of these observations guarantee
  stopping or recovery, and the initiating cause of the earlier connection loss
  and HTTP grant exclusivity/release remain unresolved. See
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
