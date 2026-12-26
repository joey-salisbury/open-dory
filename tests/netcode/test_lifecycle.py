"""App-level session lifecycle tests (R2.c model).

The fake peer is an offline model of the documented server behavior
[VERIFIED where captures confirm: try-connect/acceptance payloads, keepalive
content, handshake cadence].  Duplicate/out-of-order acceptance handling
exercises the documented non-deduplication rule; nothing here claims the
actual ROV behaves this way — it is a client-fidelity test only.
"""

from __future__ import annotations

from open_dory.netcode.codec import (
    Packet,
    PacketType,
    decode_packet,
    encode_payload,
)
from open_dory.netcode.lifecycle import (
    DEFAULT_TRY_CONNECT_ADDRESS,
    NetcodeSessionManager,
)
from open_dory.netcode.protocol import ClientState
from open_dory.netcode.transport import InMemoryNetwork, InMemoryTransport

SERVER = ("192.168.1.1", 40000)
CLIENT = ("192.168.1.88", 65523)

CH_E2 = bytes.fromhex(
    "8201000000000000804c010000000000000100000000000000241003f8664cdf19"
)
KA_SC = bytes.fromhex("1400010000000200000087e9e648")
TC = b'{"id":0,"address":"192.168.1.88:1000"}'
AC = b'{"id":1,"ackTo":0}'


class _LifecycleHarness:
    """Manager + in-memory peer; ticks driven by a hand clock."""

    def __init__(self, max_attempts=None, try_connect_address=None) -> None:
        self.network = InMemoryNetwork()
        self.peer_t = self.network.connect(SERVER)
        self.clock = 0.0
        self.sent_payloads: list[bytes] = []
        self.accepted_payloads: list[bytes] = []
        self.closed_transports: list[InMemoryTransport] = []

        def factory() -> InMemoryTransport:
            # Fresh transport per connection attempt; the previous one is
            # closed by the session on teardown, freeing the CLIENT address.
            try:
                endpoint = self.network.connect(CLIENT)
                self.closed_transports.append(endpoint)
                return endpoint
            except Exception as exc:  # surface for debugging; manager retries
                print("DEBUG factory raised:", exc)
                raise

        self.manager = NetcodeSessionManager(
            factory,
            server_address="192.168.1.1:40000",
            clock=lambda: self.clock,
            try_connect_address=try_connect_address or DEFAULT_TRY_CONNECT_ADDRESS,
            max_attempts=max_attempts,
            on_accepted=lambda p: self.accepted_payloads.append(p),
        )

    def tick(self, advance: float = 0.5) -> None:
        self.clock += advance
        self.manager.tick()

    def peer_send(self, frame: bytes, source=SERVER) -> None:
        self.network.inject(frame, source, CLIENT)

    def delivered(self) -> list[tuple[bytes, tuple[str, int]]]:
        return self.peer_t.receive()


def test_lifecycle_connect_and_accept_latches_once():
    h = _LifecycleHarness()
    h.tick(0.5)
    assert h.manager.state == ClientState.SENDING_CONNECTION_REQUEST
    h.peer_send(CH_E2)
    h.tick(0.5)
    assert h.manager.state == ClientState.SENDING_CONNECTION_RESPONSE
    h.peer_send(KA_SC)
    h.tick(0.5)
    assert h.manager.state == ClientState.CONNECTED
    # try-connect delivered exactly as the capture payload
    frames = h.delivered()
    payloads = [
        decode_packet(f).content
        for f, _ in frames
        if isinstance(decode_packet(f), Packet)
        and decode_packet(f).packet_type == PacketType.PAYLOAD
    ]
    assert TC in payloads
    h.peer_send(encode_payload(0, AC))
    h.tick(0.5)
    assert h.manager.accepted is True
    assert h.accepted_payloads == [AC]
    # duplicate acceptance must not re-fire the callback
    h.peer_send(encode_payload(0, AC))
    h.tick(0.5)
    assert h.accepted_payloads == [AC]


def test_lifecycle_try_connect_address_default():
    h = _LifecycleHarness()
    h.tick(0.5)
    h.peer_send(CH_E2)
    h.tick(0.5)
    h.peer_send(KA_SC)
    h.tick(0.5)
    frames = h.delivered()
    payloads = payload_contents(frames)
    assert TC in payloads


def test_lifecycle_custom_try_connect_address():
    custom = b'{"id":0,"address":"10.0.0.9:1000"}'
    h = _LifecycleHarness(try_connect_address="10.0.0.9:1000")
    h.tick(0.5)
    h.peer_send(CH_E2)
    h.tick(0.5)
    h.peer_send(KA_SC)
    h.tick(0.5)
    frames = h.delivered()
    payloads = payload_contents(frames)
    assert custom in payloads
    assert h.manager.state == ClientState.CONNECTED


def test_lifecycle_disconnect_and_reconnect():
    h = _LifecycleHarness()
    h.tick(0.5)
    h.peer_send(CH_E2)
    h.tick(0.5)
    h.peer_send(KA_SC)
    h.tick(0.5)
    assert h.manager.state == ClientState.CONNECTED
    h.manager.stop()
    assert h.manager.state is None  # session destroyed by stop()
    assert h.manager.last_terminal_state == ClientState.DISCONNECTED
    # should have sent a graceful burst
    frames = h.delivered()
    disconnects = [
        f
        for f, _ in frames
        if isinstance(decode_packet(f), Packet)
        and decode_packet(f).packet_type == PacketType.DISCONNECT
    ]
    assert len(disconnects) == 10


def test_lifecycle_max_attempts_stops_reconnecting():
    h = _LifecycleHarness(max_attempts=1)
    h.tick(0.5)
    # never complete the handshake -> timeout -> reconnect attempt
    for _ in range(15):
        h.tick(6.0)
    assert h.manager.attempts == 1
    assert h.manager.last_terminal_state is not None
    assert h.manager.last_terminal_state.value <= 0


def test_lifecycle_reconnect_after_timeout():
    h = _LifecycleHarness()
    h.tick(0.5)
    # never complete -> timeout; reconnect should fire on the next tick
    for _ in range(10):
        h.tick(6.0)
    assert h.manager.attempts >= 2
    assert h.manager.state == ClientState.SENDING_CONNECTION_REQUEST


def payload_contents(frames: list[tuple[bytes, tuple[str, int]]]) -> list[bytes]:
    """Extract application payload bytes from type-5 frames in ``frames``."""
    out: list[bytes] = []
    for data, _ in frames:
        result = decode_packet(data)
        if isinstance(result, Packet) and result.packet_type == PacketType.PAYLOAD:
            out.append(result.content)
    return out
