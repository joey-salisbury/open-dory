"""Transport abstraction for MAVLink reception.

The MAVLink stream is deliberately transport-independent: it talks to an
injectable :class:`MavlinkTransport` and an injectable clock, so automated
tests run deterministically without real sockets or wall-clock delays.

Two implementations ship:

* :class:`InMemoryMavlinkTransport` — deterministic, in-memory datagram
  endpoint (offline tests only, no network I/O).
* :class:`UdpMavlinkTransport` — concrete non-blocking IPv4 UDP datagram
  socket bound to a configurable port (default 14550).  This performs real
  network I/O and must only be used with explicit operator authorization
  (see the hardware-safety guardrail).

Nothing else in this module performs any network I/O.
"""

from __future__ import annotations

import socket
from collections import deque
from typing import Optional

from open_dory.mavlink.exceptions import MavlinkStartupError

Address = tuple[str, int]
"""An IPv4 endpoint as a ``(host, port)`` tuple."""


class MavlinkTransport:
    """Abstract datagram transport the MAVLink stream drives.

    * :meth:`receive` returns every datagram currently queued (data,
      source-address pairs), blocking up to ``timeout`` seconds.
    * :meth:`close` releases the underlying resources.
    """

    def receive(self, timeout: float) -> list[tuple[bytes, Address]]:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def send(self, data: bytes, destination: Address) -> None:
        """Send a complete datagram; raise on failure (optional for receivers)."""
        raise NotImplementedError

    @property
    def closed(self) -> bool:
        raise NotImplementedError


class InMemoryMavlinkTransport(MavlinkTransport):
    """In-memory :class:`MavlinkTransport` for offline tests.

    Datagrams are delivered via :meth:`inject`.  :meth:`receive` returns
    immediately with whatever is queued (no blocking, no busy-spinning).
    """

    def __init__(self) -> None:
        self._inbox: deque[tuple[bytes, Address]] = deque()
        self._closed = False
        self.sent: list[tuple[bytes, Address]] = []

    def inject(self, data: bytes, source: Address) -> None:
        """Test hook: deliver ``data`` as if from ``source``."""
        if self._closed:
            raise RuntimeError("transport is closed")
        self._inbox.append((bytes(data), source))

    def receive(self, timeout: float) -> list[tuple[bytes, Address]]:
        """Drain all pending datagrams (FIFO), or ``[]`` when idle.

        The ``timeout`` parameter is accepted for interface compatibility
        but this transport never blocks.
        """
        if self._closed:
            raise RuntimeError("transport is closed")
        received: list[tuple[bytes, Address]] = []
        while self._inbox:
            received.append(self._inbox.popleft())
        return received

    def close(self) -> None:
        self._closed = True
        self._inbox.clear()

    def send(self, data: bytes, destination: Address) -> None:
        """Record a simulated send without opening a socket."""
        if self._closed:
            raise RuntimeError("transport is closed")
        self.sent.append((bytes(data), destination))

    @property
    def closed(self) -> bool:
        return self._closed


class UdpMavlinkTransport(MavlinkTransport):
    """Concrete non-blocking IPv4 UDP datagram transport.

    Binds to ``(bind_address, port)`` and receives datagrams with a socket
    receive timeout.  The socket is non-blocking between receives so that
    shutdown is prompt.

    This performs real network I/O.  It must only be used with explicit
    operator authorization (see the hardware-safety guardrail).
    """

    def __init__(self, bind_address: str = "0.0.0.0", port: int = 14550) -> None:
        self._bind_address = bind_address
        self._port = port
        self._socket: Optional[socket.socket] = None
        self._closed = False
        self._open_socket()

    def _open_socket(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            try:
                exclusive_addr_use = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
                if exclusive_addr_use is not None:
                    sock.setsockopt(socket.SOL_SOCKET, exclusive_addr_use, 1)
            except (AttributeError, OSError):
                pass
            sock.bind((self._bind_address, self._port))
            sock.settimeout(0.5)
        except Exception:
            sock.close()
            raise MavlinkStartupError(
                f"failed to bind UDP {self._bind_address}:{self._port}"
            ) from None
        self._socket = sock

    @property
    def address(self) -> Address:
        """The locally bound ``(host, port)``."""
        assert self._socket is not None
        host, port = self._socket.getsockname()
        return (str(host), int(port))

    @property
    def closed(self) -> bool:
        return self._closed

    def receive(self, timeout: float) -> list[tuple[bytes, Address]]:
        """Receive one datagram, blocking up to ``timeout`` seconds.

        Returns ``[(data, source)]`` or ``[]`` on timeout.
        """
        if self._closed:
            raise RuntimeError("transport is closed")
        assert self._socket is not None
        self._socket.settimeout(timeout)
        try:
            data, source = self._socket.recvfrom(65535)
        except TimeoutError:
            return []
        except OSError:
            if self._closed:
                return []
            raise
        return [(bytes(data), (str(source[0]), int(source[1])))]

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
            self._socket = None

    def send(self, data: bytes, destination: Address) -> None:
        """Send using the receive socket; reject short sends and closed use."""
        if self._closed or self._socket is None:
            raise RuntimeError("transport is closed")
        if self._socket.sendto(data, destination) != len(data):
            raise OSError("short MAVLink datagram send")

    def send_bounded(self, data: bytes, destination: Address) -> None:
        """One nonblocking motor send; no wait/retry or application lock required.

        The session worker owns socket use, so restoring the receive timeout
        cannot race another socket operation. Would-block is a terminal send
        failure, not queued work. This is not a hard-real-time OS guarantee.
        """
        if self._closed or self._socket is None:
            raise RuntimeError("transport is closed")
        timeout = self._socket.gettimeout()
        self._socket.setblocking(False)
        try:
            if self._socket.sendto(data, destination) != len(data):
                raise OSError("short motor datagram send")
        finally:
            self._socket.settimeout(timeout)
