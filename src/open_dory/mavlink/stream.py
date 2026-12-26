"""Public MavlinkStream API for the Chasing Dory MAVLink module.

Receives Dory MAVLink v1 telemetry over UDP port 14550 in receive-only
mode.  No outbound MAVLink messages are sent in Stage 4.

Thread safety: all public methods are thread-safe.  Health and telemetry
snapshots are taken under a lock and are consistent at the moment of the
call.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from types import TracebackType
from typing import Optional

from open_dory.mavlink.exceptions import MavlinkStreamClosedError
from open_dory.mavlink.parser import MavlinkMessage, MavlinkParser
from open_dory.mavlink.telemetry import (
    MavlinkHealth,
    TelemetrySnapshot,
    TelemetryState,
)
from open_dory.mavlink.transport import MavlinkTransport, UdpMavlinkTransport

DEFAULT_PORT = 14550
"""Default Dory MAVLink UDP port."""

_DEFAULT_QUEUE_SIZE = 16
"""Maximum number of decoded messages buffered before dropping the oldest."""

_RECEIVE_TIMEOUT = 0.5
"""Seconds the receiver thread blocks on each transport receive call."""

_SHUTDOWN_JOIN_TIMEOUT = 5.0
"""Seconds to wait for the receiver thread to terminate on stop()."""


class MavlinkStream:
    """Receives Dory MAVLink v1 telemetry over UDP 14550 (receive-only).

    Provides a simple start/receive/stop lifecycle. Decoded messages are
    delivered as :class:`MavlinkMessage` objects. Telemetry state (vehicle
    identity, heartbeat, health) is maintained independently of consumer
    message retrieval.

    Args:
        host: Local interface to bind. Defaults to ``"0.0.0.0"``.
        port: UDP port to listen on. Defaults to 14550.
        transport: Optional injectable transport. When omitted, a
            :class:`UdpMavlinkTransport` is created on :meth:`start`.
        parser: Optional injectable parser. When omitted, a
            :class:`MavlinkParser` is created on :meth:`start`.

    Example::

        stream = MavlinkStream()
        try:
            stream.start()
            while True:
                msg = stream.receive_message(timeout=1.0)
                if msg is None:
                    continue  # no message yet; check health/telemetry
                # msg.msg_name == "HEARTBEAT", etc.
        finally:
            stream.close()
    """

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = DEFAULT_PORT,
        transport: Optional[MavlinkTransport] = None,
        parser: Optional[MavlinkParser] = None,
    ) -> None:
        if port < 1 or port > 0xFFFF:
            raise ValueError(f"port must be in 1..65535: {port}")
        self._host = host
        self._port = port
        self._injected_transport = transport
        self._injected_parser = parser
        self._queue: queue.Queue[Optional[MavlinkMessage]] = queue.Queue(
            maxsize=_DEFAULT_QUEUE_SIZE
        )
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._transport: Optional[MavlinkTransport] = None
        self._parser: Optional[MavlinkParser] = None
        self._state = TelemetryState()
        self._health = MavlinkHealth()
        self._start_time: Optional[float] = None
        self._closed = False
        self._log = logging.getLogger("open_dory.mavlink.stream")

    # --- properties ------------------------------------------------------

    @property
    def running(self) -> bool:
        """True if the receiver thread is currently alive."""
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    @property
    def health(self) -> MavlinkHealth:
        """Thread-safe snapshot of current MAVLink connection health."""
        snapshot, health = self._state.snapshot()
        # Capture running outside the lock to avoid nested lock acquisition
        # (threading.Lock is not reentrant).
        is_receiving = self.running
        with self._lock:
            health.is_receiving = is_receiving
        return health

    @property
    def telemetry(self) -> TelemetrySnapshot:
        """Thread-safe snapshot of current telemetry state."""
        snapshot, _health = self._state.snapshot()
        return snapshot

    # --- lifecycle -------------------------------------------------------

    def start(self) -> None:
        """Start the receiver thread and begin receiving MAVLink datagrams.

        Idempotent: calling ``start`` on an already-running stream is a
        no-op.  A closed stream cannot be restarted.  A stopped (but not
        closed) stream can be restarted; queue, parser, vehicle identity,
        and telemetry state are reset for a fresh session.
        """
        with self._lock:
            if self._closed:
                raise MavlinkStreamClosedError("mavlink stream is closed")
            if self._thread is not None and self._thread.is_alive():
                return  # already running

            self._stop_event.clear()
            self._purge_queue_locked()
            self._state = TelemetryState()
            self._health = MavlinkHealth()
            self._start_time = time.monotonic()

            self._transport = self._injected_transport
            if self._transport is None:
                self._transport = UdpMavlinkTransport(
                    bind_address=self._host, port=self._port
                )
            self._parser = self._injected_parser
            if self._parser is None:
                self._parser = MavlinkParser()
            # Injected parsers must not retain data from another session/owner.
            self._parser.reset()

            self._thread = threading.Thread(
                target=self._run_receiver,
                name="open_dory.mavlink.receiver",
                daemon=True,
            )
            self._thread.start()

    def receive_message(self, timeout: float = 1.0) -> Optional[MavlinkMessage]:
        """Return the next decoded MAVLink message, or ``None`` on timeout.

        Ordinary timeouts return ``None`` (no exception).  Exceptions are
        reserved for meaningful failures such as operating on a closed
        stream.

        Args:
            timeout: Maximum seconds to wait for a message. A timeout of 0
                returns immediately.

        Returns:
            The next :class:`MavlinkMessage`, or ``None`` if no message is
            available within ``timeout``.
        """
        if self._closed:
            raise MavlinkStreamClosedError("mavlink stream is closed")
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def stop(self) -> None:
        """Stop the receiver thread and release resources.

        Idempotent: calling ``stop`` on a stopped or never-started stream
        is a no-op.  Blocks until the receiver thread has terminated or the
        shutdown timeout elapses.
        """
        with self._lock:
            thread = self._thread
            if thread is None or not thread.is_alive():
                self._thread = None
                self._transport = None
                self._parser = None
                return
            self._stop_event.set()

        thread.join(timeout=_SHUTDOWN_JOIN_TIMEOUT)
        if thread.is_alive():
            self._log.error(
                "receiver thread did not terminate within %ss",
                _SHUTDOWN_JOIN_TIMEOUT,
            )
            # Keep the live owner reachable: do not permit restart or reset its
            # parser concurrently while a transport is still blocking.
            return

        with self._lock:
            self._thread = None
            self._transport = None
            self._parser = None
            self._health.is_receiving = False
            if self._start_time is not None:
                self._health.uptime = time.monotonic() - self._start_time

    def close(self) -> None:
        """Stop the stream and mark it closed. No further operations allowed."""
        self.stop()
        with self._lock:
            self._closed = True

    def __enter__(self) -> MavlinkStream:
        self.start()
        return self

    def __exit__(
        self,
        __exc_type: Optional[type[BaseException]],
        __exc_val: Optional[BaseException],
        __exc_tb: Optional[TracebackType],
    ) -> None:
        self.stop()

    # --- internals -------------------------------------------------------

    def _run_receiver(self) -> None:
        """Wrapper run by the receiver thread."""
        with self._lock:
            self._health.is_receiving = True
        try:
            while not self._stop_event.is_set():
                if self._transport is None or self._parser is None:
                    break
                try:
                    datagrams = self._transport.receive(_RECEIVE_TIMEOUT)
                except Exception as exc:
                    self._state.record_parse_error(exc)
                    continue

                before = self._parser.incomplete_frames
                expired = self._parser.expire_incomplete()
                if expired:
                    self._state.record_parse_errors(expired)
                self._state.record_incomplete_frames(
                    self._parser.incomplete_frames - before
                )
                for data, source in datagrams:
                    self._state.record_datagram()
                    if self._stop_event.is_set():
                        break
                    try:
                        before = self._parser.incomplete_frames
                        messages, parse_errors = self._parser.decode_datagram(
                            data, source
                        )
                    except Exception as exc:
                        self._state.record_parse_error(exc)
                        continue

                    self._state.record_incomplete_frames(
                        self._parser.incomplete_frames - before
                    )
                    if parse_errors > 0:
                        self._state.record_parse_errors(parse_errors)

                    for msg in messages:
                        self._state.update_from_message(msg)
                        try:
                            self._queue.put_nowait(msg)
                        except queue.Full:
                            # Drop the oldest message and buffer the newest.
                            try:
                                self._queue.get_nowait()
                            except queue.Empty:
                                pass
                            self._queue.put_nowait(msg)
                            self._state.record_message_dropped()

        finally:
            if self._parser is not None:
                remaining = self._parser.reset()
                if remaining:
                    self._state.record_parse_errors(remaining)
                    self._state.record_incomplete_frames(remaining)
            if self._injected_transport is None and self._transport is not None:
                self._transport.close()
            with self._lock:
                self._health.is_receiving = False

    def _purge_queue_locked(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
