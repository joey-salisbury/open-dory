"""Pilot failure matrix: real memory runtime, no sockets or physical actuation."""

import json
import logging
import socket
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from open_dory import DoryClient
from open_dory.apps.pilot import _diagnostics as diagnostics
from open_dory.apps.pilot import _shutdown as shutdown
from open_dory.apps.pilot import app
from open_dory.apps.pilot._logic import InputSample


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("socket"))
    )
    monkeypatch.setattr(app, "default_log_path", lambda: tmp_path / "default.log")


@pytest.mark.parametrize(
    "failure",
    [
        "normal",
        "poll",
        "draw",
        "interrupt",
        "telemetry",
        "native",
        "video",
        "disarm_timeout",
    ],
)
def test_armed_exit_matrix(monkeypatch, tmp_path, failure):
    clients = []
    calls = []

    def create(**kwargs):
        client = DoryClient(**kwargs)
        original = client.motors.disarm

        def disarm():
            calls.append("disarm")
            return original()

        monkeypatch.setattr(client.motors, "disarm", disarm)
        clients.append(client)
        return client

    class Window:
        identity = {"source": "scripted"}

        def __init__(self, *args):
            self.started = time.monotonic()
            self.sent = self.armed = self.failed = False

        def poll(self):
            assert time.monotonic() - self.started < 8
            now = time.monotonic()
            if self.armed and not self.failed:
                self.failed = True
                if failure == "poll":
                    raise RuntimeError("primary polling failure")
                if failure == "interrupt":
                    raise KeyboardInterrupt
                if failure == "native":
                    clients[0]._fail("native session terminated")
                if failure == "telemetry":
                    with clients[0]._condition:
                        heartbeat = clients[0]._heartbeat
                        clients[0]._heartbeat = SimpleNamespace(
                            received_at=now - 4, fields=heartbeat.fields
                        )
                    # Let the actual worker detect freshness failure before input.
                    deadline = now + 1
                    while clients[0].status.state not in (
                        "FAILED",
                        "CLOSING",
                        "CLOSED",
                    ):
                        assert time.monotonic() < deadline
                        time.sleep(0.01)
                if failure == "video":
                    monkeypatch.setattr(
                        clients[0].video._stream,
                        "read",
                        MagicMock(side_effect=TimeoutError("mock video timeout")),
                    )
                    time.sleep(0.12)  # Conversion worker observes the mocked failure.
                if failure == "disarm_timeout":
                    # Peer cannot acknowledge the disarm, but continues heartbeats.
                    monkeypatch.setattr(
                        clients[0]._peer, "consume_motor", lambda *a: None
                    )
            if clients and clients[0].status.initialization == "READY":
                try:
                    state = clients[0].motors.status
                except Exception:
                    return InputSample(now)
                if state.transition.phase == "ARMED":
                    self.armed = True
                if not self.sent and state.owner is not None:
                    self.sent = True
                    return InputSample(now, start=True)
            return InputSample(
                now,
                quit=self.failed
                and failure
                in ("normal", "video", "disarm_timeout", "native", "telemetry"),
            )

        def draw(self, frame, lines):
            if self.armed and failure == "draw":
                raise RuntimeError("primary display failure")

        def pace(self):
            time.sleep(0.01)

        def close(self):
            calls.append("window close")

    monkeypatch.setattr(app, "DoryClient", create)
    monkeypatch.setattr(app, "PilotWindow", Window)
    path = tmp_path / "report.json"
    code = app.main(["--report", str(path)])
    report = json.loads(path.read_text())
    assert report["cleanup_complete"]
    assert calls[-1] == "window close"
    assert clients[0].close_report.complete
    if failure in ("native", "telemetry"):
        assert code == 1
        assert report["termination_reason"] == "user_exit"
        assert report["shutdown"]["outcome"] == "session_unavailable"
        assert "disarm" not in calls
        assert report["motor_before_close"]["revoked"]
    elif failure == "disarm_timeout":
        assert code == 1
        assert calls.count("disarm") == 1
        assert report["shutdown"]["outcome"] == "unconfirmed"
        assert "physical vehicle state unknown" in report["errors"][0]
        assert report["motor_before_close"]["observed_armed"] is True
    else:
        assert calls.count("disarm") == 1
        assert report["shutdown"]["outcome"] == "confirmed_disarmed"
        assert report["motor_before_close"]["observed_armed"] is False
        assert code == (
            130 if failure == "interrupt" else 1 if failure in ("poll", "draw") else 0
        )
    assert report["shutdown"]["physical_state"] == "unknown"
    log = (tmp_path / "default.log").read_text()
    assert "pilot exit status=" in log
    assert "pilot health" in log


