# Consolidated protocol overview

This specification describes the implemented Dory interfaces. It is independently
worded, not reproduced OEM source. Source-derived behavior is not a hardware
guarantee; software contracts and observed behavior are distinguished below.

Evidence tags: **[VERIFIED]** observed physical/captured behavior within the named
scope; **[SOURCE]** reference-derived behavior; **[HYPOTHESIS]** unresolved inference.
Software contracts are identified separately and are not device observations.

## Sessions and observation

[VERIFIED] Independent Dory operation was demonstrated with a native UDP session
to the tested endpoint `192.168.1.1:40000`, concurrent MAVLink on local UDP 14550,
and RTP/H.264 video on UDP 5600 in testing on 2026-12-11, firmware unknown.
Default private-network addresses are not universal topology.

[VERIFIED] The native framing/checksum implementation interoperated in recorded
sessions. CRC is an accidental-error check, not authentication. Do not treat
endpoint filtering or successful connection as secure peer identity/exclusivity.
The public implementation and codec tests describe functional framing; no
proprietary native library is distributed or required.

[VERIFIED] The supported initialized/continued-session path demonstrated version
and indexed parameter responses, rich telemetry and independent lighting in
testing on 2026-12-21. These observations
establish tested sufficiency, not necessity of every startup step or cold-start
universality. HTTP grant is a transaction outcome, not continuous ownership proof.

## Shared manual control

[VERIFIED] Pool testing captured accepted arm/disarm command ACKs and matching heartbeat
states across three cycles. Continuous graded simultaneous surge/yaw/heave used
one RC override stream, nominally 10 Hz, on 2026-12-22. Tested bounds and
qualifications are in [validation](VALIDATION.md). Timing is not real time.

| Channel | Implemented command composition (software contract) |
|---|---|
| 1 | 1500 + heave |
| 2 | 1500 + retained commanded pitch offset |
| 3 | 1500 + surge |
| 4 | 1500 + yaw |
| 5 | 1500 |
| 6 | retained LED on 41 / off 1 |
| 7 | 0 |
| 8 | floor((channel 2 + 1500) / 2) |

[VERIFIED] These channel relationships and retained pitch/light composition
occurred within ±60 surge/heave, ±40 yaw and ±100 pitch. This is not proof
of calibrated physical response, physical pitch polarity/reset, armed LED-toggle
acceptance or physical stopping. Earlier bounded direction tests do not establish
the same observations for the continuous integrated session.

## Explicitly unresolved

- Remote ownership identity, competing-controller detection, release and expiry.
- Physical loss-stop/command-hold bounds and center versus zero-thrust behavior.
- Pitch physical sign/range/asymmetry, release and dedicated reset behavior.
- Charge/current semantics, usable depth/attitude/heading and calibration outcomes.
- Cold-start generality, per-client stream state and initialization necessity.
- Android/iOS/firmware differences and Dory Explore/other-model applicability.
- Discovery/CenterLink behavior, alternate topology and native media operations.

Applications must not assume these unsupported behaviors from related-model
documentation or from successful transmission alone.