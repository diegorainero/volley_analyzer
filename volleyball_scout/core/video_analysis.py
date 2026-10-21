"""Pure-logic helpers for frame-precise manual video analysis."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2


@dataclass
class VideoMarker:
    """A labeled analysis marker pinned to one exact video frame."""

    frame_index: int
    timestamp_ms: int
    label: str


def frame_to_ms(frame: int, fps: float) -> int:
    """Convert a frame index to milliseconds using the source fps."""
    if fps <= 0:
        return 0
    return int(round((float(frame) / float(fps)) * 1000.0))


def ms_to_frame(ms: float, fps: float) -> int:
    """Convert milliseconds to the nearest frame index."""
    if fps <= 0:
        return 0
    return int(round((float(ms) / 1000.0) * float(fps)))


def format_timestamp_ms(ms: float) -> str:
    """Format milliseconds as HH:MM:SS.mmm."""
    total = max(0, int(round(float(ms))))
    hours, remainder = divmod(total, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def compute_clip_bounds(
    frame: int,
    total_frames: int,
    pre_seconds: float,
    post_seconds: float,
    fps: float,
) -> tuple[int, int]:
    """Compute the inclusive frame window around a moment, clamped to the video."""
    if fps <= 0 or total_frames <= 0:
        return (0, 0)
    start = int(round(float(frame) - float(pre_seconds) * float(fps)))
    end = int(round(float(frame) + float(post_seconds) * float(fps)))
    return (max(0, start), min(int(total_frames) - 1, max(0, end)))


def _video_writer(out_path: str, fps: float, width: int, height: int) -> cv2.VideoWriter:
    """Create a VideoWriter selecting the codec from the output extension."""
    fourcc = getattr(cv2, "VideoWriter_fourcc", None)
    if fourcc is None:
        raise IOError("cv2.VideoWriter_fourcc not available")

    extension = Path(str(out_path)).suffix.lower()
    if extension in (".mp4", ".m4v", ".mov"):
        codec = "mp4v"
    elif extension == ".avi":
        codec = "XVID"
    else:
        codec = "mp4v"

    writer = cv2.VideoWriter(str(out_path), fourcc(*codec), float(fps), (width, height))
    if not writer.isOpened():
        if extension in (".mp4", ".m4v", ".mov", ".avi"):
            raise IOError(f"Cannot create video writer for: {out_path}")
        raise IOError(
            "Cannot create video writer for: "
            f"{out_path}. Use a .mp4 or .avi output path."
        )
    return writer


def write_clip(
    video_path: str,
    out_path: str,
    start_frame: int,
    end_frame: int,
    fps: float,
) -> int:
    """Write an inclusive frame range to a new clip. Returns frames written."""
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise IOError(f"Cannot open video: {video_path}")
    try:
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        writer_fps = float(fps) if fps and fps > 0 else 25.0

        writer = _video_writer(out_path, writer_fps, width, height)

        written = 0
        try:
            ok, frame = capture.read()
            while ok and frame is not None and written <= end_frame:
                if written >= start_frame:
                    writer.write(frame)
                ok, frame = capture.read()
                written += 1
        finally:
            writer.release()

        return max(0, min(end_frame, written - 1) - start_frame + 1)
    finally:
        capture.release()


def coalesce_segments(segments: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Sort segments by start and merge overlapping or touching ones."""
    if not segments:
        return []
    ordered = sorted(segments)
    merged: list[list[int]] = []
    for start, end in ordered:
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def write_compilation(
    video_path: str,
    out_path: str,
    segments: list[tuple[int, int]],
    fps: float | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> int:
    """Concatenate frame segments into one video. Returns frames written."""
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise IOError(f"Cannot open video: {video_path}")
    try:
        if fps is None or fps <= 0:
            fps = float(capture.get(cv2.CAP_PROP_FPS)) or 0.0
        if fps <= 0:
            fps = 25.0

        total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if total <= 0:
            total = max((end for _, end in segments), default=-1) + 1

        valid: list[tuple[int, int]] = []
        for start, end in segments:
            start = max(0, int(start))
            end = min(int(total) - 1, int(end))
            if end >= start:
                valid.append((start, end))
        segments = coalesce_segments(valid)

        if not segments:
            raise ValueError("no valid segments")

        total_frames = sum(end - start + 1 for start, end in segments)
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        writer = _video_writer(out_path, fps, width, height)

        written = 0
        try:
            for start, end in segments:
                if should_stop is not None and should_stop():
                    break
                capture.set(cv2.CAP_PROP_POS_FRAMES, start)
                for _frame_index in range(start, end + 1):
                    ok, frame = capture.read()
                    if not ok or frame is None:
                        break
                    writer.write(frame)
                    written += 1
                    if should_stop is not None and should_stop():
                        break
                    if on_progress is not None:
                        on_progress(written, total_frames)
        finally:
            writer.release()
        return written
    finally:
        capture.release()
