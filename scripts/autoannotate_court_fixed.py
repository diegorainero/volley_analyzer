"""Auto-annotate fixed-camera court frames with the 4 pilot court corners.

The camera is fixed, so the court corners are constant across all frames.
Writes one YOLO pose label per image in data/court_keypoints/raw_frames into
data/court_keypoints/labels/all/<same_basename>.txt:

    class cx cy w h  kx ky v  kx ky v  kx ky v  kx ky v   (17 tokens, [0,1])

The bounding box is the bounding box of the 4 visible points, padded by at
least 8 px on each side and clipped to the image. All keypoints use v=2.

Usage:
    venv/bin/python scripts/autoannotate_court_fixed.py [--force] [--render-overlays N]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from annotate_court_keypoints import CourtAnnotationStore, is_label_annotated  # noqa: E402

# Pilot-verified corners on the fixed DVR camera (1920x1080), +-5 px accuracy.
# Order: 0 alto-sinistra, 1 alto-destra, 2 basso-destra, 3 basso-sinistra.
CORNERS_PX = [(340, 287), (980, 285), (1390, 570), (520, 765)]
FRAME_W = 1920
FRAME_H = 1080
BBOX_PAD_PX = 8  # minimum padding on each side, in pixels

DEFAULT_FRAMES_DIR = PROJECT_ROOT / "data" / "court_keypoints" / "raw_frames"
DEFAULT_LABELS_DIR = PROJECT_ROOT / "data" / "court_keypoints" / "labels" / "all"
DEFAULT_OVERLAY_DIR = Path("/tmp/opencode/court_overlays")

POINT_COLORS_BGR = {
    0: (0, 0, 255),    # P0 red
    1: (0, 255, 0),    # P1 green
    2: (255, 0, 0),    # P2 blue
    3: (0, 255, 255),  # P3 yellow
}
POLYGON_COLOR_BGR = (255, 255, 255)  # white polygon outline
CROSSHAIR_HALF = 10


def build_label_text(class_id: int = 0) -> str:
    """Build the 17-token YOLO pose row for the fixed corners."""
    xs = [float(x) for x, _ in CORNERS_PX]
    ys = [float(y) for _, y in CORNERS_PX]
    pad = float(BBOX_PAD_PX)

    x0 = max(min(xs) - pad, 0.0)
    y0 = max(min(ys) - pad, 0.0)
    x1 = min(max(xs) + pad, float(FRAME_W))
    y1 = min(max(ys) + pad, float(FRAME_H))

    cx = (x0 + x1) / 2.0 / FRAME_W
    cy = (y0 + y1) / 2.0 / FRAME_H
    bw = (x1 - x0) / FRAME_W
    bh = (y1 - y0) / FRAME_H

    row = [str(class_id), f"{cx:.6f}", f"{cy:.6f}", f"{bw:.6f}", f"{bh:.6f}"]
    for kx, ky in CORNERS_PX:
        nx = min(max(float(kx) / FRAME_W, 0.0), 1.0)
        ny = min(max(float(ky) / FRAME_H, 0.0), 1.0)
        row.extend([f"{nx:.6f}", f"{ny:.6f}", "2"])
    return " ".join(row)


def _overlay_indices(total: int, n: int) -> list[int]:
    """First n indices, then n/2 from the middle and n/2 from the end."""
    if total == 0 or n <= 0:
        return []
    n = min(n, total)
    n_half = max(1, n // 2)
    indices = list(range(min(n, total)))
    mid = total // 2
    for start in (mid, max(total - n_half, 0)):
        for idx in range(start, min(start + n_half, total)):
            if idx not in indices:
                indices.append(idx)
    return sorted(set(indices))


def render_overlays(
    frames_dir: Path, overlay_dir: Path, n: int
) -> list[Path]:
    """Draw corners + polygon on a sample of frames and save them."""
    import cv2
    import numpy as np

    overlay_dir.mkdir(parents=True, exist_ok=True)
    frames = sorted(
        p for p in frames_dir.iterdir()
        if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".bmp"}
    )
    written: list[Path] = []
    for idx in _overlay_indices(len(frames), n):
        frame_path = frames[idx]
        img = cv2.imread(str(frame_path))
        if img is None:
            continue
        for i, (x, y) in enumerate(CORNERS_PX):
            color = POINT_COLORS_BGR[i]
            cv2.drawMarker(
                img, (x, y), color, cv2.MARKER_CROSS,
                thickness=1, markerSize=2 * CROSSHAIR_HALF,
            )
            cv2.circle(img, (x, y), 4, color, -1)
            cv2.putText(
                img, f"P{i}", (x + 8, y - 8),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1, cv2.LINE_AA,
            )
        polygon = np.array([(x, y) for x, y in CORNERS_PX], dtype=int)
        cv2.polylines(
            img, [polygon], True, POLYGON_COLOR_BGR, 2, cv2.LINE_AA
        )
        out_path = overlay_dir / f"overlay_{frame_path.stem}.jpg"
        cv2.imwrite(str(out_path), img)
        written.append(out_path)
    return written


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Auto-annota i 4 angoli del campo su tutti i frame (camera fissa)"
    )
    parser.add_argument(
        "--frames-dir", type=Path, default=DEFAULT_FRAMES_DIR,
        help=f"Cartella frame grezzi (default: {DEFAULT_FRAMES_DIR})",
    )
    parser.add_argument(
        "--labels-dir", type=Path, default=DEFAULT_LABELS_DIR,
        help=f"Cartella label di destinazione (default: {DEFAULT_LABELS_DIR})",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="Sovrascrive le label esistenti (default: salta i frame già annotati)",
    )
    parser.add_argument(
        "--render-overlays", type=int, default=0, metavar="N",
        help=(
            "Disegna punti e poligono sui primi N frame (più N/2 da metà e fine) "
            f"in {DEFAULT_OVERLAY_DIR}"
        ),
    )
    parser.add_argument(
        "--overlay-dir", type=Path, default=DEFAULT_OVERLAY_DIR,
        help=f"Cartella overlay (default: {DEFAULT_OVERLAY_DIR})",
    )
    args = parser.parse_args()

    if not args.frames_dir.is_dir():
        print(f"ERRORE: cartella frame non trovata: {args.frames_dir}")
        return 1

    store = CourtAnnotationStore(args.frames_dir, args.labels_dir)
    frames = store.list_frames()
    if not frames:
        print(f"ERRORE: nessun frame in {args.frames_dir}")
        return 1

    label_text = build_label_text()
    written, skipped = 0, 0
    for frame in frames:
        label_path = store.label_path(frame)
        if not args.force and is_label_annotated(store.load_label_text(frame)):
            skipped += 1
            continue
        label_path.parent.mkdir(parents=True, exist_ok=True)
        label_path.write_text(label_text + "\n", encoding="utf-8")
        written += 1

    print(
        f"Label scritte: {written} | saltate (già annotate): {skipped} | "
        f"frame totali: {len(frames)} | destinazione: {store.labels_dir}"
    )

    if args.render_overlays > 0:
        overlays = render_overlays(args.frames_dir, args.overlay_dir, args.render_overlays)
        print(f"Overlay generati: {len(overlays)} in {args.overlay_dir}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
