"""Focused acceptance entry points: public API only and no physical sockets."""

import ast
import inspect
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from examples import client_demo
from open_dory import DoryClient


@pytest.fixture(autouse=True)
def no_sockets(monkeypatch):
    monkeypatch.setattr(
        "socket.socket", MagicMock(side_effect=AssertionError("real socket attempted"))
    )


@pytest.mark.parametrize("scenario,duration", [("7A", "0.4"), ("7B", "3"), ("7C", "3")])
def test_acceptance_real_memory_main(monkeypatch, capsys, scenario, duration):
    clients = []
    if scenario != "7A":
        # Keep real SDK workers, receive paths and phase evidence, but make the
        # application's monitoring deadline follow operation completion rather
        # than treating the host scheduler as a three-second benchmark. Actual
        # budget cancellation is independently tested below.
        completed = threading.Event()
        clock_origin = time.monotonic()

        class OperationWorker(threading.Thread):
            def run(self):
                try:
                    super().run()
                finally:
                    completed.set()

        monkeypatch.setattr(
            client_demo,
            "threading",
            SimpleNamespace(Lock=threading.Lock, Thread=OperationWorker),
        )
        monkeypatch.setattr(
            client_demo,
            "time",
            SimpleNamespace(
                monotonic=lambda: clock_origin
                + (float(duration) + 1 if completed.is_set() else 0)
            ),
        )

    def construct(**kwargs):
        client = DoryClient(**kwargs)
        clients.append(client)
        return client

    monkeypatch.setattr(client_demo, "DoryClient", construct)
    assert client_demo.main(["--acceptance", scenario, "--duration", duration]) == 0
    output = capsys.readouterr().out
    assert "simulated=True" in output
    assert "video_frames" in output and "HEARTBEAT" in output
    assert len(clients) == (2 if scenario == "7A" else 1)
    for client in clients:
        assert client.status.state == "CLOSED"
        assert client.close_report.complete
        assert client.close_report.remote_ownership == "unknown"
        assert not client.video.running
    assert not any(t.name == "demo.operations" for t in threading.enumerate())
    if scenario == "7A":
        assert "Context exception cleanup: CloseReport(complete=True" in output
        assert "BEGIN initialized" not in output
        assert all(c.status.acquisition == "not_attempted" for c in clients)
    else:
        assert "requested=True" in output
        assert "complete=True" in output
        assert "requests_sent=40" in output
        assert ("LED on: LedResult" in output) == (scenario == "7C")
        if scenario == "7C":
            assert "LED off: LedResult(enabled=False, frames_sent=50" in output
            assert "physical_confirmation='unavailable'" in output


@pytest.mark.parametrize(
    "args",
    [
        ["--acceptance", "7A", "--initialize"],
        ["--acceptance", "7B", "--no-video"],
        ["--acceptance", "7C", "--led"],
        ["--acceptance", "7A", "--transport", "udp"],
        ["--acceptance", "7B", "--transport", "udp", "--authorize-connect"],
        [
            "--acceptance",
            "7C",
            "--transport",
            "udp",
            "--authorize-connect",
            "--authorize-control",
        ],
    ],
)
def test_acceptance_gate_before_construction(monkeypatch, args):
    constructor = MagicMock()
    monkeypatch.setattr(client_demo, "DoryClient", constructor)
    with pytest.raises(SystemExit):
        client_demo.main(args)
    constructor.assert_not_called()


@pytest.mark.parametrize(
    "scenario,budget", [("7A", 10.0), ("7B", 120.0), ("7C", 150.0)]
)
def test_acceptance_defaults_reach_runtime(monkeypatch, scenario, budget):
    run = MagicMock(return_value=0)
    monkeypatch.setattr(client_demo, "run_session", run)
    assert client_demo.main(["--acceptance", scenario]) == 0
    args = run.call_args.args[0]
    assert args.duration == budget
    assert args.initialize == (scenario != "7A")
    assert args.led == (scenario == "7C")
    assert run.call_count == (2 if scenario == "7A" else 1)


