"""Pure packet codec for the Dory native netcode wire protocol.

Implements the framing, CRC-32, sequence encoding, and receive-validation
rules documented in ``docs/protocol/native-interoperability.md`` §11.1-§11.7:

* frame = ``[(nseq << 4) | type][sequence 0..8 bytes LE][content][CRC-32 LE]``
* CRC-32: the *reflected* (zlib-family) polynomial 0xEDB88320 with
  **init = 0** and **no final XOR** — check value ``b"123456789" ->
  0x2DFD2D88`` [VERIFIED on 2,288/2,288 captured packets].
* sequence bytes: minimal for the value (1 byte < 256 ... 8 bytes >= 2^56);
  type-0 requests serialize **zero** sequence bytes [SOURCE+VERIFIED].

This module is pure: it operates only on ``bytes`` and knows nothing about
sockets, time, or sessions.
"""

from __future__ import annotations

import struct
from collections.abc import Set
from dataclasses import dataclass
from typing import Optional

from open_dory.netcode.protocol import (
    CHALLENGE_CONTENT_SIZE,
    CLIENT_INBOUND_TYPES,
    MAX_PAYLOAD_IN,
    MAX_PAYLOAD_OUT,
    MAX_SEQUENCE_BYTES,
    MIN_DATAGRAM_SIZE,
    PACKET_CONTENT_SIZES,
    PROTOCOL_ID_APP,
    REQUEST_FRAME_SIZE,
    REQUEST_TEMPLATE,
    PacketType,
    RejectReason,
)

_UINT64_MAX = 0xFFFFFFFFFFFFFFFF
_UINT32_MAX = 0xFFFFFFFF


def _build_crc32_table() -> list[int]:
    """Build the reflected CRC-32 table for polynomial 0xEDB88320."""
    table = []
    for index in range(256):
        value = index
        for _ in range(8):
            if value & 1:
                value = (value >> 1) ^ 0xEDB88320
            else:
                value >>= 1
        table.append(value)
    return table


_CRC32_TABLE: list[int] = _build_crc32_table()


def crc32_netcode(data: bytes, crc: int = 0) -> int:
    """Netcode CRC-32: reflected table step, init 0, no final XOR.

    Identical to ``~zlib.crc32(data, 0xFFFFFFFF) & 0xFFFFFFFF`` — the
    standard algorithm except init/final-XOR are removed [SOURCE §11.3,
    VERIFIED against every captured packet].
    """
    for byte in data:
        crc = _CRC32_TABLE[(byte ^ crc) & 0xFF] ^ (crc >> 8)
    return crc


def sequence_bytes_required(sequence: int) -> int:
    """Minimal sequence serialization size, always 1..8 bytes [SOURCE §11.4].

    1 byte if < 256, 2 if < 65536, ..., 8 if >= 2^56.  Zero encodes as one
    byte ("< 256"); values beyond u64 are rejected.
    """
    if sequence < 0 or sequence > _UINT64_MAX:
        raise ValueError(f"sequence out of u64 range: {sequence}")
    count = 1
    while count < MAX_SEQUENCE_BYTES and sequence >= (1 << (8 * count)):
        count += 1
    return count


def encode_frame(packet_type: PacketType, sequence: int, content: bytes) -> bytes:
    """Serialize one frame ``prefix + sequence + content + CRC-32``.

    Type-0 requests serialize zero sequence bytes; every other type uses
    the minimal encoding of ``sequence`` (which must fit a u64).  Clean-room
    equivalent of ``NetCodeWritePacket`` @ 0x104bdc [SOURCE §11.4].
    """
    if not isinstance(packet_type, PacketType):
        raise ValueError(f"not a netcode packet type: {packet_type!r}")
    if packet_type == PacketType.REQUEST:
        sequence_bytes = b""
    else:
        sequence_bytes = sequence.to_bytes(sequence_bytes_required(sequence), "little")
    prefix = (len(sequence_bytes) << 4) | int(packet_type)
    body = bytes((prefix,)) + sequence_bytes + content
    return body + crc32_netcode(body).to_bytes(4, "little")


