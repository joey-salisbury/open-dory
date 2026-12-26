"""Regenerate synthetic standard MAVLink fixtures without captures or SDK codec."""

from __future__ import annotations

import argparse
from pathlib import Path

from pymavlink.dialects.v10 import ardupilotmega as dialect

FIXTURES = Path(__file__).resolve().parents[1] / "tests/fixtures/mavlink"


def fixtures() -> dict[str, bytes]:
    """Return deterministic synthetic heartbeats, noise and a truncated prefix."""
    result = {}
    for name, system, mode, armed in (
        ("heartbeat_depth_hold.bin", 1, 2, 0),
        ("heartbeat_armed_manual.bin", 1, 19, 128),
        ("heartbeat_other_sys.bin", 2, 2, 0),
    ):
        encoder = dialect.MAVLink(None, srcSystem=system, srcComponent=1)
        result[name] = bytes(
            encoder.heartbeat_encode(0, 0, armed, mode, 0, 3).pack(encoder)
        )
    result["garbage_payload.bin"] = bytes(range(6))
    result["malformed_truncated.bin"] = result["heartbeat_depth_hold.bin"][:4]
    return result


def main() -> int:
    """Generate files or verify existing files with --check."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for name, data in fixtures().items():
        path = FIXTURES / name
        if args.check:
            if not path.is_file() or path.read_bytes() != data:
                raise SystemExit(f"synthetic fixture mismatch: {name}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    print(
        "Five synthetic fixtures verified"
        if args.check
        else "Five synthetic fixtures generated"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
