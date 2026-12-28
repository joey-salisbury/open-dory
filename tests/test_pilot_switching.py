"""In-session sensitivity changes preserve authority, retained state and expiry."""

import pytest

from open_dory.apps.pilot._logic import InputSample, PilotLogic
from open_dory.exceptions import SessionStateError
from open_dory.motors import MovementIntent
from tests.test_continuous_pilot import Motors, armed, step
from tests.test_pilot_profiles import profile_for


def test_neutral_toggle_retains_runtime_authority_pitch_led_and_phase():
    motors, logic = armed(profile_for("fine"))
    step(logic, pitch_up=1, led_toggle=True)
    step(logic)
    runtime, token = motors.runtime, logic.token
    state = motors.status
    step(logic, profile_toggle=True)
    changed = motors.status
    assert logic.mode == "cruise" and logic.pending_mode is None
    assert motors.runtime is runtime and logic.token is token
    assert changed.authority_generation == state.authority_generation
    assert changed.commanded_pitch == state.commanded_pitch
    assert changed.pitch_channels == state.pitch_channels
    assert changed.commanded_led == state.commanded_led
    assert changed.transition.phase == "ARMED"
    assert changed.commanded_axes == (0, 0, 0)
    step(logic, axes=(1, -1, 1), profile_toggle=True)  # held Y: no repeat
    assert motors.status.commanded_axes == (400, -400, 200)
    step(logic, axes=(1, -1, 1))
    step(logic, axes=(1, -1, 1), profile_toggle=True)
    assert logic.mode == "fine"
    assert motors.status.commanded_axes == (120, -120, 60)


def test_increase_pending_until_fresh_stick_neutral_without_pitch_reset():
    motors, logic = armed(profile_for("fine"))
    step(logic, axes=(1, -1, 1), pitch_up=1, led_toggle=True)
    pitch = motors.status.commanded_pitch
    step(logic, axes=(1, -1, 1), profile_toggle=True)
    assert logic.mode == "fine" and logic.pending_mode == "cruise"
    assert motors.status.commanded_axes == (120, -120, 60)
    step(logic, axes=(0.5, 0, 0))
    assert logic.pending_mode == "cruise"
    step(logic, pitch_up=1)  # sticks neutral; trigger need not be released
    assert logic.mode == "cruise" and logic.pending_mode is None
    assert motors.status.commanded_axes == (0, 0, 0)
    assert motors.status.commanded_pitch > pitch
    assert motors.status.commanded_led


@pytest.mark.parametrize("name", ["acceptance", "precision", "normal"])
def test_commissioning_ceiling_never_silently_expands(name):
    motors, logic = armed(profile_for(name))
    config = motors.runtime.config
    step(logic, profile_toggle=True)
    assert logic.mode == name and logic.pending_mode is None
    assert motors.runtime.config == config
    assert "ceiling" in logic.profile_feedback


def test_stale_toggle_never_renews_movement_or_restores_after_loss():
    motors, logic = armed(profile_for("fine"))
    step(logic, axes=(1, 0, 0))
    motors.at += 0.3
    stale = InputSample(motors.at - 0.3, profile_toggle=True)
    logic.step(stale, motors.at)
    assert logic.mode == "fine"
    assert motors.status.movement_inhibited
    step(logic, axes=(1, 0, 0))
    assert motors.status.commanded_axes == (0, 0, 0)
    step(logic)
    step(logic, axes=(1, 0, 0))
    assert motors.status.commanded_axes == (120, 0, 0)
    motors.runtime.revoke("lost")
    with pytest.raises(SessionStateError):
        motors.submit(
            logic.token, MovementIntent(100, motors.at, motors.at + 0.25, surge=1)
        )


def test_disarm_wins_over_mode_toggle():
    motors, logic = armed(profile_for("fine"))
    step(logic, disarm=True, profile_toggle=True)
    assert logic.mode == "fine"
    assert motors.status.transition.phase == "DISARMING"


def test_disarmed_selection_does_not_arm_or_change_expiry_contract():
    profile = profile_for("fine")
    motors = Motors(profile.runtime_control)
    logic = PilotLogic(motors, profile)
    step(logic)
    token = logic.token
    step(logic, profile_toggle=True)
    assert logic.mode == "cruise" and logic.token is token
    assert motors.status.transition.phase == "DISARMED"
    assert motors.status.commanded_axes == (0, 0, 0)
    assert motors.runtime.config.lifetime == 0.25
    assert motors.runtime.config.interval == 0.1


def test_switch_keeps_original_sample_timestamps_and_lifetime():
    motors, logic = armed(profile_for("fine"))
    step(logic, profile_toggle=True)
    motors.at += 0.02
    sample = InputSample(motors.at - 0.01, axes=(1, 0, 0))
    logic.step(sample, motors.at)
    assert motors.runtime.intent[1] == sample.at
    assert motors.runtime.intent[2] == sample.at + 0.25
    assert motors.status.commanded_axes == (400, 0, 0)
