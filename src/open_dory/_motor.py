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


MIN_DISARM_CONFIRM_HEARTBEATS = 3
MIN_DISARM_CONFIRM_SECONDS = 1.0


@dataclass(frozen=True)
class MotorPolicy:
    """Explicit local bounds, not experimentally validated safe envelopes.

    Disarm confirmation minimums (3 distinct fresh consistent disarmed
    heartbeats and >= 1.0 s observation window post-ACK) are provisional
    conservative criteria, not hardware-validated guarantees, and cannot be
    weakened through configuration.
    """

    duration: float = 15.0
    interval: float = 0.1
    lifetime: float = 0.25
    delta: int = 40
    frame_limit: int = 200
    transition_timeout: float = 2.0
    disarm_confirm_heartbeats: int = MIN_DISARM_CONFIRM_HEARTBEATS
    disarm_confirm_seconds: float = MIN_DISARM_CONFIRM_SECONDS

    def __post_init__(self) -> None:
        for name in ("duration", "interval", "lifetime", "transition_timeout"):
            positive(getattr(self, name), name)
        if not self.interval <= self.lifetime <= 0.25:
            raise ValueError("interval <= lifetime <= 0.25 required")
        if type(self.delta) is not int or not 1 <= self.delta <= 200:
            raise ValueError("delta must be an integer in 1..200")
        if type(self.frame_limit) is not int or self.frame_limit < 1:
            raise ValueError("frame_limit must be a positive integer")
        if (
            type(self.disarm_confirm_heartbeats) is not int
            or self.disarm_confirm_heartbeats < MIN_DISARM_CONFIRM_HEARTBEATS
        ):
            raise ValueError(
                f"disarm_confirm_heartbeats must be an integer >= {MIN_DISARM_CONFIRM_HEARTBEATS}"
            )
        if (
            isinstance(self.disarm_confirm_seconds, bool)
            or not math.isfinite(self.disarm_confirm_seconds)
            or self.disarm_confirm_seconds < MIN_DISARM_CONFIRM_SECONDS
        ):
            raise ValueError(
                f"disarm_confirm_seconds must be finite and >= {MIN_DISARM_CONFIRM_SECONDS}"
            )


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
        armed_inhibited: bool = False,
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
        self.armed_inhibited = bool(armed_inhibited)
        self.revoked = False
        self.reason: Optional[str] = None
        self.phase = "ARMED" if self.armed_inhibited else "DISARMED"
        self.observed: Optional[bool] = True if self.armed_inhibited else False
        self.observed_at = self.started
        self.freshness: Optional[float] = None
        self.pending: Optional[str] = None
        self.sent_at: Optional[float] = None
        self.ack: Optional[int] = None
        self.disarm_ack_at: Optional[float] = None
        self.disarm_confirm_count = 0
        self.disarm_confirm_first_at: Optional[float] = None
        self.disarm_confirm_last_at: Optional[float] = None
        self.disarm_confirm_tuple: Optional[tuple[Any, Any, Any]] = None
        self.disarm_outcome: Optional[str] = None
        self.association_uncertain = False
        self.arm_attempted = bool(self.armed_inhibited)
        self.command_due: Optional[str] = None
        self.center_due = False
        self.next_rc = self.started
        self.next_heartbeat = self.started
        self.rc_count = 0
        self.last_axes = (0, 0, 0)
        self.in_flight = False
        self.events: list[dict[str, Any]] = []
        self.continuous = False

    def _reset_disarm_confirmation(self) -> None:
        self.disarm_confirm_count = 0
        self.disarm_confirm_first_at = None
        self.disarm_confirm_last_at = None
        self.disarm_confirm_tuple = None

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
                disarm_confirm_count=self.disarm_confirm_count,
                disarm_confirm_required=self.policy.disarm_confirm_heartbeats,
                disarm_confirm_window_seconds=self.policy.disarm_confirm_seconds,
                armed_inhibited=self.armed_inhibited,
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
            if self.armed_inhibited and armed:
                raise SessionStateError(
                    "arm disabled on armed-inhibited attachment; explicit disarm only"
                )
            if armed and (
                self.arm_attempted
                or self.phase != "DISARMED"
                or self.observed is not False
            ):
                raise SessionStateError("arm requires confirmed disarmed state")
            if armed:
                self.arm_attempted = True
                self.disarm_outcome = None
                self.disarm_ack_at = None
                self._reset_disarm_confirmation()
            else:
                if self.pending == "disarm":
                    raise SessionStateError(
                        "disarm already pending; no automatic retry"
                    )
                if not self._observed_fresh():
                    self._invalidate()
                    self.pending = None
                    self.command_due = None
                    self.center_due = not self.armed_inhibited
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
                        self.center_due = not self.armed_inhibited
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
                        self.center_due = not self.armed_inhibited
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
                    self.center_due = not self.armed_inhibited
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
                self.disarm_ack_at = None
                self._reset_disarm_confirmation()
            self._invalidate()
            self.pending = "arm" if armed else "disarm"
            self.command_due = self.pending
            # Armed-inhibited attachment must never emit RC_CHANNELS_OVERRIDE,
            # including neutral RC vectors.
            self.center_due = not self.armed_inhibited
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
            self.center_due = not self.armed_inhibited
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
            if self.armed_inhibited:
                raise SessionStateError(
                    "armed-inhibited attachment permits explicit disarm only"
                )
            self.cancel()
            self.owner = owner
            return self.generation

    def enable(self) -> int:
        """Deliberately acknowledge centered restart; never arm automatically."""
        with self.lock:
            if self.armed_inhibited:
                raise SessionStateError(
                    "armed-inhibited attachment permits explicit disarm only"
                )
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
            if self.armed_inhibited:
                raise SessionStateError(
                    "armed-inhibited attachment permits explicit disarm only"
                )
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
                self._reset_disarm_confirmation()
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
            if self.armed_inhibited and kind != "disarm":
                raise SessionStateError(
                    "armed-inhibited attachment forbids non-disarm transmission"
                )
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
            now = self.clock()
            if name == "HEARTBEAT":
                if self.freshness is not None and not (
                    0.0 <= now - at <= self.freshness
                ):
                    self._event("heartbeat_ignored", reason="stale_or_future")
                    return
                if at < self.observed_at:
                    self._event("heartbeat_ignored", reason="out_of_order")
                    return
                armed = bool(fields["base_mode"] & 128)
                hb_tuple = (
                    fields.get("base_mode"),
                    fields.get("custom_mode"),
                    fields.get("system_status"),
                )
                self.observed, self.observed_at = armed, at
                if armed and self.phase == "DISARMED":
                    self.revoke("unexpected arming")
                    return
                if not armed and self.phase == "ARMED":
                    self.revoke("unexpected disarming")
                    return
                if (
                    self.pending == "disarm"
                    and self.phase == "DISARMING"
                    and self.sent_at is not None
                    and self.disarm_ack_at is not None
                    and at >= self.disarm_ack_at
                ):
                    if armed:
                        if self.disarm_confirm_count > 0:
                            self._event(
                                "disarm_confirm_reset",
                                reason="armed_heartbeat",
                                previous_count=self.disarm_confirm_count,
                            )
                        self._reset_disarm_confirmation()
                    else:
                        distinct = (
                            self.disarm_confirm_last_at is None
                            or at > self.disarm_confirm_last_at
                        )
                        if distinct:
                            if (
                                self.disarm_confirm_tuple is None
                                or hb_tuple == self.disarm_confirm_tuple
                            ):
                                self.disarm_confirm_count += 1
                                if self.disarm_confirm_first_at is None:
                                    self.disarm_confirm_first_at = at
                                self.disarm_confirm_last_at = at
                                self.disarm_confirm_tuple = hb_tuple
                                self._event(
                                    "disarm_confirm_heartbeat",
                                    count=self.disarm_confirm_count,
                                    required=self.policy.disarm_confirm_heartbeats,
                                    elapsed_since_ack=at - self.disarm_ack_at,
                                )
                            else:
                                self._event(
                                    "disarm_confirm_reset",
                                    reason="inconsistent_heartbeat_tuple",
                                    previous_tuple=self.disarm_confirm_tuple,
                                    new_tuple=hb_tuple,
                                )
                                self.disarm_confirm_count = 1
                                self.disarm_confirm_first_at = at
                                self.disarm_confirm_last_at = at
                                self.disarm_confirm_tuple = hb_tuple
            if (
                name == "COMMAND_ACK"
                and self.pending is not None
                and fields.get("command") == 400
                and self.sent_at is not None
                and at >= self.sent_at
                and fields.get("target_system", 0) in (0, 255)
                and fields.get("target_component", 0) in (0, 190)
            ):
                result = int(fields["result"])
                if (
                    self.pending == "disarm"
                    and result == 0
                    and self.disarm_ack_at is not None
                ):
                    # Ignore duplicate success ACKs so confirmation window is not reset.
                    self._event("ack_duplicate", result=result)
                else:
                    self.ack = result
                    self._event(
                        "ack",
                        result=self.ack,
                        association_uncertain=self.association_uncertain,
                    )
                    if self.ack != 0:
                        if self.pending == "disarm":
                            self.disarm_outcome = "rejected"
                            self.disarm_ack_at = None
                            self._reset_disarm_confirmation()
                        self.phase = "UNCERTAIN"
                        self._invalidate()
                    elif self.pending == "disarm":
                        self.disarm_ack_at = at
                        self._reset_disarm_confirmation()
            if (
                self.pending == "arm"
                and self.sent_at is not None
                and self.ack == 0
                and self.observed_at >= self.sent_at
                and self.observed is True
                and self.phase != "UNCERTAIN"
            ):
                self.phase = "ARMED"
                self._event("transition_complete", action="arm")
                self.pending = None
                # Explicit enable + fresh submission still required.
            elif (
                self.pending == "disarm"
                and self.sent_at is not None
                and self.ack == 0
                and self.disarm_ack_at is not None
                and self.observed is False
                and self._observed_fresh()
                and self.disarm_confirm_count >= self.policy.disarm_confirm_heartbeats
                and self.disarm_confirm_last_at is not None
                and (
                    self.disarm_confirm_last_at - self.disarm_ack_at
                    >= self.policy.disarm_confirm_seconds
                )
                and self.phase != "UNCERTAIN"
            ):
                self.disarm_outcome = "confirmed_disarmed"
                self.phase = "DISARMED"
                self._event(
                    "transition_complete",
                    action="disarm",
                    confirm_heartbeats=self.disarm_confirm_count,
                    confirm_window=self.disarm_confirm_last_at - self.disarm_ack_at,
                )
                self.pending = None
                self.disarm_ack_at = None
                # Explicit enable + fresh submission still required (and never
                # permitted on armed-inhibited attachments).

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
            if self.pending is not None:
                if (
                    self.pending == "disarm"
                    and self.ack == 0
                    and self.disarm_ack_at is not None
                ):
                    confirm_timeout = max(
                        self.policy.transition_timeout,
                        self.policy.disarm_confirm_seconds + 4.0,
                    )
                    timed_out = now - self.disarm_ack_at >= confirm_timeout
                else:
                    timed_out = (
                        self.sent_at is not None
                        and now - self.sent_at >= self.policy.transition_timeout
                    )
                if timed_out:
                    if self.pending == "disarm":
                        self.disarm_outcome = "unconfirmed_timeout"
                        self.disarm_ack_at = None
                        self._reset_disarm_confirmation()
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
            if self.armed_inhibited:
                # Never emit periodic RC_CHANNELS_OVERRIDE (even neutral), arm,
                # or extra heartbeat frames while attached armed-inhibited.
                if self.command_due == "disarm":
                    kind = "disarm"
                    axes = (0, 0, 0)
                    self.center_due = False
                    self.command_due = None
                    self.sent_at = now
                else:
                    return
            elif self.command_due is not None:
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