def encode_request(protocol_id: int = PROTOCOL_ID_APP) -> bytes:
    """Type-0 connection request [SOURCE+VERIFIED §11.1/§11.4].

    Content = the fixed 31-byte template + protocol-id u32, frame exactly
    40 bytes; byte-identical across both captures.  The caller advances
    the global sequence counter without serializing anything here.
    """
    if not 0 <= protocol_id <= _UINT32_MAX:
        raise ValueError("protocol id must fit a u32")
    content = REQUEST_TEMPLATE + struct.pack("<I", protocol_id)
    return encode_frame(PacketType.REQUEST, 0, content)


def encode_challenge(sequence: int, field1: int, field2: int, field3: int) -> bytes:
    """Type-2 challenge: content u64, u64, u32 (exactly 20 B) [SOURCE §11.4]."""
    if not 0 <= field1 <= _UINT64_MAX or not 0 <= field2 <= _UINT64_MAX:
        raise ValueError("challenge u64 fields out of range")
    if not 0 <= field3 <= _UINT32_MAX:
        raise ValueError("challenge u32 field out of range")
    content = struct.pack("<QQI", field1, field2, field3)
    return encode_frame(PacketType.CHALLENGE, sequence, content)


def encode_response(sequence: int, challenge_content: bytes) -> bytes:
    """Type-3 response: ``"APP "`` u32 + the 20-byte challenge verbatim.

    The echo rule is capture-proven byte-exact in both sessions with
    different challenges [VERIFIED §11.1]: content == ``b"APP " +
    challenge_content`` (exactly 24 bytes).
    """
    if len(challenge_content) != CHALLENGE_CONTENT_SIZE:
        raise ValueError(
            f"challenge content must be exactly {CHALLENGE_CONTENT_SIZE} "
            f"bytes, got {len(challenge_content)}"
        )
    content = struct.pack("<I", PROTOCOL_ID_APP) + challenge_content
    return encode_frame(PacketType.RESPONSE, sequence, content)


def encode_keepalive(
    sequence: int, client_index: int = 0, max_clients: int = 0
) -> bytes:
    """Type-4 keepalive: content two u32s (exactly 8 B) [VERIFIED §11.1].

    The client sends ``(0, 0)``; the server sends
    ``(client_index=1, max_clients=2)``.
    """
    if not 0 <= client_index <= _UINT32_MAX or not 0 <= max_clients <= _UINT32_MAX:
        raise ValueError("keepalive fields must fit a u32")
    content = struct.pack("<II", client_index, max_clients)
    return encode_frame(PacketType.KEEPALIVE, sequence, content)


def encode_payload(sequence: int, data: bytes) -> bytes:
    """Type-5 payload: application bytes [SOURCE §11.4].

    Enforces the native send gate: 1..1300 bytes (``SendData`` rejects
    >= 0x515, i.e. > 1300; the Go2 app additionally guards empty payloads
    app-side, mirrored here for symmetry with the inbound rule §11.7).
    """
    if not 1 <= len(data) <= MAX_PAYLOAD_OUT:
        raise ValueError(f"payload must be 1..{MAX_PAYLOAD_OUT} bytes, got {len(data)}")
    return encode_frame(PacketType.PAYLOAD, sequence, data)


def encode_denied(sequence: int) -> bytes:
    """Type-1 denial: zero content [SOURCE §11.4]."""
    return encode_frame(PacketType.DENIED, sequence, b"")


def encode_disconnect(sequence: int) -> bytes:
    """Type-6 disconnect: prefix + sequence + CRC only, zero content.

    ``NetCodeWritePacket`` has no serialization branch for type 6 at
    all [SOURCE §11.4/§11.6] — the graceful-disconnect burst reuses this
    frame and nothing else.
    """
    return encode_frame(PacketType.DISCONNECT, sequence, b"")


