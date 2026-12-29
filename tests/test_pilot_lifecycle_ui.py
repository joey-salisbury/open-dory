"""Live SDL dummy window and scripted lifecycle actions; all networking mocked."""

import time
from types import SimpleNamespace

import pytest

from open_dory import DoryClient
from open_dory.apps.pilot import app
from open_dory.apps.pilot._connection import PilotConnection
from open_dory.apps.pilot._logic import InputSample, Profile
from open_dory.apps.pilot._window import PilotWindow
from tests.test_pilot_connection import wait_for


def test_real_window_buttons_keyboard_and_stale_overlay(monkeypatch):
    window = PilotWindow("keyboard", 0)
    pg = window.pg
    try:
        pg.event.clear()
        for x, field in (
            (20, "retry_connection"),
            (230, "cancel_connection"),
            (450, "recover_disarm"),
        ):
            pg.event.post(pg.event.Event(pg.MOUSEBUTTONDOWN, button=1, pos=(x, 20)))
            assert getattr(window.poll(), field)
        keys = {pg.K_ESCAPE: False, pg.K_F5: True, pg.K_F6: False, pg.K_F7: False}
        for name in ("w", "s", "r", "f", "d", "a", "RETURN", "e", "q", "c", "l", "m"):
            keys[getattr(pg, "K_" + name)] = False
        monkeypatch.setattr(pg.key, "get_pressed", lambda: keys)
        assert window.poll().retry_connection
        window.draw(
            None, ["CONNECTION: Connection failed", "VIDEO STALE / unavailable"]
        )
    finally:
        window.close()


def test_route_failure_retry_reevaluates_and_propagates_address(monkeypatch):
    selected = []

    def select(requested):
        selected.append(requested)
        if len(selected) == 1:
            raise OSError("adapter unavailable")
        return "192.168.1.21", "mocked OS route"

    clients = []

    def create(**kwargs):
        assert kwargs["bind_address"] == "192.168.1.21"
        client = DoryClient(video=True)
        clients.append(client)
        return client

    args = app.build_parser().parse_args(
        [
            "--transport",
            "udp",
            "--authorize-connect",
            "--authorize-control",
            "--authorize-propulsion",
        ]
    )
    monkeypatch.setattr("open_dory.apps.pilot._connection.select_address", select)
    manager = PilotConnection(
        args, Profile(), create, app.initialize, app.VideoPreparation
    )
    try:
        assert manager.start()
        wait_for(lambda: not manager.busy)
        assert manager.state == "Connection failed" and not clients
        assert manager.start()
        wait_for(lambda: manager.session_ready)
        assert selected == ["auto", "auto"]
        assert manager.binding["selected"] == "192.168.1.21"
    finally:
        manager.close()


@pytest.mark.parametrize("stage", ["native", "http", "telemetry", "video"])
def test_initialization_failures_remain_visible_and_window_responsive(
    monkeypatch, stage
):
    frames = []
    clients = []

    def create(**kwargs):
        client = DoryClient(**kwargs)
        clients.append(client)
        if stage == "native":
            client.connect = lambda: (_ for _ in ()).throw(
                OSError("native unavailable")
            )
        elif stage == "video":
            client.video.start = lambda: (_ for _ in ()).throw(
                OSError("video initialization")
            )
        return client

    def initialize(client, *args, **kwargs):
        if stage in ("http", "telemetry"):
            # Simulate blocking startup without holding the SDL thread.
            time.sleep(0.05)
            raise OSError(stage + " initialization")
        app.initialize(client, *args, **kwargs)

    class Window:
        identity = {}

        def __init__(self, *args):
            self.failed_at = None
            self.started = time.monotonic()

        def poll(self):
            assert time.monotonic() - self.started < 3
            return InputSample(
                time.monotonic(),
                quit=self.failed_at is not None
                and time.monotonic() - self.failed_at > 0.1,
            )

        def draw(self, frame, lines):
            frames.append(lines)
            if "Connection failed" in lines[0] and self.failed_at is None:
                self.failed_at = time.monotonic()

        def pace(self):
            time.sleep(0.005)

        def close(self):
            pass

    monkeypatch.setattr(app, "PilotWindow", Window)
    monkeypatch.setattr(app, "DoryClient", create)
    monkeypatch.setattr(app, "initialize", initialize)
    args = app.build_parser().parse_args([])
    code, report = app.run(args, Profile())
    assert code == 0 and report["cleanup_complete"]
    assert report["connection_state"] == "Connection failed"
    assert report["input_cycles"] > 10
    assert any("Vehicle physical state UNKNOWN" in " ".join(lines) for lines in frames)
    assert clients[0].close_report.complete


def test_cleanup_failure_blocks_next_session():
    args = app.build_parser().parse_args([])

    class Client:
        status = SimpleNamespace(initialization="NOT_STARTED", state="NEW")
        close_report = None

        def connect(self):
            raise OSError("unavailable")

        def close(self):
            raise RuntimeError("cleanup failed")

    manager = PilotConnection(
        args, Profile(), lambda **kwargs: Client(), app.initialize, app.VideoPreparation
    )
    assert manager.start()
    wait_for(lambda: not manager.busy)
    assert manager.blocked
    assert not manager.start()
    assert manager.cleanup_errors


def test_ui_fault_race_is_persistent_and_worker_cleans_up():
    args = app.build_parser().parse_args([])
    manager = PilotConnection(
        args, Profile(), DoryClient, app.initialize, app.VideoPreparation
    )
    assert manager.start()
    wait_for(lambda: manager.session_ready)
    manager.fail("state changed while UI submitted")
    wait_for(lambda: not manager.busy)
    assert manager.state == "Connection lost"
    assert "state changed" in manager.error
    assert manager.client.close_report.complete


def test_repeated_cancel_does_not_skip_healthy_shutdown():
    args = app.build_parser().parse_args([])
    manager = PilotConnection(
        args, Profile(), DoryClient, app.initialize, app.VideoPreparation
    )
    assert manager.start()
    wait_for(lambda: manager.session_ready)
    manager.cancel()
    manager.cancel()
    manager.close()
    assert not manager.busy
    assert manager.result["shutdown"]["outcome"] == "already_disarmed"
    assert manager.result["shutdown"]["command_sent"] is False
    assert manager.result["shutdown"]["physical_state"] == "unknown"


def test_legacy_cli_rejects_recovery_only():
    with pytest.raises(SystemExit) as exc_info:
        app.main(["--recovery-only"])
    assert exc_info.value.code != 0
