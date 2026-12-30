# Compatibility, validation, and limitations (v0.1.0)

This report summarizes automated offline verification, operator-reported Windows
physical testing, and known limitations for OpenDory `0.1.0`. No new firmware
version, measured thrust/velocity/latency values, calibrated sensor readings, or
physical acceptance runs are claimed beyond what is listed below.

## Compatibility

| Area | Status |
|---|---|
| Vehicle | CHASING DORY only; other models are not validated |
| Firmware | Unknown in recorded physical sessions |
| Python | `>=3.12` (CPython 3.12–3.14 target) |
| Offline CI | Ubuntu (`3.12`, `3.13`, `3.14`) and Windows (`3.14`) |
| Physical hardware testing | Windows only (supervised pool/operating-area sessions) |
| Linux / macOS hardware runtime | Not validated |

## Offline CI coverage

The GitHub Actions workflow **Offline SDK verification**
(`.github/workflows/ci.yml`) runs on pushes to `main`, pull requests, and manual
dispatch using headless drivers (`SDL_VIDEODRIVER=dummy`,
`SDL_AUDIODRIVER=dummy`, `QT_QPA_PLATFORM=offscreen`) and pre-collection socket
blocking:

- **Regression matrix:** `ubuntu-latest` with Python `3.12`, `3.13`, and `3.14`,
  and `windows-latest` with Python `3.14`.
  - Editable install of `.[dev,client,video,piloting,gui]` and `pip check`
  - Deterministic fixture check (`tools/generate_fixtures.py --check`)
  - Offline test suite (`tools/run_offline_tests.py`)
  - In-memory PyAV video integration tests (`tests/test_video_integration.py`;
    OpenCV is not installed)
  - Wheel/sdist build (`python -m build --no-isolation`), strict `twine check`,
    and archive/documentation checks (`tools/check_release.py dist`)
  - Isolated wheel install checks (`tools/verify_install.py dist` with
    `--core-only`, default `[video,piloting]`, and `--gui`)
- **Quality job (`ubuntu-latest`, Python `3.14`):** `black --check`, `ruff check`,
  and `mypy` across configured paths.

On `main` commit `c1c67ba`, all five CI jobs (four regression matrix entries and
`quality`) passed. Check the GitHub Actions run for any subsequent pull request
or commit to verify its own revision.

### What offline CI does not cover

Offline CI uses synthetic fixtures, mocks, memory transports, dummy SDL/offscreen
Qt backends, and blocked Python sockets. It does **not** exercise physical ROVs,
live UDP/RTP networking, physical cameras, real gamepads, native desktop display
stacks, or end-to-end exposure-to-display latency. Native library calls are not
universally sandboxed by the Python socket guard.

## Validated capabilities (Windows physical testing)

The following capabilities reflect **operator-reported physical acceptance on
Windows** with a CHASING DORY (firmware unknown). They are distinct from offline
CI and do not imply Linux/macOS hardware validation or calibrated performance.

- **Desktop Pilot (`opendory-pilot`, PySide6) and local capture:**
  - Windowed and fullscreen live underwater video with progressive display while
    optional telemetry initialization completes.
  - Optional rich telemetry initialization before `motors.start()`, observing
    battery percentage, voltage, pressure, attitude, and heading (all raw and
    physically unvalidated).
  - Warm reconnection optimization when
    `configure_telemetry(skip_if_active=True)` skips redundant stream requests
    after fresh multi-sample observations.
  - Local native-resolution PNG snapshot capture, local MP4 video recording, and
    clean playback without UI overlays or onboard camera/storage commands.
- **Connection lifecycle and manual piloting:**
  - Normal hardware operation of the integrated connection-lifecycle and
    Fine Control / Cruise pilot implementation, plus operator-reported
    revalidation after pilot shutdown and diagnostics fixes.
  - Supervised pool testing (2026-12-22) demonstrating continuous graded and
    combined manual movement (surge/heave ±60, yaw ±40, commanded pitch ±100 RC
    units), three arm/disarm cycles with accepted ACKs and matching observed
    heartbeat state, and retained pitch/LED command composition.
