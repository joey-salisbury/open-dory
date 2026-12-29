"""Private experimental motor policy; no physics or hardware-stop guarantees.

Evidence: docs/protocol/stage8c-results.md, sections 3–4. Timing and bounds are
provisional software policies. Only the session worker may call ``tick``.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from open_dory.exceptions import AuthorizationRequiredError, SessionStateError
from open_dory.mavlink.requests import encoder


def positive(value: float, name: str) -> float:
    """Validate a finite positive software budget."""
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")
    return value


@dataclass(frozen=True)
class MotorPolicy:
    """Explicit local bounds, not experimentally validated safe envelopes."""

    duration: float = 15.0
    interval: float = 0.1
    lifetime: float = 0.25
    delta: int = 40
    frame_limit: int = 200
    transition_timeout: float = 2.0

    def __post_init__(self) -> None:
        for name in ("duration", "interval", "lifetime", "transition_timeout"):
            positive(getattr(self, name), name)
        if not self.interval <= self.lifetime <= 0.25:
            raise ValueError("interval <= lifetime <= 0.25 required")
        if type(self.delta) is not int or not 1 <= self.delta <= 200:
            raise ValueError("delta must be an integer in 1..200")
        if type(self.frame_limit) is not int or self.frame_limit < 1:
            raise ValueError("frame_limit must be a positive integer")


def motor_frame(kind: str, sequence: int, axes: tuple[int, int, int]) -> bytes:
    """Encode narrow arm/disarm or bounded directional RC, never generic commands."""
    mav = encoder(sequence=sequence)
    if kind in ("arm", "disarm"):
        message = mav.command_long_encode(
            1, 0, 400, 0, int(kind == "arm"), 0, 0, 0, 0, 0, 0
        )
    elif kind == "rc":
        if len(axes) != 3 or any(type(v) is not int or abs(v) > 200 for v in axes):
            raise ValueError("private motor RC deltas must be integers in -200..200")
        surge, heave, yaw = axes
        message = mav.rc_channels_override_encode(
            1,
            0,
            1500 + heave,
            1500,
            1500 + surge,
            1500 + yaw,
            1500,
            1,
            0,
            1500,
        )
    else:
        raise ValueError("unsupported private motor frame")
    return bytes(message.pack(mav))


class MotorRuntime:
    """Single latest intent and owner; cancellation never waits for transport I/O.

    A reserved send is in flight and cannot be recalled. ``cancel`` invalidates
    unreserved work immediately and reports that boundary. No user callbacks run
    on the session worker; ``send`` is a private bounded transport adapter.
    """

    def __init__(
        self,
        policy: MotorPolicy,
        *,
        authorize: bool,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if authorize is not True:
            raise AuthorizationRequiredError(
                "explicit propulsion authorization required"
            )
        self.policy = policy
        self.clock = clock
        self.lock = threading.RLock()
        self.started = clock()
        self.deadline = self.started + policy.duration
        self.generation = 1
        self.owner = "diagnostic"
        self.intent: Optional[tuple[int, float, float, tuple[int, int, int]]] = None
        self.last_number = -1
        self.inhibited = True
        self.revoked = False
        self.reason: Optional[str] = None
        self.phase = "DISARMED"
        self.observed: Optional[bool] = False
        self.observed_at = self.started
        self.freshness: Optional[float] = None
        self.pending: Optional[str] = None
        self.sent_at: Optional[float] = None
        self.ack: Optional[int] = None
        self.disarm_outcome: Optional[str] = None
        self.association_uncertain = False
        self.arm_attempted = False
        self.command_due: Optional[str] = None
        self.center_due = False
        self.next_rc = self.started
        self.next_heartbeat = self.started
        self.rc_count = 0
        self.last_axes = (0, 0, 0)
        self.in_flight = False
        self.events: list[dict[str, Any]] = []
        self.continuous = False

    def _observed_fresh(self) -> bool:
        if self.observed is None:
            return False
        if self.freshness is None:
            return True
        age = self.clock() - self.observed_at
        return 0.0 <= age <= self.freshness

    def _event(self, kind: str, **detail: Any) -> None:
        self.events.append(dict(at=self.clock(), kind=kind, **detail))

    def snapshot(self) -> dict[str, Any]:
        """Return separate local, protocol and unknown physical outcomes."""
        with self.lock:
            return dict(
                phase=self.phase,
                observed_armed=self.observed,
                observed_at=self.observed_at,
                command_acceptance=self.ack,
                disarm_outcome=self.disarm_outcome,
                association_uncertain=self.association_uncertain,
                movement_inhibited=self.inhibited,
                revoked=self.revoked,
                reason=self.reason,
                generation=self.generation,
                owner=self.owner,
                last_transmitted_axes=self.last_axes,
                rc_count=self.rc_count,
                in_flight=self.in_flight,
                physical_outcome="unavailable",
                events=[dict(event) for event in self.events],
            )

    def transition(self, armed: bool) -> None:
        """Explicit operator request; never send disarm unless observed armed."""
        if type(armed) is not bool:
            raise ValueError("armed must be bool")
        with self.lock:
            if self.revoked or self.clock() >= self.deadline:
                raise SessionStateError("motor run revoked/expired")
            if armed and (
                self.arm_attempted
                or self.phase != "DISARMED"
                or self.observed is not False
            ):
                raise SessionStateError("arm requires confirmed disarmed state")
            if armed:
                self.arm_attempted = True
                self.disarm_outcome = None
            else:
                if self.pending == "disarm":
                    raise SessionStateError(
                        "disarm already pending; no automatic retry"
                    )
                if not self._observed_fresh():
                    self._invalidate()
                    self.pending = None
                    self.command_due = None
                    self.center_due = True
                    self.phase = "UNCERTAIN"
                    self.association_uncertain = True
                    self.disarm_outcome = "refused_unknown_or_stale"
                    self._event(
                        "disarm_refused",
                        reason="observed_state_unknown_or_stale",
                    )
                    raise SessionStateError(
                        "disarm refused: observed vehicle arm state unknown or stale; "
                        "physical state unknown"
                    )
                if self.observed is False:
                    if self.phase == "DISARMED":
                        self._invalidate()
                        self.command_due = None
                        self.center_due = True
                        self.disarm_outcome = "already_observed_disarmed"
                        self._event(
                            "disarm_withheld",
                            reason="already_observed_disarmed",
                        )
                        return
                    if self.phase == "ARMING" and self.command_due == "arm":
                        self._invalidate()
                        self.pending = None
                        self.command_due = None
                        self.center_due = True
                        self.phase = "DISARMED"
                        self.disarm_outcome = "cancelled_unsent_arm"
                        self._event(
                            "disarm_withheld",
                            reason="cancelled_unsent_arm",
                        )
                        return
                    self._invalidate()
                    self.pending = None
                    self.command_due = None
                    self.center_due = True
                    self.phase = "UNCERTAIN"
                    self.association_uncertain = True
                    self.disarm_outcome = "refused_observed_disarmed_uncertain"
                    self._event(
                        "disarm_withheld",
                        reason="observed_disarmed_in_uncertain_state",
                    )
                    raise SessionStateError(
                        "disarm withheld: vehicle reports disarmed in uncertain "
                        "state; physical state unknown"
                    )
                if self.pending is not None or self.phase == "UNCERTAIN":
                    self.association_uncertain = True
                self.disarm_outcome = "pending"
            self._invalidate()
            self.pending = "arm" if armed else "disarm"
            self.command_due = self.pending
            self.center_due = True
            self.sent_at = None
            self.ack = None
            self.phase = "ARMING" if armed else "DISARMING"
            self.next_rc = self.clock()
            self._event("request", action=self.pending)

    def _invalidate(self) -> None:
        self.intent = None
        self.inhibited = True
        self.generation += 1
        self.last_number = -1

    def cancel(self) -> bool:
        """Invalidate motion immediately; return whether a send was in flight."""
        with self.lock:
            self._invalidate()
            self.center_due = True
            if self.pending == "arm":
                self.command_due = None
                self.phase = "UNCERTAIN"
                self.association_uncertain = True
            self.next_rc = self.clock()
            self._event("cancel", in_flight=self.in_flight)
            return self.in_flight

    def handoff(self, owner: str) -> int:
        """Cancel old authority and return a fresh local owner generation."""
        if not owner or not isinstance(owner, str):
            raise ValueError("owner must be a nonempty string")
        with self.lock:
            if self.revoked:
                raise SessionStateError("motor run revoked")
            self.cancel()
            self.owner = owner
            return self.generation

    def enable(self) -> int:
        """Deliberately acknowledge centered restart; never arm automatically."""
        with self.lock:
            if (
                self.revoked
                or self.phase != "ARMED"
                or self.observed is not True
                or self.association_uncertain
                or self.clock() >= self.deadline
                or self.center_due
                or self.in_flight
            ):
                raise SessionStateError("confirmed armed state required")
            self._invalidate()
            self.inhibited = False
            return self.generation

    def submit(
        self,
        generation: int,
        number: int,
        created: float,
        expires: float,
        *,
        surge: float = 0,
        heave: float = 0,
        yaw: float = 0,
    ) -> None:
        """Replace the latest intent without renewing its original timestamps."""
        values = (surge, heave, yaw, created, expires)
        if any(isinstance(v, bool) or not math.isfinite(v) for v in values):
            raise ValueError("intent values must be finite numbers")
        if any(abs(v) > 1 for v in (surge, heave, yaw)):
            raise ValueError("axes must be in -1..1")
        with self.lock:
            now = self.clock()
            if not created <= now < expires <= created + self.policy.lifetime:
                raise ValueError("intent stale, future-dated or overlong")
            if (
                self.revoked
                or self.inhibited
                or self.phase != "ARMED"
                or generation != self.generation
                or now >= self.deadline
            ):
                raise SessionStateError("movement not authorized")
            if type(number) is not int or number <= self.last_number:
                raise ValueError("submission number must increase")
            self.last_number = number
            axes = tuple(round(v * self.policy.delta) for v in (surge, heave, yaw))
            self.intent = (generation, created, expires, axes)  # type: ignore[assignment]

    def revoke(self, reason: str) -> None:
        """Permanently terminate this run without cleanup actuation."""
        with self.lock:
            if not self.revoked:
                if self.pending == "disarm":
                    self.disarm_outcome = "unconfirmed_revoked"
                self._invalidate()
                self.revoked = True
                self.reason = reason
                self.observed = None
                self.command_due = None
                self._event("revoke", reason=reason)

    def validate_send(
        self, kind: str, axes: tuple[int, int, int]
    ) -> tuple[int, int, int]:
        """Final pre-I/O expiry/cancellation check; no lock spans transport I/O."""
        with self.lock:
            now = self.clock()
            if self.revoked or now >= self.deadline:
                raise SessionStateError("motor send revoked/expired")
            if kind == "rc" and axes != (0, 0, 0):
                if (
                    self.inhibited
                    or self.intent is None
                    or self.phase != "ARMED"
                    or self.intent[0] != self.generation
                    or self.intent[2] <= now
                    or self.intent[3] != axes
                ):
                    self._event("reservation_centered", reason="stale/cancelled intent")
                    return (0, 0, 0)
            if kind == "arm" and (self.pending != "arm" or self.phase != "ARMING"):
                raise SessionStateError("arm reservation cancelled")
            if kind == "disarm" and (
                self.pending != "disarm"
                or self.phase != "DISARMING"
                or self.observed is not True
                or not self._observed_fresh()
            ):
                raise SessionStateError(
                    "disarm send refused: vehicle is not freshly observed armed"
                )
            return axes

    def observe(self, name: str, fields: dict[str, Any], at: float) -> None:
        """Consume expected-peer parser results independently of public queues."""
        with self.lock:
            if self.revoked:
                return
            if name == "HEARTBEAT":
                armed = bool(fields["base_mode"] & 128)
                self.observed, self.observed_at = armed, at
                if armed and self.phase == "DISARMED":
                    self.revoke("unexpected arming")
                if not armed and self.phase == "ARMED":
                    self.revoke("unexpected disarming")
            if (
                name == "COMMAND_ACK"
                and self.pending is not None
                and fields.get("command") == 400
                and self.sent_at is not None
                and at >= self.sent_at
                and fields.get("target_system", 0) in (0, 255)
                and fields.get("target_component", 0) in (0, 190)
            ):
                self.ack = int(fields["result"])
                self._event(
                    "ack",
                    result=self.ack,
                    association_uncertain=self.association_uncertain,
                )
                if self.ack != 0:
                    if self.pending == "disarm":
                        self.disarm_outcome = "rejected"
                    self.phase = "UNCERTAIN"
                    self._invalidate()
            if (
                self.pending is not None
                and self.sent_at is not None
                and self.ack == 0
                and self.observed_at >= self.sent_at
                and self.observed == (self.pending == "arm")
                and self.phase != "UNCERTAIN"
            ):
                if self.pending == "disarm":
                    self.disarm_outcome = "confirmed_disarmed"
                self.phase = "ARMED" if self.observed else "DISARMED"
                self._event("transition_complete", action=self.pending)
                self.pending = None
                # Explicit enable + fresh submission still required.

    def tick(
        self,
        send: Callable[[str, tuple[int, int, int]], Optional[tuple[int, int, int]]],
    ) -> None:
        """Reserve at most one action per tick; never hold a lock over I/O."""
        with self.lock:
            now = self.clock()
            if self.revoked:
                return
            if now >= self.deadline or (
                not self.continuous and self.rc_count >= self.policy.frame_limit
            ):
                self.revoke("run time/frame budget exhausted")
                return
            if (
                self.sent_at is not None
                and self.pending is not None
                and now - self.sent_at >= self.policy.transition_timeout
            ):
                if self.pending == "disarm":
                    self.disarm_outcome = "unconfirmed_timeout"
                self.phase = "UNCERTAIN"
                self._invalidate()
                self.sent_at = None
                self._event("transition_timeout", action=self.pending)
            if self.intent is not None and now >= self.intent[2]:
                self._invalidate()
                self.next_rc = now
                self._event("intent_expired")
            axes = (0, 0, 0)
            if self.intent is not None and not self.inhibited and self.phase == "ARMED":
                axes = self.intent[3]
            if self.command_due == "disarm" and (
                self.observed is not True or not self._observed_fresh()
            ):
                self.command_due = None
                self.pending = None
                self.association_uncertain = True
                self.phase = "UNCERTAIN"
                self.disarm_outcome = "withheld_not_observed_armed"
                self._invalidate()
                self._event(
                    "disarm_withheld",
                    reason="not_freshly_observed_armed_at_send",
                )
            if self.command_due is not None:
                # Send a center first on every transition, without delaying disarm
                # behind an unacknowledgeable center or a full RC period.
                kind = "rc" if self.center_due else self.command_due
                axes = (0, 0, 0)
                self.center_due = False
                if kind != "rc":
                    self.command_due = None
                    self.sent_at = now
            elif now >= self.next_rc:
                kind = "rc"
                if self.center_due:
                    axes = (0, 0, 0)
                    self.center_due = False
            elif now >= self.next_heartbeat:
                kind = "heartbeat"
            else:
                return
            if kind == "rc":
                self.next_rc = (
                    max(self.next_rc + self.policy.interval, now)
                    if self.continuous and self.next_rc > now - self.policy.interval
                    else now + self.policy.interval
                )
            if kind == "heartbeat":
                self.next_heartbeat = now + 1.0
            self.in_flight = True
            reserved_generation = self.generation
        try:
            actual = send(kind, axes if kind == "rc" else (0, 0, 0))
            with self.lock:
                if actual is not None:
                    axes = actual
                if kind == "rc":
                    self.rc_count += 1
                    self.last_axes = axes
                self._event(
                    "send", action=kind, axes=axes, generation=reserved_generation
                )
        except Exception:
            self.revoke("transport send failed")
            raise
        finally:
            with self.lock:
                self.in_flight = False
