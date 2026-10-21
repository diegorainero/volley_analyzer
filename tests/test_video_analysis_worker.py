"""Tests for AnalysisFrameWorker command-driven semantics (no free-running)."""

import cv2
import numpy as np
import pytest
from PyQt6.QtCore import Qt

from volleyball_scout.ui.video_analysis_panel import AnalysisFrameWorker

FPS = 25
TOTAL_FRAMES = 10
WIDTH, HEIGHT = 64, 48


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
        frame = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)
        cv2.putText(
            frame,
            str(i),
            (5, 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (255, 255, 255),
            2,
        )
        writer.write(frame)
    writer.release()
    return path


def _wait_for(predicate, timeout=2.0):
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_worker_does_not_free_run_and_honors_seeks(synthetic_video):
    capture = cv2.VideoCapture(str(synthetic_video))
    assert capture.isOpened()

    worker = AnalysisFrameWorker(capture, FPS)
    received: list[tuple[int | None, int]] = []

    def on_frame(frame, frame_index):
        received.append((frame, frame_index))

    worker.frame_captured.connect(on_frame, type=Qt.ConnectionType.DirectConnection)
    worker.start()

    import time

    worker.request_seek(3)
    assert _wait_for(lambda: len(received) >= 1), "no frame after seek(3)"
    time.sleep(0.3)

    assert len(received) == 1, f"worker free-running: {len(received)} frames"
    assert received[0][1] == 3

    worker.request_seek(4)
    assert _wait_for(lambda: len(received) >= 2), "no frame after seek(4)"
    assert received[1][1] == 4
    time.sleep(0.1)
    assert len(received) == 2

    worker.request_stop()
    assert worker.wait(2000)
    assert len(received) == 2

    capture.release()


def test_playback_speeds_values():
    from volleyball_scout.ui.video_analysis_panel import PLAYBACK_SPEEDS

    assert [value for _, value in PLAYBACK_SPEEDS] == [
        0.25,
        0.5,
        1.0,
        2.0,
        3.0,
        5.0,
    ]
    assert PLAYBACK_SPEEDS[2] == ("1x", 1.0)
