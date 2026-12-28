"""Transport-abstracted client session state machine (clean-room netcode).

Faithful reimplementation of the semantics of ``libnetcode_client.so``
documented in ``docs/protocol/native-interoperability.md`` §10-§11, from
decompilation [SOURCE] with capture-corroborated behavior [VERIFIED] where
noted.  The one deliberate API difference: this class never performs I/O
itself — it drives an injected :class:`~open_dory.netcode.transport.DatagramTransport`
and an injected clock, so the whole state machine is deterministically
testable offline (§11.10 acceptance criteria).

Tick order per decompiled ``NetCodeUpdateClient`` @ 0x10561c [SOURCE §11.5]:
receive → send (at most one frame, gated by 0.1 s) → housekeeping
(should-disconnect / 5 s silence timeout).  Timeout in state ``s`` lands in
``~s`` (−2/−3/−4); denial lands in −1; server-initiated disconnect lands
in 0; the graceful client disconnect emits 10 redundant zero-content type-6
frames and lands in 0.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from typing import Callable, Optional

from open_dory.netcode.codec import (
    Packet,
    Rejection,
    decode_packet,
    encode_disconnect,
    encode_keepalive,
    encode_payload,
    encode_request,
    encode_response,
)
from open_dory.netcode.protocol import (
    CLIENT_INBOUND_TYPES,
    DISCONNECT_BURST_COUNT,
    PREPARE_SENT_ARM_SECONDS,
    STARTUP_TIMER_OFFSET_SECONDS,
    TIMEOUT_FINAL_STATES,
    Address,
    ClientState,
    PacketType,
    parse_address,
    state_name,
)
from open_dory.netcode.transport import DatagramTransport


class NetcodeSession:
    """One netcode client connection instance (``NetCodeCreateClient``)."""

    def __init__(
        self,
        transport: DatagramTransport,
        *,
        clock: Callable[[], float] = time.monotonic,
        timeout_seconds: float = 5.0,
        send_gate_seconds: float = 0.1,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        """Create a session bound to ``transport``; state is ``disconnected``.

        ``clock`` must be injectable for deterministic tests; the native
        equivalent receives time from its Java caller every tick.  Timers
        are initialized to ``now - 1000`` exactly like the native client
        [SOURCE §11.2] (no spurious gates; irrelevant while disconnected).
        """
        self._transport = transport
        self._clock = clock
        self._timeout = float(timeout_seconds)
        self._gate = float(send_gate_seconds)
        self._log = logger or logging.getLogger("open_dory.netcode.session")
        now = float(clock())
        self._state = ClientState.DISCONNECTED
        self._last_sent = now - STARTUP_TIMER_OFFSET_SECONDS
        self._last_received = now - STARTUP_TIMER_OFFSET_SECONDS
        self._sequence = 0
        self._server: Optional[Address] = None
        self._challenge_content = b""
        self._keepalive_value = 0
        self._should_disconnect = False
        self._disconnect_reason = 0
        self._payloads: deque[bytes] = deque()
        self._closed = False

    # --- introspection ----------------------------------------------------

    @property
    def local_address(self) -> Optional[Address]:
        """Actual transport binding where the transport exposes it."""
        return getattr(self._transport, "address", None)

    @property
    def state(self) -> ClientState:
        """Current state (``GetState``; Java polls for ``CONNECTED``)."""
        return self._state

    @property
    def state_name(self) -> str:
        """Native log/string name of the current state."""
        return state_name(int(self._state))

    @property
    def server_address(self) -> Optional[Address]:
        """Configured server endpoint, or ``None`` when unset/cleared."""
        return self._server

    @property
    def next_sequence(self) -> int:
        """Diagnostic: the value the next transmitted packet will consume."""
        return self._sequence

    @property
    def keepalive_value(self) -> int:
        """u64 carried by the accepting server keepalive (client +0x40)."""
        return self._keepalive_value

    @property
    def closed(self) -> bool:
        """Whether :meth:`close` has been called."""
        return self._closed

    # --- lifecycle ---------------------------------------------------------

    def prepare_connect(self, server_address: str) -> None:
        """Arm a connection attempt to ``"host:port"`` [SOURCE §11.5].

        Mirrors ``NetCodeClientPrepareConnect``: a graceful disconnect of any
        live session first (10-frame burst), then clear connection data,
        pre-arm ``last_sent = now - 1`` so the first request goes out on the
        very next :meth:`update`, and enter ``sending connection request``.
        ``PrepareConnect`` itself sends nothing.
        """
        self._require_open()
        host, port = parse_address(server_address)
        if self._state.value > 0:
            self._disconnect(graceful=True)
        self._should_disconnect = False
        self._disconnect_reason = 0
        self._challenge_content = b""
        self._keepalive_value = 0
        self._payloads.clear()
        self._server = (host, port)
        now = float(self._clock())
        self._last_sent = now - PREPARE_SENT_ARM_SECONDS
        self._last_received = now
        self._set_state(ClientState.SENDING_CONNECTION_REQUEST)

    def update(self) -> None:
        """Run one native update tick [SOURCE §11.5] (``NetCodeUpdateClient``).

        Order: receive (drain + validate + dispatch) → send (state-driven,
        at most one frame, 0.1 s gate, strict ``now > last_sent + gate``) →
        housekeeping (should-disconnect, then 5 s silence timeout → ``~state``).
        The Java caller drives this every 0.5 s; cadence is owned by the
        caller, never by this class.
        """
        self._require_open()
        self._receive_packets()
        self._send_packets()
        self._housekeeping()

    def send_payload(self, data: bytes) -> bool:
        """Send one application payload (``NetCodeClientSendData``) [SOURCE §11.4].

        Returns ``True`` when dispatched.  When the session is not
        ``connected`` the native logs ``"can only send data after
        DORY_CONNECTED"`` and drops the send silently — mirrored here as
        ``False`` plus a log.  Size 1..1300 is enforced by the codec.
        """
        self._require_open()
        if self._state != ClientState.CONNECTED or self._server is None:
            self._log.debug(
                "can only send data after DORY_CONNECTED (state %s)",
                self.state_name,
            )
            return False
        frame = encode_payload(self._consume_sequence(), data)
        self._transport.send(frame, self._server)
        self._last_sent = float(self._clock())
        return True

    def receive_payload(self) -> Optional[bytes]:
        """Pop the next queued inbound payload (FIFO), or ``None``.

        Mirror of the JNI payload queue: duplicates are **not** deduplicated
        here — both acceptance payloads observed per session are queued
        [VERIFIED §11.8]; the app layer latches its accepted flag instead.
        """
        if self._payloads:
            return self._payloads.popleft()
        return None

    def disconnect(self) -> None:
        """Disconnect (``NetCodeClientDisconnect_(client, 0, 1)``) [SOURCE §11.6].

        With a live session (state > 0): log, send 10 redundant zero-content
        type-6 frames (consecutive sequence numbers, each frame refreshing
        ``last_sent``, bypassing the 0.1 s gate), then reset connection
        data and settle in ``disconnected``.  When state <= 0 nothing is
        sent.  Re-preparation while connected runs the same burst
        (``PrepareConnect`` calls ``Disconnect_`` first).
        """
        self._require_open()
        self._disconnect(graceful=True)

    def close(self) -> None:
        """Destroy the client (``NetCodeDestroyClient``) [SOURCE §11.6].

        Graceful disconnect (burst included, when live) plus transport
        close and payload-queue drain.  Any further :meth:`update` or
        :meth:`send_payload` raises ``RuntimeError``.
        """
        if self._closed:
            return
        try:
            self.disconnect()
        finally:
            self._payloads.clear()
            try:
                self._transport.close()
            finally:
                self._closed = True

    # --- internals -----------------------------------------------------------

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("session is closed")

    def _consume_sequence(self) -> int:
        """Consume the global counter value, then increment [SOURCE §11.4].

        Wire-proven: the request consumes 0 without serializing it, so the
        response carries 1, the first keepalive 2, the first payload 3
        [VERIFIED §11.1].
        """
        value = self._sequence
        self._sequence += 1
        return value

    def _set_state(self, new_state: ClientState) -> None:
        if new_state != self._state:
            self._log.debug(
                "client changed state from '%s' to '%s'",
                self.state_name,
                state_name(int(new_state)),
            )
        self._state = new_state

    def _receive_packets(self) -> None:
        """Drain, validate, and dispatch every pending datagram [SOURCE §11.5]."""
        for data, source in self._transport.receive():
            result = decode_packet(data, allowed_types=CLIENT_INBOUND_TYPES)
            if isinstance(result, Rejection):
                self._log.debug(
                    "dropped invalid packet: %s (%s)",
                    result.reason.value,
                    result.detail,
                )
                continue
            server = self._server
            # Source-address check: every processed packet must come from
            # the configured server address [SOURCE §11.5, NetCodeAddressEqual].
            if server is None or source != server:
                self._log.debug("dropped packet from unexpected source %s", source)
                continue
            self._dispatch(result)

    def _dispatch(self, packet: Packet) -> None:
        """Inbound dispatch, verbatim guard table [SOURCE §11.5, §10.3].

        Denied: states 1-2; challenge: state 1; keepalive: states 2-3;
        payload and server disconnect: state 3.  Every *accepted* packet
        refreshes ``last_received``; packets failing their state guard are
        ignored without side effects (decompiled dispatcher behavior).
        """
        state_value = int(self._state)
        now = float(self._clock())
        if packet.packet_type == PacketType.DENIED:
            if state_value in (1, 2):
                self._should_disconnect = True
                self._disconnect_reason = -1  # 0xffffffff
                self._last_received = now
        elif packet.packet_type == PacketType.CHALLENGE:
            if state_value == 1:
                self._log.debug(
                    "client received connection challenge packet from server"
                )
                self._challenge_content = packet.content
                self._last_received = now
                self._set_state(ClientState.SENDING_CONNECTION_RESPONSE)
        elif packet.packet_type == PacketType.KEEPALIVE:
            if state_value == 2:
                self._timeout = 5.0  # re-set on acceptance [SOURCE §11.5]
                self._last_received = now
                self._keepalive_value = int.from_bytes(packet.content[:8], "little")
                self._set_state(ClientState.CONNECTED)
                self._log.debug("client connected to server")
            elif state_value == 3:
                self._last_received = now
        elif packet.packet_type == PacketType.PAYLOAD:
            if state_value == 3:
                self._last_received = now
                self._payloads.append(packet.content)
        elif packet.packet_type == PacketType.DISCONNECT:
            if state_value == 3:
                self._log.debug("client received disconnect packet from server")
                self._should_disconnect = True
                self._disconnect_reason = 0
                self._last_received = now

    def _send_packets(self) -> None:
        """State-driven sends: at most one frame per tick [SOURCE §11.5].

        State 1 re-sends the request, state 2 the response, state 3 a
        keepalive (client zeros) — each only when
        ``now > last_sent + 0.1`` (strict).  Every send consumes one
        global sequence counter value; request frames serialize none of it.
        """
        state_value = int(self._state)
        server = self._server
        if state_value not in (1, 2, 3) or server is None:
            return
        now = float(self._clock())
        if not now > self._last_sent + self._gate:
            return
        if state_value == 1:
            self._consume_sequence()  # consumed but not serialized
            frame = encode_request()
        elif state_value == 2:
            frame = encode_response(self._consume_sequence(), self._challenge_content)
        else:
            frame = encode_keepalive(self._consume_sequence(), 0, 0)
        self._transport.send(frame, server)
        self._last_sent = now

    def _housekeeping(self) -> None:
        """Post-send housekeeping [SOURCE §11.5, decompiled UpdateClient].

        should_disconnect (set by the dispatcher) wins over timeout; the
        final state is the dispatcher's reason (−1 denial, 0 server
        disconnect).  Otherwise, states 1-3 that hear nothing for longer
        than the 5 s timeout settle in ``~state`` (−2/−3/−4, strict >).
        Both paths reset all connection data; the error state itself
        persists (the caller observes it and drives reconnection).
        """
        state_value = int(self._state)
        now = float(self._clock())
        if self._should_disconnect:
            self._log.debug(
                "client should disconnect -> %s",
                state_name(self._disconnect_reason),
            )
            if state_value > 0:
                self._log.debug("client disconnected")
                self._reset_connection_data(ClientState(self._disconnect_reason))
        elif state_value in (1, 2, 3) and self._timeout > 0.0:
            if now > self._last_received + self._timeout:
                final_state = TIMEOUT_FINAL_STATES[state_value]
                self._log.debug(
                    "client connect failed. %s", state_name(int(final_state))
                )
                if state_value > 0:
                    self._log.debug("client disconnected")
                    self._reset_connection_data(final_state)

    def _disconnect(self, graceful: bool) -> None:
        """``NetCodeClientDisconnect_`` [SOURCE §11.6]: burst + reset, live only.

        The guard is ``state > 0`` (all call sites pass reason 0, and no
        positive state equals it).  Sequence ambiguity note: the decompiled
        burst increments the counter *before* each write while the payload
        path consumes-then-writes; the wire difference is one unit on the
        first burst frame and is invisible without a live observation —
        this implementation uses the consume-then-write convention with
        consecutive numbers, matching the documented "consecutive
        sequence numbers" behavior.
        """
        state_value = int(self._state)
        server = self._server
        if state_value <= 0:
            return
        self._log.debug("client disconnected")
        if graceful and server is not None:
            self._log.debug("client sent disconnect packets to server")
            for index in range(DISCONNECT_BURST_COUNT):
                self._log.debug("client sent disconnect packet %d", index)
                frame = encode_disconnect(self._consume_sequence())
                self._transport.send(frame, server)
                self._last_sent = float(self._clock())
        self._reset_connection_data(ClientState.DISCONNECTED)

    def _reset_connection_data(self, final_state: ClientState) -> None:
        """``NetCodeClientResetConnectionData_`` [SOURCE §11.5].

        Zeroes sequence counter, keepalive value, challenge content, and
        server target; clears should_disconnect/reason; re-arms timers
        (``last_sent = now - 1``, ``last_received = now``); drains the
        payload queue; settles in ``final_state`` (the native passes the
        caller's reason / ``~state`` / 0 through to its SetState call).
        """
        self._sequence = 0
        self._keepalive_value = 0
        self._challenge_content = b""
        self._server = None
        self._should_disconnect = False
        self._disconnect_reason = 0
        self._last_sent = float(self._clock()) - PREPARE_SENT_ARM_SECONDS
        self._last_received = float(self._clock())
        self._payloads.clear()
        self._set_state(final_state)
