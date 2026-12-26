"""Offline unit tests for open_dory.video.receiver._VideoReceiver.

All PyAV operations are mocked; no real network sockets are opened.
"""

from __future__ import annotations

import queue
import sys
import threading
from unittest.mock import MagicMock

import numpy as np
import pytest

# PyAV cannot load in this Windows environment due to an Application Control
# policy blocking its bundled FFmpeg DLL. Mock ``av`` so the video module
# can be imported and tested without real PyAV.
#
# The mock is scoped to this module's tests via the ``_av_scoped`` fixture
# below, which restores sys.modules["av"] after each test so the mock does
# not leak into other test modules (e.g. test_video_integration.py).
_av_original = sys.modules.get("av")
sys.modules["av"] = MagicMock()


@pytest.fixture(autouse=True)
def _av_scoped():
    """Ensure the mocked ``av`` is active during each test, then restore."""
    sys.modules["av"] = MagicMock()
    yield
    sys.modules["av"] = _av_original
    if _av_original is None:
        sys.modules.pop("av", None)


from open_dory.video.frame import VideoFrame, VideoHealth  # noqa: E402
from open_dory.video.receiver import _VideoReceiver  # noqa: E402


def _make_mock_container():
    """Build a mock PyAV container with a mock video stream."""
    container = MagicMock()
    stream = MagicMock()
    container.streams.video = [stream]
    return container, stream


def _make_mock_frame(image=None):
    if image is None:
        image = np.zeros((480, 640, 3), dtype=np.uint8)
    frame = MagicMock()
    frame.to_ndarray.return_value = image
    return frame


def _make_receiver() -> _VideoReceiver:
    """Create a _VideoReceiver bypassing __init__ but with needed attrs set."""
    receiver = _VideoReceiver.__new__(_VideoReceiver)
    receiver._queue = queue.Queue(maxsize=1)
    receiver._health = VideoHealth()
    receiver._health_lock = threading.Lock()
    receiver._sdp_path = None
    receiver._sequence = 0
    receiver._frames_decoded = 0
    receiver._frames_dropped = 0
    receiver._decode_errors = 0
    receiver._last_frame_time = None
    receiver._last_error = None
    receiver._start_time = None
    return receiver


class TestReceiverSDP:
    @pytest.mark.parametrize("host", ["0.0.0.0", "192.0.2.10", "127.0.0.1"])
    def test_sdp_format(self, host: str) -> None:
        receiver = _make_receiver()
        receiver._host = host
        receiver._port = 5600
        path = receiver._write_sdp()
        try:
            with open(path) as f:
                content = f.read()
            assert "m=video 5600 RTP/AVP 96" in content
            assert "a=rtpmap:96 H264/90000" in content
            assert "c=IN IP4 0.0.0.0" in content
            if host != "0.0.0.0":
                assert f"c=IN IP4 {host}" not in content
        finally:
            receiver._cleanup_sdp()

    def test_sdp_cleanup_removes_file(self) -> None:
        receiver = _make_receiver()
        receiver._port = 5601
        path = receiver._write_sdp()
        assert __import__("os").path.exists(path)
        receiver._cleanup_sdp()
        assert not __import__("os").path.exists(path)


class TestReceiverPushFrame:
    def test_push_frame_into_empty_queue(self) -> None:
        receiver = _make_receiver()
        frame = VideoFrame(
            image=np.zeros((10, 10, 3), dtype=np.uint8),
            timestamp=1.0,
            sequence=0,
            width=10,
            height=10,
        )
        receiver._push_frame(frame)
        assert receiver._queue.qsize() == 1
        assert receiver._queue.get_nowait().sequence == 0

    def test_push_frame_drops_stale(self) -> None:
        receiver = _make_receiver()

        # Fill queue with first frame
        receiver._push_frame(
            VideoFrame(
                image=np.zeros((10, 10, 3), dtype=np.uint8),
                timestamp=1.0,
                sequence=0,
                width=10,
                height=10,
            )
        )
        assert receiver._queue.qsize() == 1

        # Push second frame - should drop the first
        receiver._push_frame(
            VideoFrame(
                image=np.zeros((10, 10, 3), dtype=np.uint8),
                timestamp=2.0,
                sequence=0,
                width=10,
                height=10,
            )
        )
        assert receiver._queue.qsize() == 1
        assert receiver._frames_dropped == 1
        # The queued frame should be the second one
        queued = receiver._queue.get_nowait()
        assert queued.timestamp == 2.0


class TestReceiverDeliverFrame:
    def test_burst_replaces_old_frames_without_decode_failure(self) -> None:
        receiver = _make_receiver()
        # Reproduce a consumer paused by console/status processing: no sleeps,
        # no packet loss simulation, just decoded-frame backpressure.
        for _ in range(30):
            receiver._deliver_frame(_make_mock_frame())
        assert receiver._health.frames_decoded == 30
        assert receiver._health.frames_dropped == 29
        assert receiver._health.decode_errors == 0
        assert receiver._health.last_error is None
        assert receiver._queue.qsize() == 1
        frame = receiver._queue.get_nowait()
        assert frame.sequence == 30
        assert frame.timestamp == receiver._health.last_frame_time

    def test_deliver_frame_updates_health(self) -> None:
        receiver = _make_receiver()
        mock_frame = _make_mock_frame()
        receiver._deliver_frame(mock_frame)

        assert receiver._queue.qsize() == 1
        assert receiver._health.frames_decoded == 1
        assert receiver._health.last_frame_time is not None
        assert receiver._sequence == 1

    def test_deliver_frame_bgr24(self) -> None:
        receiver = _make_receiver()
        image = np.zeros((480, 640, 3), dtype=np.uint8)
        image[100:200, 100:200] = [255, 0, 0]
        mock_frame = _make_mock_frame(image)
        receiver._deliver_frame(mock_frame)
        frame = receiver._queue.get_nowait()
        assert frame.image.shape == (480, 640, 3)
        assert frame.image[150, 150, 0] == 255  # BGR: blue channel
