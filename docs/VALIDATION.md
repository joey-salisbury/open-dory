# Compatibility, validation and limitations

## Desktop Pilot MVP (PySide6) and local capture

The desktop Pilot (`open_dory.apps.pilot_qt`, optional `[gui]` extra using
`PySide6-Essentials`) is promoted to `opendory-pilot`, with `opendory-pilot-qt`
retained as a compatibility alias and the earlier SDL application retained as
`opendory-pilot-legacy` (`open-dory[video,piloting]`).

The operator reports successful physical acceptance on Windows hardware for:
- Windowed and fullscreen live underwater video with progressive display while
  optional telemetry initialization completes.
- Optional rich telemetry initialization before `motors.start()`, including
  battery percentage, voltage, pressure, attitude, and heading observations
  (all retained as raw/unvalidated readings).
- Faster warm reconnection when `configure_telemetry(skip_if_active=True)` skips
  redundant stream requests after fresh multi-sample observations.
- Local native-resolution PNG snapshot capture, local MP4 video recording, and
  playback of clean video without UI overlays.

This is operator-reported physical acceptance on Windows, not a claim of Linux
or macOS runtime hardware validation, sensor calibration, depth conversion, or
native onboard media support. Control initialization still includes 25 seconds
of unconditional fixed waits (15 s settle + 10 s GCS-heartbeat wait) within
roughly 28 s total physical initialization; those waits remain unchanged and
are tracked as a separate future SDK optimization opportunity. All recovery,
ownership, physical-stopping, and sensor qualifications below remain active.

## December 28 operator acceptance of the combined candidate

