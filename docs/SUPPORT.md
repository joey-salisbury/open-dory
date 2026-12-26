# Support

Use repository issues for installation questions, reproducible bugs and feature
requests. Include SDK, Python and operating-system versions, a minimal example,
and whether the transport/data are simulated. Remove personal or sensitive
information from logs. Follow [security guidance](../SECURITY.md) for private reports.

This is an independent personal project with best-effort support, not manufacturer
support. Compatibility is limited to the [documented validation](VALIDATION.md).
No warranty, response-time guarantee or safety certification is provided.

## Reference-pilot diagnostics

`opendory-pilot` prints its diagnostic-log location at startup. By default it
keeps `pilot.log` plus at most four rotated files, each approximately 2 MiB:

- Windows: `%LOCALAPPDATA%\OpenDory\logs\pilot.log`
- macOS: `~/Library/Logs/OpenDory/pilot.log`
- Linux/other POSIX: `$XDG_STATE_HOME/opendory/pilot.log`, or
  `~/.local/state/opendory/pilot.log` when that variable is unset or not absolute.

Use `--log-file PATH` to override the location (parent directories are created),
or `--no-log-file` for console-only diagnostics. Existing log files are appended
and rotated. If the location cannot be opened, the pilot warns and retains console
output. File logging is best effort: process termination, disk errors or an
overloaded diagnostic queue can lose records. Concurrent pilots should not share
a log file; physical operation must have only one pilot process.

INFO logs include versions, session state, periodic heartbeat/video timing and
motor snapshots, transition outcomes, termination reason and cleanup results.
`--log-level DEBUG` adds existing low-level SDK diagnostics, including command
bytes. No packet capture is required. Logs do not intentionally collect Wi-Fi
credentials, controller identifiers or environment dumps, but tracebacks can
contain local paths. Review/redact logs before sharing. `--report PATH` optionally
writes a new JSON report; unlike logs, an existing report is not overwritten.

If the application exits, preserve the log and console/report exit reason.
Check the OS network connection and WLAN records, and distinguish startup failure,
connection loss, unconfirmed disarm and incomplete local cleanup. Do not infer
physical stopping from any of these. A failed session is not reconnected and is
not used for emergency actuation. Regain control using the established operator
recovery procedure; verify actual vehicle state before any fresh launch.

If relaunch fails, retain that attempt's error too. Check for a still-running
prior process/port owner, the intended network/interface and the required observed
disarmed initialization state. Remote HTTP ownership/release is not established
by closing the application. Do not bypass freshness or initialization checks.
