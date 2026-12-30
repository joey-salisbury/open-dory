# OpenDory

OpenDory is an **independent, unofficial** Python SDK for the CHASING DORY underwater ROV.
Use the included **graphical reference pilot** for live video and supervised
keyboard/gamepad control, or build your own application. Not affiliated with or
endorsed by CHASING.

![OpenDory Pilot displaying live underwater video, vehicle telemetry, and local media capture controls during testing with a CHASING DORY.](docs/assets/pilot-hardware.png)

## Pilot your Dory

> **IMPORTANT — Loss of communications & disabled recovery**
>
> OpenDory is experimental software. During testing, the vehicle's thrusters
> remained engaged when Wi-Fi was disconnected during armed operation and
> following an earlier application failure.
>
> **Critical defect — automatic recovery disabled:** In earlier physical
> testing after Wi-Fi loss while disarmed, OpenDory's restricted
> connect-and-disarm recovery (`F7` / `initialize_recovery()`) unexpectedly
> engaged the physical thrusters while reporting **"Protocol disarm confirmed."**
> Automatic connect-and-disarm recovery remains **disabled** across the SDK,
> Qt Pilot, legacy Pilot, CLI (`--recovery-only`), and recovery dialog option.
>
> **Validated manual reconnection:** The normal **Reconnect (F5)** workflow
> has passed operator-reported repeated physical acceptance on Windows
> (firmware unknown): reconnecting after Wi-Fi interruption while armed,
> reacquiring control in an inhibited armed state (zero periodic RC output),
> explicitly disarming with visually confirmed thruster stopping, returning to
> normal piloting, and completing multiple loss-and-reconnect cycles. Normal
> reconnection never automatically arms, disarms, or replays prior commands.
> Guaranteed physical stopping, firmware fail-safe behavior, HTTP ownership
> exclusivity/release, and universal recovery remain unestablished.
>
> Do not assume that loss of Wi-Fi connectivity, application closure, or an
> application crash will stop the vehicle. Although automatic stopping was
> observed once following application termination, that does not establish
> universal crash-stop behavior.
>
> Operate under direct supervision, with people clear of the thrusters and an
> independently usable means of safely intervening if communications are lost.
> **Do not retrieve, handle, or disconnect the buoy-side tether on an actively
> propelling Dory as an emergency stopping method** (wet electrical
> disconnection is unverified and handling a propelling vehicle is hazardous).
> Keep the official CHASING application available for fallback (demonstrated in
> earlier testing, not repeated in the latest session). Do not rely exclusively
> on either application as an emergency stopping mechanism.
>
> See [operating limitations](https://github.com/joey-salisbury/open-dory/blob/main/docs/VALIDATION.md#operating-limitations)
> for full safety qualifications.

### 1. Install before joining the Dory Wi-Fi

Use **Python 3.12+**. In a terminal, create and activate a virtual environment:

```bash
python -m venv .venv
```

- Windows PowerShell: `.venv\Scripts\Activate.ps1`
- macOS/Linux: `source .venv/bin/activate`

```bash
python -m pip install "open-dory[video,piloting,gui]"
```

Video adds PyAV and NumPy; piloting adds pygame-ce; GUI adds PySide6-Essentials
for the desktop Pilot application. OpenCV is not required. On minimal or
headless Linux systems, install Qt's runtime libraries (for example `libegl1`,
`libgl1`, `libxkbcommon0`, `libfontconfig1`, and `libdbus-1-3` on Debian/Ubuntu).
The core-only SDK install is `python -m pip install open-dory`, and the legacy
SDL pilot uses `python -m pip install "open-dory[video,piloting]"`.
See [compatibility and validation](https://github.com/joey-salisbury/open-dory/blob/main/docs/VALIDATION.md)
for tested configurations. If the package or command is not yet available from your package index, use the
source install below.

### 2. Connect the vehicle and controller

Prepare the Dory following the manufacturer's setup/handling guidance, in a
suitable supervised operating area with thrusters clear. Connect your computer
to the buoy's Wi-Fi, close the official app/other control sessions, and allow
local UDP through your firewall **only on that isolated network**. Check local
IPv4 routing to the current native peer, `192.168.1.1:40000`; discovery is not automatic.

Connect an SDL-mapped gamepad before launch (Xbox-style labels below), or select
**Keyboard** in Settings or the connect dialog. There is no silent fallback from
a selected gamepad.

> **Before enabling hardware:** review the
> [loss-of-communications warning](#pilot-your-dory) above and keep thrusters
> clear under direct supervision. This is not a safety system; sensors and
> battery readings are raw/unvalidated. Read the
> [operating limits](https://github.com/joey-salisbury/open-dory/blob/main/docs/VALIDATION.md#operating-limitations).

### 3. Launch OpenDory Pilot

```bash
opendory-pilot
```

By default, `opendory-pilot` opens in a clean disconnected state with prominent
**Start Simulation** and **Connect to Dory** actions. No sockets open until you
explicitly connect.

- **Connect to Dory** lets you select one connection mode:
  - **Manual Piloting** (connect, control, propulsion, and normal lighting)
  - **Observation Only** (connect and view live video/telemetry; no control)
  - **Recovery / disarm only** is **disabled** pending safety validation
- Advanced connection settings (collapsed by default) expose manual bind-address
  selection and the **Enhanced telemetry initialization** preference.
- `opendory-pilot-qt` is retained as a compatibility alias for `opendory-pilot`.
- The earlier SDL interface remains available as `opendory-pilot-legacy`
  (requires `open-dory[video,piloting]`) for troubleshooting and regression tests.

Permissions express operator intent, not authentication. Launch and connection
do not arm the motors. UDP failure never falls back to simulation; there is no
automatic reconnect. Live video displays progressively as soon as frames arrive
while optional telemetry initialization finishes. Connection failures remain
visible in the open window with **Retry Connection (F5)**, **Cancel /
Disconnect (F6)**, and **Observe Vehicle State (F7)** (read-only reconnection
that sends no HTTP control acquisition or propulsion commands). See
[connection lifecycle and qualifications](docs/PILOT_CONNECTION.md).

Keep the window focused. Wait for live video, a connected session and confirmed
disarmed status. Center sticks and release pitch triggers/movement keys, then
click **Arm** or press **Start / Enter**; wait for **ARMED** before moving controls.

### 4. Pilot, capture, disarm and exit

| Action | Gamepad (SDL Xbox labels) | Keyboard |
|---|---|---|
| Surge positive / negative | Left stick up / down | W / S |
| Yaw positive / negative | Left stick right / left | D / A |
| Heave positive / negative | Right stick up / down | R / F |
| Switch Fine Control / Cruise | Y | M |
| Increase / decrease retained pitch command | Hold RT / LT | Hold E / Q |
| Center commanded pitch | Right-stick click | C |
| Arm when disarmed; disarm when armed/pending/uncertain | Start | Enter |
| Explicit disarm | B or keyboard Escape | Escape |
| Toggle lighting | A | L |
| Fullscreen video | — | F11 |
| Exit and request disarm | Close window | Close window |

These signs are normalized commands, not guaranteed physical directions.
**Target Pitch** is a retained normalized commanded value, not a measured angle;
physical polarity, range and reset remain qualified. Raw `ch2`/`ch8` values are
available in the expandable **Diagnostics** drawer. Movement inputs may be
combined; opposite movement keys are invalid. Unlisted buttons do nothing.
Escape disarms without closing the window.

- **Telemetry & status:** Battery percentage appears in the header and fullscreen
  HUD, with voltage, source, freshness, and unvalidated provenance in tooltips
  and **Diagnostics**. Optional pressure, attitude, and heading fields appear in
  the collapsible telemetry overlay and remain raw/unvalidated.
- **Local photo & video capture:** Compact camera and record buttons on the
  right edge of the video viewport save native-resolution **PNG** snapshots and
  **MP4** recordings locally with **no UI overlays or telemetry**. Capture uses
  the decoded live/simulated stream only; it never issues native onboard Dory
  camera or storage commands. Simulation captures use the `dory_sim_` filename
  prefix. Configure the output directory in **Settings → Capture** (default:
  `~/OpenDory/captures`, outside source control). Active recordings finalize on
  disconnect, connection loss, and normal shutdown; abrupt process termination
  is not guaranteed to leave a playable MP4.
- **Settings & diagnostics:** Configure default bind address, enhanced telemetry
  initialization, input source/controller, startup profile, telemetry overlay,
  capture folder, and diagnostics expansion. Armed state, authority, movement,
  pitch, LED state, authorizations, and active recording state are never persisted.
- **Developers / CLI overrides:** Explicit flags such as `--transport memory`,
  `--transport udp --authorize-...`, `--input`, `--profile`, `--duration`, and
  `--report` remain supported. Run `opendory-pilot --help` for the full list.

**To finish:** press B/Escape and confirm **DISARMED**, then close the window.
Normal window exit also requests disarm and waits for confirmation; an unconfirmed
disarm requires operator intervention. Focus/input loss cancels local movement;
center controls before recovery. LED toggling while armed is not fully validated.

## No hardware? Try simulation

Launch `opendory-pilot` and click **Start Simulation**, or launch directly:

```bash
opendory-pilot --transport memory --input keyboard
```

Simulation supplies **synthetic video and state**, opens no sockets, and needs
no hardware permissions. It is not a vehicle-physics simulator. The controls
above also work with `--input gamepad`. Memory is never a silent UDP fallback.

To check a gamepad mapping without an SDK session or sockets (legacy CLI):

```bash
opendory-pilot-legacy --transport memory --input gamepad --monitor-input --monitor-seconds 30
```

## Source installation and other examples

See [Pilot profiles and pitch adjustment](docs/PILOT_CONTROLS.md) for movement
bounds, pitch sensitivity versus range, offline rehearsal and proposed supervised
comparisons. Fine Control is the startup default; Y / M switches to Cruise.
Acceptance remains an explicit commissioning profile, not the default or a
hidden Cruise limiter.

To run from a source checkout or contribute, activate a virtual environment, then:

```bash
git clone https://github.com/joey-salisbury/open-dory.git
cd open-dory
python -m pip install -e ".[video,piloting,gui]"
opendory-pilot
```

The source launcher `python -m examples.manual_pilot` runs the **legacy SDL**
pilot (`opendory-pilot-legacy`) so `[video,piloting]`-only workflows remain
available without installing Qt. Use the built wheel from your checkout for an
unreleased, non-editable installation.

[Other examples](https://github.com/joey-salisbury/open-dory/blob/main/examples/README.md)
include headless video/telemetry and a memory-only motor API walkthrough. For an
SDK application (install the video extra for this snippet):

```python
from open_dory import DoryClient

with DoryClient(video=True) as dory:  # memory transport; no sockets
    print(dory.status)
    frame = dory.video.read(timeout=1.0)
    if frame is not None:
        print(frame.width, frame.height)
    print(dory.telemetry)
```

### Connection troubleshooting

If connection/video fails, check buoy Wi-Fi, IPv4 routing, competing apps and
local firewall rules before deliberately starting a fresh session. The pilot's
`--help` lists input shaping, duration, logging and report options.
`--bind-address <local-ipv4>` selects the native-session/MAVLink address, **not** a
restricted video interface: video SDP uses `0.0.0.0`. Use network isolation and
firewall policy for video exposure, not that argument.

## Capabilities

- Memory and explicit UDP sessions with owned lifecycle and status snapshots.
- Video reception, raw MAVLink access and typed telemetry observations.
- Version and indexed parameter reads; bounded rich-telemetry initialization.
- Explicit arm/disarm, combined proportional surge/yaw/heave and commanded pitch.
- Shared retained lighting, expiring movement input and local authority handoffs.

Mode changes, parameter writes, native media management, discovery and autonomous
operation are not implemented. No other ROV model is currently validated.

## Operating limits

Telemetry is raw and physically unvalidated. OpenDory is experimental software:
loss of communications, local cancellation, application closure, or a crash does
not guarantee physical stopping, disarm, or remote ownership release. Pitch
reset, polarity and range, and LED toggling while armed are not fully
validated. Use an isolated network and direct supervision.
[Full limitations](https://github.com/joey-salisbury/open-dory/blob/main/docs/VALIDATION.md#operating-limitations).

## Documentation

- [Public API](https://github.com/joey-salisbury/open-dory/blob/main/docs/API.md) · [Examples](https://github.com/joey-salisbury/open-dory/blob/main/examples/README.md)
- [Architecture](https://github.com/joey-salisbury/open-dory/blob/main/docs/ARCHITECTURE.md) · [Protocol](https://github.com/joey-salisbury/open-dory/blob/main/docs/PROTOCOL.md)
- [Compatibility and validation](https://github.com/joey-salisbury/open-dory/blob/main/docs/VALIDATION.md) · [Testing fixtures](https://github.com/joey-salisbury/open-dory/blob/main/docs/FIXTURES.md)
- [Contributing](https://github.com/joey-salisbury/open-dory/blob/main/CONTRIBUTING.md) · [Security](https://github.com/joey-salisbury/open-dory/blob/main/SECURITY.md) · [Support](https://github.com/joey-salisbury/open-dory/blob/main/docs/SUPPORT.md)
- [License](https://github.com/joey-salisbury/open-dory/blob/main/LICENSE) · [Third-party notices](https://github.com/joey-salisbury/open-dory/blob/main/THIRD_PARTY_NOTICES.md)
- [Changelog](https://github.com/joey-salisbury/open-dory/blob/main/CHANGELOG.md) · [Citation](https://github.com/joey-salisbury/open-dory/blob/main/CITATION.cff)
- [AI-assisted development disclosure](https://github.com/joey-salisbury/open-dory/blob/main/docs/AI_DEVELOPMENT.md)

Copyright © 2026 Joey Salisbury. Original contributions are available under the
MIT license; third-party components retain their respective licenses.
