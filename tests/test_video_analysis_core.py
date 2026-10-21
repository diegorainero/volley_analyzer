"""Tests for volleyball_scout.core.video_analysis pure logic."""

import cv2
import numpy as np
import pytest

from volleyball_scout.core.video_analysis import (
    coalesce_segments,
    compute_clip_bounds,
    format_timestamp_ms,
    frame_to_ms,
    ms_to_frame,
    write_clip,
    write_compilation,
)

FPS = 25.0
TOTAL_FRAMES = 60
WIDTH, HEIGHT = 320, 240


@pytest.fixture()
def synthetic_video(tmp_path):
    path = tmp_path / "video.mp4"
    writer = cv2.VideoWriter(
        str(path),
        cv2.VideoWriter_fourcc(*"mp4v"),
        FPS,
        (WIDTH, HEIGHT),
    )
    assert writer.isOpened()
    for i in range(TOTAL_FRAMES):
        frame = np.full((HEIGHT, WIDTH, 3), i * 4 % 255, dtype=np.uint8)
        writer.write(frame)
    writer.release()
    return str(path)


def test_frame_to_ms_ms_to_frame_round_trip():
    for frame in (0, 1, 7, 25, 59, 1000):
        ms = frame_to_ms(frame, FPS)
        assert ms_to_frame(ms, FPS) == frame
    assert frame_to_ms(0, FPS) == 0
    assert frame_to_ms(30, FPS) == 1200
    assert ms_to_frame(1200, FPS) == 30


def test_format_timestamp_ms():
    assert format_timestamp_ms(0) == "00:00:00.000"
    assert format_timestamp_ms(1000) == "00:00:01.000"
    assert format_timestamp_ms(1500) == "00:00:01.500"
    assert format_timestamp_ms(61_234) == "00:01:01.234"
    assert format_timestamp_ms(3_661_500) == "01:01:01.500"
    assert format_timestamp_ms(-5) == "00:00:00.000"


def test_compute_clip_bounds_clamping():
    # 30 - 2*25 = -20 -> clamps to 0; 30 + 2*25 = 80 -> clamps to total-1
    start, end = compute_clip_bounds(30, TOTAL_FRAMES, 2.0, 2.0, FPS)
    assert start == 0
    assert end == TOTAL_FRAMES - 1

    start, end = compute_clip_bounds(5, TOTAL_FRAMES, 0.1, 0.1, FPS)
    assert start == max(0, round(5 - 2.5))
    assert end == min(TOTAL_FRAMES - 1, round(5 + 2.5))
    assert 0 <= start <= end < TOTAL_FRAMES

    start, end = compute_clip_bounds(0, TOTAL_FRAMES, 1.0, 1.0, FPS)
    assert start == 0
    assert end == 25


def test_write_clip_round_trip(synthetic_video, tmp_path):
    out = tmp_path / "clip.mp4"
    start, end = compute_clip_bounds(30, TOTAL_FRAMES, 2.0, 2.0, FPS)
    expected = end - start + 1
    written = write_clip(synthetic_video, str(out), start, end, FPS)
    assert written == expected
    assert out.exists()

    capture = cv2.VideoCapture(str(out))
    assert capture.isOpened()
    count = 0
    while True:
        ok, frame = capture.read()
        if not ok or frame is None:
            break
        assert frame.shape == (HEIGHT, WIDTH, 3)
        count += 1
    capture.release()
    assert count == expected


def test_coalesce_segments():
    assert coalesce_segments([]) == []
    assert coalesce_segments([(5, 9)]) == [(5, 9)]
    assert coalesce_segments([(20, 24), (5, 9)]) == [(5, 9), (20, 24)]
    # Overlapping
    assert coalesce_segments([(5, 10), (8, 15)]) == [(5, 15)]
    # Touching (next.start <= current.end + 1)
    assert coalesce_segments([(5, 9), (10, 15)]) == [(5, 15)]
    assert coalesce_segments([(5, 9), (11, 15)]) == [(5, 9), (11, 15)]
    # Contained segment
    assert coalesce_segments([(5, 15), (7, 9)]) == [(5, 15)]
    # Chained merges
    assert coalesce_segments([(0, 3), (2, 6), (6, 9)]) == [(0, 9)]


def test_write_compilation(synthetic_video, tmp_path):
    out = tmp_path / "compilation.mp4"
    written = write_compilation(synthetic_video, str(out), [(5, 9), (20, 24)], fps=FPS)
    assert written == 10
    assert out.exists()

    capture = cv2.VideoCapture(str(out))
    assert capture.isOpened()
    count = 0
    while True:
        ok, frame = capture.read()
        if not ok or frame is None:
            break
        assert frame.shape == (HEIGHT, WIDTH, 3)
        count += 1
    capture.release()
    assert count == 10


def test_write_compilation_empty_segments(synthetic_video, tmp_path):
    out = tmp_path / "empty.mp4"
    with pytest.raises(ValueError):
        write_compilation(synthetic_video, str(out), [], fps=FPS)