The operator reports successful **normal hardware acceptance** of integrated
candidate `4ec976f1a63eec985dea9bd99f5b635af6eb4e04` on
`integration/pilot-combined-acceptance`, followed by merging reliability PR
[#55](https://github.com/joey-salisbury/open-dory/pull/55). This is positive
operator-reported acceptance of the combined implementation, not a new hardware
run or independent reproduction by the updating agent. No new session logs,
firmware, duration, exact settings or per-step observations were supplied with
this report; do not infer that every proposed checklist item or pitch comparison
was exercised.

PR [#53](https://github.com/joey-salisbury/open-dory/pull/53) reuses that candidate
and its existing conflict resolutions. The post-#55 remote `main` (`a3ee69e`) has
the exact tree of candidate parent `5e33033`; the ancestry-only integration merge
retains the entire accepted candidate tree unchanged. Subsequent acceptance-record
edits are documentation only. The operator's README remains byte-for-byte equal
to the accepted candidate, with operator commit `33866e3` retained in ancestry.

Post-update Windows CPython 3.14.11 checks: **160 targeted Pilot/lifecycle/profile/
recovery tests passed**, followed by **545 full offline tests passed** with eight
existing PyAV deprecation warnings. Both runs blocked Python sockets before
collection. Black (91 files), Ruff, configured MyPy (50 source files), five
synthetic fixtures and `git diff --check` pass. The installed Pilot import resolves
to the canonical checkout. Implementation, tests, tools, examples, packaging
configuration and README are unchanged from the accepted candidate; only this
record and the combined-acceptance document differ. Hosted CI must independently
validate the pushed revision; these local results are not a hosted-CI claim.

Normal-operation acceptance does **not** establish the initiating connection-loss
cause, physical recovery interoperability, ownership exclusivity/release,
physical stopping under communications loss, calibrated movement envelopes,
pitch polarity/range/reset, armed lighting, or unreported settings/platforms.
The recurrent connection-loss and recovery qualification and the operating
limitations below remain active; this record does not close that qualification or
authorize induced failures, armed recovery handoffs, calibration, additional
hardware experiments, release or merge. Earlier offline-only records below
describe their original validation stages, not the later operator report.

## December 28 combined integration candidate (offline only)

- Canonical Windows checkout, CPython 3.14.11: **545 passed**, eight existing
  PyAV deprecation warnings, with sockets blocked before test collection.
- Black (91 files), Ruff and configured MyPy (50 source files) pass; five
  synthetic fixtures verified. A 30-second armed memory rehearsal passes with
  retained pitch/light, confirmed protocol disarm and complete local cleanup.
- Wheel/sdist build and strict Twine metadata checks pass. Fresh isolated core
  and video/piloting wheel installations resolve dependencies normally and pass
  outside-checkout smoke/examples and both Pilot launchers with sockets blocked.
- Five additional combined tests cover profile/runtime-ceiling propagation,
  fresh Fine/Cruise sessions, pending selection, cancellation/loss, explicit retry,
  and startup cancellation followed by restricted recovery and normal readiness.
- No hardware acceptance, physical recovery interoperability or connection-loss
  root-cause claim. See [combined acceptance procedure](PILOT_COMBINED_ACCEPTANCE.md).

## December 28 connection lifecycle implementation (offline only)

- Windows CPython 3.14.11: **482 passed**, 8 existing PyAV deprecation warnings,
  using the pre-collection socket-blocked offline runner.
- Black, Ruff and configured MyPy pass (50 source files).
- Wheel/sdist build, exact SDK archive payload and local documentation targets
  verified. Both installed console/source launchers pass outside the checkout with
  sockets blocked and SDL dummy video; source/wheel/installed SDK bytes match.
- Installed checks reused existing dependencies through a validation-only site
  path; this is not clean dependency-resolution or cross-platform validation.
- Coverage includes persistent offline/failed startup, retry, cancellation,
  responsive initialization, teardown exclusion, connection loss, route changes,
  real SDL button mapping, recovery grant denial and one bounded disarm, excluded
  normal operations, wrong identity/state, missing heartbeat and cancellation.
- **No physical validation or release approval.** Recovery interoperability,
  ownership semantics, physical stopping and initiating incident cause remain
  qualified. See [lifecycle/revalidation guidance](PILOT_CONNECTION.md) and the
connection-loss/recovery qualification.

## December 28 in-session profiles (offline only)

- Windows CPython 3.14.11: **512 passed**, 8 existing PyAV deprecation warnings,
  through the pre-collection socket-blocked offline runner.
- Black, Ruff and configured MyPy pass (47 source files).
- Wheel/sdist, exact archive payload and local documentation links verified;
  installed console/source launchers pass outside checkout with sockets blocked.
  Source/wheel/installed SDK bytes match. Validation shares existing dependencies,
  not a clean dependency-resolution installation.
- Added Fine/Cruise neutral/pending/decrease/held-button/disarmed switching,
  retained pitch/light/token, original timestamp/expiry and commissioning-ceiling
  checks. Existing shaping, command bounds and revocation tests remain passing.
- **No physical profile or pitch acceptance.** Fine Control startup is a proposal;
  pitch delta 100/rate 0.8 and delta 200/rate 0.4 remain separate configurable
  assessments, not physically validated defaults. See [controls](PILOT_CONTROLS.md).
- The connection/recovery qualification remains separate from this feature.

## Compatibility

| Area | Evidence |
|---|---|
| Vehicle | CHASING DORY; other models are not validated |
| Firmware | Unknown in the recorded physical sessions |
| Python | CPython 3.12–3.14 target; Windows 3.14.11 locally tested |
| Linux CPython 3.12.16 | Independent review of `12e8637`: builds, archive boundary/payload, syntax, links, dependency-free wheel install and limited dependency-independent runtime checks; not full runtime acceptance |
| Other Python/OS combinations | Not validated by the results recorded here |
| Physical operating context | Supervised pool use, initialized/continued session |

## Physical validation

[VERIFIED] On 2026-12-22, operator-conducted pool testing demonstrated continuous
graded and combined manual movement, three arm/disarm cycles with accepted ACKs
and matching observed state, and retained pitch/LED command composition. Tested
RC deltas were surge/heave ±60, yaw ±40 and commanded pitch ±100. The operator
reported useful, generally responsive piloting. These are command units, not
calibrated thrust, velocity or angles.

[VERIFIED] Operator-reported observation, recorded 2026-12-26: Joey Salisbury
reported successful hardware revalidation following the pilot shutdown and
diagnostics corrections. This closes the immediate incident-specific blocker
for the initial GitHub development checkpoint. The report was not independently
reproduced or accompanied by new session logs in this housekeeping review;
firmware, exact commands/responses, duration and individual checks were not
provided. It does not establish stopping under communication loss or extend the
operating envelope and compatibility claims below.

## Operating limitations

- No guaranteed physical stopping, zero thrust, loss-response bound or real-time
  command latency. Closing resources does not disarm or release remote ownership.
  The reference pilot separately attempts a bounded explicit disarm on normal
  exit, interruption or a recoverable application exception only while existing
  session/readiness checks pass. Failure/loss skips or aborts that attempt; even
  confirmed protocol disarm is not independent physical-stop confirmation.
  Abrupt termination cannot run this handler. See [diagnostics](SUPPORT.md).
- Exact physical pitch polarity/range, dedicated reset and release behavior are
  not established. Adjustment worked qualitatively but appeared asymmetric.
- Retained LED-on coexisted with movement; armed/moving LED toggling was not
  separately established by the recorded session.
- Battery remaining was transmitted as raw zero, consistent with decoding; the
  operator later reported OEM zero too. Actual charge and current semantics remain
  unvalidated. No confirmed SDK battery-decoding defect was established.
- Attitude, depth, heading and other sensors are raw and physically unvalidated.
  Zero/sentinel/missing/stale values must remain distinguishable.
- Captured video decoded offline with losses/errors. Correct original live camera
  presentation, lossless delivery and exposure-to-display latency were not measured.
- Cold-start universality, ownership exclusivity/release, other firmware/models and
  larger movement envelopes are not implied by successful manual operation.
- Video interface selection is not implemented: generated SDP uses `0.0.0.0`
  regardless of the requested host/bind address. Native-session/MAVLink binding
  still uses the selected address. Do not treat that option as video isolation.

## Automated software checks

The offline Pilot profile refinement passed **497 public tests** on Windows
CPython 3.14.11 using the socket-blocked launcher, with eight existing PyAV
deprecation warnings. Black, Ruff and MyPy passed. New coverage exercises named
profile propagation into memory runtime, movement/pitch/light composition, shaping,
pitch rate versus range, saturation, release/reset and retained safeguards. Normal
and High, the proposed faster pitch setting and wider pitch range have **not**
received physical acceptance. The Pilot default remains Acceptance. See
[settings and proposed supervised comparison](PILOT_CONTROLS.md).

The pilot shutdown/diagnostics update passed **451 public tests** on Windows
CPython 3.14.11 (PyAV 19.1.0), including **107 focused tests** for pilot failures,
cleanup, freshness/native loss, scheduling and video separation. Eight existing
PyAV deprecation warnings remain. Black, Ruff and MyPy passed. An exact wheel
install outside the checkout passed core/video memory smoke, both pilot launchers
and dependency checks with runtime networking blocked. This install reused existing
local optional dependencies; it was not a new dependency-resolution acceptance.
The subsequent operator-reported physical revalidation is qualified above.

The offline suite passed **425 tests** on Windows CPython 3.14.11 during the
2026-12-26 onboarding update. A separate
real PyAV in-memory check passed **2 tests**. Black, Ruff and MyPy passed; wheel
and source archives were inspected and the installed wheel passed a socket-free
memory video/telemetry/control smoke test in a fresh environment.

The onboarding update also checked both `opendory-pilot` and the copied
source-checkout launcher outside the repository in fresh core-only and
video/piloting wheel-install environments. Missing-extra errors, authorization
rejection, SDL-dummy memory runs, duration/profile/input propagation and cleanup
passed with Python sockets blocked. Existing mocked-UDP regressions cover
authorization and runtime argument propagation; no hardware was contacted.

Independent Linux CPython 3.12.16 review of commit `12e8637` built wheel/sdist,
verified archive boundaries and exact SDK payload, parsed all 72 Python files,
checked 29 documentation links and installed the wheel without dependencies.
Dependency-independent codec, memory transport, configuration and lifecycle checks
passed. Missing dependencies prevented the full regression suite and simulated
client from running there. This is **not full Linux runtime acceptance**, nor a
Linux runtime validation of later revisions.

The tests cover session lifecycle, permission/readiness checks, requests, raw and
typed telemetry, motor authority/expiry/composition, current example entry points,
video queues and synthetic MAVLink segmentation. They do not require OpenCV or
private captures. Binary fixtures are reproducibly generated; some short inline
protocol vectors retain their capture-derived origin. [Fixture notes](FIXTURES.md).

The PyAV integration check uses a helper decoder, **not** the production UDP/RTP
receiver loop. Some receiver tests use mocks or isolated operations. These checks
do not establish end-to-end live-video behavior; neither do simulated loss tests
establish physical stopping. No exhaustive branch-coverage claim is made.

The test launcher blocks Python sockets before collection. Native library calls
are not universally sandboxed by that guard; codec integration uses memory buffers.
The installation checker resolves dependencies normally in fresh environments,
then forbids sockets during memory/runtime checks. The configured CI matrix is
not itself evidence of a successful run or validated compatibility.

See [contribution instructions](../CONTRIBUTING.md) to reproduce tests and
archive/install checks.