@dataclass(frozen=True)
class Packet:
    """A decoded, fully validated inbound netcode frame (§11.7)."""

    packet_type: PacketType
    num_sequence_bytes: int
    sequence: Optional[int]
    content: bytes


@dataclass(frozen=True)
class Rejection:
    """Explicit deny-reason result for an invalid inbound frame (§11.7);

    the decode API returns ``Packet | Rejection`` so every failure mode is
    a visible, machine-readable value rather than an exception.
    """

    reason: RejectReason
    detail: str = ""


def decode_request(data: bytes) -> Packet | Rejection:
    """Server-side request parser path [SOURCE §11.1/§11.7].

    The parser embedded in the same library requires exactly 40 total
    bytes, verifies the trailer CRC (init=0), and checks only the first
    9 content bytes (``"CI 1.0.0\\0"``); the remaining 21 template bytes
    and the protocol-id u32 are not validated by the server [SOURCE].
    """
    if len(data) != REQUEST_FRAME_SIZE:
        return Rejection(
            RejectReason.CONTENT_SIZE,
            f"request must be {REQUEST_FRAME_SIZE} bytes, got {len(data)}",
        )
    if crc32_netcode(data[:-4]) != int.from_bytes(data[-4:], "little"):
        return Rejection(RejectReason.CHECKSUM)
    content = data[1:-4]
    if content[:9] != REQUEST_TEMPLATE[:9]:
        return Rejection(RejectReason.CONTENT_SIZE, "request template mismatch")
    return Packet(PacketType.REQUEST, 0, None, content)


def decode_packet(
    data: bytes,
    *,
    allowed_types: Set[PacketType] = CLIENT_INBOUND_TYPES,
    max_payload_bytes: int = MAX_PAYLOAD_IN,
) -> Packet | Rejection:
    """Validate and decode one inbound datagram (§11.7 rules, in order).

    The order is faithful to the native ``NetCodeReadOtherPacket_``/
    ``NetCodeReadRequestPacket_`` gate sequence: minimum size, then type
    membership, then (for type 0) the request parser, sequence-byte count,
    minimum length, CRC trailer, exact per-type content size.  Type-0
    requests are accepted only via :func:`decode_request` (prefix 0x00
    dispatches to the server-side parser); a zero sequence-byte count is
    invalid for every other type.
    """
    if len(data) < MIN_DATAGRAM_SIZE:
        return Rejection(RejectReason.TOO_SMALL)
    type_number = data[0] & 0x0F
    if type_number > int(PacketType.DISCONNECT):
        return Rejection(RejectReason.TYPE_UNKNOWN)
    packet_type = PacketType(type_number)
    if packet_type not in allowed_types:
        return Rejection(RejectReason.TYPE_NOT_ALLOWED)
    if packet_type == PacketType.REQUEST:
        return decode_request(data)
    num_sequence_bytes = data[0] >> 4
    if not 1 <= num_sequence_bytes <= MAX_SEQUENCE_BYTES:
        return Rejection(RejectReason.SEQUENCE_BYTES)
    if len(data) < num_sequence_bytes + 4:
        return Rejection(RejectReason.TRUNCATED)
    if crc32_netcode(data[:-4]) != int.from_bytes(data[-4:], "little"):
        return Rejection(RejectReason.CHECKSUM)
    content = data[1 + num_sequence_bytes : -4]
    if packet_type == PacketType.PAYLOAD:
        if not 1 <= len(content) <= max_payload_bytes:
            return Rejection(RejectReason.CONTENT_SIZE, f"payload {len(content)} bytes")
    else:
        expected = PACKET_CONTENT_SIZES[type_number]
        if len(content) != expected:
            return Rejection(
                RejectReason.CONTENT_SIZE,
                f"{packet_type.name} content {len(content)} != {expected}",
            )
    sequence = int.from_bytes(data[1 : 1 + num_sequence_bytes], "little")
    return Packet(packet_type, num_sequence_bytes, sequence, content)
