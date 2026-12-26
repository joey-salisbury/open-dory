# Developer tools

- `run_offline_tests.py`: blocks Python networking before pytest collection.
- `generate_fixtures.py --check`: verifies deterministic synthetic fixtures.
- `check_release.py dist`: inspects both archives, metadata and documentation.
- `verify_install.py dist`: normal wheel/extras dependency resolution in a fresh
  venv, pip check, memory smoke and copied examples outside the checkout. Package
  installation may access the index; runtime checks forbid Python networking.
  Add `--core-only` to verify the default installation without video/GUI extras.
- `smoke_install.py`: socket-forbidden installed core check; `--video` adds a
  synthetic-frame assertion. Run with the installed environment's interpreter.
- `mavlink_payload_audit.py`: independent offline raw-payload auditor; no sockets.
- `pilot_sustained_check.py --seconds 180`: scripted real-time armed memory pilot,
  pitch/light composition and confirmed simulated disarm/cleanup. Blocks Python
  networking; no physical controller or vehicle. Run against source with `src` on
  `PYTHONPATH`, or copy outside the checkout and use a wheel-install interpreter.
  Periodic fresh neutral inputs permit existing stale-input recovery after stalls.

These tools do not connect to a vehicle or upload artifacts.