def test_cleanup_attempts_independent_and_primary_preserved(monkeypatch, tmp_path):
    calls = []

    class Window:
        identity = {}

        def __init__(self, *args):
            pass

        def poll(self):
            raise RuntimeError("primary poll")

        def close(self):
            calls.append("window")
            raise RuntimeError("window cleanup")

    class Video:
        last_frame_at = None

        def __init__(self, client):
            pass

        def close(self):
            calls.append("video")
            raise RuntimeError("video cleanup")

    client = DoryClient()
    original = client.close

    def close():
        calls.append("client")
        original()
        raise RuntimeError("client cleanup")

    monkeypatch.setattr(client, "close", close)
    monkeypatch.setattr(app, "initialize", lambda *a, **k: None)
    monkeypatch.setattr(app, "DoryClient", lambda **k: client)
    monkeypatch.setattr(app, "PilotWindow", Window)
    monkeypatch.setattr(app, "VideoPreparation", Video)
    path = tmp_path / "errors.json"
    assert app.main(["--report", str(path)]) == 1
    report = json.loads(path.read_text())
    assert calls[-1] == "window"
    assert "client" in calls
    assert report["primary_error"] == "primary poll"
    assert report["errors"][0] == "primary poll"
    assert report["cleanup_errors"]
    assert not report["cleanup_complete"]


def healthy_client():
    state = SimpleNamespace(
        fresh=True,
        revoked=False,
        observed_armed=True,
        transition=SimpleNamespace(phase="DISARMING", association_uncertain=False),
    )
    client = SimpleNamespace(
        status=SimpleNamespace(
            state="CONNECTED",
            native_connected=True,
            initialization="READY",
            last_error=None,
        ),
        motors=SimpleNamespace(status=state),
    )
    return client


def test_bounded_disarm_timeout_and_loss_during_wait(monkeypatch):
    at = [0.0]
    monkeypatch.setattr(shutdown.time, "monotonic", lambda: at[0])
    monkeypatch.setattr(
        shutdown.time, "sleep", lambda seconds: at.__setitem__(0, at[0] + seconds)
    )
    client = healthy_client()
    logic = SimpleNamespace(disarm=MagicMock())
    assert shutdown.disarm_before_close(client, logic, 0.03)["outcome"] == "unconfirmed"
    assert at[0] <= 0.04
    logic.disarm.assert_called_once()
    logic.disarm = MagicMock(
        side_effect=lambda: setattr(client.status, "state", "FAILED")
    )
    assert (
        shutdown.disarm_before_close(client, logic)["outcome"] == "session_unavailable"
    )
    logic.disarm.assert_called_once()


@pytest.mark.parametrize("field,value", [("fresh", False), ("revoked", True)])
def test_no_disarm_without_existing_prerequisites(field, value):
    client = healthy_client()
    setattr(client.motors.status, field, value)
    logic = SimpleNamespace(disarm=MagicMock())
    assert (
        shutdown.disarm_before_close(client, logic)["outcome"] == "session_unavailable"
    )
    logic.disarm.assert_not_called()


@pytest.mark.parametrize(
    "field,value",
    [("state", "FAILED"), ("native_connected", False), ("initialization", "FAILED")],
)
def test_no_disarm_without_ready_session(field, value):
    client = healthy_client()
    setattr(client.status, field, value)
    logic = SimpleNamespace(disarm=MagicMock())
    assert (
        shutdown.disarm_before_close(client, logic)["outcome"] == "session_unavailable"
    )
    logic.disarm.assert_not_called()


def test_public_disarm_rejection_not_bypassed_or_retried():
    client = healthy_client()
    logic = SimpleNamespace(
        disarm=MagicMock(side_effect=RuntimeError("not authorized"))
    )
    result = shutdown.disarm_before_close(client, logic)
    assert result["outcome"] == "unconfirmed"
    assert result["reason"] == "not authorized"
    logic.disarm.assert_called_once()


def test_confirmed_requires_observation_not_phase_alone(monkeypatch):
    client = healthy_client()
    client.motors.status.transition.phase = "DISARMED"
    at = [0.0]
    monkeypatch.setattr(shutdown.time, "monotonic", lambda: at[0])
    monkeypatch.setattr(shutdown.time, "sleep", lambda s: at.__setitem__(0, at[0] + s))
    assert (
        shutdown.disarm_before_close(
            client, SimpleNamespace(disarm=lambda: None), 0.02
        )["outcome"]
        == "unconfirmed"
    )


def test_disarm_before_logic_creation_uses_existing_runtime():
    client = healthy_client()

    def disarm():
        client.motors.status.transition.phase = "DISARMED"
        client.motors.status.observed_armed = False

    client.motors.disarm = MagicMock(side_effect=disarm)
    assert shutdown.disarm_before_close(client, None)["outcome"] == "confirmed_disarmed"
    client.motors.disarm.assert_called_once()


