"""Dory-specific telemetry state management for the MAVLink module.

Thread-safe state that tracks:

* the most recently observed UDP endpoint (any MAVLink source),
* the established vehicle identity (system/component ID from the first
  valid ROV heartbeat),
* the established vehicle endpoint,
* the latest heartbeat associated with the established vehicle,
* heartbeat freshness (independent of other future telemetry freshness).

All snapshot fields are ``Optional``: unknown or unavailable telemetry is
``None``, deliberately distinct from legitimate zero-valued telemetry.

Raw MAVLink values (especially ``custom_mode``) are preserved without any
Dory-specific semantic interpretation.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Optional

from open_dory.mavlink.parser import MavlinkMessage

MAV_TYPE_ROV = 12
"""MAVLink micro air vehicle type for ROV (used to identify Dory heartbeats)."""

ARMED_BIT = 0x80
"""MAV_MODE_FLAG_SAFETY_ARMED bit in HEARTBEAT base_mode."""


@dataclass(frozen=True)
class Heartbeat:
    """Typed, immutable HEARTBEAT interpretation for the established vehicle.

    Raw MAVLink values are preserved as-is. No Dory-specific mode or
    status interpretation is applied.
    """

    system_id: int
    component_id: int
    base_mode: int
    custom_mode: int
    system_status: int
    mavlink_version: int
    armed: bool
    received_at: float


@dataclass(frozen=True)
class TelemetrySnapshot:
    """Immutable telemetry snapshot for the established vehicle.

    All fields are ``Optional``.  A field is ``None`` when no corresponding
    MAVLink message has been observed for the established vehicle; it is
    not zero-filled.  This distinguishes unknown/unavailable telemetry from
    legitimate zero-valued telemetry.
    """

    system_id: Optional[int] = None
    component_id: Optional[int] = None
    peer_endpoint: Optional[tuple[str, int]] = None
    heartbeat: Optional[Heartbeat] = None
    last_message_time: Optional[float] = None


@dataclass
class MavlinkHealth:
    """Connection-health snapshot for a MAVLink stream.

    Counters are cumulative for the current session (since the most recent
    :meth:`MavlinkStream.start`).  Heartbeat freshness is tracked
    independently of other message freshness.
    """

    datagrams_received: int = 0
    messages_decoded: int = 0
    messages_dropped: int = 0
    parse_errors: int = 0
    incomplete_frames: int = 0
    is_receiving: bool = False
    uptime: float = 0.0
    last_message_time: Optional[float] = None
    last_error: Optional[str] = None
    system_id: Optional[int] = None
    component_id: Optional[int] = None
    peer_endpoint: Optional[tuple[str, int]] = None
    heartbeat_age: Optional[float] = None


class TelemetryState:
    """Thread-safe MAVLink telemetry state.

    Establishes vehicle identity from the first valid ROV heartbeat
    (MAV_TYPE_ROV).  Messages from unrelated systems are decoded and
    delivered but do not overwrite the established vehicle identity,
    endpoint, or heartbeat.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._start_time = time.monotonic()

        self._observed_endpoint: Optional[tuple[str, int]] = None
        self._vehicle_system_id: Optional[int] = None
        self._vehicle_component_id: Optional[int] = None
        self._vehicle_endpoint: Optional[tuple[str, int]] = None
        self._heartbeat: Optional[Heartbeat] = None
        self._last_message_time: Optional[float] = None
        self._datagrams_received = 0
        self._messages_decoded = 0
        self._messages_dropped = 0
        self._parse_errors = 0
        self._incomplete_frames = 0
        self._last_error: Optional[str] = None

    # --- intake -----------------------------------------------------------

    def record_incomplete_frames(self, count: int) -> None:
        """Record discarded partial frames (also included in parse_errors)."""
        with self._lock:
            self._incomplete_frames += count

    def record_datagram(self) -> None:
        with self._lock:
            self._datagrams_received += 1

    def record_parse_error(self, exc: Exception) -> None:
        with self._lock:
            self._parse_errors += 1
            self._last_error = f"parse error: {exc}"

    def record_parse_errors(self, count: int) -> None:
        with self._lock:
            self._parse_errors += count
            if count > 0:
                self._last_error = f"parse error: {count} malformed frame(s)"

    def update_from_message(self, msg: MavlinkMessage) -> None:
        """Fold a decoded message into telemetry state.

        The observed endpoint is always updated.  Vehicle identity and
        heartbeat are updated only for messages from the established
        vehicle (or the first ROV heartbeat, which establishes identity).
        """
        with self._lock:
            self._observed_endpoint = msg.source_endpoint
            self._messages_decoded += 1
            self._last_message_time = msg.received_at

            is_rov_heartbeat = (
                msg.msg_id == 0
                and msg.msg_name == "HEARTBEAT"
                and msg.fields.get("type") == MAV_TYPE_ROV
            )

            if self._vehicle_system_id is None and is_rov_heartbeat:
                self._vehicle_system_id = msg.system_id
                self._vehicle_component_id = msg.component_id
                self._vehicle_endpoint = msg.source_endpoint
                self._heartbeat = self._build_heartbeat(msg)
                return

            if (
                self._vehicle_system_id is not None
                and msg.system_id == self._vehicle_system_id
                and msg.component_id == self._vehicle_component_id
                and is_rov_heartbeat
            ):
                self._vehicle_endpoint = msg.source_endpoint
                self._heartbeat = self._build_heartbeat(msg)

    def record_message_dropped(self) -> None:
        with self._lock:
            self._messages_dropped += 1

    # --- snapshots --------------------------------------------------------

    def snapshot(self) -> tuple[TelemetrySnapshot, MavlinkHealth]:
        """Return an immutable telemetry snapshot and health snapshot."""
        with self._lock:
            now = time.monotonic()

            heartbeat = self._heartbeat
            heartbeat_age: Optional[float] = None
            if heartbeat is not None:
                heartbeat_age = now - heartbeat.received_at

            snapshot = TelemetrySnapshot(
                system_id=self._vehicle_system_id,
                component_id=self._vehicle_component_id,
                peer_endpoint=self._vehicle_endpoint,
                heartbeat=(
                    Heartbeat(
                        system_id=heartbeat.system_id,
                        component_id=heartbeat.component_id,
                        base_mode=heartbeat.base_mode,
                        custom_mode=heartbeat.custom_mode,
                        system_status=heartbeat.system_status,
                        mavlink_version=heartbeat.mavlink_version,
                        armed=heartbeat.armed,
                        received_at=heartbeat.received_at,
                    )
                    if heartbeat is not None
                    else None
                ),
                last_message_time=self._last_message_time,
            )

            health = MavlinkHealth(
                datagrams_received=self._datagrams_received,
                messages_decoded=self._messages_decoded,
                messages_dropped=self._messages_dropped,
                parse_errors=self._parse_errors,
                incomplete_frames=self._incomplete_frames,
                is_receiving=False,
                uptime=now - self._start_time,
                last_message_time=self._last_message_time,
                last_error=self._last_error,
                system_id=self._vehicle_system_id,
                component_id=self._vehicle_component_id,
                peer_endpoint=self._vehicle_endpoint,
                heartbeat_age=heartbeat_age,
            )
            return snapshot, health

    # --- internal ---------------------------------------------------------

    @staticmethod
    def _build_heartbeat(msg: MavlinkMessage) -> Heartbeat:
        fields = msg.fields
        # fields is a MappingProxyType (read-only dict view), not a plain dict.
        base_mode = int(fields.get("base_mode", 0)) if fields else 0
        custom_mode = int(fields.get("custom_mode", 0)) if fields else 0
        system_status = int(fields.get("system_status", 0)) if fields else 0
        mavlink_version = int(fields.get("mavlink_version", 0)) if fields else 0
        return Heartbeat(
            system_id=msg.system_id,
            component_id=msg.component_id,
            base_mode=base_mode,
            custom_mode=custom_mode,
            system_status=system_status,
            mavlink_version=mavlink_version,
            armed=bool(base_mode & ARMED_BIT),
            received_at=msg.received_at,
        )
