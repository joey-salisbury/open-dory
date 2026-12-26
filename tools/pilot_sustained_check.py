"""Sustained scripted memory pilot validation; blocks Python networking."""

from __future__ import annotations

import argparse
import json
import socket
import ssl
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from open_dory import DoryClient
from open_dory.apps.pilot import app
from open_dory.apps.pilot._logic import InputSample


def main() -> int:
    """Exercise the installed or source pilot for a real-time armed interval."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=180)
    args = parser.parse_args()
    if not 0 < args.seconds < float("inf"):
        parser.error("seconds must be finite and positive")
    assert ssl.SSLSocket is not None

    def forbidden(*a: object, **k: object) -> None:
        raise AssertionError("sustained check: networking forbidden")

    clients = []

    def create(**kwargs: object) -> DoryClient:
        client = DoryClient(**kwargs)
        clients.append(client)
        return client

    class Window:
        identity = {"source": "scripted memory (no physical input)"}

        def __init__(self, *a: object) -> None:
            self.started = time.monotonic()
            self.sent = False
            self.armed_at: float | None = None
            self.ready_at: float | None = None

        def poll(self) -> InputSample:
            now = time.monotonic()
            assert now - self.started < args.seconds + 15, "startup/arming stalled"
            if self.armed_at is not None:
                elapsed = now - self.armed_at
                return InputSample(
                    now,
                    axes=(0, 0, 0) if elapsed % 5 < 0.3 else (0.5, -0.5, 0.5),
                    pitch_up=0.1 if elapsed < 2 else 0,
                    led_toggle=1 < elapsed < 1.2,
                    quit=elapsed >= args.seconds,
                )
            if clients and clients[0].status.initialization == "READY":
                try:
                    state = clients[0].motors.status
                except Exception:
                    return InputSample(now)
                if state.transition.phase == "ARMED":
                    self.armed_at = now
                elif state.owner and not self.sent:
                    self.ready_at = self.ready_at or now
                    # Allow imports/first diagnostic snapshot to settle. Emit a
                    # single Start edge after neutral input, never retry/rearm.
                    if now - self.ready_at >= 1:
                        self.sent = True
                        return InputSample(now, start=True)
            return InputSample(now)

        def draw(self, frame: object, lines: object) -> None:
            pass

        def pace(self) -> None:
            time.sleep(1 / 60)

        def close(self) -> None:
            pass

    with tempfile.TemporaryDirectory(prefix="opendory-sustained-") as directory:
        path = Path(directory) / "report.json"
        with (
            patch.object(socket, "socket", forbidden),
            patch.object(socket, "create_connection", forbidden),
            patch.object(app, "PilotWindow", Window),
            patch.object(app, "DoryClient", create),
        ):
            started = time.monotonic()
            code = app.main(
                ["--transport", "memory", "--no-log-file", "--report", str(path)]
            )
        report = json.loads(path.read_text())
    assert code == 0 and report["cleanup_complete"], report
    assert report["shutdown"]["outcome"] == "confirmed_disarmed", report
    assert report["motor_before_close"]["rc_count"] >= args.seconds * 8, report
    assert report["motor_before_close"]["commanded_pitch"] > 0, report
    assert report["motor_before_close"]["commanded_led"], report
    assert time.monotonic() - started >= args.seconds
    print(f"Sustained armed memory PASS seconds={args.seconds} module={app.__file__}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
