"""Offline checks for publication helpers; never build/install/contact hardware."""

import importlib.util
import socket
from pathlib import Path
from unittest.mock import patch

import pytest

from tools.check_release import check_members
from tools.generate_fixtures import FIXTURES, fixtures
from tools.verify_install import SMOKE


@pytest.mark.parametrize(
    "name",
    [
        "references/secret.txt",
        "docs/wire.pcapng",
        "experiments/test.py",
        "analysis/report.json",
        "publication-private/RELEASING.md",
        "docs/output.ipynb",
        "library.so",
    ],
)
def test_archive_rejects_private_artifacts(name):
    with pytest.raises(AssertionError):
        check_members([name], False)


def test_wheel_rejects_non_sdk_payload():
    check_members(
        ["open_dory/client.py", "open_dory-0.1.0rc1.dist-info/METADATA"], True
    )
    with pytest.raises(AssertionError):
        check_members(["tools/tool.py"], True)


def test_synthetic_fixture_bytes_are_reproducible():
    assert len(fixtures()) == 5
    for name, data in fixtures().items():
        assert (FIXTURES / name).read_bytes() == data


def test_global_guard_blocks_socket_and_connection():
    with pytest.raises(AssertionError, match="network disabled"):
        socket.socket()
    with pytest.raises(AssertionError, match="network disabled"):
        socket.create_connection(("192.0.2.1", 1))


def test_test_runner_entry_point_forwards_arguments(monkeypatch):
    # Load in isolation; pytest.main is mocked, no recursive run or live sockets.
    from tools import run_offline_tests as runner

    monkeypatch.setattr(
        runner.sys, "argv", ["run_offline_tests.py", "tests/test_client.py"]
    )
    with patch("pytest.main", return_value=0) as main:
        assert runner.main() == 0
    assert main.call_args.args[0][-1] == "tests/test_client.py"
    assert "not hardware" in main.call_args.args[0]


def test_installed_smoke_is_valid_python_and_socket_forbidden():
    compile(SMOKE, "installed-smoke", "exec")
    assert "socket.socket = forbidden" in SMOKE
    assert "DoryClient(video=args.video)" in SMOKE
    assert 'metadata.version("open-dory")' in SMOKE


def test_no_opencv_dependency_in_test_launcher():
    spec = importlib.util.find_spec("tools.run_offline_tests")
    assert spec is not None and spec.origin is not None
    assert "import cv2" not in Path(spec.origin).read_text()
