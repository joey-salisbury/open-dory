# Pilot profiles and pitch adjustment

**Fine Control is the proposed ordinary startup default. Fine Control and Cruise
await supervised physical acceptance.** Profiles are application settings, not vehicle modes, calibrated
speeds, or safe envelopes. Public SDK defaults, bounds and encoding are unchanged.

## Movement profiles

Bounds are symmetric RC offsets about 1500 in **surge/heave/yaw** order.

| `--profile` | Bounds | Purpose / qualification |
|---|---|---|
| `fine` | 120/120/60 | Proposed ordinary startup default; not hardware-validated |
| `cruise` | 400/400/200 | Captured OEM spans; not hardware-validated as an OpenDory envelope |
| `acceptance` | 60/60/40 | Commissioning; historically exercised in qualified continuous piloting |
| `precision` | 30/30/20 | Existing smaller-command option; no separate physical acceptance claim |
| `normal` | 200/200/100 | Proposed ordinary manual profile; not hardware-validated |
| `high` | 400/400/200 | Captured OEM movement spans; not independent-client physical acceptance at these bounds |
| `custom` | `--bounds SURGE HEAVE YAW` | Existing configurable option; physical use needs separate review |

Selection changes movement bounds only: not pitch, deadzones, gains, permissions
or freshness. Default gains remain 1/1/1, rescaled deadzones 0.15/0.15/0.15, and
exponent 1 (linear). Exponent 2 softens intermediate commands without reducing
endpoints. Keyboard movement keys request full normalized input, so wider profiles
also increase keyboard commands. **Xbox Y / keyboard M** switches Fine Control and
Cruise in the existing session. Increases requested with deflected movement sticks
remain pending until a fresh movement-neutral sample; the active mode continues
using fresh input meanwhile. Decreases apply to newly sampled input immediately.
Pitch triggers need not be centered to select movement sensitivity. Pitch, lighting,
authority, sequences and original command timestamps/expiry remain intact.

Fine/Cruise declare one fixed 400/400/200 runtime ceiling and scale movement only
in Pilot. No runtime replacement, rearm, reconnect, dead-man, pulse/rest restriction,
cached-input renewal or silent pitch rescaling is introduced. Existing CLI profiles
and custom bounds remain session ceilings: Y/M cannot silently expand commissioning
bounds; the display explains an unavailable selection. Normal/high retain their
existing names and launch settings. SDK defaults and bounds are unchanged.

Acceptance heave 60 is 15% of observed OEM maximum RC deflection 400, plausibly
explaining weak descent. That is not 15% calibrated thrust or speed. No new
propulsion protocol operation or SDK-bound expansion is justified by this report.

The traced Android Low/High setting changes surge gain by 0.3/1.0, not every axis.
Neither Normal nor Precision is an OEM Low replica. Normal's half-High bounds are
an application proposal, not an OEM-defined setting. RC ratios are not thrust or
velocity ratios. See [protocol](PROTOCOL.md) and [validation](VALIDATION.md).

## Pitch sensitivity versus range

| Option | Meaning | Unchanged default |
|---|---|---|
| `--pitch-rate` | Trigger sensitivity in normalized units/second; >0 through 2 | 0.4 |
| `--pitch-delta` | Maximum absolute commanded ch2 offset, integer 1..230 RC units | 100 |
| `--trigger-deadzone` | Rescaled trigger deadzone | 0.05 |
| `--pitch-polarity` | Command sign, +1 or -1; physical polarity remains qualified | +1 |

Full-trigger nominal ch2 rate is `pitch-rate * pitch-delta` RC units/s. Partial
trigger pressure reduces it. Quantization and nominal 10 Hz transmission mean wire
updates are not an exact continuous ramp. None of these values is measured degrees.

| Settings | Full-trigger rate | Center to bound | Qualification |
|---|---|---|---|
| Rate 0.4, delta 100 | 40 RC/s | 2.5 s | Existing defaults; physical sign/range still qualified |
| Rate 0.8, delta 100 | 80 RC/s | 1.25 s | Proposed sensitivity comparison; not hardware-validated |
| Rate 0.4, delta 200 | 80 RC/s | 2.5 s | Separate proposed range comparison; not hardware-validated |

