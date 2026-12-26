"""Public reference application's main/argument propagation without sockets."""

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest

from examples import client_demo


class InlineWorker:
    """Run operation-order tests without racing the monitoring budget."""

    def __init__(self, *, target, name):
        self.target = target

    def start(self):
        self.target()

    def is_alive(self):
        return False

    def join(self, timeout):
        pass


def test_memory_main_runs_real_client_no_sockets(monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        raise AssertionError("socket attempted")

    monkeypatch.setattr("socket.socket", forbidden)
    assert client_demo.main(["--duration", "0.1", "--no-video"]) == 0
    assert "simulated=True" in capsys.readouterr().out


def test_complete_memory_main(monkeypatch, capsys):
    monkeypatch.setattr(
        "socket.socket", MagicMock(side_effect=AssertionError("socket"))
    )
    # Verify full real-memory operation output, not OS thread scheduling within
    # a three-second monitor window. Concurrent reception/expiry have dedicated
    # acceptance and cancellation tests with real workers.
    monkeypatch.setattr(
        client_demo,
        "threading",
        SimpleNamespace(Lock=threading.Lock, Thread=InlineWorker),
    )
    assert client_demo.main(["--duration", "3", "--initialize", "--led"]) == 0
    output = capsys.readouterr().out
    assert "LED on:" in output and "LED off:" in output
    assert "telemetry configuration:" in output


def test_udp_flags_forwarded_to_mock_runtime(monkeypatch):
    client = MagicMock()
    client.status.state = "CONNECTED"
    client.capabilities = {}
    client.mavlink.receive_message.return_value = None
    constructor = MagicMock(return_value=client)
    monkeypatch.setattr(client_demo, "DoryClient", constructor)

    # This is an argument/order test, not a 50 ms scheduler benchmark. Execute
    # the mock operation worker inline and advance only the application's clock.
    ticks = iter([0.0] * 12 + [0.1])
    monkeypatch.setattr(
        client_demo, "time", SimpleNamespace(monotonic=lambda: next(ticks))
    )
    monkeypatch.setattr(
        client_demo,
        "threading",
        SimpleNamespace(Lock=threading.Lock, Thread=InlineWorker),
    )
    assert (
        client_demo.main(
            [
                "--transport",
                "udp",
                "--authorize-connect",
                "--initialize",
                "--authorize-control",
                "--led",
                "--authorize-led",
                "--duration",
                "0.05",
                "--no-video",
            ]
        )
        == 0
    )
    constructor.assert_called_once_with(
        transport="udp", authorize_connect=True, video=False, bind_address="0.0.0.0"
    )
    client.initialize_control.assert_called_once_with(
        authorize_control=True, authorize_led=True
    )
    assert client.set_led.call_count == 2
    assert client.method_calls == [
        call.connect(),
        call.initialize_control(authorize_control=True, authorize_led=True),
        call.request_version(),
        call.read_parameters(),
        call.configure_telemetry(),
        call.set_led(True),
        call.set_led(False),
        call.mavlink.receive_message(timeout=0.01),
        call.close(),
    ]
    client.close.assert_called_once()


@pytest.mark.parametrize(
    "args",
    [
        ["--transport", "udp"],
        ["--duration", "nan"],
        ["--duration", "0"],
        ["--led"],
        ["--transport", "udp", "--authorize-connect", "--initialize"],
        [
            "--transport",
            "udp",
            "--authorize-connect",
            "--initialize",
            "--authorize-control",
            "--led",
        ],
    ],
)
def test_invalid_cli_before_client_creation(monkeypatch, args):
    constructor = MagicMock()
    monkeypatch.setattr(client_demo, "DoryClient", constructor)
    with pytest.raises(SystemExit):
        client_demo.main(args)
    constructor.assert_not_called()
