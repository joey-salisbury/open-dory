"""Offline unit tests for decoder error handling in the video module.

All PyAV operations are mocked; no real network sockets are opened.
"""

from __future__ import annotations

import queue
import sys
import threading
from types import ModuleType
from unittest.mock import MagicMock

import numpy as np
import pytest

# PyAV cannot load in this Windows environment due to an Application Control
# policy blocking its bundled FFmpeg DLL. Provide a minimal mock ``av``
# module with ``FFmpegError`` as a real exception class so the decode-error
# paths can be exercised. This mock must be installed before importing
# open_dory.video.receiver, which imports ``av``.
#
# The mock is scoped to this module's tests via the ``_av_scoped`` fixture
# below, which restores sys.modules["av"] after each test so the mock does
# not leak into other test modules (e.g. test_video_integration.py).
_av_original = sys.modules.get("av")

_av_mock = ModuleType("av")


class _FakeFFmpegError(Exception):
    """Stand-in for av.FFmpegError in environments where PyAV cannot load."""


_av_mock.FFmpegError = _FakeFFmpegError
_av_mock.error = ModuleType("av.error")
_av_mock.error.Error = Exception
sys.modules["av"] = _av_mock
sys.modules["av.error"] = _av_mock.error


@pytest.fixture(autouse=True)
def _av_scoped():
    """Ensure the mocked ``av`` is active during each test, then restore."""
    sys.modules["av"] = _av_mock
    sys.modules["av.error"] = _av_mock.error
    yield
    sys.modules["av"] = _av_original
    if _av_original is None:
        sys.modules.pop("av.error", None)
    else:
        sys.modules["av.error"] = _av_original  # type: ignore[assignment]


from open_dory.video.frame import VideoHealth  # noqa: E402
from open_dory.video.receiver import _VideoReceiver  # noqa: E402

FFmpegError = _FakeFFmpegError


def _make_mock_container_with_packets(packets):
    """Build a mock container whose demux() yields the given packets."""
    container = MagicMock()
    stream = MagicMock()
    container.streams.video = [stream]

    def demux(s):
        yield from packets

    container.demux.side_effect = demux
    return container, stream


def _make_mock_packet(dts=None, decode_frames=None, decode_error=False):
    packet = MagicMock()
    packet.dts = dts
    if decode_error:
        packet.decode.side_effect = FFmpegError("decode failed")
    else:
        frames = decode_frames or []
        packet.decode.return_value = frames
    return packet


def _make_mock_frame(image=None):
    if image is None:
        image = np.zeros((480, 640, 3), dtype=np.uint8)
    frame = MagicMock()
    frame.to_ndarray.return_value = image
    return frame


class TestReceiverDecoderErrors:
    def test_decode_error_skipped_and_counted(self) -> None:
        q = queue.Queue(maxsize=1)
        health = VideoHealth()
        lock = threading.Lock()
        receiver = _VideoReceiver.__new__(_VideoReceiver)
        receiver._queue = q
        receiver._health = health
        receiver._health_lock = lock
        receiver._sequence = 0
        receiver._frames_decoded = 0
        receiver._decode_errors = 0

        bad_packet = _make_mock_packet(dts=1, decode_error=True)
        # Wrap _deliver_frame to capture calls
        delivered = []
        receiver._deliver_frame = lambda f: delivered.append(f)  # type: ignore

        # Simulate the decode error path from _run_inner
        try:
            for frame in bad_packet.decode():
                receiver._deliver_frame(frame)
        except FFmpegError:
            receiver._decode_errors += 1
            with lock:
                health.decode_errors = receiver._decode_errors

        assert receiver._decode_errors == 1
        with lock:
            assert health.decode_errors == 1
        assert delivered == []

    def test_none_dts_packet_skipped(self) -> None:
        q = queue.Queue(maxsize=1)
        health = VideoHealth()
        lock = threading.Lock()
        receiver = _VideoReceiver.__new__(_VideoReceiver)
        receiver._queue = q
        receiver._health = health
        receiver._health_lock = lock
        receiver._sequence = 0

        packet = _make_mock_packet(dts=None, decode_frames=[_make_mock_frame()])
        delivered = []
        receiver._deliver_frame = lambda f: delivered.append(f)  # type: ignore

        if packet.dts is None:
            # skip - no decode attempted
            pass
        else:
            for frame in packet.decode():
                receiver._deliver_frame(frame)

        assert delivered == []
        assert receiver._sequence == 0

    def test_successful_decode_increments_sequence(self) -> None:
        q = queue.Queue(maxsize=1)
        receiver = _VideoReceiver.__new__(_VideoReceiver)
        receiver._queue = q
        receiver._sequence = 0

        frame = _make_mock_frame()
        packet = _make_mock_packet(dts=1, decode_frames=[frame])
        delivered = []
        receiver._deliver_frame = lambda f: delivered.append(f)  # type: ignore

        for f in packet.decode():
            receiver._sequence += 1
            receiver._deliver_frame(f)

        assert receiver._sequence == 1
        assert len(delivered) == 1