Fresh samples alone drive adjustment, with at most 50 ms integration per sample
and no stall catch-up. Pitch saturates at normalized -1/+1 without windup. Equal
triggers cancel adjustment. Trigger release stops adjustment, **not** the retained
command. Movement release, input cancellation and disarm do not silently center
pitch; inspect the command before rearming. New client sessions start centered
and never restore earlier-session pitch.

Right-stick click / C explicitly **centers the pitch command**, not a measured
vehicle angle. Reset wins until both triggers are released. The captured iPhone
pairing remains `ch8 = floor((ch2 + 1500) / 2)`. Android paths differ; do not assume
identical Android/iOS pitch behavior or infer physical leveling from command reset.

## Offline rehearsal and supervised comparison

Offline rehearsal uses synthetic state/video, not vehicle physics:

```bash
opendory-pilot --transport memory --input keyboard --profile normal --pitch-rate 0.8 --pitch-delta 100
```

Replace `keyboard` with `gamepad` for controller rehearsal. Check neutral drift
and trigger mapping without an SDK session using:

```bash
opendory-pilot-legacy --transport memory --input gamepad --monitor-input --monitor-seconds 30
```

**Physical comparison requires separate scoped approval; these instructions do not
authorize hardware execution.** Follow the [setup and warnings](../README.md#pilot-your-dory).
Use exclusive control, direct visibility, clear thrusters, suitable space and
accessible operator intervention. Record revision, controller/settings, firmware
and calibration history (unknown where unknown), and circulation conditions.

1. Start with Acceptance and default pitch settings. Confirm connected/disarmed,
   center sticks and release triggers, explicitly arm, and wait for ARMED. Pilot
   naturally with graded inputs, combinations, release and corrections appropriate
   to the space. No rigid direction order or artificial pulse/rest cycle is required.
2. In a separately approved ordinary Fine Control session, compare Cruise with Y/M
   without reconnecting or disarm/rearm. Exercise neutral and pending selection
   during practical graded movement where space permits. Confirm mode feedback
   and retained pitch/light state. Acceptance remains an explicit commissioning
   launch, not a hidden Cruise limiter.
3. Compare pitch sensitivity separately with `--pitch-rate 0.8 --pitch-delta 100`.
   Label trigger actions and release alongside DEBUG logs and independent physical
   observations/video. Record actual nose direction rather than assuming RT/LT
   establishes polarity. Observe release persistence, then explicitly reset with
   right-stick click / C; record command centering and physical response separately.
4. Only after separate range review, compare `--pitch-rate 0.4 --pitch-delta 200`.
   This retains the proposed 80 RC/s while increasing offset. Do not change range,
   rate, deadzone and polarity together when diagnosing a difference.
5. Finish with B/Escape; confirm DISARMED and separately observe physical cessation.
   Stop on unexpected motion, uncertain polarity/state, communication problems or
   inadequate clearance. Local cancellation, centered RC and protocol disarm are
   not independently measured physical stopping guarantees.

For approved physical runs, retain the README's explicit UDP/authorization flags
and add only reviewed options. Use `--log-level DEBUG --report <new-file.json>`;
reports retain effective settings, but logs do not replace labeled physical
observations. Do not deliberately disconnect control or test loss-stop here.

Track profiles in [#15](https://github.com/joey-salisbury/open-dory/issues/15),
pitch polarity/range/asymmetry in [#16](https://github.com/joey-salisbury/open-dory/issues/16),
and physical release/reset in [#17](https://github.com/joey-salisbury/open-dory/issues/17).
Physical criteria remain outstanding. Level calibration stays a separate
[#20 investigation](https://github.com/joey-salisbury/open-dory/issues/20), not a
startup operation or established cause of asymmetry. No calibration, mode change
or autonomous propulsion is introduced.

## Pitch evidence and release qualifications

Existing iPhone capture extrema were ch2 1270–1779 (offsets -230/+279), with
positive-slope ch8 pairing. These are not calibrated angles or proven asymmetric
physical limits. The symmetric ±100 application clamp is conservative; ±200 is a
separately configurable assessment, not a new physically validated default. Keep
the SDK maximum 230 and physical polarity/calibration causality qualified.
Rate 0.8/delta 100 and rate 0.4/delta 200 both command nominal 80 RC/s with different
endpoints. No calibration or new pitch/OEM protocol operation is introduced.

Connection/recovery remains release-blocking under
[#54](https://github.com/joey-salisbury/open-dory/issues/54); profile convenience
does not resolve it. Do not induce armed communications loss or an armed recovery
handoff during routine hardware acceptance.