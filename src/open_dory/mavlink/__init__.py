"""MAVLink module for the Chasing Dory Python SDK.

Receives Dory MAVLink v1 telemetry over UDP port 14550 in receive-only
mode, exposing decoded messages programmatically to SDK consumers.

Reception, parsing, and telemetry interpretation are separated into
independent concerns. This module does not transmit any MAVLink messages
and performs no active telemetry initialization.

Public API:
    MavlinkStream        - Live MAVLink receiver (start/receive/stop lifecycle)
    MavlinkMessage       - A single decoded MAVLink v1 message
    MavlinkParser        - MAVLink v1 datagram decoder (pymavlink-backed)
    MavlinkTransport     - Abstract datagram transport (receive-only)
    UdpMavlinkTransport  - Concrete UDP transport (port 14550)
    InMemoryMavlinkTransport - Deterministic in-memory transport (tests)
    Heartbeat            - Typed HEARTBEAT interpretation
    TelemetrySnapshot    - Immutable telemetry snapshot (all fields Optional)
    MavlinkHealth        - Connection-health snapshot
    TelemetryState       - Thread-safe telemetry state
    MavlinkError         - Base MAVLink exception
    MavlinkStartupError  - Raised when the stream cannot be started
    MavlinkStreamClosedError - Raised on operations on a closed stream
    MavlinkParseError    - Raised on unrecoverable parsing failures

Sub-module imports are lazy so that ``import open_dory.mavlink`` does
not require pymavlink; only the specific names accessed trigger their
respective sub-module imports.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "Address",
    "DEFAULT_PORT",
    "Heartbeat",
    "InMemoryMavlinkTransport",
    "MavlinkError",
    "MavlinkHealth",
    "MavlinkMessage",
    "MavlinkParseError",
    "MavlinkParser",
    "MavlinkSnapshot",
    "MavlinkStartupError",
    "MavlinkStream",
    "MavlinkStreamClosedError",
    "MavlinkTransport",
    "TelemetrySnapshot",
    "TelemetryState",
    "UdpMavlinkTransport",
]


def __getattr__(name: str) -> Any:
    """Lazy import of public API names to avoid hard dependency on pymavlink."""
    if name == "Address":
        from open_dory.mavlink.transport import Address

        return Address
    if name == "DEFAULT_PORT":
        from open_dory.mavlink.stream import DEFAULT_PORT

        return DEFAULT_PORT
    if name == "Heartbeat":
        from open_dory.mavlink.telemetry import Heartbeat

        return Heartbeat
    if name == "InMemoryMavlinkTransport":
        from open_dory.mavlink.transport import InMemoryMavlinkTransport

        return InMemoryMavlinkTransport
    if name == "MavlinkError":
        from open_dory.mavlink.exceptions import MavlinkError

        return MavlinkError
    if name == "MavlinkHealth":
        from open_dory.mavlink.telemetry import MavlinkHealth

        return MavlinkHealth
    if name == "MavlinkMessage":
        from open_dory.mavlink.parser import MavlinkMessage

        return MavlinkMessage
    if name == "MavlinkParseError":
        from open_dory.mavlink.exceptions import MavlinkParseError

        return MavlinkParseError
    if name == "MavlinkParser":
        from open_dory.mavlink.parser import MavlinkParser

        return MavlinkParser
    if name == "MavlinkSnapshot":
        from open_dory.mavlink.telemetry import TelemetrySnapshot

        return TelemetrySnapshot
    if name == "MavlinkStartupError":
        from open_dory.mavlink.exceptions import MavlinkStartupError

        return MavlinkStartupError
    if name == "MavlinkStream":
        from open_dory.mavlink.stream import MavlinkStream

        return MavlinkStream
    if name == "MavlinkStreamClosedError":
        from open_dory.mavlink.exceptions import MavlinkStreamClosedError

        return MavlinkStreamClosedError
    if name == "MavlinkTransport":
        from open_dory.mavlink.transport import MavlinkTransport

        return MavlinkTransport
    if name == "TelemetrySnapshot":
        from open_dory.mavlink.telemetry import TelemetrySnapshot

        return TelemetrySnapshot
    if name == "TelemetryState":
        from open_dory.mavlink.telemetry import TelemetryState

        return TelemetryState
    if name == "UdpMavlinkTransport":
        from open_dory.mavlink.transport import UdpMavlinkTransport

        return UdpMavlinkTransport
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
