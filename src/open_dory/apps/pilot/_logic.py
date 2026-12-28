"""Continuous controller policy, independent of SDL and protocol implementation."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Optional

from open_dory.exceptions import AuthorizationRequiredError
from open_dory.motors import ControlConfig, ControlToken, MovementIntent, PitchUpdate

# Application choices in surge/heave/yaw order, not SDK defaults or safe envelopes.
PROFILE_BOUNDS = {
    "acceptance": (60, 60, 40),
    "precision": (30, 30, 20),
    "normal": (200, 200, 100),
    "high": (400, 400, 200),
}


@dataclass(frozen=True)
class Profile:
    """Application shaping; no pulse, rest, campaign or frame-count restrictions."""

    control: ControlConfig = field(default_factory=ControlConfig)
    deadzones: tuple[float, float, float] = (0.15, 0.15, 0.15)
    gains: tuple[float, float, float] = (1.0, 1.0, 1.0)
    exponent: float = 1.0
    trigger_deadzone: float = 0.05
    pitch_rate: float = 0.4
    name: str = "acceptance"

    def __post_init__(self) -> None:
        for values, maximum in ((self.deadzones, 0.999999), (self.gains, 1.0)):
            if len(values) != 3 or any(
                isinstance(v, bool) or not math.isfinite(v) or not 0 <= v <= maximum
                for v in values
            ):
                raise ValueError("three finite deadzones [0,1) / gains [0,1] required")
        for value in (self.exponent, self.trigger_deadzone, self.pitch_rate):
            if isinstance(value, bool) or not math.isfinite(value):
                raise ValueError("shaping values must be finite")
        if not 1 <= self.exponent <= 4:
            raise ValueError("exponent must be in 1..4")
        if not 0 <= self.trigger_deadzone < 1 or not 0 < self.pitch_rate <= 2:
            raise ValueError("invalid trigger deadzone or pitch rate")


@dataclass(frozen=True)
class InputSample:
    """One monotonic poll; axes order surge/heave/yaw and triggers in [0,1]."""

    at: float
    axes: tuple[float, float, float] = (0, 0, 0)
    start: bool = False
    disarm: bool = False
    pitch_up: float = 0.0
    pitch_down: float = 0.0
    pitch_reset: bool = False
    led_toggle: bool = False
    focused: bool = True
    connected: bool = True
    interrupted: bool = False
    quit: bool = False


def condition(value: float, deadzone: float, exponent: float = 1.0) -> float:
    """Apply a continuous deadzone and optional signed-power input response."""
    if isinstance(value, bool) or not math.isfinite(value) or abs(value) > 1:
        raise ValueError("invalid normalized input")
    if abs(value) <= deadzone:
        return 0.0
    return math.copysign(((abs(value) - deadzone) / (1 - deadzone)) ** exponent, value)


class PilotLogic:
    """Fresh manual producer; normal release does not require repeated enable."""

    def __init__(self, motors: Any, profile: Profile) -> None:
        self.motors = motors
        self.profile = profile
        self.token: Optional[ControlToken] = None
        self.previous = InputSample(0, focused=False)
        self.number = 0
        self.last_at: Optional[float] = None
        self.recovery = True
        self.reset_held = False
        self.intent = (0.0, 0.0, 0.0)
        self.reason = "Center controls before arming"

    def cancel(self, reason: str) -> None:
        """Cancel movement after actual input/focus loss, preserving pitch/light."""
        if not self.recovery and self.token is not None:
            self.motors.cancel_movement(self.token)
        self.recovery = True
        self.intent = (0.0, 0.0, 0.0)
        self.reason = reason

    def disarm(self) -> None:
        """Explicit priority disarm, independent of display freshness."""
        self.motors.disarm()
        self.intent = (0.0, 0.0, 0.0)
        self.recovery = True
        self.reason = "Disarm requested; waiting for vehicle state"

    def step(self, sample: InputSample, now: float) -> None:
        """Service current values; never renew cached movement or trigger samples."""
        old, self.previous = self.previous, sample
        gap = 0.0 if self.last_at is None else sample.at - self.last_at
        self.last_at = sample.at
        state = self.motors.status
        phase = state.transition.phase
        if state.revoked or not state.fresh:
            self.cancel("Session/state stale; physical state unknown")
            return
        if sample.disarm:
            if not old.disarm or phase not in ("DISARMING", "DISARMED"):
                self.disarm()
            return
        if sample.start and not old.start and phase in ("ARMED", "ARMING", "UNCERTAIN"):
            self.disarm()
            return
        if not (
            sample.connected
            and sample.focused
            and not sample.interrupted
            and 0 <= now - sample.at < self.profile.control.lifetime
            and 0 <= gap < self.profile.control.lifetime
        ):
            self.cancel("Input/focus/controller lost: center controls to recover")
            return
        try:
            if len(sample.axes) != 3:
                raise ValueError("three movement axes required")
            axes = tuple(
                condition(v, d, self.profile.exponent) * g
                for v, d, g in zip(
                    sample.axes,
                    self.profile.deadzones,
                    self.profile.gains,
                    strict=False,
                )
            )
            for trigger in (sample.pitch_up, sample.pitch_down):
                if (
                    isinstance(trigger, bool)
                    or not math.isfinite(trigger)
                    or not 0 <= trigger <= 1
                ):
                    raise ValueError("invalid trigger")
            up = condition(sample.pitch_up, self.profile.trigger_deadzone)
            down = condition(sample.pitch_down, self.profile.trigger_deadzone)
        except (TypeError, ValueError):
            self.cancel("Invalid controller input")
            return
        if self.token is None:
            self.token = self.motors.acquire_authority("manual-pilot")
        token = self.token
        if sample.led_toggle and not old.led_toggle:
            try:
                self.motors.request_led(not state.commanded_led)
            except AuthorizationRequiredError:
                # An unavailable accessory must not interrupt active propulsion.
                # Authorization is always visible in the status display.
                pass
        neutral = not any(axes) and up == down == 0
        if phase not in ("ARMED", "DISARMED"):
            self.reason = "Transition pending; B/Escape disarms"
            return
        if phase == "DISARMED" and not neutral:
            self.reason = "Disarmed: center controls before Start"
            return
        if sample.pitch_reset and not old.pitch_reset:
            self.number += 1
            self.motors.reset_pitch(
                token,
                PitchUpdate(
                    self.number, sample.at, sample.at + self.profile.control.lifetime
                ),
            )
            self.reset_held = True
        if up == down == 0:
            self.reset_held = False
        if self.recovery or state.movement_inhibited:
            if not neutral:
                self.reason = "Center sticks and release triggers to recover"
                return
            self.recovery = False
        self.number += 1
        surge, heave, yaw = axes
        self.motors.submit(
            token,
            MovementIntent(
                self.number,
                sample.at,
                sample.at + self.profile.control.lifetime,
                surge=surge,
                yaw=yaw,
                heave=heave,
            ),
        )
        self.intent = axes  # type: ignore[assignment]
        if sample.start and not old.start and phase == "DISARMED":
            if neutral and old.focused and old.connected:
                self.motors.arm()
                self.recovery = True
                self.reason = "Arming: waiting for ACK and observed state"
            return
        if phase == "ARMED" and up != down and not self.reset_held:
            self.number += 1
            increment = (up - down) * self.profile.pitch_rate * min(gap, 0.05)
            self.motors.adjust_pitch(
                token,
                PitchUpdate(
                    self.number,
                    sample.at,
                    sample.at + self.profile.control.lifetime,
                    increment,
                ),
            )
        self.reason = (
            "Pilot continuously; B/Escape disarms"
            if phase == "ARMED"
            else (
                "Center controls; Start arms (retained pitch shown below)"
                if phase == "DISARMED"
                else "Transition pending; B/Escape disarms"
            )
        )
