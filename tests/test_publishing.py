"""Offline release-support regression tests; never install or publish."""

import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import verify_install


@pytest.mark.parametrize("core_only", [True, False])
def test_normal_install_cli_and_outside_example_propagation(
    monkeypatch, tmp_path, core_only
):
    root = tmp_path / "checkout"
    (root / "examples").mkdir(parents=True)
    (root / "examples/client_demo.py").write_text("# copied example\n")
    (root / "tools").mkdir()
    (root / "tools/pilot_install_check.py").write_text("# copied checker\n")
    dist = tmp_path / "dist"
    dist.mkdir()
    wheel = dist / "open_dory-0.1.0rc1-py3-none-any.whl"
    wheel.write_bytes(b"mock wheel")
    monkeypatch.setattr(verify_install, "ROOT", root)
    monkeypatch.setattr(verify_install.venv.EnvBuilder, "create", lambda *_: None)
    monkeypatch.setattr(
        verify_install.sys,
        "argv",
        ["verify_install", str(dist)] + (["--core-only"] if core_only else []),
    )
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        if "-c" in command:
            compile(command[-1], "outside-example", "exec")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(verify_install.subprocess, "run", run)
    assert verify_install.main() == 0
    install = calls[0][0]
    assert install[-1] == str(wheel.resolve()) + (
        "" if core_only else "[video,piloting]"
    )
    assert "--no-deps" not in install and "--no-index" not in install
    assert "PYTHONPATH" not in calls[0][1]["env"]
    assert any("check" in command for command, _ in calls)
    assert any(
        "-c" in command and "examples.client_demo" in command[-1]
        for command, _ in calls
    )
    assert any(
        "-c" in command and "examples.motor_api_memory" in command[-1]
        for command, _ in calls
    )
    assert any("--video" in command for command, _ in calls) == (not core_only)


def test_core_namespace_and_metadata():
    import importlib.metadata
    import importlib.util

    import open_dory

    project = tomllib.loads(
        (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(
            encoding="utf-8"
        )
    )["project"]
    assert open_dory.__version__ == project["version"]
    assert open_dory.DoryClient.__name__ == "DoryClient"
    assert importlib.metadata.version("open-dory") == open_dory.__version__
    assert importlib.util.find_spec("chasing" + "_dory") is None
