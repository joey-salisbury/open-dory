# OpenDory

OpenDory is an **independent, unofficial** Python SDK for the CHASING DORY underwater ROV.
Use the included **graphical reference pilot** for live video and supervised
keyboard/gamepad control, or build your own application. Not affiliated with or
endorsed by CHASING.

## Pilot your Dory

### 1. Install before joining the Dory Wi-Fi

Use **Python 3.12+**. In a terminal, create and activate a virtual environment:

```bash
python -m venv .venv
```

- Windows PowerShell: `.venv\Scripts\Activate.ps1`
- macOS/Linux: `source .venv/bin/activate`

```bash
python -m pip install "open-dory[video,piloting]"
```

Video adds PyAV and NumPy; piloting adds pygame-ce. OpenCV is not required.
The core-only install is `python -m pip install open-dory`.
See [compatibility and validation](https://github.com/joey-salisbury/open-dory/blob/main/docs/VALIDATION.md)
for tested configurations. This checkout is a release candidate; if the package
or command is not available from your package index, use the source install below.

### 2. Connect the vehicle and controller

Prepare the Dory following the manufacturer's setup/handling guidance, in a
suitable supervised operating area with thrusters clear. Connect your computer
to the buoy's Wi-Fi, close the official app/other control sessions, and allow
local UDP through your firewall **only on that isolated network**. Check local
IPv4 routing to the current native peer, `192.168.1.1:40000`; discovery is not automatic.

Connect an SDL-mapped gamepad before launch (Xbox-style labels below). The first
controller is selected; use `--controller-index 1` for the second. No gamepad?
Replace `--input gamepad` with `--input keyboard`. There is no silent fallback.

> **Before enabling hardware:** keep direct supervision and a means of operator
> intervention. This is not a safety system. Input loss, centered commands and
> application closure do **not** guarantee physical stopping or disarm. Sensors
> and battery readings are raw/unvalidated. Read the
> [operating limits](https://github.com/joey-salisbury/open-dory/blob/main/docs/VALIDATION.md#operating-limitations).

### 3. Launch the video and piloting window

Run only when you intend to authorize connection, control initialization and propulsion:

```bash
opendory-pilot --transport udp --input gamepad --authorize-connect --authorize-control --authorize-propulsion --authorize-led
```

Permissions express operator intent, not authentication.
Launch initializes control but does not itself arm the motors.
UDP failure never falls back to simulation; there is no automatic reconnect.
Connection failures remain visible in the open window. Use **Retry Connection
(F5)** after checking power/Wi-Fi, **Cancel (F6)**, or the restricted
**Recovery: connect + disarm (F7)** action. Recovery cannot arm or restore movement.
See [connection lifecycle and qualifications](docs/PILOT_CONNECTION.md).

Keep the window focused. Wait for live video, a connected session and confirmed
disarmed status. Center sticks and release pitch triggers/movement keys, then
press **Start / Enter** to arm; wait for **ARMED** before moving controls.

### 4. Pilot, disarm and exit

| Action | Gamepad (SDL Xbox labels) | Keyboard |
|---|---|---|
| Surge positive / negative | Left stick up / down | W / S |
| Yaw positive / negative | Left stick right / left | D / A |
| Heave positive / negative | Right stick up / down | R / F |
| Increase / decrease retained pitch command | Hold RT / LT | Hold E / Q |
| Center commanded pitch | Right-stick click | C |
| Arm when disarmed; disarm when armed/pending/uncertain | Start | Enter |
| Explicit disarm | B or keyboard Escape | Escape |
| Toggle lighting | A | L |
| Exit and request disarm | Close window | Close window |

These signs are normalized commands, not guaranteed physical directions. Pitch
is retained commanded offset, not measured angle; physical polarity/range/reset
remain qualified. Movement inputs may be combined; opposite movement keys are
invalid. Unlisted buttons do nothing. Escape disarms without closing the window.

**To finish:** press B/Escape and confirm **DISARMED**, then close the window.
Normal window exit also requests disarm and waits for confirmation; an unconfirmed
disarm requires operator intervention. Focus/input loss cancels local movement;
center controls before recovery. LED toggling while armed is not fully validated.

<!-- Reserved for an authentic screenshot of this reference pilot. Add only an
operator-supplied, reviewed image; identify hardware versus synthetic video.
Do not substitute generated hardware imagery or an unverified UI mockup. -->

**Reference-pilot screenshot:** space reserved for an authentic operator capture.

## No hardware? Try the same pilot

After the same extras installation:

```bash
opendory-pilot --transport memory --input keyboard
```

The same window supplies **synthetic video/state**, opens no sockets, and needs no
hardware permissions. It is not a vehicle-physics simulator. The controls above
also work with `--input gamepad`. Memory is the default transport, never a UDP fallback.

To check a gamepad mapping without an SDK session or sockets:

```bash
opendory-pilot --transport memory --input gamepad --monitor-input --monitor-seconds 30
```

## Source installation and other examples

See [Pilot profiles and pitch adjustment](docs/PILOT_CONTROLS.md) for movement
bounds, pitch sensitivity versus range, offline rehearsal and proposed supervised
comparisons. Fine Control is the proposed startup default; Y / M switches to
Cruise. These await physical acceptance; Acceptance remains an explicit commissioning
profile, not the default or a hidden Cruise limiter.

To run this checkout's pilot or contribute, activate a virtual environment, then:

```bash
git clone https://github.com/joey-salisbury/open-dory.git
cd open-dory
python -m pip install -e ".[video,piloting]"
python -m examples.manual_pilot --transport memory --input keyboard
```

The source launcher uses the same installed pilot. For hardware, replace
`opendory-pilot` in the hardware command above with `python -m examples.manual_pilot`.
Use the built wheel from your checkout for an unreleased, non-editable installation.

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

Telemetry is raw and physically unvalidated. Local cancellation/closure is not a
guarantee of physical stopping, disarm or remote ownership release. Pitch reset,
polarity and range, and LED toggling while armed are not fully validated. Use an isolated
network and direct supervision. [Full limitations](https://github.com/joey-salisbury/open-dory/blob/main/docs/VALIDATION.md).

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
