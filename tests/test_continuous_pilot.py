"""Continuous H4 entry-point/controller tests; all sockets forbidden."""

import json
import socket
import time
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from open_dory import DoryClient
from open_dory._motor_public import ContinuousRuntime
from open_dory.apps.pilot import app
from open_dory.apps.pilot._logic import InputSample, PilotLogic, Profile, condition
from open_dory.apps.pilot._window import PilotWindow
from open_dory.motors import ControlConfig


@pytest.fixture(autouse=True)
def no_sockets(monkeypatch):
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("socket"))
    )


class Motors:
    """Use actual continuous policy with a deterministic clock for application input."""

    def __init__(self, config=None):
        self.at = 100.0
        self.runtime = ContinuousRuntime(config or ControlConfig(), authorize=True)
        self.runtime.clock = lambda: self.at
        self.runtime.observed_at = self.at
        self.led_calls = 0

    @property
    def status(self):
        self.runtime.observed_at = self.at
        return self.runtime.public_status(True, 3, True)

    def acquire_authority(self, owner):
        return self.runtime.acquire(owner)

    def submit(self, token, intent):
        self.runtime.submit_public(token, intent)

    def arm(self):
        self.runtime.request_transition(True)

    def disarm(self):
        self.runtime.request_transition(False)

    def cancel_movement(self, token):
        self.runtime.cancel_public(token)

    def reset_pitch(self, token, update):
        self.runtime.update_pitch(token, update, relative=False)

    def adjust_pitch(self, token, update):
        self.runtime.update_pitch(token, update, relative=True)

    def request_led(self, enabled):
        self.led_calls += 1
        self.runtime.request_led(enabled)


def step(logic, **kwargs):
    logic.motors.at += 0.02
    sample = InputSample(logic.motors.at, **kwargs)
    logic.step(sample, sample.at)


def armed(profile=None):
    profile = profile or Profile()
    m = Motors(profile.runtime_control)
    logic = PilotLogic(m, profile)
    step(logic)
    step(logic, start=True)
    assert m.status.transition.phase == "ARMING"
    m.runtime.phase, m.runtime.observed, m.runtime.pending = "ARMED", True, None
    m.runtime.center_due = False
    step(logic)
    return m, logic


def test_continuous_axes_reversals_no_deadman_pulse_or_rest():
    m, logic = armed()
    for _ in range(250):
        step(logic, axes=(1, -1, 1))
        assert m.status.commanded_axes == (60, -60, 40)
    step(logic)
    step(logic, axes=(-1, 1, -1))
    assert m.status.commanded_axes == (-60, 60, -40)
    assert not logic.recovery


def test_led_a_edge_pitch_and_expiry_independent():
    m, logic = armed()
    step(logic, axes=(1, 1, 1), pitch_up=1.0)
    retained = m.status.commanded_pitch
    assert retained > 0
    step(logic, axes=(1, 1, 1), led_toggle=True)
    assert m.status.commanded_led and m.led_calls == 1
    assert m.status.commanded_pitch == retained
    for _ in range(4):
        step(logic, axes=(1, 1, 1), led_toggle=True)
    assert m.led_calls == 1
    step(logic)
    step(logic, led_toggle=True)
    assert not m.status.commanded_led and m.led_calls == 2


def test_disarmed_led_and_persistent_pitch_visible_before_rearm():
    m, logic = armed()
    step(logic, pitch_down=1.0)
    retained = m.status.commanded_pitch
    step(logic, disarm=True)
    m.runtime.phase, m.runtime.observed, m.runtime.pending = "DISARMED", False, None
    step(logic, led_toggle=True)
    assert m.status.commanded_led and m.status.commanded_pitch == retained
    step(logic, start=True)
    assert m.status.transition.phase == "ARMING"
    assert m.status.commanded_pitch == retained


def test_pitch_reset_wins_until_triggers_released():
    m, logic = armed()
    step(logic, pitch_up=1.0)
    step(logic, pitch_up=1.0, pitch_reset=True)
    assert m.status.commanded_pitch == 0
    for _ in range(4):
        step(logic, pitch_up=1.0)
    assert m.status.commanded_pitch == 0
    step(logic)
    step(logic, pitch_up=1.0)
    assert m.status.commanded_pitch > 0


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(focused=False),
        dict(connected=False),
        dict(interrupted=True),
        dict(axes=(float("nan"), 0, 0)),
        dict(pitch_up=float("nan")),
    ],
)
def test_input_loss_cancels_preserves_pitch_and_neutral_recovery(kwargs):
    m, logic = armed()
    step(logic, axes=(1, 0, 0), pitch_up=1.0)
    retained = m.status.commanded_pitch
    step(logic, **kwargs)
    assert logic.recovery and m.status.intent_expires_at is None
    assert m.status.commanded_pitch == retained
    step(logic, axes=(1, 0, 0))
    assert logic.recovery
    step(logic)
    step(logic, axes=(-1, 0, 0))
    assert m.status.commanded_axes == (-60, 0, 0)


