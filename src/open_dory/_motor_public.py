"""Continuous specialization of the hardware-tested motor transition scheduler."""

from __future__ import annotations

import logging
import math
from collections import deque
from typing import Any, Optional

from open_dory._motor import MotorPolicy, MotorRuntime, motor_frame
from open_dory.exceptions import SessionStateError
from open_dory.mavlink.requests import encoder
from open_dory.motors import (
    CancellationResult,
    ControlConfig,
    ControlToken,
    MotorStatus,
    MovementIntent,
    PitchUpdate,
    TransitionStatus,
)


class ContinuousRuntime(MotorRuntime):
    """Reuse transitions/cancellation/send reservation; omit diagnostic run caps.

    Authority lifetime is independent of movement cancellation. Fresh neutral is
    required after expiration/loss/handoff, but not after ordinary stick release.
    """

    def __init__(
        self,
        config: ControlConfig,
        *,
        authorize: bool,
        armed_inhibited: bool = False,
    ) -> None:
        super().__init__(
            MotorPolicy(
                interval=config.interval,
                lifetime=config.lifetime,
                transition_timeout=config.transition_timeout,
                disarm_confirm_heartbeats=config.disarm_confirm_heartbeats,
                disarm_confirm_seconds=config.disarm_confirm_seconds,
            ),
            authorize=authorize,
            armed_inhibited=armed_inhibited,
        )
        self.config = config
        self.deadline = math.inf
        self.continuous = True
        # Public tick overrides the count cap without changing historical policy.
        self.events = deque(maxlen=128)  # type: ignore[assignment]
        self.owner = ""
        self.token: Optional[ControlToken] = None
        self.authority_generation = 0
        self.pitch = 0.0
        self.led = False
        self.pitch_sequence = -1
        self.movement_sequence = -1
        self.neutral_at: Optional[float] = None
        self.transition_id = 0
        self.last_send_at: Optional[float] = None
        self.max_rc_gap = 0.0
        self.log = logging.getLogger("open_dory.motors")

    def _event(self, kind: str, **detail: Any) -> None:
        event = dict(at=self.clock(), kind=kind, **detail)
        self.events.append(event)
        logging.getLogger("open_dory.motors").debug("control event=%s", event)

    def _invalidate(self) -> None:
        super()._invalidate()
        self.neutral_at = None

    def _check_token(self, token: ControlToken) -> None:
        if (
            self.revoked
            or not isinstance(token, ControlToken)
            or token is not self.token
        ):
            raise SessionStateError("authority revoked, transferred or not owned")

    def _fresh_update(self, sequence: int, created: float, expires: float) -> None:
        if type(sequence) is not int or sequence < 0:
            raise ValueError("sequence must be a nonnegative integer")
        if any(isinstance(v, bool) or not math.isfinite(v) for v in (created, expires)):
            raise ValueError("timestamps must be finite")
        if not created <= self.clock() < expires <= created + self.config.lifetime:
            raise ValueError("stale, future or overlong command")

    def acquire(self, producer: str, *, preempt: bool = False) -> ControlToken:
        """Acquire or deliberately preempt exclusive authority."""
        if not isinstance(producer, str) or not producer.strip():
            raise ValueError("producer must be a nonempty string")
        with self.lock:
            if self.armed_inhibited:
                raise SessionStateError(
                    "armed-inhibited attachment permits explicit disarm only"
                )
            if self.revoked or (self.token is not None and not preempt):
                raise SessionStateError("authority unavailable")
            self.cancel()
            self.authority_generation += 1
            self.owner = producer
            self.token = ControlToken(producer, self.authority_generation, object())
            self.pitch_sequence = self.movement_sequence = -1
            return self.token

    def transfer(self, token: ControlToken, producer: str) -> ControlToken:
        """Transfer with atomic old-token invalidation."""
        with self.lock:
            self._check_token(token)
            return self.acquire(producer, preempt=True)

    def release(self, token: ControlToken) -> None:
        """Release without resetting retained fields."""
        with self.lock:
            self._check_token(token)
            self.cancel()
            self.token = None
            self.owner = ""
            self.authority_generation += 1

    def cancel_public(self, token: ControlToken) -> CancellationResult:
        """Cancel only this authority's movement."""
        with self.lock:
            self._check_token(token)
            return CancellationResult(self.cancel())

    def request_transition(self, armed: bool) -> int:
        """Explicit cycles with neutral-before-arm and no redundant disarmed TX."""
        with self.lock:
            if not armed:
                if self.revoked or self.clock() >= self.deadline:
                    raise SessionStateError("motor run revoked/expired")
                if self.pending == "disarm":
                    return self.transition_id
                if self._observed_fresh() and self.observed is False:
                    if self.phase == "DISARMED":
                        self.cancel()
                        self.disarm_outcome = "already_observed_disarmed"
                        self._event(
                            "disarm_withheld",
                            reason="already_observed_disarmed",
                        )
                        return self.transition_id
                    if self.phase == "ARMING" and self.command_due == "arm":
                        self.transition(False)
                        self.transition_id += 1
                        return self.transition_id
            if armed:
                if self.armed_inhibited:
                    raise SessionStateError(
                        "arm disabled on armed-inhibited attachment; explicit disarm only"
                    )
                if (
                    self.token is None
                    or self.neutral_at is None
                    or self.clock() - self.neutral_at >= self.config.lifetime
                    or self.association_uncertain
                ):
                    raise SessionStateError(
                        "fresh neutral intent and certain state required"
                    )
                self.arm_attempted = False
            self.transition(armed)
            self.transition_id += 1
            return self.transition_id

    def submit_public(self, token: ControlToken, intent: MovementIntent) -> None:
        """Retain original timestamps and independently scale simultaneous axes."""
        if not isinstance(intent, MovementIntent):
            raise ValueError("MovementIntent required")
        axes = (
            self.config.surge.scale(intent.surge),
            self.config.heave.scale(intent.heave),
            self.config.yaw.scale(intent.yaw),
        )
        neutral = not any((intent.surge, intent.yaw, intent.heave))
        with self.lock:
            if self.armed_inhibited:
                raise SessionStateError(
                    "armed-inhibited attachment permits explicit disarm only"
                )
            self._check_token(token)
            self._fresh_update(intent.sequence, intent.created_at, intent.expires_at)
            # A producer can race the scheduler's expiry tick. A fresh nonneutral
            # submission must not silently revive an already expired stream.
            if self.intent is not None and self.intent[2] <= self.clock():
                self._invalidate()
                self.center_due = True
                self.next_rc = self.clock()
                self._event("intent_expired")
            if intent.sequence <= self.movement_sequence:
                raise ValueError("movement sequence must increase")
            if not neutral:
                self.neutral_at = None
            if not neutral and (
                self.phase != "ARMED" or self.inhibited or self.association_uncertain
            ):
                raise SessionStateError(
                    "movement requires confirmed arm and neutral recovery"
                )
            self.movement_sequence = intent.sequence
            if neutral:
                self.neutral_at = intent.created_at
                if self.phase == "ARMED" and not self.association_uncertain:
                    self.inhibited = False
            if self.phase == "ARMED" and not self.inhibited:
                self.intent = (
                    self.generation,
                    intent.created_at,
                    intent.expires_at,
                    axes,
                )
            else:
                self.intent = None

    def update_pitch(
        self, token: ControlToken, update: PitchUpdate, *, relative: bool
    ) -> None:
        """Apply fresh retained pitch, separately from movement expiration."""
        if not isinstance(update, PitchUpdate):
            raise ValueError("PitchUpdate required")
        if isinstance(update.value, bool) or not math.isfinite(update.value):
            raise ValueError("pitch must be finite")
        if abs(update.value) > 1:
            raise ValueError("pitch must be normalized")
        with self.lock:
            if self.armed_inhibited:
                raise SessionStateError(
                    "armed-inhibited attachment permits explicit disarm only"
                )
            self._check_token(token)
            self._fresh_update(update.sequence, update.created_at, update.expires_at)
            if self.intent is not None and self.intent[2] <= self.clock():
                self._invalidate()
                self.center_due = True
                self.next_rc = self.clock()
            if update.sequence <= self.pitch_sequence:
                raise ValueError("pitch sequence must increase")
            if self.phase != "ARMED" and update.value != 0:
                raise SessionStateError(
                    "nonzero pitch adjustment requires confirmed arm"
                )
            if self.association_uncertain or self.inhibited and update.value != 0:
                raise SessionStateError("pitch adjustment inhibited")
            self.pitch_sequence = update.sequence
            self.pitch = max(
                -1.0, min(1.0, self.pitch + update.value if relative else update.value)
            )
            self._event("pitch", commanded=self.pitch)

    def request_led(self, enabled: bool) -> None:
        """Retain illumination without touching intent/authority/pitch."""
        if type(enabled) is not bool:
            raise ValueError("LED state must be bool")
        with self.lock:
            if self.armed_inhibited:
                raise SessionStateError(
                    "armed-inhibited attachment permits explicit disarm only"
                )
            if self.revoked:
                raise SessionStateError("control revoked")
            self.led = enabled
            self._event("led", commanded=enabled)

    def pitch_channels(self) -> tuple[int, int]:
        """Compose the packet-observed positive-slope iPhone pitch pair."""
        channel = 1500 + round(
            self.pitch * self.config.pitch_delta * self.config.pitch_polarity
        )
        return channel, (channel + 1500) // 2

    def encode(self, kind: str, sequence: int, axes: tuple[int, int, int]) -> bytes:
        """Compose final shared state; only called by the existing session writer."""
        if kind != "rc":
            return motor_frame(kind, sequence, axes)
        with self.lock:
            surge, heave, yaw = axes
            p2, p8 = self.pitch_channels()
            mav = encoder(sequence=sequence)
            message = mav.rc_channels_override_encode(
                1,
                0,
                1500 + heave,
                p2,
                1500 + surge,
                1500 + yaw,
                1500,
                41 if self.led else 1,
                0,
                p8,
            )
            return bytes(message.pack(mav))

    def prepare_send(
        self, kind: str, sequence: int, axes: tuple[int, int, int]
    ) -> tuple[bytes, tuple[int, int, int]]:
        """Atomically validate reservation and compose all channel state before I/O."""
        with self.lock:
            actual = self.validate_send(kind, axes)
            return self.encode(kind, sequence, actual), actual

    def tick(self, send: Any) -> None:
        """Reuse reservation/final validation with no diagnostic frame cap."""
        previous = self.rc_count
        super().tick(send)
        with self.lock:
            if self.rc_count != previous:
                now = self.clock()
                if self.last_send_at is not None:
                    self.max_rc_gap = max(self.max_rc_gap, now - self.last_send_at)
                self.last_send_at = now

    def public_status(
        self, simulated: bool, freshness: float, connected: bool
    ) -> MotorStatus:
        """Read status without copying the event history on every input cycle."""
        with self.lock:
            age = max(0.0, self.clock() - self.observed_at)
            return MotorStatus(
                simulated,
                TransitionStatus(
                    self.transition_id,
                    self.pending,
                    self.phase,
                    self.ack,
                    self.association_uncertain,
                    self.disarm_outcome,
                    self.disarm_confirm_count,
                    self.policy.disarm_confirm_heartbeats,
                ),
                self.observed,
                self.observed_at,
                age,
                connected and not self.revoked and age <= freshness,
                self.owner or None,
                self.authority_generation,
                self.inhibited,
                self.revoked,
                self.reason,
                self.intent[2] if self.intent is not None else None,
                self.intent[3] if self.intent is not None else (0, 0, 0),
                self.last_axes,
                self.pitch,
                self.pitch_channels(),
                self.led,
                self.rc_count,
                self.in_flight,
                self.last_send_at,
                self.max_rc_gap,
                self.armed_inhibited,
            )
