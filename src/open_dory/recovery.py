"""Disabled automatic/restricted disarm-only recovery capability.

Automatic connect-and-disarm recovery is disabled following an observed
unexpected-propulsion event when ``COMMAND_LONG(400, param1=0)`` was sent to a
vehicle reporting disarmed. Use observation-only ``DoryClient.connect()`` to
inspect fresh vehicle state without transmitting propulsion-affecting commands.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from open_dory.exceptions import SessionStateError

if TYPE_CHECKING:
    from open_dory.client import DoryClient

RECOVERY_DISABLED_REASON = (
    "automatic/restricted recovery disarm is disabled due to an unexpected-propulsion "
    "defect when sending COMMAND_LONG(400, param1=0) to a disarmed vehicle; use "
    "observation-only connect() to inspect fresh telemetry without sending "
    "propulsion-affecting commands"
)


@dataclass(frozen=True)
class RecoveryStatus:
    """Protocol observations only, never confirmation of physical stopping."""

    phase: str
    acknowledgement: Optional[int]
    observed_armed: Optional[bool]
    physical_state: str = "unknown"


class RecoveryControl:
    """Fail-closed placeholder; automatic recovery disarm is disabled."""

    def __init__(self, client: DoryClient) -> None:
        self._client = client
        self._sent_at: Optional[float] = None
        self._phase = "DISABLED"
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
        del name, fields, at

    def disarm(self, *, timeout: float = 3.0) -> RecoveryStatus:
        """Disabled fail-closed stub; never acquires control or transmits frames."""
        del timeout
        raise SessionStateError(RECOVERY_DISABLED_REASON)
