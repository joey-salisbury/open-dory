"""Public VideoStream API for the Chasing Dory video module.

Provides a simple start/read/stop lifecycle for receiving and decoding
Dory's RTP/H.264 video stream. Decoded frames are delivered as
:class:`~open_dory.video.frame.VideoFrame` objects containing BGR24
NumPy arrays. Visualization is deliberately separated from reception and
decoding; this module does not import or require OpenCV.

Thread safety: all public methods are thread-safe. Health snapshots are
taken under a lock and are consistent at the moment of the call.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from types import TracebackType
from typing import Optional

from open_dory.video.exceptions import (
    VideoError,
    VideoStreamClosedError,
)
from open_dory.video.frame import VideoFrame, VideoHealth
from open_dory.video.receiver import _VideoReceiver


class VideoStream:
    """Receives and decodes Dory's RTP/H.264 video stream.

    Provides a simple start/read/stop lifecycle. Decoded frames are delivered
    as :class:`VideoFrame` objects containing BGR24 NumPy arrays.
    Visualization is deliberately separated from reception and decoding;
    this module does not import or require OpenCV.

    Args:
        host: Requested local address, retained for diagnostics. The receiver's
            SDP currently uses ``"0.0.0.0"`` (all interfaces) regardless of this
            value; selecting a video interface is not currently supported.
        port: UDP port to listen on. Defaults to 5600 (Dory video port).
        queue_size: Maximum number of decoded frames to buffer.
            Defaults to 1 (latest frame only; stale frames are dropped).

    Example::

        stream = VideoStream()
        try:
            stream.start()
            while True:
                frame = stream.read(timeout=1.0)
                if frame is None:
                    continue  # no frame yet; check health for connection status
                # frame.image is a BGR24 NumPy array
        finally:
            stream.stop()
    """

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 5600,
        queue_size: int = 1,
    ) -> None:
        """Initialize the video stream.

        No network resources are opened until :meth:`start` is called.
        """
        if queue_size < 1:
            raise ValueError("queue_size must be at least 1")
        self._host = host
        self._port = port
        self._queue_size = queue_size
        self._queue: queue.Queue[Optional[VideoFrame]] = queue.Queue(maxsize=queue_size)
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._receiver: Optional[_VideoReceiver] = None
        self._health = VideoHealth()
        self._start_time: Optional[float] = None
        self._closed = False
        self._log = logging.getLogger("open_dory.video.stream")

    # --- properties -------------------------------------------------------

    @property
    def running(self) -> bool:
        """True if the receiver thread is currently alive."""
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    @property
    def health(self) -> VideoHealth:
        """A thread-safe snapshot of current video connection health.

        Receiver status is distinguished from actual video availability:
        a receiver can be running while no frames have yet been decoded.
        """
        with self._lock:
            health = VideoHealth(
                frames_decoded=self._health.frames_decoded,
                frames_dropped=self._health.frames_dropped,
                decode_errors=self._health.decode_errors,
                last_frame_time=self._health.last_frame_time,
                is_receiving=self._health.is_receiving,
                uptime=self._uptime_locked(),
                last_error=self._health.last_error,
            )
        return health

    # --- lifecycle --------------------------------------------------------

    def start(self) -> None:
        """Start the receiver thread and begin decoding video.

        Idempotent: calling ``start`` on an already-running stream is a
        no-op. A stopped stream can be restarted; session statistics are
        reset and stale frames are cleared.
        """
        with self._lock:
            if self._closed:
                raise VideoStreamClosedError("video stream is closed")
            if self._thread is not None and self._thread.is_alive():
                return  # already running

            # Reset session state for a fresh start.
            self._stop_event.clear()
            self._clear_queue_locked()
            self._health = VideoHealth()
            self._start_time = time.monotonic()

            self._receiver = _VideoReceiver(
                host=self._host,
                port=self._port,
                frame_queue=self._queue,
                stop_event=self._stop_event,
                health_lock=self._lock,
                health=self._health,
                logger=self._log,
            )
            self._thread = threading.Thread(
                target=self._run_receiver,
                name="open_dory.video.receiver",
                daemon=True,
            )
            self._thread.start()

    def read(self, timeout: float = 1.0) -> Optional[VideoFrame]:
        """Return the latest decoded frame, or ``None`` if none is available.

        Ordinary timeouts return ``None`` (no exception). Exceptions are
        reserved for meaningful failures such as operating on a closed
        stream.

        Args:
            timeout: Maximum seconds to wait for a frame. A timeout of 0
                returns immediately.

        Returns:
            The most recent :class:`VideoFrame`, or ``None`` if no frame is
            available within ``timeout``.
        """
        if self._closed:
            raise VideoStreamClosedError("video stream is closed")
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def stop(self) -> None:
        """Stop the receiver thread and release all resources.

        Idempotent: calling ``stop`` on a stopped or never-started stream
        is a no-op. Blocks until the receiver thread has terminated or the
        shutdown timeout elapses.
        """
        with self._lock:
            thread = self._thread
            if thread is None or not thread.is_alive():
                self._thread = None
                self._receiver = None
                return
            self._stop_event.set()

        # Join outside the lock to avoid deadlock with the receiver thread.
        # Opening PyAV is bounded at 10s and reading at 1s. Allow that
        # owner to finish rather than reporting failure before open can return.
        join_timeout = 12.0
        thread.join(timeout=join_timeout)
        if thread.is_alive():
            self._log.error(
                "receiver thread did not terminate within %ss", join_timeout
            )
            raise VideoError(
                "receiver thread did not terminate within shutdown timeout"
            )

        with self._lock:
            self._thread = None
            self._receiver = None
            self._health.is_receiving = False
            if self._start_time is not None:
                self._health.uptime = time.monotonic() - self._start_time

    def close(self) -> None:
        """Stop the stream and mark it closed. No further operations allowed."""
        self.stop()
        with self._lock:
            self._closed = True

    def __enter__(self) -> VideoStream:
        self.start()
        return self

    def __exit__(
        self,
        __exc_type: Optional[type[BaseException]],
        __exc_val: Optional[BaseException],
        __exc_tb: Optional[TracebackType],
    ) -> None:
        self.stop()

    # --- internals --------------------------------------------------------

    def _run_receiver(self) -> None:
        """Wrapper run by the receiver thread."""
        with self._lock:
            self._health.is_receiving = True
        try:
            if self._receiver is not None:
                self._receiver.run()
        finally:
            with self._lock:
                self._health.is_receiving = False

    def _uptime_locked(self) -> float:
        if self._start_time is None:
            return 0.0
        return time.monotonic() - self._start_time

    def _clear_queue_locked(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
