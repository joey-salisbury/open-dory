# Examples

## Start with the graphical pilot

Follow the main README's [installation and hardware quick start](../README.md#pilot-your-dory)
for live video, in-app connection modes, controller mappings, local capture and
disarm precautions, or [try simulation without hardware](../README.md#no-hardware-try-simulation).
The primary desktop command is `opendory-pilot` (compatibility alias:
`opendory-pilot-qt`; requires `open-dory[video,piloting,gui]`). The legacy SDL
pilot remains available as `opendory-pilot-legacy` and via
`python -m examples.manual_pilot` (requires `open-dory[video,piloting]`).

## Other source-checkout examples

Run from a [source checkout](../README.md#source-installation-and-other-examples).
These examples are not installed with the wheel.

| Example | Command | Requirements |
|---|---|---|
| Headless video, telemetry and status | `python examples/client_demo.py --initialize --led --duration 5` | `[video]`; memory by default |
| Motor API walkthrough | `python -m examples.motor_api_memory` | Core only; strictly memory-only |

The motor walkthrough covers authority tokens, fresh intents, confirmed arm/disarm,
cancellation and handoff; it is not a hardware control loop. Memory uses synthetic
data, not vehicle physics, and never substitutes for a failed UDP connection.

For headless observation on hardware, `python examples/client_demo.py --transport udp
--authorize-connect --duration 15` connects without control initialization, arming,
movement or lighting. It still sends session-maintenance traffic; it is not
network-passive. Use the same network/supervision precautions as the quick start.

Build independent applications against the public SDK, not private runtime
modules or application internals. None of these examples requires OpenCV.
