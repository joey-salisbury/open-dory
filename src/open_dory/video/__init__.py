"""Video module for the Chasing Dory Python SDK.

Receives and decodes Dory's RTP/H.264 video stream over UDP port 5600,
exposing decoded frames programmatically to SDK consumers.

Reception and decoding are separated from visualization. This module does
not import or require OpenCV; frame display is the responsibility of the
consumer (see ``examples/manual_pilot.py``).

Public API:
    VideoStream        - Live video receiver (start/read/stop lifecycle)
    VideoFrame         - A single decoded video frame
    VideoHealth        - Connection-health snapshot
    VideoError         - Base video exception
    VideoStartupError  - Raised when the stream cannot be started
    VideoDecoderError  - Raised on unrecoverable decoder failure
    VideoStreamClosedError - Raised on operations on a closed stream

Sub-module imports are lazy so that ``import open_dory.video.frame`` does
not require PyAV/NumPy; only the specific names accessed trigger their
respective sub-module imports.
"""

from typing import Any

__all__ = [
    "VideoDecoderError",
    "VideoError",
    "VideoFrame",
    "VideoHealth",
    "VideoStartupError",
    "VideoStream",
    "VideoStreamClosedError",
]


def __getattr__(name: str) -> Any:
    """Lazy import of public API names to avoid hard dependency on PyAV."""
    if name == "VideoStream":
        from open_dory.video.stream import VideoStream

        return VideoStream
    if name == "VideoFrame":
        from open_dory.video.frame import VideoFrame

        return VideoFrame
    if name == "VideoHealth":
        from open_dory.video.frame import VideoHealth

        return VideoHealth
    if name == "VideoDecoderError":
        from open_dory.video.exceptions import VideoDecoderError

        return VideoDecoderError
    if name == "VideoError":
        from open_dory.video.exceptions import VideoError

        return VideoError
    if name == "VideoStartupError":
        from open_dory.video.exceptions import VideoStartupError

        return VideoStartupError
    if name == "VideoStreamClosedError":
        from open_dory.video.exceptions import VideoStreamClosedError

        return VideoStreamClosedError
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