- **Unified physical reconnection and manual disarm (operator-reported on Windows, firmware unknown):**
  - Repeated physical acceptance passed covering normal connection and arming,
    Wi-Fi interruption while armed, reconnection and HTTP control reacquisition
    in `ARMED_INHIBITED` mode (zero periodic `RC_CHANNELS_OVERRIDE`, controls
    inhibited), explicit manual disarm with visually confirmed thruster
    stopping, sustained protocol disarm confirmation (`>= 3` consecutive distinct
    fresh consistent disarmed heartbeats and `>= 1.0 s` post-ACK), return to
    normal piloting and subsequent rearming, multiple repeated loss-and-reconnect
    cycles, and the simplified **Reconnect (F5)** connection-loss screen.
  - This acceptance resolves the functional reconnection and manual-disarm
    workflow defects; it does **not** establish guaranteed physical stopping,
    firmware fail-safe behavior, universal recovery across firmware/platforms,
    HTTP grant exclusivity/release, or the initiating cause of Wi-Fi loss.
- **Hardware recovery acceptance (operator-reported, superseded by post-PR #60 defect):**
  - **R1–R3 (Normal lifecycle and warnings):** Passed in the earlier run.
  - **R4 (Wi-Fi loss and restricted OpenDory recovery — SUPERSEDED / FAILED):**
    When Wi-Fi was disconnected during armed operation, thrusters remained
    engaged. In the first post-PR #59 test, restricted Recovery / Disarm stopped
    the thrusters after Wi-Fi returned. However, in **subsequent post-PR #60
    hardware acceptance**, selecting `F7` Recovery after Wi-Fi loss while
    **disarmed** unexpectedly **engaged the physical thrusters** while Pilot
    displayed **"Protocol disarm confirmed."** `Retry (F5)` from the Link
    Unavailable screen also failed to establish a normal connection. This
    critical defect **supersedes** the prior R4 recovery acceptance. Automatic
    connect-and-disarm recovery is now **disabled** across the SDK, Qt Pilot,
    legacy Pilot, CLI (`--recovery-only`), and `F7` shortcut, and replaced with
    read-only **Observe Vehicle State (F7)**.
  - **R5 (Application termination):** Following termination of the Pilot
    application during armed operation in the earlier run, thrusters
    automatically stopped and a fresh Pilot process connected, armed, and
    operated the vehicle without a Dory power cycle. This single observation
    does **not** establish universal crash-stop behavior.
  - **R6 (OEM fallback):** Official CHASING app fallback was successfully
    demonstrated during earlier testing (not repeated in these sessions).

Those values are **RC command units**, not calibrated thrust, velocity, or
angles. Reported acceptance does **not** attest to calibrated movement envelopes
(including Fine Control, Cruise, `normal`, or `high`), pitch comparison presets
(`--pitch-rate 0.8` or `--pitch-delta 200`), armed LED toggling, universal
crash-stop behavior, or guaranteed physical recovery.

## Operating limitations

- **Initialization timing & experimental policy:** `initialize_control()`
  enforces `legacy_fixed` defaults (`15.0 s` settle + `10.0 s` GCS-heartbeat
  wait on UDP) in `v0.1.0`. Unvalidated accelerated timing
  (`InitializationTimingPolicy.evidence_based_candidate()`, or waits shortened
  below the `15.0 s` / `10.0 s` defaults) is rejected on physical UDP sessions
  and retained solely for offline research and future validation.
- **Progressive connection & reconnection qualifications:** Separation of
  observation from explicit control acquisition (`denied` vs `ambiguous`),
  sustained protocol disarm confirmation (3 distinct fresh consistent disarmed
  heartbeats and >= 1.0 s post-ACK), and `ARMED_INHIBITED` reconnection have
  passed offline tests and operator-reported repeated Windows hardware
  acceptance (firmware unknown). Protocol confirmation never guarantees physical
  stopping, and universal recovery / Linux & macOS hardware runtime remain
  unvalidated.
- **No physical-stop guarantee:** OpenDory is experimental software, not a
  verified fail-safe mechanism. Local cancellation, centered commands,
  protocol disarm ACKs, `CONFIRMED_DISARMED`, and application closure or crash
  do **not** guarantee physical stopping, zero thrust, a loss-response bound, or
  real-time command latency. Closing SDK resources does not disarm or release
  remote ownership. The pilot attempts a bounded explicit disarm on normal exit
  or recoverable errors only while session/readiness checks pass; abrupt
  termination cannot run cleanup handlers.
- **Loss of communications and disabled recovery:** During testing, the
  vehicle's thrusters remained engaged when Wi-Fi was disconnected during armed
  operation (R4) and following an earlier application failure. In subsequent
  testing after Wi-Fi loss while **disarmed**, restricted Recovery / Disarm
  (`initialize_recovery()` / `F7`) unexpectedly engaged the physical thrusters
  while reporting `"Protocol disarm confirmed."` Automatic connect-and-disarm
  recovery is therefore **disabled** and fails closed across all SDK, CLI, and
  UI entry points; `F7` now performs read-only **Observe Vehicle State** with no
  HTTP control acquisition or outbound propulsion commands. Normal SDK disarm
  paths also withhold `COMMAND_LONG(400, param1=0)` unless the vehicle is
  freshly observed armed (and explicitly distinguish `already_disarmed`,
  `cancelled_unsent_arm`, `refused`, `unconfirmed`, `session_unavailable`, and
  `confirmed_disarmed`, without claiming withholding proves physical stopping).
  Containment alone does **not** resolve the live-propulsion release gate. In a
  separate earlier test (R5), thrusters automatically stopped after Pilot was
  terminated during armed operation and a fresh Pilot process reconnected,
  armed, and operated the vehicle without a power cycle; that single
  observation does **not** establish universal crash-stop behavior. Official
  CHASING application fallback was also demonstrated during earlier testing
  (R6, not repeated in the later sessions). None of these observations
  guarantee stopping or recovery under future failure conditions, and the
  initiating cause of the earlier connection loss remains unresolved. Do not
  rely exclusively on either OpenDory or the official CHASING application as an
  emergency stopping mechanism. **Do not retrieve, handle, or disconnect the
  buoy-side tether on an actively propelling Dory as an emergency stopping
  method**: handling a propelling vehicle is hazardous, and wet electrical
  disconnection of the tether connector is unverified. Do not intentionally test
  tether disconnection or deliberately interrupt armed communications outside a
  separately reviewed safety procedure. See
  [Pilot connection and recovery](PILOT_CONNECTION.md) for session details.
- **Ownership unestablished:** HTTP control-grant exclusivity, remote ownership
  release, and competing-controller detection remain unestablished. No force
  takeover is implemented.
- **Video interface limitation:** Generated SDP always uses `c=IN IP4 0.0.0.0`
  regardless of `--bind-address` or `VideoStream(host=...)`. Use an isolated
  network and firewall policy for video exposure.
- **Raw, unvalidated telemetry and sensors:** Battery percentage/voltage/current,
  attitude, pressure/depth, and heading readings are raw and physically
  unvalidated. Battery remaining has been observed as raw zero (consistent with
  OEM reporting in the same session). Missing, sentinel, stale, and raw zero
  values must remain distinguishable.
- **Commanded pitch qualifications:** Target Pitch is a retained normalized
  command offset, not a measured angle. Exact physical polarity, range,
  asymmetry, release behavior, and dedicated reset are not established.
- **Armed lighting:** Retained LED-on coexisted with movement in pool testing,
  but toggling LEDs while armed/moving is not separately established.
- **Initialization waits:** `initialize_control()` retains 25 s of
  unconditional fixed waits (15 s settle + 10 s GCS-heartbeat wait) within
  roughly 28 s total physical initialization on UDP. These waits remain
  unchanged while tracked separately for optimization and validation. Rich
  telemetry configuration adds ~30 s when streams are not already active.
  Heartbeat state tuple transitions `(base_mode, custom_mode, system_status)`
  and initialization rejections are logged at `INFO`/`WARNING` level.
- **Video fidelity and latency:** Live camera presentation accuracy, lossless
  delivery, and exposure-to-display latency are unmeasured.
- **Local MP4 finalization:** Abrupt process termination (for example `SIGKILL`
  or power loss) is not guaranteed to leave a playable MP4 recording.
- **Unsupported features:** Onboard Dory photo/video/storage commands, device
  discovery, mode changes, parameter writes, cold-start universality, autonomous
  operation, and other ROV models or firmware are not implemented or validated.

## Reproducing offline verification

From a repository checkout with a Python 3.12+ virtual environment:

```bash
python -m pip install -e ".[dev,client,video,piloting,gui]"
python -m pip check
python tools/generate_fixtures.py --check
python tools/run_offline_tests.py
python tools/run_offline_tests.py tests/test_video_integration.py
python -m black --check src tests examples tools
python -m ruff check --no-cache src tests examples tools
python -m mypy
python -m build --no-isolation
python -m twine check --strict dist/*
python tools/check_release.py dist
python tools/verify_install.py dist --core-only
python tools/verify_install.py dist
python tools/verify_install.py dist --gui
```

On headless Linux systems, set `SDL_VIDEODRIVER=dummy`, `SDL_AUDIODRIVER=dummy`,
and `QT_QPA_PLATFORM=offscreen` (and install the Qt runtime libraries listed in
the [README](../README.md#1-install-before-joining-the-dory-wi-fi)). See
[CONTRIBUTING.md](../CONTRIBUTING.md) for development conventions and
[FIXTURES.md](FIXTURES.md) for test fixture provenance.
