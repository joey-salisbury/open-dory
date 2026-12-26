"""Video frame and connection-health dataclasses."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np


@dataclass(frozen=True)
class VideoFrame:
    """A single decoded video frame.

    Attributes:
        image: Decoded frame as a BGR24 NumPy array (OpenCV-compatible).
            Shape is ``(height, width, 3)`` with ``dtype=np.uint8``.
        timestamp: Local monotonic clock time when the frame was decoded
            (seconds). This is decode time, not camera acquisition time;
            it is suitable for measuring inter-frame intervals and staleness,
            not for synchronizing with the camera's capture clock.
        sequence: Monotonically increasing frame sequence number, starting
        at 1 for the first decoded frame of a session.
        width: Frame width in pixels.
        height: Frame height in pixels.
    """

    image: np.ndarray
    timestamp: float
    sequence: int
    width: int
    height: int


@dataclass
class VideoHealth:
    """Connection-health snapshot for a :class:`~open_dory.video.stream.VideoStream`.

    All statistics are cumulative for the current session (since the most
    recent :meth:`~open_dory.video.stream.VideoStream.start`). Receiver
    status is distinguished from actual video availability: a receiver can
    be running while no frames have yet been decoded.

    Attributes:
        frames_decoded: Total frames successfully decoded this session.
        frames_dropped: Total frames dropped from the bounded queue because
            a newer frame arrived before the previous one was consumed.
        decode_errors: Total H.264 decode errors caught and skipped.
        last_frame_time: Monotonic time of the last successfully decoded
            frame, or ``None`` if no frame has been decoded yet.
        is_receiving: Whether the receiver thread is currently running.
        uptime: Seconds since :meth:`~open_dory.video.stream.VideoStream.start`
            was called, or ``0.0`` if not started.
        last_error: Description of the last significant receiver error, or
            ``None`` if no error has occurred.
    """

    frames_decoded: int = 0
    frames_dropped: int = 0
    decode_errors: int = 0
    last_frame_time: Optional[float] = None
    is_receiving: bool = False
    uptime: float = 0.0
    last_error: Optional[str] = None
