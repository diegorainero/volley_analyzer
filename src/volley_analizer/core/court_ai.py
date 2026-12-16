from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np

try:
    from ultralytics import YOLO
except Exception:  # pragma: no cover
    YOLO = None

# Number of frames sampled across the video for auto-detection.
AUTO_DETECT_FRAME_COUNT = 5
# Minimum frames that must return 4 keypoints to accept the median result.
AUTO_DETECT_MIN_SUCCESS = 3
# Max per-keypoint MAD (as a fraction of the frame diagonal) tolerated when
# accepting the median result. 0.02 = 2% of the diagonal (~42 px at 1080p).
AUTO_DETECT_MAX_SPREAD_RATIO = 0.02
# Frame diagonal used to normalize spread when the real frame size is unknown.
REFERENCE_FRAME_DIAG = 2202.0  # diagonal of a 1920x1080 frame


def _video_frame_indices(cap, count: int) -> list[int]:
    """Pick `count` frame indices spread across the video (0-based, ordered)."""
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total <= 0:
        return [0]
    count = max(1, min(count, total))
    step = max(1, (total - 1) // count)
    indices = sorted(set(min(i * step, total - 1) for i in range(count)))
    return indices or [0]


def auto_detect_field_points(
    video_path: str | int,
    model_path: str | Path,
    frame_count: int = AUTO_DETECT_FRAME_COUNT,
    conf: float = 0.25,
) -> tuple[list[list[float]] | None, int]:
    """Try to detect the 4 court corners on frames spread across the video.

    Samples `frame_count` frames, keeps detections that return exactly 4
    keypoints, and combines them per-keypoint with the MEDIAN. Accepts the
    result only when at least `AUTO_DETECT_MIN_SUCCESS` frames succeeded and
    the per-keypoint spread (median absolute deviation) is sane.

    Returns (points, successes). `points` is None when not accepted.
    Never raises: inference errors are swallowed and reported as failures.
    """
    if YOLO is None:
        return None, 0
    try:
        detector = CourtKeypointDetector(model_path)
    except Exception:
        return None, 0

    detections: list[list[list[float]]] = []
    try:
        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            return None, 0
        try:
            indices = _video_frame_indices(cap, frame_count)
            for idx in indices:
                cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                ret, frame = cap.read()
                if not ret or frame is None:
                    continue
                try:
                    points = detector.detect_field_points(frame, conf=conf)
                except Exception:
                    continue
                if points and len(points) == 4:
                    detections.append(points)
        finally:
            cap.release()
    except Exception:
        return None, 0

    return combine_detections(detections)


def combine_detections(
    detections: list[list[list[float]]],
    min_success: int = AUTO_DETECT_MIN_SUCCESS,
    max_spread_ratio: float = AUTO_DETECT_MAX_SPREAD_RATIO,
    frame_w: float | None = None,
    frame_h: float | None = None,
) -> tuple[list[list[float]] | None, int]:
    """Median-combine 4-point detections; accept only if enough and stable.

    The per-keypoint spread (max median absolute deviation across frames) is
    normalized by the frame diagonal and must stay below ``max_spread_ratio``
    (default 2%). ``frame_w``/``frame_h`` default to a 1920x1080 reference
    frame, so pixel-space detections are handled consistently.

    Backward compatible: extra kwargs are optional; returns (points|None, n).
    """
    if len(detections) < min_success:
        return None, len(detections)

    if frame_w is None or frame_h is None:
        frame_w, frame_h = REFERENCE_FRAME_DIAG * 0.8716, REFERENCE_FRAME_DIAG * 0.49

    diagonal = math.hypot(frame_w, frame_h)
    if diagonal <= 0:
        return None, len(detections)

    stacked = np.array(detections, dtype=float)  # (n, 4, 2)
    median = np.median(stacked, axis=0)  # (4, 2)
    spread_px = float(np.median(np.abs(stacked - median), axis=0).max())
    if spread_px / diagonal > max_spread_ratio:
        return None, len(detections)
    return [[float(x), float(y)] for x, y in median], len(detections)


def median_spread_px(detections, frame_w, frame_h) -> float:
    """Max per-keypoint median absolute deviation, in pixel units."""
    stacked = np.array(detections, dtype=float)
    median = np.median(stacked, axis=0)
    return float(np.median(np.abs(stacked - median), axis=0).max())


class CourtKeypointDetector:
    """Rilevatore sperimentale dei 4 angoli campo tramite modello YOLO keypoints.

    Richiede un modello custom addestrato a restituire almeno 4 keypoint ordinati:
    alto-sinistra, alto-destra, basso-destra, basso-sinistra.
    """

    def __init__(self, model_path: str | Path):
        if YOLO is None:
            raise RuntimeError("Ultralytics non disponibile: installa ultralytics")
        self.model = YOLO(str(model_path))

    def detect_field_points(
        self, frame: np.ndarray, conf: float = 0.25
    ) -> list[list[float]] | None:
        results = self.model.predict(frame, verbose=False, conf=conf)
        if not results:
            return None
        result = results[0]
        keypoints = getattr(result, "keypoints", None)
        if keypoints is None or keypoints.xy is None or len(keypoints.xy) == 0:
            return None

        points = keypoints.xy[0].cpu().numpy().tolist()
        if len(points) < 4:
            return None
        return [[float(x), float(y)] for x, y in points[:4]]
