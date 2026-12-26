"""Exceptions for the Chasing Dory video module."""

from __future__ import annotations

from open_dory.exceptions import DorySDKError


class VideoError(DorySDKError):
    """Base exception for all video module errors."""


class VideoStartupError(VideoError):
    """Raised when the video stream cannot be started.

    This covers failures such as being unable to open the UDP/RTP socket,
    parse the SDP descriptor, or initialize the PyAV container.
    """


class VideoDecoderError(VideoError):
    """Raised when the H.264 decoder fails unrecoverably.

    Individual decode errors on single frames are caught and skipped
    internally (incrementing ``decode_errors`` in health statistics). This
    exception is reserved for failures that prevent continued operation.
    """


class VideoStreamClosedError(VideoError):
    """Raised when an operation is attempted on a closed video stream.

    A stream is closed after :meth:`VideoStream.close` has been called.
    Once closed, the stream cannot be restarted.
    """
