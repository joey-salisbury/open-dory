"""MAVLink v1 parser for Dory telemetry reception.

Wraps pymavlink with an explicit wire version (MAVLink v1) and dialect
(ardupilotmega), matching the hardware-validated diagnostic approach in
``tools/mavlink_diagnostic.py``.

The parser returns decoded messages and parse-error counts. Incomplete tails
are retained per endpoint until completion, absolute expiry, eviction or reset.
Discarded partial frames are counted separately and also remain parse errors.
No CRC checks are bypassed. This parser is single-owner, not thread-safe.
"""

from __future__ import annotations

import math
import time
from types import MappingProxyType
from typing import Callable

from open_dory.mavlink.transport import Address

MAVLINK_START_BYTE = 0xFE
"""MAVLink v1 frame start signature byte."""

MAVLINK_V1_FRAME_OVERHEAD = 8
"""Bytes of fixed overhead per MAVLink v1 frame."""


class MavlinkMessage:
    """An immutable decoded MAVLink v1 message.

    Attributes:
        msg_id: MAVLink message ID (0 = HEARTBEAT, etc.).
        msg_name: Human-readable message type name (e.g. ``"HEARTBEAT"``).
        system_id: Source system ID from the MAVLink header.
        component_id: Source component ID from the MAVLink header.
        received_at: Monotonic clock time when the datagram was received.
        source_endpoint: ``(ip, port)`` of the datagram sender.
        fields: Immutable mapping of decoded pymavlink field names to values.
    """

    def __init__(
        self,
        msg_id: int,
        msg_name: str,
        system_id: int,
        component_id: int,
        received_at: float,
        source_endpoint: Address,
        fields: dict,
        raw_frame: bytes = b"",
        present_fields: tuple[str, ...] = (),
    ) -> None:
        for name, value in (
            ("msg_id", msg_id),
            ("msg_name", msg_name),
            ("system_id", system_id),
            ("component_id", component_id),
            ("received_at", received_at),
            ("source_endpoint", source_endpoint),
            ("fields", _freeze(fields)),
            ("raw_frame", bytes(raw_frame)),
            ("present_fields", tuple(present_fields)),
        ):
            object.__setattr__(self, name, value)

    msg_id: int
    msg_name: str
    system_id: int
    component_id: int
    received_at: float
    source_endpoint: Address
    fields: MappingProxyType
    raw_frame: bytes
    present_fields: tuple[str, ...]

    def __repr__(self) -> str:
        return (
            f"MavlinkMessage(msg_id={self.msg_id}, msg_name={self.msg_name!r}, "
            f"system_id={self.system_id}, component_id={self.component_id})"
        )


def _freeze(value: object) -> object:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, dict):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(v) for v in value)
    if isinstance(value, set):
        return frozenset(_freeze(v) for v in value)
    return value


