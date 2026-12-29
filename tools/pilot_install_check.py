"""Exercise both pilot launchers outside the checkout; never contact hardware."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    """Check installed CLI, missing extras and real socket-free SDL simulation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core-only", action="store_true")
    args = parser.parse_args()
    root = Path.cwd()
    guard = root / "network-guard"
    guard.mkdir()
    (guard / "sitecustomize.py").write_text(
        "import socket, ssl\n"
        "def forbidden(*a, **k):\n"
        '    raise AssertionError("pilot install check: sockets forbidden")\n'
        "socket.socket = forbidden\n"
        "socket.create_connection = forbidden\n",
        encoding="utf-8",
    )
    env = dict(
        os.environ,
        PYTHONPATH=str(guard),
        SDL_VIDEODRIVER="dummy",
        SDL_AUDIODRIVER="dummy",
        PYTHONIOENCODING="utf-8",
    )
    console = Path(sys.executable).parent / (
        "opendory-pilot.exe" if os.name == "nt" else "opendory-pilot"
    )
    launchers = [[str(console)], [sys.executable, "-m", "examples.manual_pilot"]]
    for index, launcher in enumerate(launchers):

        def run(
            flags: list[str], command: list[str] = launcher
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                command + flags,
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )

        help_result = run(["--help"])
        assert help_result.returncode == 0, help_result.stderr
        assert "--authorize-led" in help_result.stdout
        if not args.core_only:
            denied = run(
                [
                    "--transport",
                    "udp",
                    "--input",
                    "keyboard",
                    "--duration",
                    "0.2",
                    "--no-log-file",
                ]
            )
            assert denied.returncode == 0, denied.stderr
            assert '"connection_state": "Not connected"' in denied.stdout
        if args.core_only:
            result = run(["--transport", "memory", "--input", "keyboard"])
            assert result.returncode == 2, result.stderr
            assert "open-dory[video,piloting]" in result.stderr
            assert "Traceback" not in result.stderr
            continue
        report = root / f"pilot-{index}.json"
        started = time.monotonic()
        result = run(
            [
                "--transport",
                "memory",
                "--input",
                "keyboard",
                "--duration",
                "1",
                "--profile",
                "fine",
                "--report",
                str(report),
            ]
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert time.monotonic() - started >= 1
        data = json.loads(report.read_text())
        assert data["simulated"] and data["cleanup_complete"]
        assert data["controller"]["source"] == "keyboard"
        assert data["profile"]["name"] == "fine"
        assert data["selected_mode"] == "fine" and data["pending_mode"] is None
        assert data["runtime_control"]["surge"]["positive"] == 400
        assert data["profile"]["control"]["surge"]["positive"] == 120
        assert data["input_cycles"] > 1
        assert data["motor_before_close"]["transition"]["phase"] == "DISARMED"
        monitor = run(
            [
                "--transport",
                "memory",
                "--input",
                "keyboard",
                "--monitor-input",
                "--monitor-seconds",
                "0.1",
            ]
        )
        assert monitor.returncode == 0, monitor.stderr
    print("Both pilot launchers PASS (outside checkout, sockets blocked)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
