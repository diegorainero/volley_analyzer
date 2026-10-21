"""QThread worker building a per-skill video compilation from scout events."""

from __future__ import annotations

import threading

import cv2
from PyQt6.QtCore import QThread, pyqtSignal

from volleyball_scout.core.video_analysis import write_compilation

DEFAULT_FPS = 25.0


class VideoCompilationWorker(QThread):
    """Render one concatenated mp4 around every anchor timestamp."""

    progress = pyqtSignal(int, int)
    finished_ok = pyqtSignal(str)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(
        self,
        video_path: str,
        out_path: str,
        anchor_seconds: list[float],
        pre_seconds: float,
        post_seconds: float,
        parent=None,
    ):
        super().__init__(parent)
        self._video_path = video_path
        self._out_path = out_path
        self._anchor_seconds = anchor_seconds
        self._pre_seconds = pre_seconds
        self._post_seconds = post_seconds
        self._stop_event = threading.Event()

    def request_stop(self) -> None:
        """Request a cooperative stop from the UI thread."""
        self._stop_event.set()

    def _is_stopped(self) -> bool:
        return self._stop_event.is_set()

    def _read_probe(self) -> tuple[float, int]:
        capture = cv2.VideoCapture(str(self._video_path))
        try:
            if not capture.isOpened():
                return DEFAULT_FPS, 0
            fps = float(capture.get(cv2.CAP_PROP_FPS))
            total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        finally:
            capture.release()
        if not fps or fps <= 0:
            fps = DEFAULT_FPS
        return fps, total

    def _compute_segments(self, fps: float, total: int) -> list[tuple[int, int]]:
        pre_frames = int(round(self._pre_seconds * fps))
        post_frames = int(round(self._post_seconds * fps))
        last_frame = max(0, total - 1)
        segments: list[tuple[int, int]] = []
        for anchor in self._anchor_seconds:
            frame = int(round(float(anchor) * fps))
            start = max(0, frame - pre_frames)
            end = min(last_frame, frame + post_frames)
            segments.append((start, end))
        return segments

    def run(self) -> None:
        try:
            fps, total = self._read_probe()
            segments = self._compute_segments(fps, total)
            write_compilation(
                self._video_path,
                self._out_path,
                segments,
                fps=fps,
                on_progress=self.progress.emit,
                should_stop=self._is_stopped,
            )
            if self._is_stopped():
                self.cancelled.emit()
            else:
                self.finished_ok.emit(self._out_path)
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI thread
            if self._is_stopped():
                self.cancelled.emit()
            else:
                self.failed.emit(str(exc))
