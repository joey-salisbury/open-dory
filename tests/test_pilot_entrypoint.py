"""Packaging boundaries, optional dependencies and source launcher regressions."""

import runpy
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from open_dory.apps.pilot import app


@pytest.mark.parametrize("missing", ["pygame", "av", "numpy"])
def test_missing_optional_dependency_before_resources(monkeypatch, capsys, missing):
    monkeypatch.delitem(sys.modules, missing, raising=False)
    monkeypatch.setattr(
        app.importlib.util,
        "find_spec",
        lambda name: None if name == missing else object(),
    )
    run = MagicMock()
    monkeypatch.setattr(app, "run", run)
    with pytest.raises(SystemExit) as error:
        app.main(["--transport", "memory", "--input", "keyboard"])
    assert error.value.code == 2
    assert "open-dory[video,piloting]" in capsys.readouterr().err
    run.assert_not_called()


def test_source_launcher_delegates_unchanged_argv(monkeypatch):
    main = MagicMock(return_value=7)
    monkeypatch.setattr(app, "main", main)
    argv = ["manual_pilot", "--transport", "memory", "--duration", "0.5"]
    monkeypatch.setattr(sys, "argv", argv)
    path = Path(__file__).resolve().parents[1] / "examples/manual_pilot.py"
    with pytest.raises(SystemExit) as error:
        runpy.run_path(str(path), run_name="__main__")
    assert error.value.code == 7
    main.assert_called_once_with()
    assert sys.argv == argv


def test_application_uses_public_sdk_and_not_examples():
    root = Path(app.__file__).parent
    for path in root.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "from examples" not in text
        assert "from open_dory._" not in text
