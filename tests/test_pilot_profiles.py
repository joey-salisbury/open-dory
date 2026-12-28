"""Offline profile and retained-pitch regressions; no physical acceptance claims."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from pymavlink.dialects.v20 import ardupilotmega

from open_dory.apps.pilot import app
from open_dory.apps.pilot._logic import PROFILE_BOUNDS, InputSample, Profile
from open_dory.exceptions import SessionStateError
from open_dory.motors import AxisConfig, ControlConfig, PitchUpdate
from tests.test_continuous_pilot import Window, armed, step

EXPECTED_BOUNDS = {
    "fine": (120, 120, 60),
    "cruise": (400, 400, 200),
    "acceptance": (60, 60, 40),
    "precision": (30, 30, 20),
    "normal": (200, 200, 100),
    "high": (400, 400, 200),
}


def profile_for(name, **kwargs):
    surge, heave, yaw = EXPECTED_BOUNDS[name]
    return Profile(
        name=name,
        control=ControlConfig(
            surge=AxisConfig(surge, surge),
            heave=AxisConfig(heave, heave),
            yaw=AxisConfig(yaw, yaw),
        ),
        **kwargs,
    )


@pytest.mark.parametrize("name,bounds", EXPECTED_BOUNDS.items())
def test_cli_profile_propagation_and_unchanged_pitch(monkeypatch, name, bounds):
    captured = []
    monkeypatch.setattr(
        app, "run", lambda args, profile: (captured.append(profile) or 0, {})
    )
    assert app.main(["--profile", name, "--no-log-file"]) == 0
    profile = captured[0]
    assert PROFILE_BOUNDS == EXPECTED_BOUNDS
    assert profile.name == name
    assert tuple(
        (a.negative, a.positive, a.gain)
        for a in (profile.control.surge, profile.control.heave, profile.control.yaw)
    ) == tuple((b, b, 1) for b in bounds)
    assert profile.control.pitch_delta == 100
    assert profile.pitch_rate == 0.4
    assert profile.deadzones == (0.15, 0.15, 0.15)
    assert profile.gains == (1, 1, 1) and profile.exponent == 1
    assert profile.control.lifetime == 0.25 and profile.control.interval == 0.1


def test_defaults_and_pitch_cli_are_independent(monkeypatch):
    captured = []
    monkeypatch.setattr(
        app, "run", lambda args, profile: (captured.append(profile) or 0, {})
    )
    assert app.main(["--no-log-file"]) == 0
    assert captured[-1].name == "fine"
    assert captured[-1].control.heave.positive == 120
    assert captured[-1].runtime_control.heave.positive == 400
    assert ControlConfig() == Profile().control
    assert (
        app.main(
            [
                "--profile",
                "normal",
                "--pitch-rate",
                "0.8",
                "--pitch-delta",
                "100",
                "--no-log-file",
            ]
        )
        == 0
    )
    assert captured[-1].pitch_rate == 0.8
    assert captured[-1].control.pitch_delta == 100
    assert (
        app.main(
            [
                "--profile",
                "normal",
                "--pitch-rate",
                "0.4",
                "--pitch-delta",
                "200",
                "--no-log-file",
            ]
        )
        == 0
    )
    assert captured[-1].pitch_rate == 0.4
    assert captured[-1].control.pitch_delta == 200


@pytest.mark.parametrize(
    "flags",
    [
        ["--profile", "normal", "--bounds", "200", "200", "100"],
        ["--profile", "high", "--bounds", "400", "400", "200"],
        ["--pitch-rate", "0"],
        ["--pitch-rate", "2.01"],
        ["--pitch-rate", "nan"],
        ["--pitch-delta", "0"],
        ["--pitch-delta", "231"],
    ],
)
def test_new_profiles_preserve_cli_validation_before_resources(monkeypatch, flags):
    def forbidden(*args, **kwargs):
        raise AssertionError("invalid configuration reached runtime")

    monkeypatch.setattr(app, "run", forbidden)
    with pytest.raises(SystemExit) as exc:
        app.main(flags)
    assert exc.value.code == 2


@pytest.mark.parametrize("name", ["normal", "high"])
def test_actual_memory_runtime_receives_profile(monkeypatch, name):
    monkeypatch.setattr(app, "PilotWindow", Window)
    clients = []
    original = app.DoryClient

    def create(**kwargs):
        client = original(**kwargs)
        clients.append(client)
        return client

    monkeypatch.setattr(app, "DoryClient", create)
    assert app.main(["--profile", name, "--no-log-file"]) == 0
    config = clients[0].motors._runtime.config
    assert (
        config.surge.positive,
        config.heave.positive,
        config.yaw.positive,
    ) == EXPECTED_BOUNDS[name]


@pytest.mark.parametrize("name", EXPECTED_BOUNDS)
@pytest.mark.parametrize("sign", [-1, 1])
def test_profile_commands_compose_movement_pitch_and_light(name, sign):
    m, logic = armed(profile_for(name))
    step(logic, axes=(sign, -sign, sign), pitch_up=1, led_toggle=True)
    expected = tuple(
        v * s for v, s in zip(EXPECTED_BOUNDS[name], (sign, -sign, sign), strict=True)
    )
    assert m.status.commanded_axes == expected
    frame = m.runtime.encode("rc", 7, m.status.commanded_axes)
    message = ardupilotmega.MAVLink(None).parse_char(frame)
    assert message.chan3_raw == 1500 + expected[0]
    assert message.chan1_raw == 1500 + expected[1]
    assert message.chan4_raw == 1500 + expected[2]
    assert message.chan2_raw == m.status.pitch_channels[0]
    assert message.chan8_raw == (message.chan2_raw + 1500) // 2
    assert (
        message.chan6_raw == 41 and message.chan5_raw == 1500 and message.chan7_raw == 0
    )


@pytest.mark.parametrize("name", ["normal", "high"])
@pytest.mark.parametrize("exponent", [1, 2])
def test_shaping_deadzone_gains_and_signed_curve(name, exponent):
    m, logic = armed(profile_for(name, gains=(0.5, 0.8, 1), exponent=exponent))
    step(logic, axes=(0.15, -0.15, 0))
    assert m.status.commanded_axes == (0, 0, 0)
    step(logic, axes=(0.575, -0.575, 1))
    s, h, y = EXPECTED_BOUNDS[name]
    assert m.status.commanded_axes == (
        round(s * 0.5 * 0.5**exponent),
        round(-h * 0.8 * 0.5**exponent),
        y,
    )


@pytest.mark.parametrize("delta,rate", [(100, 0.4), (100, 0.8), (200, 0.4), (230, 2)])
@pytest.mark.parametrize("gap,trigger", [(0.01, 1), (0.02, 0.525), (0.1, 1)])
def test_pitch_rate_range_trigger_and_elapsed_cap(delta, rate, gap, trigger):
    profile = replace(
        Profile(pitch_rate=rate), control=ControlConfig(pitch_delta=delta)
    )
    m, logic = armed(profile)
    m.at += gap
    logic.step(InputSample(m.at, pitch_up=trigger), m.at)
    expected = ((trigger - 0.05) / 0.95) * rate * min(gap, 0.05)
    assert m.status.commanded_pitch == pytest.approx(expected)
    assert m.status.pitch_channels == (
        1500 + round(expected * delta),
        (3000 + round(expected * delta)) // 2,
    )
    retained = m.status.commanded_pitch
    step(logic, pitch_up=0.05, pitch_down=0.05)
    step(logic, pitch_up=0.7, pitch_down=0.7)
    step(logic)
    assert m.status.commanded_pitch == retained


@pytest.mark.parametrize("polarity", [-1, 1])
def test_pitch_saturation_reset_and_retention(polarity):
    profile = replace(
        profile_for("normal", pitch_rate=0.8),
        control=replace(
            profile_for("normal").control, pitch_delta=200, pitch_polarity=polarity
        ),
    )
    m, logic = armed(profile)
    for _ in range(100):
        step(logic, pitch_up=1)
    assert m.status.commanded_pitch == 1
    assert m.status.pitch_channels == (1500 + 200 * polarity, 1500 + 100 * polarity)
    for _ in range(200):
        step(logic, pitch_down=1)
    assert m.status.commanded_pitch == -1
    step(logic, axes=(1, 0, 0))
    step(logic, focused=False)
    assert m.status.commanded_pitch == -1 and logic.recovery
    step(logic)
    step(logic, disarm=True)
    m.runtime.phase, m.runtime.observed, m.runtime.pending = "DISARMED", False, None
    step(logic)
    assert m.status.commanded_pitch == -1
    step(logic, pitch_reset=True)
    assert m.status.pitch_channels == (1500, 1500)
    step(logic, start=True)
    m.runtime.phase, m.runtime.observed, m.runtime.pending = "ARMED", True, None
    m.runtime.center_due = False
    step(logic)
    step(logic, pitch_up=1)
    step(logic, pitch_up=1, pitch_reset=True)
    for _ in range(5):
        step(logic, pitch_up=1)
    assert m.status.commanded_pitch == 0
    step(logic)
    step(logic, pitch_up=1)
    assert m.status.commanded_pitch > 0


@pytest.mark.parametrize("name", ["normal", "high"])
def test_wider_profiles_preserve_freshness_authority_and_revocation(name):
    m, logic = armed(profile_for(name, pitch_rate=0.8))
    step(logic, axes=(1, 1, 1), pitch_up=1)
    retained = m.status.commanded_pitch
    m.at += 0.25
    step(logic, axes=(1, 1, 1), pitch_up=1)
    assert logic.recovery and m.status.intent_expires_at is None
    assert m.status.commanded_pitch == retained
    step(logic, axes=(1, 1, 1), pitch_up=1)
    assert logic.recovery and m.status.commanded_pitch == retained
    step(logic)
    step(logic, axes=(1, 1, 1))
    old = logic.token
    m.runtime.transfer(old, "replacement")
    with pytest.raises(SessionStateError):
        m.runtime.update_pitch(
            old, PitchUpdate(999, m.at, m.at + 0.25, 0.1), relative=True
        )
    assert m.runtime.validate_send("rc", EXPECTED_BOUNDS[name]) == (0, 0, 0)
    m.runtime.revoke("connection lost")
    # The unchanged application loop treats failed-session operations as errors
    # and tears down; revoked/old authority must never regain command access.
    with pytest.raises(SessionStateError):
        step(logic, axes=(1, 1, 1), pitch_up=1)
    assert m.status.revoked and m.status.commanded_pitch == retained
    assert m.status.intent_expires_at is None


def test_help_and_status_explain_units_and_qualification():
    help_text = app.build_parser().format_help()
    assert "normal=200/200/100" in help_text and "high=400/400/200" in help_text
    assert "sensitivity" in help_text and "not degrees" in help_text
    m, logic = armed(profile_for("normal", pitch_rate=0.8))
    client = SimpleNamespace(
        motors=m,
        status=SimpleNamespace(state="CONNECTED"),
        telemetry=SimpleNamespace(battery=None),
        capabilities={"led": SimpleNamespace(authorized=True)},
    )
    lines = app.status_lines(
        client, logic, SimpleNamespace(last_frame_at=None, error=None), logic.profile
    )
    assert any(
        "+/-200/200/100 RC" in line
        and "pitch max +/-100 RC" in line
        and "80 RC/s" in line
        for line in lines
    )
    assert any("awaiting physical acceptance" in line for line in lines)
