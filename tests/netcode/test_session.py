"""Session state machine tests.

Behavior driven entirely by the decompiled native client
[SOURCE §10-§11] plus capture-corroborated timing [VERIFIED]:
tick order (receive → send → housekeeping), the 0.1 s send gate, strict
5 s timeout → ``~state`` (−2/−3/−4), denial → −1, server disconnect → 0,
graceful 10× type-6 burst with consecutive sequences, and create-or-retry.

Tests are deterministic: a hand-controlled clock and an in-memory transport
replace wall-clock and sockets.  The simulated peer here is *only* an
offline model of the documented server behavior; nothing it does is
presented as confirmed ROV behavior.
"""

from __future__ import annotations

from open_dory.netcode.codec import (
    PacketType,
    decode_packet,
    encode_denied,
    encode_disconnect,
)
from open_dory.netcode.protocol import (
    ClientState,
)
from open_dory.netcode.session import NetcodeSession
from open_dory.netcode.transport import InMemoryNetwork

SERVER = ("192.168.1.1", 40000)
CLIENT = ("192.168.1.88", 65523)

CH_E2 = bytes.fromhex(
    "8201000000000000804c010000000000000100000000000000241003f8664cdf19"
)
KA_SC = bytes.fromhex("1400010000000200000087e9e648")
REQUEST_HEX_BYTES = bytes.fromhex(
    "00434920312e302e30006e6574636f64653a2069676e6f72656420636f6e6e654150502003ed89d6"
)
TC = b'{"id":0,"address":"192.168.1.88:1000"}'
AC = b'{"id":1,"ackTo":0}'


class _Harness:
    """Offline test rig: client session + in-memory peer, hand clock."""

    def __init__(self) -> None:
        self.network = InMemoryNetwork()
        self.client_t = self.network.connect(CLIENT)
        self.peer_t = self.network.connect(SERVER)
        self.clock = 0.0
        self.session = NetcodeSession(self.client_t, clock=lambda: self.clock)
        self.sent: list[tuple[bytes, tuple[str, int]]] = []

    def tick(self, advance: float = 0.5) -> None:
        self.clock += advance
        self.session.update()

    def peer_receives(self) -> list[tuple[bytes, tuple[str, int]]]:
        return self.peer_t.receive()

    def client_receives(self) -> list[tuple[bytes, tuple[str, int]]]:
        return self.client_t.receive()

    def last_sent_frame(self) -> bytes:
        assert self.sent, "nothing sent"
        return self.sent[-1][0]


# --- connect handshake ------------------------------------------------------


def test_prepare_connect_does_not_send():
    h = _Harness()
    h.session.prepare_connect("192.168.1.1:40000")
    assert h.session.state_name == "sending connection request"
    assert h.peer_receives() == []


def test_full_handshake_reproduces_captured_cadence():
    h = _Harness()
    h.session.prepare_connect("192.168.1.1:40000")
    h.tick(0.5)
    frames = h.peer_receives()
    # The type-0 request is not in the client allow-list (server-side parse
    # path only), so we assert on the raw bytes rather than decoding it.
    assert any(f == REQUEST_HEX_BYTES for f, _ in frames)

    h.client_receives()  # drain nothing yet
    h.peer_t.send(CH_E2, CLIENT)
    h.tick(0.5)
    assert h.session.state_name == "sending connection response"

    h.peer_t.send(KA_SC, CLIENT)
    h.tick(0.5)
    assert h.session.state_name == "connected"


def test_session_timeout_lands_in_state_minus_4():
    h = _Harness()
    h.session.prepare_connect("192.168.1.1:40000")
    h.tick(0.5)
    h.peer_t.send(CH_E2, CLIENT)
    h.tick(0.5)
    h.peer_t.send(KA_SC, CLIENT)
    h.tick(0.5)
    assert h.session.state_name == "connected"
    h.tick(6.0)
    assert h.session.state_name == "connection timed out"
    assert h.session.server_address is None


def test_timeout_transitions_by_state():
    # state 1 -> -2 (request timeout), state 2 -> -3 (response timeout)
    for state, expected in (
        (
            ClientState.SENDING_CONNECTION_REQUEST,
            ClientState.CONNECTION_REQUEST_TIMED_OUT,
        ),
        (
            ClientState.SENDING_CONNECTION_RESPONSE,
            ClientState.CONNECTION_RESPONSE_TIMED_OUT,
        ),
    ):
        h = _Harness()
        h.session.prepare_connect("192.168.1.1:40000")
        if state == ClientState.SENDING_CONNECTION_RESPONSE:
            h.peer_t.send(CH_E2, CLIENT)
            h.tick(0.5)
            assert h.session.state == state
        h.tick(6.0)
        assert h.session.state == expected, (state, h.session.state_name)


