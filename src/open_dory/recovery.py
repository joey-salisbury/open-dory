"""Restricted disarm-only session capability; no movement runtime or RC writer."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from open_dory.exceptions import SessionStateError, TimeoutError

if TYPE_CHECKING:
    from open_dory.client import DoryClient


@dataclass(frozen=True)
class RecoveryStatus:
    """Protocol observations only, never confirmation of physical stopping."""

    phase: str
    acknowledgement: Optional[int]
    observed_armed: Optional[bool]
    physical_state: str = "unknown"


class RecoveryControl:
    """One explicitly requested disarm per recovery session, without authority."""

    def __init__(self, client: DoryClient) -> None:
        self._client = client
        self._sent_at: Optional[float] = None
        self._phase = "NOT_STARTED"
        self._ack: Optional[int] = None
        self._deadline = 0.0

    @property
    def status(self) -> RecoveryStatus:
        """Expose stale/absent vehicle state as unknown, not disarmed."""
        client = self._client
        with client._condition:
            heartbeat = client._heartbeat
            fresh = (
                client._state == "CONNECTED"
                and heartbeat is not None
                and 0 <= time.monotonic() - heartbeat.received_at <= client._freshness
            )
            armed = (
                bool(heartbeat.fields["base_mode"] & 128)
                if fresh and heartbeat is not None
                else None
            )
            return RecoveryStatus(self._phase, self._ack, armed)

    def _observe(self, name: str, fields: dict, at: float) -> None:
        if self._sent_at is None or at < self._sent_at:
            return
        if (
            name == "COMMAND_ACK"
            and fields.get("command") == 400
            and fields.get("target_system", 0) in (0, 255)
            and fields.get("target_component", 0) in (0, 190)
            and self._ack is None
        ):
            self._ack = int(fields["result"])

    def disarm(self, *, timeout: float = 3.0) -> RecoveryStatus:
        """Request once; require accepted ACK and a subsequent disarmed heartbeat.

        A timeout or rejected/ambiguous reply never triggers an automatic retry.
        Closing the client cancels the operation. Physical interoperability of
        recovery entry remains unvalidated; ordinary initialization is unchanged.
        """
        from open_dory.client import _seconds

        _seconds(timeout, "timeout")
        client = self._client
        with client._operation:
            deadline = time.monotonic() + timeout
            with client._condition:
                client._ready()
                if client._initialization != "RECOVERY_READY":
                    raise SessionStateError("initialize_recovery first")
                if self._phase != "READY":
                    raise SessionStateError(
                        "disarm already attempted; no automatic retry"
                    )
                self._phase = "DISARMING"
                self._deadline = deadline
            try:
                client._send("recovery_disarm")
                with client._condition:
                    while True:
                        client._ready()
                        if self._ack is not None and self._ack != 0:
                            raise SessionStateError("recovery disarm rejected")
                        heartbeat = client._heartbeat
                        if (
                            self._ack == 0
                            and heartbeat is not None
                            and self._sent_at is not None
                            and heartbeat.received_at > self._sent_at
                            and heartbeat.fields["base_mode"] == 0
                        ):
                            self._phase = "CONFIRMED_DISARMED"
                            return self.status
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError(
                                "recovery disarm unconfirmed; physical state unknown"
                            )
                        client._condition.wait(min(remaining, 0.05))
            except Exception:
                with client._condition:
                    self._phase = "UNCONFIRMED"
                raise
