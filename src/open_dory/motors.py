"""Public, controller-independent movement and retained RC-state contracts.

Normalized values describe commands, not measured speed or attitude. Only the
client session worker writes frames. Local cancellation is not physical stopping.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

from open_dory.exceptions import SessionStateError

if TYPE_CHECKING:
    from open_dory._motor_public import ContinuousRuntime
    from open_dory.client import DoryClient


def _finite(value: float, name: str) -> None:
    if isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"{name} must be finite")


@dataclass(frozen=True)
class AxisConfig:
    """Independent negative/positive RC bounds and normalized command gain."""

    negative: int = 60
    positive: int = 60
    gain: float = 1.0

    def __post_init__(self) -> None:
        for value in (self.negative, self.positive):
            if type(value) is not int or not 1 <= value <= 400:
                raise ValueError("axis bounds must be integers in 1..400")
        _finite(self.gain, "gain")
        if not 0 <= self.gain <= 1:
            raise ValueError("gain must be in 0..1")

    def scale(self, value: float) -> int:
        """Convert a normalized value to a bounded signed RC offset."""
        _finite(value, "axis")
        if abs(value) > 1:
            raise ValueError("axis must be in -1..1")
        return round(
            value * self.gain * (self.positive if value >= 0 else self.negative)
        )


MIN_DISARM_CONFIRM_HEARTBEATS = 3
MIN_DISARM_CONFIRM_SECONDS = 1.0


@dataclass(frozen=True)
class ControlConfig:
    """Continuous local policy with bounded movement command defaults.

    Pitch bounds are provisional, not independently hardware validated. There
    are no pulse, rest, campaign or frame-count limits in public control.
    Disarm confirmation minimums (3 distinct fresh consistent disarmed
    heartbeats and >= 1.0 s observation window post-ACK) are provisional
    conservative criteria and cannot be weakened.
    """

    surge: AxisConfig = field(default_factory=AxisConfig)
    yaw: AxisConfig = field(default_factory=lambda: AxisConfig(40, 40))
    heave: AxisConfig = field(default_factory=AxisConfig)
    lifetime: float = 0.25
    interval: float = 0.1
    transition_timeout: float = 2.0
    pitch_delta: int = 100
    pitch_polarity: int = 1
    disarm_confirm_heartbeats: int = MIN_DISARM_CONFIRM_HEARTBEATS
    disarm_confirm_seconds: float = MIN_DISARM_CONFIRM_SECONDS

    def __post_init__(self) -> None:
        for axis in (self.surge, self.yaw, self.heave):
            if not isinstance(axis, AxisConfig):
                raise ValueError("AxisConfig required")
        if max(self.yaw.negative, self.yaw.positive) > 200:
            raise ValueError("yaw bounds exceed captured +/-200 envelope")
        for name in ("lifetime", "interval", "transition_timeout"):
            _finite(getattr(self, name), name)
        if not 0.02 <= self.interval <= self.lifetime <= 0.25:
            raise ValueError("0.02 <= interval <= lifetime <= 0.25 required")
        if self.transition_timeout <= 0:
            raise ValueError("transition timeout must be positive")
        if type(self.pitch_delta) is not int or not 1 <= self.pitch_delta <= 230:
            raise ValueError("pitch delta must be in 1..230 (captured envelope)")
        if type(self.pitch_polarity) is not int or self.pitch_polarity not in (-1, 1):
            raise ValueError(
                "pitch polarity must be -1 or 1; physical sign provisional"
            )
        if (
            type(self.disarm_confirm_heartbeats) is not int
            or self.disarm_confirm_heartbeats < MIN_DISARM_CONFIRM_HEARTBEATS
        ):
            raise ValueError(
                f"disarm_confirm_heartbeats must be an integer >= {MIN_DISARM_CONFIRM_HEARTBEATS}"
            )
        _finite(self.disarm_confirm_seconds, "disarm_confirm_seconds")
        if self.disarm_confirm_seconds < MIN_DISARM_CONFIRM_SECONDS:
            raise ValueError(
                f"disarm_confirm_seconds must be >= {MIN_DISARM_CONFIRM_SECONDS}"
            )


@dataclass(frozen=True)
class MovementIntent:
    """One original monotonic input sample; increasing sequence per authority."""

    sequence: int
    created_at: float
    expires_at: float
    surge: float = 0.0
    yaw: float = 0.0
    heave: float = 0.0


@dataclass(frozen=True)
class PitchUpdate:
    """Fresh, sequenced pitch operation; value is normalized offset or increment."""

    sequence: int
    created_at: float
    expires_at: float
    value: float = 0.0


@dataclass(frozen=True)
class ControlToken:
    """Opaque client-bound authority capability; obtain it from MotorControl."""

    producer: str
    generation: int
    _identity: object = field(repr=False)


@dataclass(frozen=True)
class TransitionStatus:
    """Separate request, acknowledgement and observed-state completion."""

    identifier: int
    requested: Optional[str]
    phase: str
    acknowledgement: Optional[int]
    association_uncertain: bool
    disarm_outcome: Optional[str] = None
    disarm_confirm_count: int = 0
    disarm_confirm_required: int = MIN_DISARM_CONFIRM_HEARTBEATS


@dataclass(frozen=True)
class CancellationResult:
    """Local invalidation boundary; an in-flight datagram cannot be recalled."""

    in_flight: bool


@dataclass(frozen=True)
class MotorStatus:
    """Immutable local/protocol status; pitch and LED are commanded, not sensed."""

    simulated: bool
    transition: TransitionStatus
    observed_armed: Optional[bool]
    observed_at: float
    observed_age: float
    fresh: bool
    owner: Optional[str]
    authority_generation: int
    movement_inhibited: bool
    revoked: bool
    reason: Optional[str]
    intent_expires_at: Optional[float]
    commanded_axes: tuple[int, int, int]
    last_transmitted_axes: tuple[int, int, int]
    commanded_pitch: float
    pitch_channels: tuple[int, int]
    commanded_led: bool
    rc_count: int
    in_flight: bool
    last_send_at: Optional[float]
    max_rc_gap: float
    armed_inhibited: bool = False


class MotorControl:
    """Additive public facade owned by DoryClient; construction performs no I/O."""

    def __init__(self, client: DoryClient) -> None:
        self._client = client
        self._runtime: Optional[ContinuousRuntime] = None

    def start(
        self,
        config: Optional[ControlConfig] = None,
        *,
        authorize_propulsion: bool = False,
        allow_armed_attach: bool = False,
    ) -> None:
        """Select continuous control explicitly, without arming the vehicle.

        ``allow_armed_attach=True`` is strictly unavailable on physical UDP
        sessions and exists only for offline memory-transport validation of
        armed-inhibited attachment and explicit manual disarm.
        """
        if config is not None and not isinstance(config, ControlConfig):
            raise ValueError("ControlConfig required")
        self._client._start_public_motor(
            config or ControlConfig(),
            authorize_propulsion,
            allow_armed_attach=allow_armed_attach,
        )

    def _get(self, *, healthy: bool = True) -> ContinuousRuntime:
        if self._runtime is None:
            raise SessionStateError("call motors.start first")
        if healthy:
            with self._client._condition:
                if (
                    self._runtime.armed_inhibited
                    and self._client._initialization == "ARMED_INHIBITED"
                ):
                    self._client._ready()
                else:
                    self._client._require_initialized()
        return self._runtime

    @property
    def status(self) -> MotorStatus:
        """Read retained pitch even while disarmed, failed or closed."""
        return self._get(healthy=False).public_status(
            self._client._simulated,
            self._client._freshness,
            self._client.status.state == "CONNECTED",
        )

    def arm(self) -> int:
        """Request arm after a fresh neutral intent; never infer a toggle locally."""
        return self._get().request_transition(True)

    def disarm(self) -> int:
        """Cancel movement and explicitly request disarm; do not retry pending work."""
        return self._get().request_transition(False)

    def acquire_authority(self, producer: str) -> ControlToken:
        """Acquire unowned authority; existing producers must explicitly hand off."""
        return self._get().acquire(producer)

    def transfer_authority(self, token: ControlToken, producer: str) -> ControlToken:
        """Invalidate the old producer and all outstanding movement atomically."""
        return self._get().transfer(token, producer)

    def preempt_authority(self, producer: str) -> ControlToken:
        """Explicit supervisor/manual override; never automatically restore old owner."""
        return self._get().acquire(producer, preempt=True)

    def release_authority(self, token: ControlToken) -> None:
        """Invalidate this producer and cancel movement, preserving pitch and light."""
        self._get().release(token)

    def submit(self, token: ControlToken, intent: MovementIntent) -> None:
        """Replace movement using the original sample timestamp, never a cached renewal."""
        self._get().submit_public(token, intent)

    def set_pitch(self, token: ControlToken, update: PitchUpdate) -> None:
        """Set retained normalized pitch; this is not a measured attitude angle."""
        self._get().update_pitch(token, update, relative=False)

    def adjust_pitch(self, token: ControlToken, update: PitchUpdate) -> None:
        """Apply one fresh relative normalized increment, with saturation at bounds."""
        self._get().update_pitch(token, update, relative=True)

    def reset_pitch(self, token: ControlToken, update: PitchUpdate) -> None:
        """Explicitly center pitch; updates must carry value zero."""
        if update.value != 0:
            raise ValueError("reset requires zero value")
        self.set_pitch(token, update)

    def cancel_movement(self, token: ControlToken) -> CancellationResult:
        """Cancel momentary movement only; old producers cannot cancel a new owner."""
        return self._get().cancel_public(token)

    def request_led(self, enabled: bool) -> None:
        """Nonblocking retained on/off, armed or disarmed, with LED authorization.

        Does not change pitch, authority, or movement timestamps. The next shared
        RC frame carries the state; no physical acknowledgement is available.
        """
        runtime = self._get()
        with self._client._condition:
            if not self._client._led_authorized:
                from open_dory.exceptions import AuthorizationRequiredError

                raise AuthorizationRequiredError("initialize with authorize_led=True")
        runtime.request_led(enabled)
