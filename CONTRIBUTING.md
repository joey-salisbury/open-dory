# Contributing

Bug reports, documentation improvements and small, tested changes are welcome.
For a substantial API change, discuss the design in an issue first. Keep UI,
computer vision and application-specific policies outside the SDK core.

## Development setup

```bash
git clone https://github.com/joey-salisbury/open-dory.git
cd open-dory
python -m pip install -e ".[dev,video,piloting]"
python tools/run_offline_tests.py
python -m black --check src tests examples tools
python -m ruff check --no-cache src tests examples tools
python -m mypy
```

Memory examples run without device connectivity and are the development default;
UDP is explicit, never an automatic fallback. See the README for the separate
[physical piloting quick start](README.md#pilot-your-dory).

Tests must work without hardware, OpenCV, private captures or reference trees.
Use memory transports or mocks, and test CLI entry points and argument propagation
for hardware-capable examples. Never connect physical hardware from automated tests.

Describe the change, tests performed and known limitations in your pull request.
Device-behavior claims should distinguish observed results, reference-derived
facts and untested hypotheses. Do not infer physical behavior from a local send,
an ACK or an unvalidated sensor field.

Submit only material you have permission to distribute under MIT. Do not include
decompiled proprietary implementation, unclear-license code, credentials,
unreviewed captures or personal paths. Sensitive reports belong in the
[private reporting channel](SECURITY.md), not a public issue.

There is no CLA or copyright transfer. Contributors retain copyright in their
contributions. Include a changelog entry for user-visible changes; pre-1.0 API
changes may be breaking and should be documented explicitly.

## Local archive and install checks

```bash
python -m build
python -m twine check --strict dist/*
python tools/check_release.py dist
python tools/verify_install.py dist --core-only
python tools/verify_install.py dist
```

The wheel contains the SDK and the optional reference application under a separate
application package. The core never imports the pilot. The install checker resolves
dependencies normally, then tests outside the checkout with Python sockets blocked.
These commands do not publish or connect to hardware.