def test_stalled_input_not_extended_or_automatically_resumed():
    m, logic = armed()
    step(logic, axes=(1, 0, 0))
    m.at += 0.642
    step(logic, axes=(1, 0, 0))
    assert m.status.intent_expires_at is None and logic.recovery
    step(logic)
    step(logic, axes=(1, 0, 0))
    assert m.status.commanded_axes == (60, 0, 0)


def test_start_pending_and_uncertain_never_blind_toggle():
    m, logic = armed()
    step(logic, start=True)
    assert m.status.transition.phase == "DISARMING"
    identifier = m.status.transition.identifier
    step(logic)
    step(logic, start=True)
    assert m.status.transition.identifier == identifier
    m.runtime.phase = "UNCERTAIN"
    step(logic)
    step(logic, start=True)
    assert m.status.transition.phase != "ARMING"


@pytest.mark.parametrize(
    "kwargs", [dict(axes=(1, 0, 0)), dict(pitch_up=0.5), dict(pitch_down=0.5)]
)
def test_arm_requires_neutral_sticks_and_triggers(kwargs):
    m = Motors()
    logic = PilotLogic(m, Profile())
    step(logic)
    step(logic, start=True, **kwargs)
    assert m.status.transition.phase == "DISARMED"


@pytest.mark.parametrize("exponent", [1, 2, 3])
def test_shaping(exponent):
    assert condition(0.575, 0.15, exponent) == pytest.approx(0.5**exponent)
    assert condition(-0.575, 0.15, exponent) == pytest.approx(-(0.5**exponent))


class Window:
    instances = []
    identity = {"name": "mock offline"}

    def __init__(self, source, index):
        self.source, self.index = source, index
        self.closed = False
        self.started = time.monotonic()
        self.ready = False
        self.instances.append(self)

    def poll(self):
        return InputSample(time.monotonic(), quit=self.ready)

    def draw(self, frame, lines):
        self.ready |= any("observed armed=" in s for s in lines)

    def pace(self):
        time.sleep(0.01)

    def close(self):
        self.closed = True


def test_actual_memory_main_public_api_cleanup(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "PilotWindow", Window)
    path = tmp_path / "run.json"
    assert app.main(["--report", str(path)]) == 0
    report = json.loads(path.read_text())
    assert report["cleanup_complete"]
    assert report["motor_before_close"]["commanded_pitch"] == 0
    assert Window.instances[-1].closed
    assert report["max_stage_seconds"]["cycle"] < 0.25


def test_actual_main_continuous_inputs_light_pitch_and_disarm(monkeypatch, tmp_path):
    class Scripted(Window):
        def __init__(self, *args):
            super().__init__(*args)
            self.stage = "startup"
            self.at = time.monotonic()
            self.sent_start = False
            self.moved = False

        def draw(self, frame, lines):
            super().draw(frame, lines)
            if self.stage == "arm" and any(" ARMED " in s for s in lines):
                self.stage, self.at = "move", time.monotonic()

        def poll(self):
            now = time.monotonic()
            if self.stage == "startup" and self.ready:
                self.stage, self.at = "arm", now
                return InputSample(now)
            if self.stage == "arm" and not self.sent_start:
                self.sent_start = True
                return InputSample(now, start=True)
            if self.stage == "move":
                elapsed = now - self.at
                self.moved |= elapsed > 0.1
                return InputSample(
                    now,
                    axes=(0.5, 0.5, 0.5) if 0.1 < elapsed < 0.7 else (0, 0, 0),
                    pitch_up=0.5 if 0.1 < elapsed < 0.7 else 0.0,
                    led_toggle=0.3 < elapsed < 0.4,
                    quit=elapsed > 0.9,
                )
            assert now - self.at < 4
            return InputSample(now)

    monkeypatch.setattr(app, "PilotWindow", Scripted)
    clients = []

    def create(**kw):
        c = DoryClient(**kw)
        clients.append(c)
        return c

    monkeypatch.setattr(app, "DoryClient", create)
    path = tmp_path / "run.json"
    assert app.main(["--report", str(path)]) == 0
    r = json.loads(path.read_text())
    assert r["motor_before_close"]["transition"]["phase"] == "DISARMED"
    assert r["motor_before_close"]["commanded_pitch"] > 0
    assert r["motor_before_close"]["commanded_led"]
    frames = [c for c in clients[0]._peer.motor_frames if c[7:10] == b"F\x00\x00"]
    assert frames and Scripted.instances[-1].moved


