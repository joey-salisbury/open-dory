"""Reusable, Qt-independent local photo and MP4 video capture using PyAV.

Captures decoded BGR24 :class:`~open_dory.video.frame.VideoFrame` arrays at
native resolution with no UI overlays or vehicle protocol traffic. Works
identically with live video and synthetic simulation streams.

Note:
    Local recording uses bounded background buffering so disk or encoding
    overhead cannot stall video preview or control loops. Clean MP4 container
    finalization occurs on :meth:`VideoRecorder.stop`; abrupt process
    termination (e.g., ``SIGKILL`` or power loss) is not guaranteed to leave
    a playable file.
"""

from __future__ import annotations

import logging
import os
import queue
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import Any, Optional

import numpy as np

from open_dory.video.frame import VideoFrame

_LOG = logging.getLogger("open_dory.video.capture")


def default_capture_dir() -> Path:
    """Return a cross-platform user directory outside source-controlled trees."""
    return Path.home() / "OpenDory" / "captures"


def build_capture_path(
    directory: Path,
    *,
    kind: str,
    extension: str,
    simulated: bool = False,
    now: Optional[datetime] = None,
) -> Path:
    """Build a unique timestamped filename distinguishing simulation output."""
    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S_%f")[:-3]
    prefix = "dory_sim" if simulated else "dory"
    ext = extension if extension.startswith(".") else f".{extension}"
    base = directory / f"{prefix}_{kind}_{stamp}{ext}"
    if not base.exists():
        return base
    index = 1
    while True:
        candidate = directory / f"{prefix}_{kind}_{stamp}_{index}{ext}"
        if not candidate.exists():
            return candidate
        index += 1


def _validate_bgr_frame(frame: VideoFrame) -> np.ndarray:
    image = np.ascontiguousarray(frame.image)
    if image.ndim != 3 or image.shape[2] != 3 or image.dtype != np.uint8:
        raise ValueError("expected contiguous BGR24 uint8 image array")
    if image.shape[0] <= 0 or image.shape[1] <= 0:
        raise ValueError("frame dimensions must be positive")
    return image


