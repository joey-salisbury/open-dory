"""Exercise installed OpenDory memory APIs without network or source imports."""

from __future__ import annotations

import argparse
import importlib.metadata
import socket
import ssl
import sys
from pathlib import Path


def main() -> int:
    """Validate installed core APIs, optionally including synthetic video."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video", action="store_true")
    args = parser.parse_args()
    assert ssl.SSLSocket is not None

    def forbidden(*unused: object, **kwargs: object) -> None:
        raise AssertionError("installed memory smoke attempted network")

    socket.socket = forbidden  # type: ignore[assignment,misc]
    socket.create_connection = forbidden  # type: ignore[assignment]
    import open_dory
    from open_dory import ControlConfig, DoryClient

    assert Path(open_dory.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    assert open_dory.__version__ == importlib.metadata.version("open-dory")
    with DoryClient(video=args.video) as client:
        if args.video:
            assert client.video.read(timeout=1.0) is not None
        client.initialize_control(authorize_control=True, authorize_led=True)
        assert client.request_version().simulated
        assert client.read_parameters().complete
        client.configure_telemetry()
        assert client.telemetry.heartbeat is not None
        client.motors.start(ControlConfig(), authorize_propulsion=True)
        token = client.motors.acquire_authority("installed-smoke")
        client.motors.cancel_movement(token)
        client.motors.request_led(False)
    assert client.close_report.complete
    print(
        f"Installed OpenDory {open_dory.__version__}: memory core/video={args.video} PASS"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
