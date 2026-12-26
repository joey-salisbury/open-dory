"""Run pytest with Python networking blocked before test collection."""

from __future__ import annotations

import os
import socket
import ssl  # Import socket subclasses before replacing socket.socket.
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
assert ssl.SSLSocket is not None


def forbidden(*args: object, **kwargs: object) -> None:
    """Reject real socket creation/connection; tests may replace it with mocks."""
    raise AssertionError("network disabled before offline test collection")


def main() -> int:
    """Run all non-hardware tests, including real in-memory codec integration."""
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "src"))
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
    socket.socket = forbidden  # type: ignore[assignment,misc]
    socket.create_connection = forbidden  # type: ignore[assignment]
    import pytest

    return int(
        pytest.main(
            ["-q", "-m", "not hardware", "-p", "no:cacheprovider", *sys.argv[1:]]
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