def save_snapshot_png(
    frame: VideoFrame,
    directory: Path,
    *,
    simulated: bool = False,
    now: Optional[datetime] = None,
) -> Path:
    """Encode a decoded BGR24 VideoFrame as a native-resolution PNG atomically."""
    import av

    image = _validate_bgr_frame(frame)
    height, width, _ = image.shape
    target_dir = Path(directory).expanduser()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = build_capture_path(
        target_dir, kind="photo", extension=".png", simulated=simulated, now=now
    )

    av_frame = av.VideoFrame.from_ndarray(image, format="bgr24")
    rgb_frame = av_frame.reformat(format="rgb24")
    codec = av.CodecContext.create("png", "w")
    codec.width = width
    codec.height = height
    codec.pix_fmt = "rgb24"
    codec.time_base = Fraction(1, 1)
    packets = codec.encode(rgb_frame) + codec.encode(None)
    payload = b"".join(bytes(pkt) for pkt in packets)
    if not payload.startswith(b"\x89PNG\r\n\x1a\n"):
        raise RuntimeError("PNG encoder produced invalid output")

    fd, tmp_name = tempfile.mkstemp(
        prefix=".opendory_tmp_", suffix=".png", dir=str(target_dir)
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


@dataclass(frozen=True)
class RecordingStatus:
    """Immutable snapshot of local MP4 recording state."""

    active: bool = False
    path: Optional[Path] = None
    elapsed_seconds: float = 0.0
    frames_written: int = 0
    frames_dropped: int = 0
    error: Optional[str] = None
    simulated: bool = False
    codec: str = ""


class VideoRecorder:
    """Bounded background MP4 recorder consuming decoded BGR24 VideoFrames.

    Thread-safe: :meth:`submit` is strictly non-blocking and drops frames when
    the bounded queue is full, preventing disk or encoder stalls from delaying
    preview rendering or control loops.
    """

    def __init__(
        self,
        directory: Path,
        *,
        simulated: bool = False,
        max_queue_size: int = 8,
        preferred_codec: str = "libx264",
    ) -> None:
        if max_queue_size < 1:
            raise ValueError("max_queue_size must be at least 1")
        self._directory = Path(directory).expanduser()
        self._simulated = simulated
        self._max_queue_size = max_queue_size
        self._preferred_codec = preferred_codec

        self._lock = threading.Lock()
        self._queue: queue.Queue[Optional[tuple[np.ndarray, float]]] = queue.Queue(
            maxsize=max_queue_size
        )
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._path: Optional[Path] = None
        self._started_at: Optional[float] = None
        self._stopped_at: Optional[float] = None
        self._frames_written = 0
        self._frames_dropped = 0
        self._error: Optional[str] = None
        self._codec_used = ""
        self._active = False

    @property
    def status(self) -> RecordingStatus:
        """Return an immutable snapshot of recording state and counters."""
        with self._lock:
            if self._started_at is None:
                elapsed = 0.0
            elif self._stopped_at is not None:
                elapsed = max(0.0, self._stopped_at - self._started_at)
            else:
                elapsed = max(0.0, time.monotonic() - self._started_at)
            return RecordingStatus(
                active=self._active,
                path=self._path,
                elapsed_seconds=elapsed,
                frames_written=self._frames_written,
                frames_dropped=self._frames_dropped,
                error=self._error,
                simulated=self._simulated,
                codec=self._codec_used,
            )

    def start(self) -> Path:
        """Create destination directory, reserve output path, and start worker."""
        with self._lock:
            if self._active or (self._thread is not None and self._thread.is_alive()):
                raise RuntimeError("recording is already active")
            self._directory.mkdir(parents=True, exist_ok=True)
            # Probe writability early so permission errors fail immediately.
            target = build_capture_path(
                self._directory,
                kind="video",
                extension=".mp4",
                simulated=self._simulated,
            )
            self._queue = queue.Queue(maxsize=self._max_queue_size)
            self._stop = threading.Event()
            self._path = target
            self._started_at = time.monotonic()
            self._stopped_at = None
            self._frames_written = 0
            self._frames_dropped = 0
            self._error = None
            self._codec_used = ""
            self._active = True
            thread = threading.Thread(
                target=self._run,
                args=(target,),
                name="open_dory.capture.video",
                daemon=True,
            )
            self._thread = thread
            thread.start()
            return target

    def submit(self, frame: VideoFrame) -> bool:
        """Queue a copy of a decoded frame without blocking; False if dropped."""
        with self._lock:
            if not self._active or self._stop.is_set():
                return False
            q = self._queue
        try:
            image = _validate_bgr_frame(frame).copy()
        except ValueError as exc:
            with self._lock:
                self._frames_dropped += 1
                if self._error is None:
                    self._error = str(exc)
            return False
        try:
            q.put_nowait((image, float(frame.timestamp)))
            return True
        except queue.Full:
            with self._lock:
                self._frames_dropped += 1
            return False

    def stop(self, timeout: float = 5.0) -> RecordingStatus:
        """Request stop, drain queued frames, finalize MP4, and return status."""
        with self._lock:
            thread = self._thread
            self._stop.set()
            q = self._queue
        try:
            q.put_nowait(None)
        except queue.Full:
            pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.1, timeout))
        with self._lock:
            self._active = False
            if self._stopped_at is None and self._started_at is not None:
                self._stopped_at = time.monotonic()
            if thread is not None and thread.is_alive():
                self._error = self._error or "recording worker did not stop in time"
            self._thread = None
        return self.status

    def _open_encoder(self, av_mod: Any, target: Path, width: int, height: int) -> Any:
        candidates = (
            (self._preferred_codec, "mpeg4")
            if self._preferred_codec != "mpeg4"
            else ("mpeg4",)
        )
        last_exc: Optional[Exception] = None
        for codec_name in candidates:
            if codec_name not in av_mod.codecs_available:
                continue
            container = None
            try:
                container = av_mod.open(
                    str(target),
                    mode="w",
                    format="mp4",
                    options={"movflags": "faststart"},
                )
                stream = container.add_stream(codec_name, rate=30)
                stream.cctx.width = width
                stream.cctx.height = height
                stream.cctx.pix_fmt = "yuv420p"
                # Set BOTH encoder (cctx) and muxer stream time_base to 1/1000 so
                # millisecond PTS values are never quantized to 1/30 ticks (which
                # causes duplicate DTS and EINVAL=22 on real irregular arrival rates).
                stream.cctx.time_base = Fraction(1, 1000)
                stream.time_base = Fraction(1, 1000)
                if codec_name == "libx264":
                    stream.cctx.options = {
                        "preset": "veryfast",
                        "crf": "23",
                        "tune": "zerolatency",
                    }
                with self._lock:
                    self._codec_used = codec_name
                return container, stream
            except Exception as exc:
                last_exc = exc
                if container is not None:
                    try:
                        container.close()
                    except Exception:
                        pass
        raise RuntimeError(
            f"unable to open MP4 encoder ({', '.join(candidates)}): {last_exc}"
        )

    def _run(self, target: Path) -> None:
        container: Any = None
        stream: Any = None
        first_ts: Optional[float] = None
        last_pts = -1
        last_mux_dts: Optional[int] = None
        width = 0
        height = 0

        def mux_packet(pkt: Any) -> None:
            nonlocal last_mux_dts
            if pkt.dts is not None:
                if last_mux_dts is not None and pkt.dts <= last_mux_dts:
                    pkt.dts = last_mux_dts + 1
                last_mux_dts = int(pkt.dts)
                if pkt.pts is not None and pkt.pts < pkt.dts:
                    pkt.pts = pkt.dts
            container.mux(pkt)

        try:
            import av

            while True:
                try:
                    item = self._queue.get(timeout=0.1)
                except queue.Empty:
                    if self._stop.is_set():
                        break
                    continue
                if item is None:
                    break
                image, ts = item
                if container is None:
                    # H.264 yuv420p requires even dimensions.
                    h, w, _ = image.shape
                    height = h - (h % 2)
                    width = w - (w % 2)
                    if width < 2 or height < 2:
                        raise ValueError(f"frame too small for MP4: {w}x{h}")
                    container, stream = self._open_encoder(av, target, width, height)
                    first_ts = ts
                if image.shape[0] != height or image.shape[1] != width:
                    image = image[:height, :width, :]
                av_frame = av.VideoFrame.from_ndarray(image, format="bgr24")
                assert first_ts is not None
                pts_ms = max(0, int(round((ts - first_ts) * 1000.0)))
                if pts_ms <= last_pts:
                    pts_ms = last_pts + 1
                last_pts = pts_ms
                av_frame.pts = pts_ms
                av_frame.time_base = Fraction(1, 1000)
                for packet in stream.encode(av_frame):
                    mux_packet(packet)
                with self._lock:
                    self._frames_written += 1
            if container is not None and stream is not None:
                for packet in stream.encode(None):
                    mux_packet(packet)
        except Exception as exc:
            _LOG.warning("local video recording stopped with error: %s", exc)
            with self._lock:
                self._error = str(exc) or type(exc).__name__
        finally:
            if container is not None:
                try:
                    container.close()
                except Exception as exc:
                    with self._lock:
                        if self._error is None:
                            self._error = f"finalize failed: {exc}"
            with self._lock:
                self._active = False
                if self._stopped_at is None and self._started_at is not None:
                    self._stopped_at = time.monotonic()
            # Avoid leaving an empty 0-frame stub if stopped before any frame arrived.
            if self._frames_written == 0 and target.exists():
                try:
                    target.unlink()
                except OSError:
                    pass
