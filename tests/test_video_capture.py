"""Offline tests for reusable Qt-independent local photo and video capture."""

from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from open_dory.video.capture import (
    VideoRecorder,
    build_capture_path,
    default_capture_dir,
    save_snapshot_png,
)
from open_dory.video.frame import VideoFrame

# Ensure real PyAV is active even if unit test modules installed a MagicMock
# in sys.modules["av"] during collection (matches test_video_integration.py).
_existing_av = sys.modules.get("av")
if _existing_av is not None and not hasattr(_existing_av, "__file__"):
    sys.modules.pop("av", None)
    sys.modules.pop("av.error", None)

import av  # noqa: E402

sys.modules["av"] = av
sys.modules["av.error"] = av.error


@pytest.fixture(autouse=True)
def _ensure_real_av():
    """Keep real PyAV bound regardless of test execution order."""
    sys.modules["av"] = av
    sys.modules["av.error"] = av.error
    yield


def _make_frame(
    width: int, height: int, ts: float, color_bgr: tuple[int, int, int], seq: int = 1
) -> VideoFrame:
    image = np.zeros((height, width, 3), dtype=np.uint8)
    image[:, :, 0] = color_bgr[0]
    image[:, :, 1] = color_bgr[1]
    image[:, :, 2] = color_bgr[2]
    return VideoFrame(
        image=image, timestamp=ts, sequence=seq, width=width, height=height
    )


def test_default_capture_dir_and_unique_names(tmp_path):
    default_dir = default_capture_dir()
    assert isinstance(default_dir, Path)
    assert "OpenDory" in str(default_dir)

    stamp = datetime(2026, 12, 29, 11, 5, 12, 123000)
    real_path = build_capture_path(
        tmp_path, kind="photo", extension=".png", simulated=False, now=stamp
    )
    sim_path = build_capture_path(
        tmp_path, kind="photo", extension=".png", simulated=True, now=stamp
    )
    assert real_path.name == "dory_photo_20261229_110512_123.png"
    assert sim_path.name == "dory_sim_photo_20261229_110512_123.png"

    real_path.write_bytes(b"existing")
    collision = build_capture_path(
        tmp_path, kind="photo", extension=".png", simulated=False, now=stamp
    )
    assert collision.name == "dory_photo_20261229_110512_123_1.png"


def test_save_snapshot_png_dimensions_and_pixels(tmp_path):
    # Pure red in BGR is (0, 0, 255).
    frame = _make_frame(160, 120, time.monotonic(), (0, 0, 255))
    path = save_snapshot_png(frame, tmp_path / "photos", simulated=True)
    assert path.exists()
    assert path.name.startswith("dory_sim_photo_")
    assert path.suffix == ".png"

    with av.open(str(path), mode="r") as container:
        decoded = next(container.decode(video=0))
        assert decoded.width == 160
        assert decoded.height == 120
        bgr = decoded.to_ndarray(format="bgr24")
        assert bgr.shape == (120, 160, 3)
        assert int(bgr[60, 80, 2]) == 255
        assert int(bgr[60, 80, 0]) == 0
        assert int(bgr[60, 80, 1]) == 0


def test_video_recorder_mp4_roundtrip_timing_and_repeated_runs(tmp_path):
    recorder = VideoRecorder(tmp_path / "videos", simulated=True)
    path1 = recorder.start()
    assert recorder.status.active
    assert path1.name.startswith("dory_sim_video_")

    t0 = time.monotonic()
    for i in range(12):
        color = (i * 20 % 255, 100, 220 - (i * 15 % 200))
        assert recorder.submit(_make_frame(160, 120, t0 + i * 0.1, color, seq=i + 1))
        time.sleep(0.015)

    st = recorder.stop(timeout=5.0)
    assert not st.active
    assert st.error is None
    assert st.frames_written == 12
    assert st.path is not None and st.path.exists()
    assert st.path.stat().st_size > 0

    with av.open(str(st.path), mode="r") as container:
        frames = list(container.decode(video=0))
        assert len(frames) >= 10
        assert frames[0].width == 160
        assert frames[0].height == 120

    # Second recording produces a distinct file and works cleanly.
    path2 = recorder.start()
    assert path2 != path1
    assert recorder.submit(_make_frame(161, 121, t0 + 2.0, (0, 255, 0), seq=1))
    st2 = recorder.stop(timeout=5.0)
    assert st2.error is None
    assert st2.frames_written == 1
    assert st2.path is not None and st2.path.exists()
    with av.open(str(st2.path), mode="r") as container:
        decoded = list(container.decode(video=0))
        assert len(decoded) == 1
        # Odd dimensions rounded to even for yuv420p H.264 compatibility.
        assert decoded[0].width == 160
        assert decoded[0].height == 120


