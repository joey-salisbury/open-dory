# Combined Pilot acceptance candidate

## Accepted candidate and PR #53 follow-up

The operator subsequently reported successful **normal hardware acceptance** of
`4ec976f1a63eec985dea9bd99f5b635af6eb4e04` and merged PR #55. See the
[qualified acceptance record](VALIDATION.md#december-28-operator-acceptance-of-the-combined-candidate).
PR #53 now carries the accepted integration and its original conflict resolutions
against post-#55 `main`; no implementation or README changes were made relative
to the accepted candidate. Only acceptance documentation was updated afterward.
The integration branch remains an immutable reference for that accepted tree.

The preparation instructions and unexecuted-by-the-agent checklist below are
historical: their draft/merge-order and pending-acceptance statements describe
the pre-acceptance stage. They are not instructions to repeat hardware work.
Normal acceptance does not attest to each checklist item, induced loss, recovery
interoperability, stopping guarantees or separately proposed pitch comparisons.
PR #53 may proceed to review and hosted CI; merge still requires approval.

After #53 is approved and merged, retain the canonical `open-dory` checkout,
fast-forward its local `main` from the remote, and verify its installed Pilot
resolves to that checkout. Review the redundant `open-dory-reliability` worktree
for uncommitted/untracked evidence and environment dependencies before removing
it with `git worktree remove` (never force). Remove obsolete local feature and
integration branches only after their history/evidence is safely retained;
squash merges may require explicit confirmation before branch deletion. Keep
the separate research repository and historical references untouched. No
worktree or branch removal is performed as part of this PR update.

This is a temporary integration candidate, **not hardware acceptance or release
approval**. No hardware execution is authorized by this document.

## Candidate and review

- Branch: `integration/pilot-combined-acceptance`, based on reliability PR #55
  (`5e33033`), merging control-profile PR #53 through `33866e3`.
- The operator's `33866e3` README wording is retained, with the commit in ancestry.
  Original draft branches and `main` are unchanged. Private investigation evidence
  stays outside the SDK and is neither packaged nor copied into these documents.
- Preserve the reliability worker as sole attempt/initialization/teardown owner.
  Initialize with `profile.runtime_control`, not Fine's launch bounds: Fine/Cruise
  share the fixed runtime ceiling and scale only newly sampled movement in Pilot.
- Retain both lifecycle actions and Y/M input fields/mappings, both status lines,
  both documentation histories and all regression coverage. Retain selected and
  pending mode reporting. Increase only the existing window height to fit the
  combined status text; no control/layout redesign.
- Ordinary SDK initialization, explicit authorization, freshness, authority,
  command expiry, pitch configuration and video/control separation remain intact.
  Recovery never constructs a motor runtime or enters profile logic.
- New application-level memory tests cover Fine and Cruise startup, retained
  pitch/light through switching, fixed-ceiling scaling, pending increase during
  movement, cancellation/loss, explicit retry and fresh disarmed sessions. Fresh
  sessions discard prior tokens, pending selections, movement, pitch and lighting;
  they use the launch profile, not the previous session's active mode. Additional
  startup-cancel/recovery/normal sequencing verifies these paths remain separate.

## Install and launch exactly this workspace candidate (PowerShell)

Use the canonical SDK checkout, not the reliability worktree. Run installation
before joining Dory Wi-Fi. These commands intentionally use the environment's
absolute executables, not whichever `python`/`opendory-pilot` happens to be on PATH.
Do not switch branches or edit the candidate during acceptance.

```powershell
# Open PowerShell in the canonical open-dory checkout first.
$sdk = (Resolve-Path (git rev-parse --show-toplevel)).Path
Set-Location $sdk
if ((git branch --show-current) -ne 'integration/pilot-combined-acceptance') { throw 'Wrong candidate branch' }
if (git status --porcelain) { throw 'Candidate is not clean' }
git rev-parse HEAD  # Record this full revision with acceptance observations.
$py = Join-Path $sdk '.venv\Scripts\python.exe'
$pilot = Join-Path $sdk '.venv\Scripts\opendory-pilot.exe'
& $py -m pip install --no-deps --force-reinstall -e $sdk
if ($LASTEXITCODE) { throw 'Candidate installation failed' }
& $py -m pip check
if ($LASTEXITCODE) { throw 'Dependencies incomplete; install reviewed video/piloting extras before continuing' }
& $py -c "import pathlib,sys; from open_dory.apps.pilot import app; expected=pathlib.Path(sys.argv[1])/'src/open_dory/apps/pilot/app.py'; print(app.__file__); assert pathlib.Path(app.__file__).resolve()==expected.resolve()" $sdk
if ($LASTEXITCODE) { throw 'Installed Pilot is not this checkout' }
& $pilot --help
```

The existing workspace environment must already contain the reviewed video and
piloting extras. For a new environment, first use its explicit Python executable
with `-m pip install -e ".[video,piloting]"` from this checkout. The editable
reinstall above refreshes entrypoints without silently upgrading dependencies.

Offline interactive rehearsal (synthetic video/state, no hardware):

```powershell
& $pilot --transport memory --input keyboard
```

For the separately authorized hardware procedure below, launch **before** joining
Dory Wi-Fi. Choose a new report filename for each run; never overwrite evidence:

```powershell
$report = Join-Path $env:TEMP ('pilot-combined-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.json')
& $pilot --transport udp --input gamepad --authorize-connect --authorize-control --authorize-propulsion --authorize-led --log-level DEBUG --report $report
```

Use `--input keyboard` explicitly if needed. Default is Fine Control, pitch rate
0.4 and delta 100. An explicit `--bind-address LOCAL_IPV4` overrides automatic
route selection; `0.0.0.0` retains legacy wildcard behavior. Video still binds via
the existing wildcard SDP, not that selected native/MAVLink interface.

## Hardware procedure — not executed

Use exclusive control, direct supervision, suitable operating space, clear
thrusters and an accessible means of intervention. Follow manufacturer handling
guidance and the README warnings. Record revision, controller, firmware (unknown
if unknown), settings, adapter, timestamps, logs, report and independent physical
observations. Never infer physical stopping from local cleanup or an ACK alone.

1. **Disconnected startup, no armed vehicle:** keep the vehicle off/disarmed and
   the computer off Dory Wi-Fi. Launch the exact candidate above. Confirm a
   responsive persistent connection-failure/not-connected display, unknown vehicle
   state and no live video claim. Retry once; cancel an attempt with F6/the button.
   Confirm the window remains usable and attempts do not overlap. Never manufacture
   this condition by disconnecting an armed vehicle.
2. Prepare the disarmed Dory normally in its supervised operating area. Connect
   the computer to Dory Wi-Fi, leaving Pilot open. Press **Retry Connection / F5**
   after prior teardown finishes. There must be no automatic retry. Confirm the
   selected local address in diagnostics, live changing video, normal readiness,
   fresh confirmed **DISARMED**, Fine Control and centered commanded pitch.
3. While still disarmed, optionally exercise F6 then F5 once to verify deliberate
   local disconnect/reconnect and fresh-session defaults. Reconfirm live video and
   readiness. Do not use F7 as the ordinary connection path.
4. Focus the window, center sticks and release triggers/movement keys. Explicitly
   arm with Start/Enter and wait for **ARMED**. Pilot naturally in Fine Control:
   graded inputs, release, corrections, reversals and combined surge/yaw/heave as
   space permits. No mandatory direction order or artificial pulse/rest cycle.
5. Switch **Y / M** to Cruise at movement neutral, and back to Fine Control during
   natural piloting. Where conditions permit, verify an increase requested during
   deflection stays pending until fresh movement neutral, while a decrease takes
   effect on fresh input. Check feedback; switching must not reconnect or rearm.
   Keyboard movement is full normalized input, so Cruise is a larger command.
6. Exercise RT/LT or E/Q retained pitch, release and right-stick-click/C command
   centering; distinguish commanded offset from observed physical angle. Exercise
   A/L lighting and confirm mode switching preserves commanded pitch/light.
   Armed lighting and physical pitch response remain qualifications, not assumed
   successes. Keep pitch rate/range at defaults for this ordinary run; separately
   scoped comparisons are in `PILOT_CONTROLS.md`, not required acceptance steps.
7. Explicitly disarm with **B/Escape**, confirm fresh **DISARMED**, independently
   observe physical cessation, then close. Verify report cleanup completion and
   process exit. Preserve any unconfirmed-disarm report and intervene rather than
   assuming shutdown stopped the vehicle.

Stop on unexpected motion, uncertain state, stale/missing video, communications
problems or insufficient clearance. **Do not deliberately interrupt armed
communications, perform an armed recovery handoff, or run calibration.** If an
unplanned loss occurs, follow the operator's intervention plan and preserve
evidence; this checklist does not prescribe reconnecting to an armed vehicle.

## Remaining qualifications and merge order

The initiating connection-loss cause remains unresolved (#54). Offline mocks and
memory operation cannot establish physical recovery interoperability, HTTP grant
exclusivity/ownership release, stopping, pitch polarity/range or an accepted
Fine/Cruise physical envelope. Recovery-only testing here is offline; armed
recovery requires a separate scoped safety review. Cross-platform CI and clean
dependency-resolution results must be distinguished from local Windows checks.

Recommend **#55 first**, then update #53 against that accepted base, carrying the
reviewed shared-file resolutions, runtime-ceiling integration and combined tests;
rerun the combined checks on the eventual merge result. Do not merge #53 unchanged
and assume Git's textual merge preserves scaling. Keep both PRs draft until the
agreed acceptance/release-blocking qualifications are addressed. This integration
branch is a rehearsal candidate, not an instruction to merge `main`.