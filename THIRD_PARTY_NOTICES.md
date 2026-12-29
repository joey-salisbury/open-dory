# Licensing and technical references

Original project contributions are copyright © 2026 Joey Salisbury and licensed
under [MIT](LICENSE). Dependencies retain their own licenses. CHASING product names
identify compatibility only; the project is independent and unofficial.

## Dependencies

| Component | Examined version | License notes |
|---|---|---|
| pymavlink | 2.4.50 | LGPLv3 metadata; its COPYING distinguishes generator licensing and a generated-output exception |
| PyAV | 19.0.2 | BSD-3-Clause; FFmpeg/codecs have separate build-dependent terms |
| NumPy | 2.5.5 | BSD-3-Clause with additional bundled-component notices |
| pygame-ce | 2.5.8 | LGPL 2.1 metadata; SDL/bundled components have separate notices |
| PySide6-Essentials (`[gui]` extra) | 6.12.1 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only (Qt for Python; dynamically imported, not vendored) |
| shiboken6 (via PySide6-Essentials) | 6.12.1 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| opencv-python (`[examples]` extra; not required by bundled examples) | 5.1.0.95 | Apache-2.0 metadata plus third-party notices |
| lxml (via pymavlink) | 6.2.1 | BSD-3-Clause primary license plus component notices |
| fastcrc (via pymavlink) | 0.5.0 | MIT |

The SDK wheel vendors none of these libraries. Consult each installed version's
license files; installing a dependency does not relicense it. Redistributing a
frozen application or bundled native binaries requires its own compliance review,
including applicable LGPL, FFmpeg and codec obligations. Development tools are
not runtime dependencies.

## Technical references

- [GLADIUSmini_control by swepet](https://github.com/swepet/GLADIUSmini_control),
  reviewed at commit `e750c8c485add194ee4b9577c995b921db18fe64`, was a comparative
  technical reference for a related ROV. No license file was identified in the
  reviewed checkout. Citation does **not** grant reuse permission; this SDK does
  not claim GLADIUS implementation code was incorporated. Related-model behavior
  does not establish Dory support.
- MAVLink message definitions and pymavlink provide standard message conventions
  and serialization/parsing. Protocol field values and wire fixtures are distinct
  from third-party implementation expression.

The OEM application, decompiled tree and native libraries are not distributed or
required at runtime. Short captured protocol vectors are described in
[fixture provenance](docs/FIXTURES.md). No rights in OEM implementation code are
claimed. An implementation-provenance review is not legal clearance.