def test_video_recorder_bounded_queue_zero_frames_and_errors(tmp_path):
    # 0-frame recording removes empty stub cleanly.
    rec = VideoRecorder(tmp_path, simulated=False)
    empty_path = rec.start()
    st = rec.stop()
    assert not st.active
    assert st.frames_written == 0
    assert not empty_path.exists()

    # Invalid frame is dropped and reported without raising.
    rec2 = VideoRecorder(tmp_path, simulated=False, max_queue_size=1)
    rec2.start()
    bad = VideoFrame(
        image=np.zeros((10, 10), dtype=np.uint8),
        timestamp=time.monotonic(),
        sequence=1,
        width=10,
        height=10,
    )
    assert not rec2.submit(bad)
    st2 = rec2.stop()
    assert st2.frames_dropped >= 1
    assert st2.error is not None

    # Writing to a file path (not a directory) fails cleanly without crashing.
    blocker = tmp_path / "not_a_dir"
    blocker.write_bytes(b"x")
    with pytest.raises(OSError):
        VideoRecorder(blocker).start()


def test_video_recorder_multisecond_irregular_jitter_and_duplicate_timestamps(tmp_path):
    """Regression for EINVAL (22) caused by 1/30 encoder time_base quantization."""
    width, height = 864, 480
    pattern = [0.033, 0.001, 0.033, 0.0, 0.034, 0.002, 0.048, 0.001, 0.033, 0.025]
    total_frames = 90
    recorder = VideoRecorder(tmp_path / "jitter", simulated=True, max_queue_size=128)
    path = recorder.start()

    ts = time.monotonic()
    first_ts = ts
    for i in range(total_frames):
        dt = pattern[i % len(pattern)] if i > 0 else 0.0
        ts += dt
        image = np.zeros((height, width, 3), dtype=np.uint8)
        # Distinct moving bar and changing background so frames differ materially.
        image[:, :, 0] = (i * 3) % 256
        image[:, :, 1] = 120
        x = (i * 8) % (width - 80)
        image[120:360, x : x + 80, 2] = 255
        assert recorder.submit(
            VideoFrame(
                image=image, timestamp=ts, sequence=i + 1, width=width, height=height
            )
        )

    expected_duration = ts - first_ts
    st = recorder.stop(timeout=15.0)
    assert st.error is None, st.error
    assert st.frames_written == total_frames
    assert st.frames_dropped == 0
    assert path.exists() and path.stat().st_size > 1024

    with av.open(str(path), mode="r") as container:
        stream = container.streams.video[0]
        assert stream.time_base is not None
        pkts = [p for p in container.demux(stream) if p.dts is not None]
        dts = [int(p.dts) for p in pkts]
        pts = [int(p.pts) for p in pkts if p.pts is not None]
        assert len(pkts) == total_frames
        assert all(b > a for a, b in zip(dts, dts[1:], strict=False))
        assert all(b > a for a, b in zip(pts, pts[1:], strict=False))
        assert stream.duration is not None
        actual_duration = float(stream.duration * stream.time_base)
        assert abs(actual_duration - expected_duration) < 0.25

    with av.open(str(path), mode="r") as container:
        decoded = list(container.decode(video=0))
        assert len(decoded) == total_frames
        assert decoded[0].width == width
        assert decoded[0].height == height
        first_arr = decoded[0].to_ndarray(format="bgr24").astype(np.int16)
        mid_arr = decoded[total_frames // 2].to_ndarray(format="bgr24").astype(np.int16)
        last_arr = decoded[-1].to_ndarray(format="bgr24").astype(np.int16)
        assert float(np.abs(mid_arr - first_arr).mean()) > 10.0
        assert float(np.abs(last_arr - mid_arr).mean()) > 10.0


def test_video_recorder_720p_native_resolution(tmp_path):
    width, height = 1280, 720
    rec = VideoRecorder(tmp_path / "hd", simulated=True, max_queue_size=32)
    path = rec.start()
    t0 = time.monotonic()
    for i in range(15):
        image = np.full((height, width, 3), (i * 15) % 256, dtype=np.uint8)
        assert rec.submit(
            VideoFrame(
                image=image,
                timestamp=t0 + i * 0.033,
                sequence=i + 1,
                width=width,
                height=height,
            )
        )
    st = rec.stop(timeout=15.0)
    assert st.error is None
    assert st.frames_written == 15
    with av.open(str(path), mode="r") as container:
        decoded = list(container.decode(video=0))
        assert len(decoded) == 15
        assert decoded[0].width == width
        assert decoded[0].height == height
