"""Offline tests for reusable Qt-independent local photo and video capture."""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

import av
import numpy as np
import pytest

from open_dory.video.capture import (
    VideoRecorder,
    build_capture_path,
    default_capture_dir,
    save_snapshot_png,
)
from open_dory.video.frame import VideoFrame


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