def test_udp_acceptance_flags_and_bind_reach_runtime(monkeypatch):
    client = MagicMock()
    client.telemetry.attitude.fresh = True
    client.video.health.last_frame_time = client_demo.time.monotonic()
    client.status.state = "CONNECTED"
    client.mavlink.receive_message.return_value.msg_name = "HEARTBEAT"
    constructor = MagicMock(return_value=client)
    monkeypatch.setattr(client_demo, "DoryClient", constructor)
    # Missing ATTITUDE during LED is correctly not an acceptance pass.
    assert (
        client_demo.main(
            [
                "--acceptance",
                "7C",
                "--transport",
                "udp",
                "--authorize-connect",
                "--authorize-control",
                "--authorize-led",
                "--bind-address",
                "192.0.2.10",
                "--duration",
                "0.1",
            ]
        )
        == 1
    )
    constructor.assert_called_once_with(
        transport="udp", authorize_connect=True, video=True, bind_address="192.0.2.10"
    )
    client.initialize_control.assert_called_once_with(
        authorize_control=True, authorize_led=True
    )
    client.set_led.assert_any_call(True)
    client.set_led.assert_any_call(False)
    client.close.assert_called_once()


def test_expiry_cancels_and_reports_failure(monkeypatch, capsys):
    entered = threading.Event()
    cancelled = threading.Event()
    client = MagicMock()
    client.status.state = "CONNECTED"

    def initialize(**kwargs):
        entered.set()
        assert cancelled.wait(2)
        raise RuntimeError("cancelled")

    client.initialize_control.side_effect = initialize
    client.close.side_effect = cancelled.set
    monkeypatch.setattr(client_demo, "DoryClient", MagicMock(return_value=client))
    assert client_demo.main(["--initialize", "--duration", "0.05"]) == 1
    assert entered.is_set() and cancelled.is_set()
    client.set_led.assert_not_called()
    assert "duration expired" in capsys.readouterr().out


def test_failed_first_cycle_never_retries(monkeypatch):
    run = MagicMock(return_value=1)
    monkeypatch.setattr(client_demo, "run_session", run)
    assert client_demo.main(["--acceptance", "7A"]) == 1
    run.assert_called_once()


def test_incomplete_inventory_stops_before_rich_or_led(monkeypatch, capsys):
    client = MagicMock()
    client.status.state = "CONNECTED"
    client.read_parameters.return_value.complete = False
    monkeypatch.setattr(client_demo, "DoryClient", MagicMock(return_value=client))
    assert client_demo.main(["--acceptance", "7C", "--duration", "0.1"]) == 1
    client.configure_telemetry.assert_not_called()
    client.set_led.assert_not_called()
    client.close.assert_called_once()
    assert "incomplete parameter inventory" in capsys.readouterr().out


def test_missing_rich_readiness_blocks_led(monkeypatch, capsys):
    client = MagicMock()
    client.status.state = "CONNECTED"
    client.telemetry.attitude = None
    monkeypatch.setattr(client_demo, "DoryClient", MagicMock(return_value=client))
    assert client_demo.main(["--acceptance", "7C", "--duration", "0.1"]) == 1
    client.configure_telemetry.assert_called_once()
    client.set_led.assert_not_called()
    assert "fresh rich telemetry/video required" in capsys.readouterr().out


def test_incomplete_cleanup_fails_and_prevents_second_cycle(monkeypatch):
    client = MagicMock()
    client.status.state = "CONNECTED"
    client.mavlink.receive_message.return_value.msg_name = "HEARTBEAT"
    client.close_report.complete = False
    constructor = MagicMock(return_value=client)
    monkeypatch.setattr(client_demo, "DoryClient", constructor)
    assert client_demo.main(["--acceptance", "7A", "--duration", "0.05"]) == 1
    constructor.assert_called_once()


def test_reference_app_does_not_use_private_or_experimental_interfaces():
    tree = ast.parse(inspect.getsource(client_demo))
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            assert not node.attr.startswith("_")
        if isinstance(node, ast.ImportFrom):
            assert not node.module.startswith(("tools", "experiments", "open_dory._"))
