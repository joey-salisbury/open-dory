"""Background RTP/H.264 receiver thread for the video module.

This is an internal implementation detail of
:class:`~open_dory.video.stream.VideoStream`. Consumers should not
instantiate this class directly.
"""

from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from typing import Any, Optional

import av

from open_dory.video.exceptions import VideoStartupError
from open_dory.video.frame import VideoFrame, VideoHealth


class _VideoReceiver:
    """Background thread that receives and decodes Dory's RTP/H.264 stream.

    The receiver owns the PyAV container and is the only thread that closes
    it, avoiding unsafe concurrent container closure. It pushes decoded
    frames into a bounded queue owned by the enclosing :class:`VideoStream`.

    Args:
        host: Requested local address, retained for diagnostics only. The SDP
            currently uses 0.0.0.0 regardless of this value; it does not restrict
            video reception to a selected interface.
        port: UDP port to listen on.
        frame_queue: Bounded queue (maxsize=1 by default) for delivering
            decoded frames to the consumer.
        stop_event: Event signaled by :meth:`VideoStream.stop` to request
            shutdown.
        health_lock: Lock protecting shared health statistics.
        health: Shared :class:`~open_dory.video.frame.VideoHealth`
            object updated by the receiver.
        logger: Optional logger for diagnostic output.
    """

    #: Seconds allowed for opening the container/UDP socket.
    _OPEN_TIMEOUT_SECONDS = 10.0
    #: Seconds allowed for each blocking read before retrying (bounds
    #: shutdown latency when no video is arriving).
    _READ_TIMEOUT_SECONDS = 1.0

    def __init__(
        self,
        host: str,
        port: int,
        frame_queue: Any,
        stop_event: threading.Event,
        health_lock: threading.Lock,
        health: VideoHealth,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self._host = host
        self._port = port
        self._queue = frame_queue
        self._stop_event = stop_event
        self._health_lock = health_lock
        self._health = health
        self._log = logger or logging.getLogger("open_dory.video.receiver")
        self._container: Any = None
        self._sdp_path: Optional[str] = None
        self._sequence = 0
        self._frames_decoded = 0
        self._frames_dropped = 0
        self._decode_errors = 0
        self._last_frame_time: Optional[float] = None
        self._last_error: Optional[str] = None
        self._start_time: Optional[float] = None

    # --- public lifecycle -------------------------------------------------

    def run(self) -> None:
        """Entry point for the receiver thread.

        Runs the PyAV demux/decode loop until the stop event is set or an
        unrecoverable error occurs. All PyAV container use is confined to
        this thread; callers must not close the container from another
        thread.
        """
        self._start_time = time.monotonic()
        try:
            self._run_inner()
        except VideoStartupError:
            self._log.exception("video receiver failed to start")
        except Exception:  # noqa: BLE001 - unexpected termination must be captured
            self._record_error("unexpected receiver termination")
            self._log.exception("receiver thread terminated unexpectedly")
        finally:
            self._close_container()
            self._cleanup_sdp()
            self._finalize_health()

    # --- internal: SDP and container -------------------------------------

    def _write_sdp(self) -> str:
        """Write the Dory SDP descriptor to a temporary file.

        Returns the path of the temp file. The caller is responsible for
        cleanup via :meth:`_cleanup_sdp`.
        """
        sdp_content = (
            "v=0\n"
            "o=- 0 0 IN IP4 127.0.0.1\n"
            "s=Chasing Dory\n"
            "c=IN IP4 0.0.0.0\n"
            "t=0 0\n"
            f"m=video {self._port} RTP/AVP 96\n"
            "a=rtpmap:96 H264/90000\n"
        )
        # mkstemp creates the file securely; on Windows this avoids the
        # sharing violations that can occur with NamedTemporaryFile.
        fd, path = tempfile.mkstemp(suffix=".sdp", prefix="dory_video_")
        try:
            with os.fdopen(fd, "w") as handle:
                handle.write(sdp_content)
        except Exception:
            os.unlink(path)
            raise
        self._sdp_path = path
        return path

    def _cleanup_sdp(self) -> None:
        """Remove the temporary SDP file, if any."""
        if self._sdp_path is not None:
            try:
                os.unlink(self._sdp_path)
            except OSError:
                pass
            self._sdp_path = None

    def _open_container(self) -> Any:
        """Open the PyAV container from the SDP descriptor.

        Uses PyAV's ``timeout`` option to bound both socket open and
        blocking read operations, ensuring the receiver can shut down
        even when no video is arriving.
        """
        assert self._sdp_path is not None
        container = av.open(
            self._sdp_path,
            mode="r",
            options={
                "protocol_whitelist": "file,rtp,udp",
                "fflags": "nobuffer",
                "flags": "low_delay",
            },
            timeout=(
                self._OPEN_TIMEOUT_SECONDS,
                self._READ_TIMEOUT_SECONDS,
            ),
        )
        self._container = container
        return container

    # --- internal: demux/decode loop --------------------------------------

    def _run_inner(self) -> None:
        """Open the container and run the demux/decode loop.

        The outer ``while`` loop restarts demux when a read timeout ends
        iteration, allowing the stop event to be checked at least once per
        read-timeout interval.
        """
        self._sdp_path = self._write_sdp()
        try:
            container = self._open_container()
        except Exception as exc:
            raise VideoStartupError(
                f"failed to open video stream on {self._host}:{self._port}: {exc}"
            ) from exc

        try:
            stream = container.streams.video[0]
            stream.thread_type = "AUTO"

            while not self._stop_event.is_set():
                try:
                    for packet in container.demux(stream):
                        if self._stop_event.is_set():
                            break
                        if packet.dts is None:
                            # Skip packets before the first keyframe / no
                            # decode timestamp (e.g. non-H.264 padding).
                            continue
                        try:
                            for frame in packet.decode():
                                if self._stop_event.is_set():
                                    break
                                self._deliver_frame(frame)
                        except av.FFmpegError:
                            # Individual bad packet / partial frame: skip
                            # and continue, counting the decode error.
                            self._decode_errors += 1
                            self._record_error("H.264 decode error; frame skipped")
                            continue
                except Exception as exc:  # noqa: BLE001 - transient demux error
                    if self._stop_event.is_set():
                        break  # clean shutdown due to stop request
                    # Read timeout or other transient demux error: retry.
                    self._record_error(f"receiver demux error: {exc!s}")
                    continue
        finally:
            # Container is closed by the outer finally in run().
            pass

    # --- internal: frame delivery ----------------------------------------

    def _deliver_frame(self, frame: av.VideoFrame) -> None:
        """Decode a PyAV frame to BGR24 and publish it to the bounded queue.

        The queue holds at most one frame; a stale frame is dropped to make
        room for the newest, preventing unbounded latency growth.
        """
        now = time.monotonic()
        img = frame.to_ndarray(format="bgr24")
        self._sequence += 1
        video_frame = VideoFrame(
            image=img,
            timestamp=now,
            sequence=self._sequence,
            width=img.shape[1],
            height=img.shape[0],
        )
        self._push_frame(video_frame)
        with self._health_lock:
            self._frames_decoded += 1
            self._last_frame_time = now
            self._health.frames_decoded = self._frames_decoded
            self._health.last_frame_time = now

    def _push_frame(self, frame: VideoFrame) -> None:
        """Push a frame into the bounded queue, dropping the oldest if full."""
        try:
            self._queue.put_nowait(frame)
        except Exception:  # queue.Full
            # Drop the stale frame and insert the newest.
            try:
                self._queue.get_nowait()
            except Exception:  # queue.Empty
                pass
            self._frames_dropped += 1
            with self._health_lock:
                self._health.frames_dropped = self._frames_dropped
            try:
                self._queue.put_nowait(frame)
            except Exception:  # queue.Full again (should not happen)
                pass

    # --- internal: health and cleanup ------------------------------------

    def _record_error(self, message: str) -> None:
        """Record a significant receiver error in health state."""
        self._last_error = message
        with self._health_lock:
            self._health.last_error = message
        self._log.error("video receiver error: %s", message)

    def _close_container(self) -> None:
        """Close the PyAV container if open.

        Only called from the receiver thread, so there is no concurrent
        closure risk.
        """
        if self._container is not None:
            try:
                self._container.close()
            except Exception:  # noqa: BLE001 - best-effort cleanup
                self._log.debug("error closing video container", exc_info=True)
            self._container = None

    def _finalize_health(self) -> None:
        """Publish final counters and mark the receiver as stopped."""
        with self._health_lock:
            self._health.is_receiving = False
            self._health.frames_decoded = self._frames_decoded
            self._health.frames_dropped = self._frames_dropped
            self._health.decode_errors = self._decode_errors
            self._health.last_frame_time = self._last_frame_time
            self._health.last_error = self._last_error
            if self._start_time is not None:
                self._health.uptime = time.monotonic() - self._start_time
