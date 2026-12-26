"""Wire-protocol constants for the Dory native netcode transport.

Every value here is traceable to ``docs/protocol/native-interoperability.md``
(Investigations 4-5, sections 10-11):

* ``[SOURCE]``    -- decompilation of ``libnetcode_client.so``
  (Ghidra 12.2 headless; scripts in ``tools/NetcodeTargetedGhidra*.java``).
* ``[VERIFIED]``  -- reproduced byte-exactly against the Experiment 2-3
  captures (CRC verified on 2,288/2,288 UDP-40000 packets).

This module intentionally contains no logic.  It is the single authoritative
place where the experimentally derived constants live, so the codec, the
session, and the test suite all reference one definition and any future
correction lands in exactly one file.

All integers on the wire are little-endian.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum, IntEnum

Address = tuple[str, int]
"""An IPv4 endpoint as a ``(host, port)`` tuple (mirrors ``inet_pton`` + port)."""

# --- Packet types (prefix low nibble) -------------------------------------
# [SOURCE] NetCodeCheckWritePacket_ @ 0x104d70: valid types are 0..6.


class PacketType(IntEnum):
    """Netcode packet types, selected by the low nibble of the prefix byte."""

    REQUEST = 0
    DENIED = 1
    CHALLENGE = 2
    RESPONSE = 3
    KEEPALIVE = 4
    PAYLOAD = 5
    DISCONNECT = 6


#: Types the native client accepts inbound [SOURCE] (§11.7, "allow-list").
CLIENT_INBOUND_TYPES = frozenset(
    {
        PacketType.DENIED,
        PacketType.CHALLENGE,
        PacketType.KEEPALIVE,
        PacketType.PAYLOAD,
        PacketType.DISCONNECT,
    }
)

# --- Per-type content sizes (exact) ----------------------------------------
# [SOURCE+VERIFIED] §11.1/§11.7: request total = 40 B => content 35 B;
# challenge content exactly 20 B; response content exactly 24 B; keepalive
# content 8 B; denied/disconnect content 0 B.

REQUEST_TEMPLATE = b"CI 1.0.0\x00netcode: ignored conne"
"""31-byte request template [SOURCE+VERIFIED]:
``"CI 1.0.0\\0"`` (9 B) + 22 adjacent bytes of the ``.rodata`` blob at
0x1024bc (a log-format string tail), byte-identical in both captures."""

PROTOCOL_ID_APP = 0x20505041
"""Protocol identifier ``"APP "`` as a little-endian u32 [SOURCE+VERIFIED]
(542134337, the ``type`` value Java passes to ``NetCodeCreateClient``)."""

CHALLENGE_CONTENT_SIZE = 20
RESPONSE_CONTENT_SIZE = 24
KEEPALIVE_CONTENT_SIZE = 8

REQUEST_FRAME_SIZE = 40
"""Server-side request parser demands exactly 40 total bytes [SOURCE §11.1]."""

PACKET_CONTENT_SIZES: Mapping[int, int] = {
    int(PacketType.REQUEST): 35,
    int(PacketType.DENIED): 0,
    int(PacketType.CHALLENGE): 20,
    int(PacketType.RESPONSE): 24,
    int(PacketType.KEEPALIVE): 8,
    int(PacketType.DISCONNECT): 0,
}
"""Exact content size per packet type; PAYLOAD is 1..
:data:`MAX_PAYLOAD_IN` inbound / 1..:data:`MAX_PAYLOAD_OUT` outbound [SOURCE §11.7].
"""

MAX_PAYLOAD_OUT = 1300
"""Outbound payload cap [SOURCE]: JNI ``SendData`` gates at 1300 bytes."""

MAX_PAYLOAD_IN = 1200
"""Inbound payload acceptance cap [SOURCE] (§11.7, ``< 0x4b1``); note the
asymmetry vs. :data:`MAX_PAYLOAD_OUT`."""

MIN_DATAGRAM_SIZE = 5
"""Minimum valid inbound datagram [SOURCE]: "packet is too small to be valid"."""

MAX_SEQUENCE_BYTES = 8


# --- Client states (§10.3 / §11.5) -------------------------------------------


class ClientState(IntEnum):
    """Client state-machine states [SOURCE]; names verbatim from the
    state-name table at 0x10bb08.
    """

    CONNECT_TOKEN_EXPIRED = -6
    INVALID_CONNECT_TOKEN = -5
    CONNECTION_TIMED_OUT = -4
    CONNECTION_RESPONSE_TIMED_OUT = -3
    CONNECTION_REQUEST_TIMED_OUT = -2
    CONNECTION_DENIED = -1
    DISCONNECTED = 0
    SENDING_CONNECTION_REQUEST = 1
    SENDING_CONNECTION_RESPONSE = 2
    CONNECTED = 3


STATE_NAMES: Mapping[int, str] = {
    -6: "connect token expired",
    -5: "invalid connect token",
    -4: "connection timed out",
    -3: "connection response timed out",
    -2: "connection request timed out",
    -1: "connection denied",
    0: "disconnected",
    1: "sending connection request",
    2: "sending connection response",
    3: "connected",
}
"""Verbatim state names dumped from 0x10bb08 (§11.5).  States -5/-6 are
vestigial netcode-1.03 ancestry: no client code path ever enters them."""

# --- Timing constants -------------------------------------------------------
# [SOURCE+VERIFIED] §10.3/§11.5: the 0.1 s gate is the double constant at
# .rodata 0x3110; timeout = 5 s (client +0x10); the Java caller
# (R2/c.java) drives UpdateClient every 0.5 s.

SEND_GATE_SECONDS = 0.1
"""Minimum elapsed time between two sends in the same state (strict >)."""

DEFAULT_TIMEOUT_SECONDS = 5.0
"""Connection timeout; exceeded silence in states 1-3 tears down the session."""

APP_TICK_SECONDS = 0.5
"""Nominal caller loop cadence [SOURCE] (R2/c.java); documentation-only."""

STARTUP_TIMER_OFFSET_SECONDS = 1000.0
"""last-sent/last-received are initialized to ``now - 1000`` [SOURCE] §11.2."""

PREPARE_SENT_ARM_SECONDS = 1.0
"""PrepareConnect pre-arms last-sent to ``now - 1.0`` so the first request
is emitted on the very next update tick [SOURCE] §11.5."""

DISCONNECT_BURST_COUNT = 10
"""Redundant type-6 frames sent by a graceful disconnect [SOURCE §11.6]."""

TIMEOUT_FINAL_STATES: Mapping[int, ClientState] = {
    1: ClientState.CONNECTION_REQUEST_TIMED_OUT,
    2: ClientState.CONNECTION_RESPONSE_TIMED_OUT,
    3: ClientState.CONNECTION_TIMED_OUT,
}
"""Timeout in state ``s`` lands in ``~s`` [SOURCE] — enumerated here for
readability; identical to the bitwise complement on a 32-bit int."""


def parse_address(text: str) -> Address:
    """Parse a strict ``"host:port"`` endpoint string [SOURCE §11.2].

    Mirrors ``NetCodeParseAddress`` @ 0x104490: the port must be 1-5
    digits; anything else is rejected.  Dotted-quad validation happens in
    the concrete UDP transport (``inet_pton``) rather than here, so tests
    can use logical addresses; this function checks host shape only.
    """
    host, separator, port_text = text.rpartition(":")
    if not separator or not host or not port_text.isdigit():
        raise ValueError(f"invalid 'host:port' address: {text!r}")
    if len(port_text) > 5:
        raise ValueError(f"port must be 1-5 digits: {text!r}")
    port = int(port_text)
    if port > 0xFFFF:
        raise ValueError(f"port out of range: {port}")
    return (host, port)


def state_name(state: int) -> str:
    """Return the native log/string name for ``state`` (``"???"`` if unknown)."""
    return STATE_NAMES.get(int(state), "???")


class RejectReason(Enum):
    """Machine-readable reason an inbound datagram was rejected (§11.7 order)."""

    TOO_SMALL = "datagram shorter than 5 bytes"
    TYPE_UNKNOWN = "packet type outside 0..6"
    TYPE_NOT_ALLOWED = "packet type not in the configured allow-list"
    SEQUENCE_BYTES = "sequence byte count outside 1..8 (or nonzero for type 0)"
    TRUNCATED = "datagram shorter than nseq + 4 bytes"
    CHECKSUM = "CRC-32 trailer mismatch"
    CONTENT_SIZE = "content size does not match the packet type"
