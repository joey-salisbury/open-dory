# Changelog

## Unreleased — combined acceptance candidate (offline only)

- Integrate connection lifecycle and in-session profiles with the fixed declared
  runtime ceiling, fresh-session regression coverage and retained mode reporting.
- Preserve both input mappings and status sets; fit the combined status text in
  the existing window. Document exact-candidate launch and ordinary hardware
  acceptance without induced armed loss or recovery handoff. No hardware approval.

## Unreleased — connection reliability (release-blocking qualification)

- Keep Pilot open on unavailable Dory, initial connection/initialization failure
  and established-session loss; explicit retry/cancel/disarm-only recovery actions.
- Serialize background attempts/cleanup, revoke failed-session movement, and mark
  retained imagery stale. Preserve normal readiness, freshness and authority guards.
- Reevaluate route-derived local IPv4 each attempt with explicit override; report
  actual native/MAVLink bindings and video wildcard limitation. No OS network changes.
- Add restricted recovery initialization and one bounded explicit disarm, without
  motor runtime, RC stream or normal-control permissions. Physical interoperability
  remains unvalidated; recurrent failure initiating cause remains unresolved (#54).

## Unreleased — in-session Pilot sensitivity

- Propose Fine Control 120/120/60 as ordinary Pilot startup; Cruise 400/400/200
  uses existing SDK bounds. Y/M toggles without replacing session or authority;
  increases wait for fresh movement-stick neutral and preserve pitch/lighting.
- Retain Acceptance, Precision, Normal, High and custom commissioning ceilings;
  no silent expansion. Expose active/pending mode and actual scaling in reports.
- Keep pitch sensitivity/range independent, configurable and physically qualified:
  delta 100/rate 0.8 and subsequent delta 200/rate 0.4 both command nominal 80 RC/s.
- Connection/recovery remains a separate Critical release blocker (#54).

## Unreleased

- Pilot: add opt-in Normal (200/200/100) and High (400/400/200) movement profiles,
  awaiting physical acceptance; Acceptance remains the default and Precision is retained.
- Explain independent pitch sensitivity/range in CLI help, status and operator
  guidance; preserve SDK defaults, bounds, encoding and retained-control safeguards.
- Add offline profile propagation, shaping, pitch rate/saturation/release/reset
  and wider-profile safeguard regressions. No hardware execution or calibration changes.

- Reference pilot: consistent bounded healthy-session disarm on exit and
  recoverable exceptions, independent cleanup and distinct failure reporting.
- Default per-user rotating pilot diagnostics, with override/disable options.
- Offline shutdown/failure-matrix and sustained simulated-piloting validation.
- No changes to protocol encoding, session maintenance, HTTP, video reception or
  heartbeat freshness policies. Physical revalidation remains outstanding.

## 0.1.0rc1 — unreleased

- Installed `opendory-pilot` reference application using the existing video/piloting
  extras, with the source launcher retained and hardware-first onboarding.
- Initial OpenDory distribution (`open-dory`) and import namespace (`open_dory`).
- Memory-default sessions and explicit UDP connectivity.
- Video reception, raw/typed telemetry, version and indexed parameter reads.
- Lighting, explicit arm/disarm, combined continuous movement, retained commanded
  pitch, expiring input and local authority handoffs.
- Headless client and keyboard/gamepad reference applications.
- Offline regressions, static checks and package verification.
- Source installation and device setup guides, input mappings and a memory-only
  motor API walkthrough.

See [compatibility, validation and limitations](docs/VALIDATION.md) for tested
configurations and the supervised manual-control operating range.
