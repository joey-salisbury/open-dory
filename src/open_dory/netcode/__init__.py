"""Chasing Dory native netcode session transport (offline implementation).

Clean-room, offline-verified implementation of the client side of the Dory
native session protocol documented in
``docs/protocol/native-interoperability.md`` §10-§11 (Investigations 4-5):
pure packet codec (byte-exact against the Experiment 2-3 captures),
transport-abstracted client state machine, and app-level session lifecycle
manager. No UDP transport ships yet — live hardware communication requires
the separately authorized validation task (guardrail: never execute code
that communicates with the physical ROV without explicit authorization).

Sub-modules:

* :mod:`open_dory.netcode.protocol` — wire constants, evidence-tagged.
* :mod:`open_dory.netcode.codec` — frame encode/decode, CRC-32, sequence.
* :mod:`open_dory.netcode.transport` — transport abstraction + in-memory
  implementation (tests / offline only) plus :class:`UdpTransport` (real
  UDP, hardware-validation use only with explicit operator authorization).
* :mod:`open_dory.netcode.session` — the client state machine.
* :mod:`open_dory.netcode.lifecycle` — app-level manager (R2.c model).

Every experimentally derived constant carries an evidence tag and is
traceable to the referenced protocol document.
"""

from __future__ import annotations

from open_dory.netcode.codec import (
    Packet,
    Rejection,
    crc32_netcode,
    decode_packet,
    encode_challenge,
    encode_denied,
    encode_disconnect,
    encode_keepalive,
    encode_payload,
    encode_request,
    encode_response,
    sequence_bytes_required,
)
from open_dory.netcode.lifecycle import NetcodeSessionManager
from open_dory.netcode.protocol import (
    ClientState,
    PacketType,
    RejectReason,
    parse_address,
    state_name,
)
from open_dory.netcode.session import NetcodeSession
from open_dory.netcode.transport import (
    DatagramTransport,
    InMemoryNetwork,
    InMemoryTransport,
    TransportClosedError,
    UdpTransport,
)

__all__ = [
    "ClientState",
    "DatagramTransport",
    "InMemoryNetwork",
    "InMemoryTransport",
    "NetcodeSession",
    "NetcodeSessionManager",
    "Packet",
    "PacketType",
    "RejectReason",
    "Rejection",
    "TransportClosedError",
    "UdpTransport",
    "crc32_netcode",
    "decode_packet",
    "encode_challenge",
    "encode_denied",
    "encode_disconnect",
    "encode_keepalive",
    "encode_payload",
    "encode_request",
    "encode_response",
    "parse_address",
    "sequence_bytes_required",
    "state_name",
]