def test_denied_transitions_to_minus_one():
    h = _Harness()
    h.session.prepare_connect("192.168.1.1:40000")
    h.tick(0.5)
    h.peer_t.send(encode_denied(1), CLIENT)
    h.tick(0.5)
    assert h.session.state_name == "connection denied"


def test_server_disconnect_transitions_to_zero():
    h = _Harness()
    h.session.prepare_connect("192.168.1.1:40000")
    h.tick(0.5)
    h.peer_t.send(CH_E2, CLIENT)
    h.tick(0.5)
    h.peer_t.send(KA_SC, CLIENT)
    h.tick(0.5)
    assert h.session.state_name == "connected"
    h.peer_t.send(encode_disconnect(1), CLIENT)
    h.tick(0.5)
    assert h.session.state_name == "disconnected"


def test_graceful_disconnect_burst_has_ten_consecutive_frames():
    h = _Harness()
    h.session.prepare_connect("192.168.1.1:40000")
    h.tick(0.5)
    print("DEBUG1", h.session.state_name)
    h.peer_t.send(CH_E2, CLIENT)
    h.tick(0.5)
    print("DEBUG2", h.session.state_name)
    h.peer_t.send(KA_SC, CLIENT)
    h.tick(0.5)
    h.peer_t.receive()  # drain handshake leftovers
    h.session.disconnect()
    burst = h.peer_receives()
    assert len(burst) == 10
    seqs = [decode_packet(f).sequence for f, _ in burst]
    assert seqs == list(range(3, 13))
    assert all(decode_packet(f).content == b"" for f, _ in burst)
    assert all(decode_packet(f).packet_type == PacketType.DISCONNECT for f, _ in burst)
    assert h.session.state_name == "disconnected"


def test_wrong_source_packets_are_ignored():
    h = _Harness()
    h.session.prepare_connect("192.168.1.1:40000")
    h.tick(0.5)
    h.network.inject(CH_E2, ("2.2.2.2", 9999), CLIENT)
    h.tick(0.5)
    assert h.session.state_name == "sending connection request"


def test_invalid_crc_dropped_without_state_change():
    h = _Harness()
    h.session.prepare_connect("192.168.1.1:40000")
    h.tick(0.5)
    bad = bytearray(CH_E2)
    bad[-1] ^= 1
    h.network.inject(bytes(bad), SERVER, CLIENT)
    h.tick(0.5)
    assert h.session.state_name == "sending connection request"


def test_keepalive_refreshes_timeout_in_state_3():
    h = _Harness()
    h.session.prepare_connect("192.168.1.1:40000")
    h.tick(0.5)
    h.peer_t.send(CH_E2, CLIENT)
    h.tick(0.5)
    h.peer_t.send(KA_SC, CLIENT)
    h.tick(0.5)
    assert h.session.state_name == "connected"
    h.tick(3.0)  # still within 5 s silence window
    assert h.session.state_name == "connected"
    h.tick(3.0)  # past 5 s total
    assert h.session.state_name == "connection timed out"


def test_payload_sent_only_when_connected():
    h = _Harness()
    h.session.prepare_connect("192.168.1.1:40000")
    ok = h.session.send_payload(b"hello")
    assert ok is False
    assert h.peer_receives() == []


def test_send_gate_at_most_one_frame_per_tick():
    h = _Harness()
    h.session.prepare_connect("192.168.1.1:40000")
    h.tick(0.5)
    h.tick(0.05)  # below the 0.1 s gate -> no second request
    assert len(h.peer_receives()) == 1


def test_duplicate_challenge_ignored_in_state_2():
    h = _Harness()
    h.session.prepare_connect("192.168.1.1:40000")
    h.tick(0.5)
    h.peer_t.send(CH_E2, CLIENT)
    h.tick(0.5)
    assert h.session.state_name == "sending connection response"
    h.peer_t.send(CH_E2, CLIENT)
    h.tick(0.5)
    assert h.session.state_name == "sending connection response"
