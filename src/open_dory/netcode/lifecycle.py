"""App-level netcode session lifecycle manager.

Clean-room equivalent of the Go2 app's ``R2.c`` NetcodePresenter loop
(the ``cameraManager`` HandlerThread that drives the native client):
create-or-retry on setup failure, re-preparation when the session settles
in a terminal state (``state <= 0``), the app-layer try-connect /
acceptance handshake, and graceful shutdown [SOURCE S20/S22,
``docs/protocol/native-interface.md``; VERIFIED where captures confirm].

Like :class:`~open_dory.netcode.session.NetcodeSession`, this class is
fully passive: the caller invokes :meth:`NetcodeSessionManager.tick` and
controls time.  The production caller eventually runs a 0.5 s loop
[VERIFIED capture cadence]; tests drive ticks directly with a manual clock.
No threads and no sleeps live in this module.

App-layer message set: across *both* entire captures the payload channel
carried only the try-connect ``{"id":0,"address":"192.168.1.88:1000"}``
(C→S) and the acceptance ``{"id":1,"ackTo":0}`` (S→C) [VERIFIED §11.8]
— nothing else is required for session maintenance.  The try-connect
``address`` value is unknown server-side (Q21): it defaults to the
observed constant and stays configurable.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Callable, Optional

from open_dory.netcode.protocol import Address, ClientState, parse_address
from open_dory.netcode.session import NetcodeSession
from open_dory.netcode.transport import DatagramTransport

DEFAULT_SERVER_ADDRESS = "192.168.1.1:40000"
"""Default Dory native server endpoint [VERIFIED both captures]."""

DEFAULT_TRY_CONNECT_ADDRESS = "192.168.1.88:1000"
"""Observed try-connect ``address`` value [VERIFIED §11.8]; server-side
semantics unknown (Q21) — configurable until hardware testing."""

TRY_CONNECT_ID = 0
"""App-layer message id of the try-connect request [VERIFIED §11.8]."""


class NetcodeSessionManager:
    """Drives one :class:`NetcodeSession` through the app-level lifecycle."""

    def __init__(
        self,
        transport_factory: Callable[[], DatagramTransport],
        *,
        server_address: str = DEFAULT_SERVER_ADDRESS,
        clock: Callable[[], float] = time.monotonic,
        try_connect_address: str = DEFAULT_TRY_CONNECT_ADDRESS,
        max_attempts: Optional[int] = None,
        on_accepted: Optional[Callable[[bytes], None]] = None,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        """``transport_factory`` builds a fresh transport per connection
        attempt (create-or-retry: a raising factory is retried on the next
        tick).  ``max_attempts=None`` mirrors the Go2 loop's unlimited
        retry behavior; set a number to stop after that many connection
        attempts.  ``on_accepted`` fires exactly once with the acceptance
        payload when the try-connect handshake completes.
        """
        self._transport_factory = transport_factory
        self._server_address_text = server_address
        self._server: Address = parse_address(server_address)
        self._clock = clock
        self._try_connect_payload = json.dumps(
            {"id": TRY_CONNECT_ID, "address": try_connect_address},
            separators=(",", ":"),
        ).encode("ascii")
        self._max_attempts = max_attempts
        self._on_accepted = on_accepted
        self._log = logger or logging.getLogger("open_dory.netcode.lifecycle")
        self._session: Optional[NetcodeSession] = None
        self._accepted = False
        self._attempts = 0
        self._stopped = False
        self._last_terminal_state: Optional[ClientState] = None

    # --- introspection ------------------------------------------------------

    @property
    def state(self) -> Optional[ClientState]:
        """Live session state, or ``None`` between attempts / after stop."""
        return self._session.state if self._session is not None else None

    @property
    def accepted(self) -> bool:
        """Whether the try-connect/acceptance handshake has latched."""
        return self._accepted

    @property
    def attempts(self) -> int:
        """Number of connection attempts started so far."""
        return self._attempts

    @property
    def last_terminal_state(self) -> Optional[ClientState]:
        """Last terminal state observed before a teardown, if any."""
        return self._last_terminal_state

    @property
    def session(self) -> Optional[NetcodeSession]:
        """The live session handle (diagnostics/tests)."""
        return self._session

    # --- driving ------------------------------------------------------------

    def tick(self) -> None:
        """One app-loop iteration (nominal 0.5 s cadence, caller-owned).

        Per-iteration semantics (R2.c model [SOURCE], ordering pinned so
        the captured duplicate-try-connect pattern is reproduced):

        1. No live session → create-or-retry: build a transport (failure
           logs and defers to the next tick), prepare the connection, and
           return (``PrepareConnect`` sends nothing; the first request
           goes out on the next update tick [SOURCE §11.5]).
        2. Otherwise update the session (receive → send → housekeeping).
        3. While connected and not yet accepted, send the try-connect
           payload — even if an acceptance arrived in step 2, because the
           Go2 loop sends before it drains (the captures show exactly two
           try-connects per session [VERIFIED §11.8]).
        4. Drain queued payloads and latch acceptance once
           (``ackTo == 0``).
        5. Terminal state (``<= 0``) → record it, destroy the session
           (no burst: the disconnect path is state-gated), reconnect on a
           later tick while attempts remain.
        """
        if self._stopped:
            return
        if self._session is None:
            if not self._attempts_available():
                return
            self._attempts += 1
            try:
                transport = self._transport_factory()
            except Exception as exc:  # create-or-retry [SOURCE §11.2]
                self._log.debug("client create failed; retrying: %s", exc)
                return
            session = NetcodeSession(transport, clock=self._clock)
            session.prepare_connect(self._server_address_text)
            self._session = session
            return
        session = self._session
        session.update()
        state = session.state
        if state == ClientState.CONNECTED and not self._accepted:
            session.send_payload(self._try_connect_payload)
        self._drain_payloads(session)
        if state.value <= 0:
            self._accepted = False
            self._last_terminal_state = state
            session.close()  # DestroyClient; state-gated, no burst here
            self._session = None

    def stop(self) -> None:
        """Shut down: graceful disconnect (type-6 burst when live)."""
        if self._stopped:
            return
        session = self._session
        try:
            if session is not None:
                session.close()
                self._last_terminal_state = self._last_terminal_state or (
                    ClientState.DISCONNECTED
                )
        finally:
            self._accepted = False
            self._session = None
            self._stopped = True

    # --- internals ----------------------------------------------------------

    def _attempts_available(self) -> bool:
        if self._max_attempts is None:
            return True
        return self._attempts < self._max_attempts

    def _drain_payloads(self, session: NetcodeSession) -> None:
        while True:
            payload = session.receive_payload()
            if payload is None:
                return
            if self._accepted:
                self._log.debug("ignoring extra payload %r", payload)
                continue
            try:
                message = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._log.debug("unparseable payload %r: %s", payload, exc)
                continue
            if isinstance(message, dict) and message.get("ackTo") == TRY_CONNECT_ID:
                self._accepted = True
                self._log.debug("session accepted")
                if self._on_accepted is not None:
                    self._on_accepted(payload)
