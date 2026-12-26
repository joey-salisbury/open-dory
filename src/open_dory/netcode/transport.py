"""Transport abstraction for the netcode session.

The session state machine is deliberately transport-independent: it talks
to an injectable :class:`Transport` (`DatagramTransport`) and an injectable
clock, so automated tests run deterministically without real sockets or
wall-clock delays.

Two implementations ship:

* :class:`InMemoryTransport` — deterministic, in-memory datagram endpoint
  (offline tests only, no network I/O).
* :class:`UdpTransport` — concrete non-blocking IPv4 UDP datagram socket
  bound to an ephemeral port, matching ``NetCodeCreateClient`` semantics
  [SOURCE §11.2].  This performs real network I/O and must only be used
  with explicit operator authorization (see the hardware-safety guardrail).

Nothing else in this module performs any network I/O.
"""

from __future__ import annotations

import socket
from collections import deque

from open_dory.netcode.protocol import Address


class DatagramTransport:
    """Abstract datagram transport the session drives.

    * :meth:`receive` drains and returns every datagram currently queued
      (data, source-address pairs), mirroring the native non-blocking
      receive loop that runs until the socket reports EAGAIN.
    * :meth:`send` is fire-and-forget, like the native ``sendto`` whose
      return value is ignored [SOURCE §11.2].
    * :meth:`close` releases the underlying resources (``close(fd)``).
    """

    def receive(self) -> list[tuple[bytes, Address]]:
        raise NotImplementedError

    def send(self, data: bytes, destination: Address) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


class TransportClosedError(RuntimeError):
    """Raised when operating on a transport after :meth:`DatagramTransport.close`.

    The native library never observes this (a destroyed client is simply
    freed); raising loudly here is a deliberate tests-friendly deviation
    that catches lifecycle misuse in Python.
    """


class InMemoryNetwork:
    """Deterministic in-memory datagram network for offline tests.

    Each connected :class:`InMemoryTransport` owns a FIFO inbox.  Datagrams
    sent to an address with no connected endpoint are silently dropped
    (datagram semantics).  :meth:`inject` lets a test deliver a datagram
    from an *arbitrary* source address — used to exercise the client's
    source-address check (§11.5) without any real network.
    """

    def __init__(self) -> None:
        self._inboxes: dict = {}

    def connect(self, address: Address) -> InMemoryTransport:
        """Create and register a new endpoint at ``address``."""
        if address in self._inboxes:
            raise ValueError(f"address already connected: {address}")
        inbox: deque[tuple[bytes, Address]] = deque()
        self._inboxes[address] = inbox
        return InMemoryTransport(self, address, inbox)

    def _deliver(self, data: bytes, source: Address, destination: Address) -> None:
        inbox = self._inboxes.get(destination)
        if inbox is not None:
            inbox.append((bytes(data), source))

    def inject(self, data: bytes, source: Address, destination: Address) -> None:
        """Test hook: deliver ``data`` to ``destination`` as if from ``source``."""
        self._deliver(data, source, destination)

    def _disconnect(self, address: Address) -> None:
        self._inboxes.pop(address, None)


class InMemoryTransport(DatagramTransport):
    """In-memory :class:`DatagramTransport` bound to one address."""

    def __init__(
        self,
        network: InMemoryNetwork,
        address: Address,
        inbox: deque[tuple[bytes, Address]],
    ) -> None:
        self._network = network
        self._address = address
        self._inbox = inbox
        self._closed = False

    @property
    def address(self) -> Address:
        """The ``(host, port)`` this endpoint is bound to."""
        return self._address

    @property
    def closed(self) -> bool:
        """Whether :meth:`close` has been called."""
        return self._closed

    def receive(self) -> list[tuple[bytes, Address]]:
        """Drain all pending datagrams (FIFO), or ``[]`` when idle."""
        if self._closed:
            raise TransportClosedError(f"transport {self._address} is closed")
        received: list[tuple[bytes, Address]] = []
        while self._inbox:
            received.append(self._inbox.popleft())
        return received

    def send(self, data: bytes, destination: Address) -> None:
        """Queue ``data`` for ``destination`` with this endpoint as source."""
        if self._closed:
            raise TransportClosedError(f"transport {self._address} is closed")
        self._network._deliver(data, self._address, destination)

    def close(self) -> None:
        """Deregister; local inbox is discarded."""
        if self._closed:
            return
        self._closed = True
        self._inbox.clear()
        self._network._disconnect(self._address)


class UdpTransport(DatagramTransport):
    """Concrete non-blocking IPv4 UDP datagram transport.

    Binds to ``(bind_address, 0)`` so the operating system assigns an
    ephemeral local port, mirroring ``NetCodeCreateClient`` semantics
    [SOURCE §11.2].  The socket is non-blocking: :meth:`receive` drains
    until the socket reports ``EAGAIN`` and :meth:`send` is fire-and-forget
    ``sendto`` whose return value is ignored, like the native client.

    This performs real network I/O.  It must only be used with explicit
    operator authorization (see the hardware-safety guardrail); it never
    connects to the ROV on its own — the caller supplies the destination.
    """

    def __init__(self, bind_address: str = "0.0.0.0") -> None:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.setblocking(False)
        try:
            self._socket.bind((bind_address, 0))
        except Exception:
            self._socket.close()
            raise
        self._closed = False

    @property
    def address(self) -> Address:
        """The locally bound ``(host, port)`` (ephemeral port assigned by the OS)."""
        host, port = self._socket.getsockname()
        return (str(host), int(port))

    @property
    def closed(self) -> bool:
        """Whether :meth:`close` has been called."""
        return self._closed

    def receive(self) -> list[tuple[bytes, Address]]:
        """Drain all currently queued datagrams, or ``[]`` when idle.

        Non-blocking: returns as soon as the socket reports ``EAGAIN``.
        """
        if self._closed:
            raise TransportClosedError(f"UdpTransport {self.address} is closed")
        received: list[tuple[bytes, Address]] = []
        while True:
            try:
                data, source = self._socket.recvfrom(65535)
            except BlockingIOError:
                break
            except OSError:
                break
            received.append((bytes(data), (str(source[0]), int(source[1]))))
        return received

    def send(self, data: bytes, destination: Address) -> None:
        """Fire-and-forget ``sendto`` to ``destination`` (return value ignored)."""
        if self._closed:
            raise TransportClosedError(f"UdpTransport {self.address} is closed")
        self._socket.sendto(data, destination)

    def close(self) -> None:
        """Release the underlying socket.  Safe to call multiple times."""
        if self._closed:
            return
        self._closed = True
        try:
            self._socket.close()
        except OSError:
            pass