def test_shutdown_distinguishes_already_disarmed_and_refused():
    from open_dory.exceptions import SessionStateError

    client = healthy_client()
    client.motors.status.observed_armed = False
    client.motors.status.transition.phase = "DISARMED"
    client.motors.status.transition.disarm_outcome = "already_observed_disarmed"
    client.motors.disarm = MagicMock()
    already = shutdown.disarm_before_close(client, None)
    assert already["outcome"] == "already_disarmed"
    assert already["command_sent"] is False
    assert already["physical_state"] == "unknown"

    client2 = healthy_client()
    client2.motors.status.observed_armed = None
    client2.motors.status.transition.disarm_outcome = "refused_unknown_or_stale"
    client2.motors.disarm = MagicMock(
        side_effect=SessionStateError("disarm refused: unknown")
    )
    refused = shutdown.disarm_before_close(client2, None)
    assert refused["outcome"] == "refused"
    assert refused["command_sent"] is False
    assert refused["disarm_outcome"] == "refused_unknown_or_stale"
    assert refused["physical_state"] == "unknown"


@pytest.mark.parametrize(
    "platform,env,tail",
    [
        ("win32", {"LOCALAPPDATA": "C:/Local"}, "OpenDory/logs/pilot.log"),
        ("darwin", {}, "Library/Logs/OpenDory/pilot.log"),
        ("linux", {"XDG_STATE_HOME": "/state"}, "opendory/pilot.log"),
        ("linux", {"XDG_STATE_HOME": "relative"}, ".local/state/opendory/pilot.log"),
    ],
)
def test_log_locations(monkeypatch, platform, env, tail):
    monkeypatch.setattr(diagnostics.sys, "platform", platform)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert diagnostics.default_log_path().as_posix().endswith(tail)


def test_rotating_logs_and_unwritable_fallback(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(diagnostics, "LOG_BYTES", 150)
    monkeypatch.setattr(diagnostics, "LOG_BACKUPS", 2)
    path = tmp_path / "pilot.log"
    sinks, actual = diagnostics.log_sinks(path)
    assert actual == path
    for _ in range(20):
        sinks[1].emit(
            logging.LogRecord("test", logging.INFO, "", 0, "x" * 50, (), None)
        )
    for sink in sinks:
        sink.close()
    assert len(list(tmp_path.glob("pilot.log*"))) == 3
    blocked = tmp_path / "file"
    blocked.write_text("not a directory")
    sinks, actual = diagnostics.log_sinks(blocked / "pilot.log")
    assert actual is None and len(sinks) == 1
    assert "using console only" in capsys.readouterr().err
    sinks[0].close()


def test_disable_and_override_logging(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "run", lambda *a: (0, {}))
    assert app.main(["--no-log-file"]) == 0
    assert not (tmp_path / "default.log").exists()
    path = tmp_path / "custom.log"
    assert app.main(["--log-file", str(path)]) == 0
    assert app.main(["--log-file", str(path)]) == 0
    assert path.read_text().count("pilot started") == 2


def test_continuous_scheduler_crosses_deadlines_without_heartbeat_starvation():
    from open_dory._motor_public import ContinuousRuntime
    from open_dory.motors import ControlConfig

    runtime = ContinuousRuntime(ControlConfig(), authorize=True)
    origin = runtime.started
    at = [origin]
    runtime.clock = lambda: at[0]
    sent = []
    for tick in range(18001):
        at[0] = origin + tick * 0.01
        runtime.tick(lambda kind, axes: sent.append((at[0] - origin, kind)))
    assert not runtime.revoked
    assert runtime.rc_count >= 1700
    heartbeats = [at for at, kind in sent if kind == "heartbeat"]
    assert len(heartbeats) >= 170
    assert max(b - a for a, b in zip(heartbeats, heartbeats[1:], strict=False)) < 1.1
    assert any(at > 179 for at in heartbeats)


def test_startup_deadline_does_not_apply_after_logic_exists(monkeypatch):
    offset = [0]
    monkeypatch.setattr(
        app, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + offset[0])
    )

    class Window:
        identity = {}

        def __init__(self, *args):
            self.draws_after_jump = 0
            self.started = time.monotonic()

        def poll(self):
            assert time.monotonic() - self.started < 5
            return InputSample(time.monotonic(), quit=self.draws_after_jump > 0)

        def draw(self, frame, lines):
            if "observed armed=" in lines[0]:
                if offset[0]:
                    self.draws_after_jump += 1
                offset[0] = 61

        def pace(self):
            time.sleep(0.01)

        def close(self):
            pass

    monkeypatch.setattr(app, "PilotWindow", Window)
    assert app.main(["--no-log-file"]) == 0
    assert offset[0] == 61