class MavlinkParser:
    """Decodes MAVLink v1 byte frames using pymavlink (ardupilotmega dialect).

    The pymavlink dependency is imported lazily so that importing this
    module does not require pymavlink to be installed.
    """

    WIRE_VERSION = 1
    DIALECT = "ardupilotmega"

    def __init__(
        self,
        *,
        incomplete_timeout: float = 0.5,
        max_pending_sources: int = 16,
        allow_v2: bool = False,
        strict_noise: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Configure bounded assembly; v2/strict noise serve existing diagnostics.

        At most one incomplete frame (262 bytes v1, 279 bytes v2) is retained
        per source. Its absolute deadline is not extended by more fragments.
        These are defensive policy bounds, not measured device requirements.
        """
        if not math.isfinite(incomplete_timeout) or incomplete_timeout <= 0:
            raise ValueError("incomplete_timeout must be finite and positive")
        if not isinstance(max_pending_sources, int) or max_pending_sources < 1:
            raise ValueError("max_pending_sources must be a positive integer")
        self._timeout = incomplete_timeout
        self._max_sources = max_pending_sources
        self._allow_v2 = allow_v2
        self._strict_noise = strict_noise
        self._clock = clock
        self._pending: dict[Address, tuple[bytes, float]] = {}
        self.incomplete_frames = 0
        self._mavlink: object = None
        self._init_mavlink()

    def _init_mavlink(self) -> None:
        if self._allow_v2:
            from pymavlink.dialects.v20 import ardupilotmega as dialect
        else:
            from pymavlink.dialects.v10 import ardupilotmega as dialect
        self._mavlink = dialect.MAVLink(None)

    @property
    def pending_bytes(self) -> int:
        """Number of incomplete bytes retained across all endpoints."""
        return sum(len(data) for data, _ in self._pending.values())

    def expire_incomplete(self) -> int:
        """Discard expired frames and return their parse-error count, once only."""
        now = self._clock()
        expired = [
            s for s, (_, at) in self._pending.items() if now - at >= self._timeout
        ]
        for source in expired:
            del self._pending[source]
        self.incomplete_frames += len(expired)
        return len(expired)

    def reset(self) -> int:
        """End a session; discard/count pending frames and return parse errors."""
        count = len(self._pending)
        self._pending.clear()
        self.incomplete_frames += count
        return count

    def decode_datagram(
        self, data: bytes, source: Address
    ) -> tuple[list[MavlinkMessage], int]:
        """Decode frames, retaining only an incomplete tail for this endpoint.

        Args:
            data: Raw UDP datagram bytes.
            source: ``(ip, port)`` of the sender.

        Returns:
            A tuple of ``(messages, parse_errors)`` where ``messages`` is the
            list of successfully decoded :class:`MavlinkMessage` objects and
            ``parse_errors`` counts malformed/corrupt candidates and discarded
            incomplete frames. A pending tail is not yet an error. Message time
            is the completion datagram's monotonic reception time.
        """
        messages: list[MavlinkMessage] = []
        parse_errors = self.expire_incomplete()
        previous, began = self._pending.pop(source, (b"", self._clock()))
        buf = bytearray(previous + data)
        offset = 0
        now = self._clock()
        magic = (0xFE, 0xFD) if self._allow_v2 else (0xFE,)

        while offset < len(buf):
            start = next((i for i in range(offset, len(buf)) if buf[i] in magic), -1)
            if start < 0:
                parse_errors += int(self._strict_noise)
                break
            if start > offset:
                parse_errors += int(self._strict_noise)
            header = 6 if buf[start] == 0xFE else 10
            frame_len = None
            if len(buf) - start >= header:
                signed = header == 10 and bool(buf[start + 2] & 1)
                frame_len = header + buf[start + 1] + 2 + (13 if signed else 0)
            if frame_len is None or start + frame_len > len(buf):
                # A known impossible header is malformed, not a partial frame.
                # Do not let its declared length hide a later complete frame.
                if len(buf) - start >= header:
                    from pymavlink.dialects.v20 import ardupilotmega

                    msg_id = (
                        buf[start + 5]
                        if header == 6
                        else int.from_bytes(buf[start + 7 : start + 10], "little")
                    )
                    definition = ardupilotmega.mavlink_map.get(msg_id)
                    if definition is None:
                        parse_errors += 1
                        offset = start + 1
                        continue
                if len(self._pending) >= self._max_sources:
                    oldest = min(self._pending, key=lambda s: self._pending[s][1])
                    del self._pending[oldest]
                    self.incomplete_frames += 1
                    parse_errors += 1
                self._pending[source] = (
                    bytes(buf[start:]),
                    began if previous and start == 0 else now,
                )
                break

            try:
                msg = self._mavlink.decode(  # type: ignore[attr-defined]
                    bytearray(buf[start : start + frame_len])
                )
            except Exception:
                parse_errors += 1
                offset = start + 1
                continue

            if msg is None:
                parse_errors += 1
                offset = start + 1
                continue

            fields = self._message_fields(msg)
            if header == 6:
                from pymavlink.dialects.v10 import ardupilotmega as wire_dialect

                definition = wire_dialect.mavlink_map.get(int(msg.get_msgId()))
                present_fields = tuple(definition.fieldnames) if definition else ()
            else:
                # v2 trimming reconstructs zero values without wire bytes.
                widths = {
                    "char": 1,
                    "int8_t": 1,
                    "uint8_t": 1,
                    "int16_t": 2,
                    "uint16_t": 2,
                    "int32_t": 4,
                    "uint32_t": 4,
                    "int64_t": 8,
                    "uint64_t": 8,
                    "float": 4,
                    "double": 8,
                }
                offset_bytes = 0
                present = []
                for index, name in enumerate(msg.ordered_fieldnames):
                    if offset_bytes < buf[start + 1]:
                        present.append(name)
                    field_index = msg.fieldnames.index(name)
                    offset_bytes += widths[msg.fieldtypes[field_index]] * max(
                        1, msg.array_lengths[index]
                    )
                present_fields = tuple(present)
            messages.append(
                MavlinkMessage(
                    msg_id=int(msg.get_msgId()),
                    msg_name=msg.get_type(),
                    system_id=int(msg.get_srcSystem()),
                    component_id=int(msg.get_srcComponent()),
                    received_at=now,
                    source_endpoint=source,
                    fields=fields,
                    raw_frame=bytes(buf[start : start + frame_len]),
                    present_fields=present_fields,
                )
            )
            offset = start + frame_len

        return messages, parse_errors

    def _message_fields(self, msg: object) -> dict:
        """Collect the decoded pymavlink field names and values.

        Uses the supported ``MAVLink_message.get_fieldnames()`` API to enumerate
        only the actual decoded fields.  Iterating ``dir(msg)`` and accessing
        each attribute would surface the deprecated ``.name`` attribute
        (pymavlink 2.4.x logs ``Using .name on a MAVLink_message is not
        supported, use .get_type() instead.``), so ``.name`` is never accessed
        here.  Decoded message fields are preserved unchanged and remain
        immutable via :meth:`MavlinkMessage.__init__` freezing.
        """
        fields: dict = {}
        try:
            field_names = list(getattr(msg, "get_fieldnames", lambda: [])())
        except Exception:
            field_names = []
        for field_name in field_names:
            if field_name.startswith("_"):
                continue
            try:
                value = getattr(msg, field_name)
                if callable(value):
                    continue
                fields[field_name] = value
            except Exception:
                continue
        return fields