def test_monitor_never_creates_client(monkeypatch):
    monkeypatch.setattr(app, "PilotWindow", Window)
    construct = MagicMock(side_effect=AssertionError("client in monitor"))
    monkeypatch.setattr(app, "DoryClient", construct)
    assert app.main(["--monitor-input", "--monitor-seconds", "0.05"]) == 0
    construct.assert_not_called()


@pytest.mark.parametrize(
    "flags",
    [
        ["--duration", "nan"],
        ["--controller-index", "-1"],
        ["--deadzone", "0", "1", "0"],
        ["--pitch-rate", "inf"],
        ["--profile", "custom"],
        ["--bounds", "60", "60", "40"],
        ["--monitor-input", "--transport", "udp"],
    ],
)
def test_invalid_cli_before_resources(monkeypatch, flags):
    constructor = MagicMock()
    monkeypatch.setattr(app, "PilotWindow", constructor)
    with pytest.raises(SystemExit):
        app.main(flags)
    constructor.assert_not_called()


def test_udp_cli_mock_propagates_all_real_settings(monkeypatch):
    seen = {}

    def run(args, profile):
        seen.update(args=vars(args), profile=profile)
        return 0, {}

    monkeypatch.setattr(app, "run", run)
    assert (
        app.main(
            [
                "--transport",
                "udp",
                "--authorize-connect",
                "--authorize-control",
                "--authorize-propulsion",
                "--authorize-led",
                "--profile",
                "custom",
                "--bounds",
                "120",
                "100",
                "80",
                "--gains",
                "0.5",
                "0.6",
                "0.7",
                "--deadzone",
                "0.1",
                "0.2",
                "0.3",
                "--pitch-polarity",
                "-1",
                "--pitch-rate",
                "0.2",
                "--exponent",
                "2",
                "--duration",
                "30",
                "--bind-address",
                "192.0.2.10",
            ]
        )
        == 0
    )
    assert seen["profile"].control.surge.positive == 120
    assert seen["profile"].control.heave.positive == 100
    assert seen["profile"].control.yaw.positive == 80
    assert seen["profile"].control.pitch_polarity == -1
    assert seen["profile"].gains == (0.5, 0.6, 0.7)
    assert seen["profile"].deadzones == (0.1, 0.2, 0.3)
    assert seen["profile"].pitch_rate == 0.2
    assert seen["profile"].exponent == 2
    assert seen["args"]["duration"] == 30 and seen["args"]["authorize_led"]


def test_status_disarmed_pitch_and_led_always_visible():
    m, logic = armed()
    step(logic, pitch_down=1.0)
    m.runtime.phase, m.runtime.observed = "DISARMED", False
    client = SimpleNamespace(
        motors=m,
        status=SimpleNamespace(state="CONNECTED"),
        telemetry=SimpleNamespace(battery=None),
        capabilities={"led": SimpleNamespace(authorized=True)},
    )
    video = SimpleNamespace(last_frame_at=None, error=None)
    lines = app.status_lines(client, logic, video, Profile())
    assert any("RETAINED COMMANDED PITCH -" in s for s in lines)
    assert any("LED commanded=OFF" in s for s in lines)


def test_controller_axes_triggers_a_reset_and_focus_boundary():
    pg = MagicMock()
    pg.event.get.return_value = []
    pg.key.get_pressed.return_value = {
        pg.K_ESCAPE: False,
        pg.K_m: False,
        pg.K_F5: False,
        pg.K_F6: False,
        pg.K_F7: False,
    }
    window = PilotWindow.__new__(PilotWindow)
    window.pg, window.source, window.device = pg, "gamepad", MagicMock()
    window.device.attached.return_value = True
    values = {
        pg.CONTROLLER_AXIS_LEFTY: -32768,
        pg.CONTROLLER_AXIS_RIGHTY: 32767,
        pg.CONTROLLER_AXIS_LEFTX: 16384,
        pg.CONTROLLER_AXIS_TRIGGERRIGHT: 32767,
        pg.CONTROLLER_AXIS_TRIGGERLEFT: 0,
    }
    window.device.get_axis.side_effect = lambda key: values[key]
    window.device.get_button.side_effect = lambda key: key in (
        pg.CONTROLLER_BUTTON_A,
        pg.CONTROLLER_BUTTON_RIGHTSTICK,
        pg.CONTROLLER_BUTTON_START,
        pg.CONTROLLER_BUTTON_Y,
    )
    sample = window.poll()
    assert sample.axes == pytest.approx((1, -1, 16384 / 32767))
    assert sample.pitch_up == 1 and sample.pitch_down == 0
    assert sample.start and sample.led_toggle and sample.pitch_reset
    assert sample.profile_toggle
    window.device.attached.return_value = False
    assert not window.poll().connected


