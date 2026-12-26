"""Offline unit tests for open_dory.video.frame."""

from __future__ import annotations

import numpy as np
import pytest

from open_dory.video.frame import VideoFrame, VideoHealth


class TestVideoFrame:
    def test_creation_with_all_fields(self) -> None:
        image = np.zeros((480, 640, 3), dtype=np.uint8)
        frame = VideoFrame(
            image=image,
            timestamp=123.456,
            sequence=7,
            width=640,
            height=480,
        )
        assert frame.timestamp == 123.456
        assert frame.sequence == 7
        assert frame.width == 640
        assert frame.height == 480
        assert frame.image is image
        assert frame.image.dtype == np.uint8
        assert frame.image.shape == (480, 640, 3)

    def test_frozen(self) -> None:
        frame = VideoFrame(
            image=np.zeros((10, 10, 3), dtype=np.uint8),
            timestamp=0.0,
            sequence=1,
            width=10,
            height=10,
        )
        with pytest.raises(AttributeError):
            frame.sequence = 2  # frozen dataclass


class TestVideoHealth:
    def test_defaults(self) -> None:
        h = VideoHealth()
        assert h.frames_decoded == 0
        assert h.frames_dropped == 0
        assert h.decode_errors == 0
        assert h.last_frame_time is None
        assert h.is_receiving is False
        assert h.uptime == 0.0
        assert h.last_error is None

    def test_custom_values(self) -> None:
        h = VideoHealth(
            frames_decoded=100,
            frames_dropped=3,
            decode_errors=1,
            last_frame_time=123.456,
            is_receiving=True,
            uptime=45.0,
            last_error="demux error",
        )
        assert h.frames_decoded == 100
        assert h.frames_dropped == 3
        assert h.decode_errors == 1
        assert h.last_frame_time == 123.456
        assert h.is_receiving is True
        assert h.uptime == 45.0
        assert h.last_error == "demux error"

    def test_represents_no_frames_yet(self) -> None:
        h = VideoHealth()
        assert h.last_frame_time is None
        assert h.is_receiving is False
        assert h.frames_decoded == 0
