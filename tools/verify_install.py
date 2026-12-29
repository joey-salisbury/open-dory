"""Install a wheel with normal dependency resolution in fresh environments.

Package installation may access the configured package index. Subsequent memory
smoke tests and copied example execution forbid Python networking. No hardware.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SMOKE = (ROOT / "tools/smoke_install.py").read_text(encoding="utf-8")


def main() -> int:
    """Verify installed-package ownership and memory functionality outside checkout."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--core-only", action="store_true")
    group.add_argument("--gui", action="store_true")
    args = parser.parse_args()
    wheels = list(args.dist.resolve().glob("*.whl"))
    assert len(wheels) == 1
    with tempfile.TemporaryDirectory(prefix="dory-install-") as directory:
        root = Path(directory)
        environment = root / "venv"
        # A fresh environment with no system-site-packages or editable .pth.
        venv.EnvBuilder(with_pip=True).create(environment)
        python = environment / (
            "Scripts/python.exe" if os.name == "nt" else "bin/python"
        )
        env = dict(
            os.environ, PYTHONDONTWRITEBYTECODE="1", PIP_DISABLE_PIP_VERSION_CHECK="1"
        )
        env.pop("PYTHONPATH", None)
        extras = (
            ""
            if args.core_only
            else ("[video,piloting,gui]" if args.gui else "[video,piloting]")
        )
        subprocess.run(
            [
                str(python),
                "-m",
                "pip",
                "install",
                "--no-input",
                str(wheels[0]) + extras,
            ],
            check=True,
            cwd=root,
            env=env,
        )
        smoke = root / "smoke_install.py"
        smoke.write_text(SMOKE, encoding="utf-8")
        command = [str(python), "-B", str(smoke)]
        if not args.core_only:
            command.append("--video")
        subprocess.run(command, check=True, cwd=root, env=env)
        subprocess.run(
            [str(python), "-m", "pip", "check"], check=True, cwd=root, env=env
        )
        shutil.copytree(
            ROOT / "examples",
            root / "examples",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        pilot_check = root / "pilot_install_check.py"
        shutil.copy2(ROOT / "tools/pilot_install_check.py", pilot_check)
        pilot_flags = (
            ["--core-only"] if args.core_only else (["--gui"] if args.gui else [])
        )
        subprocess.run(
            [str(python), "-B", str(pilot_check)] + pilot_flags,
            check=True,
            cwd=root,
            env=env,
        )
        guard = 'def forbidden(*a, **k):\n raise AssertionError("network forbidden")'
        example = (
            "import runpy,socket,ssl,sys;"
            f"exec({guard!r});"
            "socket.socket=forbidden;socket.create_connection=forbidden;"
            "sys.argv=['client_demo','--no-video','--initialize','--led','--duration','5'];"
            "runpy.run_module('examples.client_demo',run_name='__main__')"
        )
        subprocess.run(
            [str(python), "-B", "-c", example], check=True, cwd=root, env=env
        )
        motor_example = (
            "import runpy,socket,ssl;"
            f"exec({guard!r});"
            "socket.socket=forbidden;socket.create_connection=forbidden;"
            "runpy.run_module('examples.motor_api_memory',run_name='__main__')"
        )
        subprocess.run(
            [str(python), "-B", "-c", motor_example], check=True, cwd=root, env=env
        )
        if not args.core_only:
            subprocess.run(
                [str(python), "-B", "-m", "examples.manual_pilot", "--help"],
                check=True,
                cwd=root,
                env=env,
                stdout=subprocess.DEVNULL,
            )
        print(
            f"Fresh normal wheel install and outside-checkout examples PASS ({sys.version.split()[0]})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