def test_profile_defaults_do_not_have_experimental_budgets():
    assert not {
        "pulse_seconds",
        "baseline_seconds",
        "frame_limit",
        "campaign_seconds",
    } & set(asdict(Profile()))
    assert app.build_parser().parse_args([]).duration is None


def test_unauthorized_a_does_not_interrupt_propulsion():
    from open_dory.exceptions import AuthorizationRequiredError

    m, logic = armed()
    m.request_led = MagicMock(side_effect=AuthorizationRequiredError("not authorized"))
    step(logic, axes=(1, 1, 1), led_toggle=True)
    assert m.status.commanded_axes == (60, 60, 40)
    assert not logic.recovery


def test_logging_overload_is_nonblocking_and_counted():
    import logging
    import queue

    q = queue.Queue(maxsize=1)
    handler = app.NonblockingLogHandler(q)
    record = logging.LogRecord("test", logging.INFO, "test", 1, "message", (), None)
    handler.emit(record)
    handler.emit(record)
    assert handler.dropped == 1


def test_slow_display_does_not_get_refreshed_by_video_worker(monkeypatch, tmp_path):
    class Slow(Window):
        def __init__(self, *args):
            super().__init__(*args)
            self.count = 0

        def poll(self):
            self.count += 1
            return InputSample(time.monotonic(), quit=self.count > 4)

        def draw(self, frame, lines):
            time.sleep(0.28)

    monkeypatch.setattr(app, "PilotWindow", Slow)
    path = tmp_path / "slow.json"
    assert app.main(["--report", str(path)]) == 0
    report = json.loads(path.read_text())
    assert report["max_stage_seconds"]["display"] >= 0.28
    assert report["max_stage_seconds"]["cycle"] >= 0.25
    assert any(s["stage"] == "display" for s in report["slow_cycles"])
    assert report["motor_before_close"]["commanded_axes"] == [0, 0, 0]


def test_mock_udp_constructor_and_duration_reach_runtime(monkeypatch, tmp_path):
    class Timed(Window):
        def poll(self):
            return InputSample(time.monotonic())

    monkeypatch.setattr(app, "PilotWindow", Timed)
    construct = MagicMock(side_effect=lambda **kw: DoryClient(video=True))
    monkeypatch.setattr(app, "DoryClient", construct)
    start = time.monotonic()
    assert (
        app.main(
            [
                "--transport",
                "udp",
                "--authorize-connect",
                "--authorize-control",
                "--authorize-propulsion",
                "--authorize-led",
                "--bind-address",
                "192.0.2.10",
                "--duration",
                "0.5",
            ]
        )
        == 0
    )
    assert time.monotonic() - start >= 0.5
    construct.assert_called_once_with(
        transport="udp", authorize_connect=True, bind_address="192.0.2.10", video=True
    )


def test_keyboard_pitch_light_reset_no_deadman():
    pg = MagicMock()
    pg.event.get.return_value = []
    names = (
        "K_ESCAPE",
        "K_w",
        "K_s",
        "K_r",
        "K_f",
        "K_a",
        "K_d",
        "K_RETURN",
        "K_e",
        "K_q",
        "K_c",
        "K_l",
        "K_F5",
        "K_F6",
        "K_F7",
        "K_m",
    )
    keys = {getattr(pg, name): False for name in names}
    for name in ("K_w", "K_r", "K_d", "K_e", "K_c", "K_l", "K_m"):
        keys[getattr(pg, name)] = True
    pg.key.get_pressed.return_value = keys
    window = PilotWindow.__new__(PilotWindow)
    window.pg, window.source = pg, "keyboard"
    sample = window.poll()
    assert sample.axes == (1, 1, 1)
    assert sample.pitch_up == 1 and sample.pitch_reset and sample.led_toggle
    assert sample.profile_toggle


def test_startup_failure_local_cleanup(monkeypatch):
    class FailureWindow(Window):
        def draw(self, frame, lines):
            self.ready |= any("Connection failed" in line for line in lines)

    monkeypatch.setattr(app, "PilotWindow", FailureWindow)
    monkeypatch.setattr(
        app, "initialize", MagicMock(side_effect=RuntimeError("startup failed"))
    )
    assert app.main([]) == 0
    assert Window.instances[-1].closed
