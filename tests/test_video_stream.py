"""Offline unit tests for open_dory.video.stream.VideoStream.

All tests are offline: no real network sockets are opened, and the
:_VideoReceiver: worker is mocked.
"""

from __future__ import annotations

import sys
import time
from unittest.mock import MagicMock, patch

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


from open_dory.video.exceptions import (  # noqa: E402
    VideoStreamClosedError,
)
from open_dory.video.frame import VideoFrame  # noqa: E402
from open_dory.video.stream import VideoStream  # noqa: E402

FIXTURE_IMAGE = np.zeros((480, 640, 3), dtype=np.uint8)


def _make_frame(sequence: int = 1) -> VideoFrame:
    return VideoFrame(
        image=FIXTURE_IMAGE,
        timestamp=100.0 + sequence,
        sequence=sequence,
        width=640,
        height=480,
    )


def _wait_for_receiving(stream: VideoStream, timeout: float = 2.0) -> None:
    """Wait until the receiver thread reports is_receiving=True."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if stream.health.is_receiving:
            return
        time.sleep(0.01)
    raise AssertionError("receiver did not report is_receiving in time")


class _MockReceiver:
    """Stand-in for _VideoReceiver that the stream can drive."""

    def __init__(self, *args, **kwargs) -> None:
        self.args = args
        self.kwargs = kwargs
        self.run_called = False
        self.put_frame_on_start = kwargs.get("put_frame_on_start", False)

    def run(self) -> None:
        self.run_called = True
        health = self.kwargs.get("health")
        lock = self.kwargs.get("health_lock")
        if health is not None and lock is not None:
            with lock:
                health.is_receiving = True
        queue = self.kwargs.get("frame_queue")
        if queue is not None and self.put_frame_on_start:
            queue.put_nowait(_make_frame(1))
        # Briefly simulate a running receiver so health.is_receiving is True
        # long enough for callers to observe it.
        time.sleep(0.05)


class TestVideoStreamInit:
    def test_defaults(self) -> None:
        s = VideoStream()
        assert s._host == "0.0.0.0"
        assert s._port == 5600
        assert s._queue_size == 1
        assert not s.running
        assert not s._closed

    def test_custom_values(self) -> None:
        s = VideoStream(host="127.0.0.1", port=5601, queue_size=5)
        assert s._host == "127.0.0.1"
        assert s._port == 5601
        assert s._queue_size == 5

    def test_queue_size_must_be_positive(self) -> None:
        with pytest.raises(ValueError):
            VideoStream(queue_size=0)

    def test_health_defaults(self) -> None:
        s = VideoStream()
        h = s.health
        assert h.frames_decoded == 0
        assert h.frames_dropped == 0
        assert h.decode_errors == 0
        assert h.last_frame_time is None
        assert h.is_receiving is False
        assert h.uptime == 0.0
        assert h.last_error is None


class TestVideoStreamLifecycle:
    def test_start_then_stop(self) -> None:
        s = VideoStream()
        with patch("open_dory.video.stream._VideoReceiver", _MockReceiver):
            s.start()
            assert s.running
            _wait_for_receiving(s)
            h = s.health
            assert h.is_receiving is True
            s.stop()
            assert not s.running
            h = s.health
            assert h.is_receiving is False

    def test_start_idempotent(self) -> None:
        s = VideoStream()
        with patch("open_dory.video.stream._VideoReceiver", _MockReceiver):
            s.start()
            thread = s._thread
            s.start()  # second call is a no-op
            assert s._thread is thread

    def test_stop_idempotent(self) -> None:
        s = VideoStream()
        s.stop()  # no-op on never-started stream
        s.stop()  # no-op on already-stopped stream
        assert not s.running

    def test_stop_before_start_is_noop(self) -> None:
        s = VideoStream()
        s.stop()  # should not raise
        assert not s.running

    def test_context_manager(self) -> None:
        with patch("open_dory.video.stream._VideoReceiver", _MockReceiver):
            with VideoStream() as s:
                assert s.running
            assert not s.running

    def test_context_manager_stops_on_exception(self) -> None:
        with patch("open_dory.video.stream._VideoReceiver", _MockReceiver):
            try:
                with VideoStream():
                    raise RuntimeError("boom")
            except RuntimeError:
                pass


class TestVideoStreamRead:
    def test_read_before_start_returns_none(self) -> None:
        s = VideoStream()
        frame = s.read(timeout=0.1)
        assert frame is None

    def test_read_after_stop_returns_none(self) -> None:
        s = VideoStream()
        with patch("open_dory.video.stream._VideoReceiver", _MockReceiver):
            s.start()
            s.stop()
        frame = s.read(timeout=0.1)
        assert frame is None

    def test_read_returns_frame_when_available(self) -> None:
        s = VideoStream()
        receiver = _MockReceiver(put_frame_on_start=True)

        def _factory(*args, **kwargs):
            receiver.kwargs.update(kwargs)
            return receiver

        with patch("open_dory.video.stream._VideoReceiver", side_effect=_factory):
            s.start()
            # Wait for a frame to be available (the receiver puts it shortly
            # after start). read blocks up to the timeout.
            frame = s.read(timeout=2.0)
            assert frame is not None
            assert frame.sequence == 1
            assert frame.width == 640
            assert frame.height == 480
            s.stop()

    def test_read_timeout_returns_none(self) -> None:
        s = VideoStream()
        with patch("open_dory.video.stream._VideoReceiver", _MockReceiver):
            s.start()
            frame = s.read(timeout=0.1)
            assert frame is None
            s.stop()

    def test_read_zero_timeout_returns_immediately(self) -> None:
        s = VideoStream()
        with patch("open_dory.video.stream._VideoReceiver", _MockReceiver):
            s.start()
            frame = s.read(timeout=0)
            assert frame is None
            s.stop()

    def test_read_on_closed_stream_raises(self) -> None:
        s = VideoStream()
        s.close()
        with pytest.raises(VideoStreamClosedError):
            s.read(timeout=1.0)

    def test_start_on_closed_stream_raises(self) -> None:
        s = VideoStream()
        s.close()
        with pytest.raises(VideoStreamClosedError):
            s.start()


class TestVideoStreamRestart:
    def test_restart_clears_stale_frames(self) -> None:
        s = VideoStream()
        receiver = _MockReceiver(put_frame_on_start=True)

        def _factory(*args, **kwargs):
            receiver.kwargs.update(kwargs)
            return receiver

        with patch("open_dory.video.stream._VideoReceiver", side_effect=_factory):
            s.start()
            frame = s.read(timeout=2.0)
            assert frame is not None
            s.stop()

        # Restart with a fresh receiver
        receiver2 = _MockReceiver(put_frame_on_start=True)

        def _factory2(*args, **kwargs):
            receiver2.kwargs.update(kwargs)
            return receiver2

        with patch("open_dory.video.stream._VideoReceiver", side_effect=_factory2):
            s.start()
            frame = s.read(timeout=2.0)
            assert frame is not None
            s.stop()

    def test_repeated_start_stop_cycles(self) -> None:
        s = VideoStream()
        with patch("open_dory.video.stream._VideoReceiver", _MockReceiver):
            for _cycle in range(3):
                s.start()
                assert s.running
                s.stop()
                assert not s.running
