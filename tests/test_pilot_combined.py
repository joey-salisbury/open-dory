"""Combined lifecycle/profile rehearsal through the application, memory only."""

import threading
import time
from dataclasses import replace

import pytest

from open_dory import DoryClient
from open_dory.apps.pilot import app
from open_dory.apps.pilot._connection import PilotConnection
from open_dory.apps.pilot._logic import InputSample, PilotLogic
from tests.test_pilot_connection import wait_for
from tests.test_pilot_profiles import profile_for


@pytest.mark.parametrize("ending", ["cancel", "loss"])
@pytest.mark.parametrize("launch", ["fine", "cruise"])
def test_profiles_teardown_and_deliberate_fresh_session(monkeypatch, ending, launch):
    clients, logics, frames = [], [], []
    snapshots = {}
    stage = "startup"
    started = time.monotonic()
    profile = profile_for(launch, pitch_rate=0.8)
    profile = replace(profile, control=replace(profile.control, pitch_delta=200))

    def create(**kwargs):
        assert kwargs["transport"] == "memory"
        client = DoryClient(**kwargs)
        clients.append(client)
        return client

    class Logic(PilotLogic):
        def __init__(self, motors, profile):
            super().__init__(motors, profile)
            logics.append(self)

    class Window:
        identity = {"source": "scripted memory combined acceptance"}

        def __init__(self, *args):
            pass

        def poll(self):
            nonlocal stage
            now = time.monotonic()
            assert now - started < 8, stage
            sample = InputSample(now)
            if not logics:
                return sample
            logic = logics[-1]
            state = logic.motors.status
            if stage == "startup" and state.owner:
                assert state.commanded_pitch == 0 and not state.commanded_led
                assert state.transition.phase == "DISARMED"
                assert clients[-1]._motor.config == profile.runtime_control
                stage = "arming"
                return replace(sample, start=True)
            if stage == "arming" and state.transition.phase == "ARMED":
                stage = "retained"
                return sample  # Fresh neutral after arming.
            if stage == "retained":
                stage = "switch"
                return replace(sample, pitch_up=1, led_toggle=True)
            if stage == "switch":
                assert state.commanded_pitch > 0 and state.commanded_led
                snapshots["retained"] = state
                stage = "switched"
                return replace(sample, profile_toggle=True)
            if stage == "switched":
                assert logic.mode == ("cruise" if launch == "fine" else "fine")
                assert state.commanded_pitch == snapshots["retained"].commanded_pitch
                assert state.commanded_led
                assert (
                    state.authority_generation
                    == snapshots["retained"].authority_generation
                )
                stage = "fine" if logic.mode == "fine" else "decrease"
                return replace(sample, axes=(1, -1, 1))
            if stage == "decrease":
                stage = "fine"
                return replace(sample, axes=(1, -1, 1), profile_toggle=True)
            if stage == "fine":
                assert logic.mode == "fine"
                assert state.commanded_axes == (120, -120, 60)
                stage = "request_increase"
                return replace(sample, axes=(1, -1, 1))
            if stage == "request_increase":
                stage = "teardown"
                return replace(sample, axes=(1, -1, 1), profile_toggle=True)
            if stage == "teardown":
                assert logic.pending_mode == "cruise"
                assert state.commanded_axes == (120, -120, 60)
                snapshots["token"] = logic.token
                stage = "closed"
                if ending == "loss":
                    clients[0]._fail("scripted offline connection loss")
                return replace(sample, cancel_connection=ending == "cancel")
            if stage == "closed":
                report = clients[0].close_report
                if report is not None and report.complete:
                    assert clients[0].motors.status.revoked
                    stage = "retry_wait"
                return sample
            if stage == "retry_wait":
                # Retry is explicit; no client appeared automatically after teardown.
                assert len(clients) == 1
                stage = "reconnecting"
                return replace(sample, retry_connection=True)
            if stage == "reconnecting" and len(logics) == 2:
                assert len(clients) == 2 and clients[0] is not clients[1]
                assert logic.mode == launch and logic.pending_mode is None
                assert logic.token is not snapshots["token"]
                assert state.commanded_pitch == 0 and not state.commanded_led
                assert state.transition.phase == "DISARMED"
                assert state.commanded_axes == (0, 0, 0)
                stage = "done"
                return replace(sample, disarm=True)
            return replace(sample, quit=stage == "done")

        def draw(self, frame, lines):
            frames.append(lines)

        def pace(self):
            time.sleep(0.01)

        def close(self):
            pass

    monkeypatch.setattr(app, "PilotWindow", Window)
    monkeypatch.setattr(app, "PilotLogic", Logic)
    monkeypatch.setattr(app, "DoryClient", create)
    args = app.build_parser().parse_args(["--input", "keyboard"])
    code, report = app.run(args, profile)
    assert code == 0 and stage == "done", report
    assert report["cleanup_complete"]
    assert report["selected_mode"] == launch and report["pending_mode"] is None
    assert report["runtime_control"]["surge"]["positive"] == 400
    assert report["profile"]["control"]["pitch_delta"] == 200
    assert report["shutdown"]["outcome"] == "already_disarmed"
    assert report["shutdown"]["command_sent"] is False
    assert report["shutdown"]["physical_state"] == "unknown"
    assert len(report["connection_attempts"]) == 2
    assert any("MODE:" in " ".join(lines) for lines in frames)
    assert all(client.close_report.complete for client in clients)


def test_cancelled_profile_startup_then_recovery_then_normal_session():
    entered = threading.Event()
    calls = []
    clients = []
    profile = profile_for("fine")

    def create(**kwargs):
        client = DoryClient(**kwargs)
        clients.append(client)
        return client

    def initialize(client, control, **kwargs):
        calls.append(control)
        assert control == profile.runtime_control
        if len(calls) == 1:
            entered.set()
            assert client._stop.wait(2)
            raise RuntimeError("scripted startup cancellation")
        app.initialize(client, control, **kwargs)

    args = app.build_parser().parse_args([])
    manager = PilotConnection(args, profile, create, initialize, app.VideoPreparation)
    try:
        assert manager.start() and entered.wait(1)
        assert not manager.session_ready
        manager.cancel()
        wait_for(lambda: not manager.busy)
        assert manager.state == "Not connected"
        assert clients[0]._motor is None and clients[0].close_report.complete
        assert manager.start(recovery=True) is False
        assert len(clients) == 1
        assert manager.start(observation_only=True)
        wait_for(lambda: manager.session_ready)
        assert clients[1]._motor is None
        assert not clients[1]._peer.motor_frames
        assert len(calls) == 1  # Observation bypasses profile initialization entirely.
        manager.cancel()
        wait_for(lambda: not manager.busy)
        assert manager.start()
        wait_for(lambda: manager.session_ready)
        state = clients[2].motors.status
        assert state.commanded_pitch == 0 and not state.commanded_led
        assert state.transition.phase == "DISARMED" and state.owner is None
    finally:
        manager.close()
    assert not manager.busy and not manager.cleanup_errors
    assert all(client.close_report.complete for client in clients)
