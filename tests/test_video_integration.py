"""Offline integration test for the video decode pipeline.

Uses real PyAV to encode a synthetic H.264 test pattern in memory, then
decode it to verify the BGR24 frame-delivery path works end-to-end.
No network sockets are opened.
"""

from __future__ import annotations

import io
import sys

import numpy as np
import pytest

# Ensure real PyAV is used, not a mock left in sys.modules by other test
# modules (test_video_decoder.py, test_video_receiver.py,
# test_video_stream.py all insert mocks into sys.modules["av"] at import
# time and those persist for the whole session).
sys.modules.pop("av", None)
sys.modules.pop("av.error", None)

try:
    import av as _av_module

    if not hasattr(_av_module, "open"):
        raise ImportError("PyAV not available (no av.open attribute)")
    av = _av_module
    _AV_AVAILABLE = True
except ImportError:
    # Release CI installs [video]; missing real codec support must fail rather
    # than turning a regression gate green through an optional-dependency skip.
    raise

# Pin sys.modules["av"] to the real PyAV module so that mocks installed by
# other test modules (at collection time) do not cause "av is not a package"
# errors when this module's tests execute.
if av is not None:
    sys.modules["av"] = av
    sys.modules["av.error"] = av.error

pytestmark = pytest.mark.skipif(not _AV_AVAILABLE, reason="PyAV not available")


@pytest.fixture(autouse=True)
def _ensure_real_av():
    """Ensure sys.modules["av"] is real PyAV before each test.

    Other test modules install mocks into sys.modules["av"] that persist
    across the session. This fixture guarantees real PyAV is active whenever
    an integration test runs, regardless of execution order.
    """
    if av is not None:
        sys.modules["av"] = av
        sys.modules["av.error"] = av.error
    yield


def _encode_synthetic_h264() -> bytes:
    """Encode a small synthetic H.264 test pattern in memory.

    Returns the raw H.264 byte stream (annex B) suitable for feeding
    back into a PyAV decoder.
    """
    width, height = 64, 64
    buffer = io.BytesIO()
    container = av.open(buffer, mode="w", format="h264")
    stream = container.add_stream("h264", rate=30)
    stream.width = width
    stream.height = height
    stream.pix_fmt = "yuv420p"

    # Create a simple test frame: gradient with a red square
    frame = av.VideoFrame(width=width, height=height, format="rgb24")
    img = np.zeros((height, width, 3), dtype=np.uint8)
    img[:, :, 0] = np.arange(width, dtype=np.uint8)[None, :]  # red gradient
    img[:, :, 1] = np.arange(height, dtype=np.uint8)[:, None]  # green gradient
    img[20:44, 20:44] = [255, 0, 0]  # red square

    frame.planes[0].update(img.tobytes())
    packet = stream.encode(frame)
    container.mux(packet)
    # Flush encoder
    for packet in stream.encode():
        container.mux(packet)
    container.close()
    return buffer.getvalue()


def _decode_h264(data: bytes):
    """Decode H.264 bytes and return list of (timestamp, image) tuples.

    PyAV 19.x delivers H.264 Annex B packets with ``dts=None`` even though
    ``packet.decode()`` still yields valid frames. Skipping on ``dts is None``
    would discard every packet, so all demuxed packets are decoded and only
    empty decode results are skipped.
    """
    container = av.open(io.BytesIO(data), format="h264")
    stream = container.streams.video[0]
    stream.thread_type = "AUTO"
    results = []
    for packet in container.demux(stream):
        for frame in packet.decode():
            img = frame.to_ndarray(format="bgr24")
            results.append((frame.time_base, img))
    container.close()
    return results


class TestVideoIntegration:
    def test_synthetic_h264_encode_decode(self) -> None:
        data = _encode_synthetic_h264()
        assert len(data) > 0
        frames = _decode_h264(data)
        assert len(frames) >= 1
        # Verify the decoded frame is BGR24
        _, img = frames[0]
        assert img.dtype == np.uint8
        assert img.shape[2] == 3  # BGR channels

    def test_frame_shape_matches_source(self) -> None:
        width, height = 64, 64
        data = _encode_synthetic_h264()
        frames = _decode_h264(data)
        assert len(frames) >= 1
        _, img = frames[0]
        assert img.shape == (height, width, 3)
