"""Exercise pilot launchers outside the checkout; never contact hardware."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def _exe(name: str) -> str:
    return str(
        Path(sys.executable).parent / (f"{name}.exe" if os.name == "nt" else name)
    )


def _check_capture_smoke(env: dict[str, str], root: Path) -> None:
    """Verify installed open_dory.video.capture PNG/MP4 roundtrip offline."""
    script = (
        "from pathlib import Path\n"
        "import numpy as np\n"
        "from open_dory.video.frame import VideoFrame\n"
        "from open_dory.video.capture import save_snapshot_png, VideoRecorder\n"
        "out = Path('capture-smoke')\n"
        "img = np.zeros((120, 160, 3), dtype=np.uint8)\n"
        "img[:, :, 0] = 200\n"
        "f0 = VideoFrame(image=img, width=160, height=120, sequence=0, timestamp=10.0)\n"
        "png = save_snapshot_png(f0, out, simulated=True)\n"
        "assert png.exists() and png.name.startswith('dory_sim_photo_') and png.stat().st_size > 100\n"
        "rec = VideoRecorder(out, simulated=True, max_queue_size=16)\n"
        "rec.start()\n"
        "for i in range(10):\n"
        "    frame_img = img.copy()\n"
        "    frame_img[:, :, 2] = (i * 25) % 256\n"
        "    assert rec.submit(VideoFrame(image=frame_img, width=160, height=120, sequence=i, timestamp=10.0 + i * 0.033)), rec.status\n"
        "st = rec.stop()\n"
        "assert st.error is None and st.frames_written == 10 and st.path is not None and st.path.exists()\n"
        "import av\n"
        "with av.open(str(st.path)) as c:\n"
        "    decoded = list(c.decode(video=0))\n"
        "assert len(decoded) >= 8, len(decoded)\n"
    )
    subprocess.run(
        [sys.executable, "-B", "-c", script],
        cwd=root,
        env=env,
        check=True,
        timeout=30,
    )


def main() -> int:
    """Check installed CLIs, missing extras, and socket-free simulation."""
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--core-only", action="store_true")
    group.add_argument("--gui", action="store_true")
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
        QT_QPA_PLATFORM="offscreen",
        PYTHONIOENCODING="utf-8",
    )
    legacy_launchers = [
        [_exe("opendory-pilot-legacy")],
        [sys.executable, "-m", "examples.manual_pilot"],
    ]
    qt_launchers = [
        [_exe("opendory-pilot")],
        [_exe("opendory-pilot-qt")],
    ]

    def run(command: list[str], flags: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            command + flags,
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    for index, launcher in enumerate(legacy_launchers):
        help_result = run(launcher, ["--help"])
        assert help_result.returncode == 0, help_result.stderr
        assert "--authorize-led" in help_result.stdout
        if args.core_only:
            result = run(launcher, ["--transport", "memory", "--input", "keyboard"])
            assert result.returncode == 2, result.stderr
            assert "open-dory[video,piloting]" in result.stderr
            assert "Traceback" not in result.stderr
            continue
        denied = run(
            launcher,
            [
                "--transport",
                "udp",
                "--input",
                "keyboard",
                "--duration",
                "0.2",
                "--no-log-file",
            ],
        )
        assert denied.returncode == 0, denied.stderr
        assert '"connection_state": "Not connected"' in denied.stdout
        report = root / f"pilot-legacy-{index}.json"
        started = time.monotonic()
        result = run(
            launcher,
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
            ],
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
            launcher,
            [
                "--transport",
                "memory",
                "--input",
                "keyboard",
                "--monitor-input",
                "--monitor-seconds",
                "0.1",
            ],
        )
        assert monitor.returncode == 0, monitor.stderr

    for index, launcher in enumerate(qt_launchers):
        help_result = run(launcher, ["--help"])
        assert help_result.returncode == 0, help_result.stderr
        assert "--authorize-led" in help_result.stdout
        if not args.gui:
            result = run(launcher, ["--transport", "memory", "--input", "keyboard"])
            assert result.returncode == 2, result.stderr
            assert "open-dory[video,piloting,gui]" in result.stderr
            assert "Traceback" not in result.stderr
            continue
        report = root / f"pilot-qt-{index}.json"
        result = run(
            launcher,
            [
                "--transport",
                "memory",
                "--input",
                "keyboard",
                "--duration",
                "1.0",
                "--profile",
                "fine",
                "--no-log-file",
                "--report",
                str(report),
            ],
        )
        assert result.returncode == 0, result.stdout + result.stderr
        data = json.loads(report.read_text())
        assert data["simulated"] and data["cleanup_complete"]
        assert data["profile"]["name"] == "fine"

    if args.gui:
        _check_capture_smoke(env, root)
        print("All pilot launchers (Qt + legacy) and capture PASS (sockets blocked)")
    elif args.core_only:
        print("Core-only missing-extra pilot checks PASS (sockets blocked)")
    else:
        print(
            "Legacy pilot launchers and Qt missing-extra check PASS (sockets blocked)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
