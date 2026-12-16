"""Standalone annotator for the 4 volleyball court corners (YOLO pose labels).

Annotates the raw frames extracted in data/court_keypoints/raw_frames and writes
YOLO pose labels (one object, 4 keypoints) to data/court_keypoints/labels/all.

Usage:
    venv/bin/python scripts/annotate_court_keypoints.py
    venv/bin/python scripts/annotate_court_keypoints.py --frames-dir <dir> --labels-dir <dir>

Click order: P0 alto-sinistra, P1 alto-destra, P2 basso-destra, P3 basso-sinistra.
Keys: Left/Right navigate, S save+next, R restart points, Del remove last, Esc quit.
Right-click on an existing point restarts the points for the current frame.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPen
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp"}
KPT_COUNT = 4
POINT_NAMES = ["P0 alto-sinistra", "P1 alto-destra", "P2 basso-destra", "P3 basso-sinistra"]
POINT_COLORS = ["#00cc44", "#ff3333", "#ff9900", "#33ccff"]
HANDLE_RADIUS_PX = 12.0  # handle radius in widget pixels


# --------------------------------------------------------------------------- #
# Core logic (Qt-free, unit-testable)
# --------------------------------------------------------------------------- #
def parse_label_text(text: str | None) -> list[list[float]] | None:
    """Parse a YOLO pose label file.

    Returns the normalized keypoints ``[kx, ky, v]`` of the first object row,
    truncated/padded to KPT_COUNT, or None when no usable row exists.
    """
    if not text:
        return None
    for raw_line in text.strip().splitlines():
        tokens = raw_line.split()
        if len(tokens) < 6:  # class cx cy + at least one keypoint
            continue
        values = tokens[5:]  # skip class id, cx, cy, w, h
        if len(values) < 3 or len(values) % 3 != 0:
            continue
        kpts: list[list[float]] = []
        valid = True
        for i in range(0, len(values), 3):
            try:
                kx = float(values[i])
                ky = float(values[i + 1])
                v = int(float(values[i + 2]))
            except ValueError:
                valid = False
                break
            kpts.append([kx, ky, v])
        if valid and kpts:
            return kpts[:KPT_COUNT]
    return None


def is_label_annotated(text: str | None) -> bool:
    """A label counts as annotated when it has KPT_COUNT keypoints, all visible."""
    kpts = parse_label_text(text)
    return bool(kpts) and len(kpts) == KPT_COUNT and all(k[2] > 0 for k in kpts)


def serialize_label(
    points: list[list[float] | list[float | int] | None],
    img_w: int,
    img_h: int,
    class_id: int = 0,
) -> str:
    """Serialize points to one YOLO pose row.

    ``points`` entries are ``[x_px, y_px, v]`` (v > 0 visible); missing entries
    are emitted with v=0. Coordinates are normalized to [0, 1]. The bounding box
    is derived from the visible keypoints.
    """
    if img_w <= 0 or img_h <= 0:
        raise ValueError("Dimensioni immagine non valide")

    kpts: list[tuple[float, float, int]] = []
    for i in range(KPT_COUNT):
        entry = points[i] if i < len(points) else None
        if entry is None or len(entry) < 2 or int(entry[2]) <= 0:
            kpts.append((0.0, 0.0, 0))
        else:
            kx = min(max(float(entry[0]) / img_w, 0.0), 1.0)
            ky = min(max(float(entry[1]) / img_h, 0.0), 1.0)
            kpts.append((kx, ky, int(entry[2])))

    visible = [(x, y) for x, y, v in kpts if v > 0]
    if visible:
        xs = [p[0] for p in visible]
        ys = [p[1] for p in visible]
        cx = (min(xs) + max(xs)) / 2.0
        cy = (min(ys) + max(ys)) / 2.0
        bw = max(max(xs) - min(xs), 0.05)
        bh = max(max(ys) - min(ys), 0.05)
        cx = min(max(cx, bw / 2.0), 1.0 - bw / 2.0)
        cy = min(max(cy, bh / 2.0), 1.0 - bh / 2.0)
    else:
        cx = cy = 0.5
        bw = bh = 0.6

    row = [str(class_id), f"{cx:.6f}", f"{cy:.6f}", f"{bw:.6f}", f"{bh:.6f}"]
    for kx, ky, v in kpts:
        row.extend([f"{kx:.6f}", f"{ky:.6f}", str(v)])
    return " ".join(row)


def normalized_to_pixels(
    kpts: list[list[float]], img_w: int, img_h: int
) -> list[list[float]]:
    """Convert visible normalized keypoints to image pixel coordinates."""
    if img_w <= 0 or img_h <= 0:
        return []
    return [
        [k[0] * img_w, k[1] * img_h] for k in kpts if len(k) >= 3 and k[2] > 0
    ]


class CourtAnnotationStore:
    """Reads/writes court corner labels for a frames directory (Qt-free)."""

    def __init__(self, frames_dir: Path | str, labels_dir: Path | str) -> None:
        self.frames_dir = Path(frames_dir)
        self.labels_dir = Path(labels_dir)
        self.labels_dir.mkdir(parents=True, exist_ok=True)

    def list_frames(self) -> list[Path]:
        if not self.frames_dir.exists():
            return []
        return sorted(
            p
            for p in self.frames_dir.iterdir()
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
        )

    def label_path(self, frame_path: Path | str) -> Path:
        return self.labels_dir / (Path(frame_path).stem + ".txt")

    def load_label_text(self, frame_path: Path | str) -> str | None:
        path = self.label_path(frame_path)
        if not path.exists():
            return None
        return path.read_text(encoding="utf-8")

    def load_points_px(
        self, frame_path: Path | str, img_w: int, img_h: int
    ) -> list[list[float]]:
        """Load existing label and map it back to pixel coordinates."""
        kpts = parse_label_text(self.load_label_text(frame_path)) or []
        return normalized_to_pixels(kpts, img_w, img_h)

    def save_label(
        self,
        frame_path: Path | str,
        points_px_v: list[list[float] | list[float | int] | None],
        img_w: int,
        img_h: int,
    ) -> Path:
        path = self.label_path(frame_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(serialize_label(points_px_v, img_w, img_h), encoding="utf-8")
        return path

    def is_annotated(self, frame_path: Path | str) -> bool:
        return is_label_annotated(self.load_label_text(frame_path))

    def annotated_count(self, frames: list[Path] | None = None) -> int:
        frames = frames if frames is not None else self.list_frames()
        return sum(1 for f in frames if self.is_annotated(f))


# --------------------------------------------------------------------------- #
# Qt canvas
# --------------------------------------------------------------------------- #
class CourtCanvas(QWidget):
    """Image canvas: click adds the next corner, drag refines, right-click restarts."""

    points_changed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(640, 360)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._image: QImage | None = None
        self._points: list[list[float]] = []
        self._drag_index: int | None = None

    # -- public API ----------------------------------------------------------
    def set_image(self, image: QImage) -> None:
        self._image = image
        self.update()

    def set_points(self, points: list[list[float]]) -> None:
        self._points = [[float(p[0]), float(p[1])] for p in points]
        self.update()
        self.points_changed.emit()

    def points(self) -> list[list[float]]:
        return [list(p) for p in self._points]

    def image_size(self) -> tuple[int, int]:
        if self._image is None or self._image.isNull():
            return (0, 0)
        return (self._image.width(), self._image.height())

    def add_point(self, x: float, y: float) -> bool:
        if len(self._points) >= KPT_COUNT:
            return False
        self._points.append([x, y])
        self.update()
        self.points_changed.emit()
        return True

    def remove_last(self) -> bool:
        if not self._points:
            return False
        self._points.pop()
        self.update()
        self.points_changed.emit()
        return True

    def clear(self) -> None:
        self._points = []
        self.update()
        self.points_changed.emit()

    # -- coordinate helpers ---------------------------------------------------
    def _layout(self) -> tuple[float, float, float]:
        if self._image is None or self._image.isNull():
            return 1.0, 0.0, 0.0
        iw, ih = self._image.width(), self._image.height()
        scale = min(self.width() / iw, self.height() / ih)
        offset_x = (self.width() - iw * scale) / 2.0
        offset_y = (self.height() - ih * scale) / 2.0
        return scale, offset_x, offset_y

    def _to_image(self, x_widget: float, y_widget: float) -> tuple[float, float]:
        scale, ox, oy = self._layout()
        return (x_widget - ox) / scale, (y_widget - oy) / scale

    def _inside_image(self, x_img: float, y_img: float) -> bool:
        if self._image is None:
            return False
        return 0.0 <= x_img <= self._image.width() and 0.0 <= y_img <= self._image.height()

    def _hit_index(self, x_img: float, y_img: float) -> int | None:
        scale, _, _ = self._layout()
        radius_img = HANDLE_RADIUS_PX / max(scale, 1e-6)
        for i, (px, py) in enumerate(self._points):
            if ((px - x_img) ** 2 + (py - y_img) ** 2) ** 0.5 <= radius_img:
                return i
        return None

    # -- mouse interaction ----------------------------------------------------
    def mousePressEvent(self, event) -> None:  # pragma: no cover (interactive)
        if self._image is None:
            return
        x_img, y_img = self._to_image(event.position().x(), event.position().y())
        hit = self._hit_index(x_img, y_img)
        if event.button() == Qt.MouseButton.LeftButton:
            if hit is not None:
                self._drag_index = hit
            elif len(self._points) < KPT_COUNT and self._inside_image(x_img, y_img):
                self.add_point(x_img, y_img)
        elif event.button() == Qt.MouseButton.RightButton and hit is not None:
            self.clear()

    def mouseMoveEvent(self, event) -> None:  # pragma: no cover (interactive)
        if self._drag_index is None:
            return
        x_img, y_img = self._to_image(event.position().x(), event.position().y())
        if not self._inside_image(x_img, y_img):
            return
        self._points[self._drag_index] = [x_img, y_img]
        self.update()
        self.points_changed.emit()

    def mouseReleaseEvent(self, event) -> None:  # pragma: no cover (interactive)
        self._drag_index = None

    # -- painting --------------------------------------------------------------
    def paintEvent(self, event) -> None:  # pragma: no cover (painting)
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#101010"))
        if self._image is None or self._image.isNull():
            painter.setPen(QColor("#888888"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Nessun frame")
            return

        scale, ox, oy = self._layout()
        painter.drawImage(
            int(ox), int(oy),
            self._image.scaled(
                int(self._image.width() * scale),
                int(self._image.height() * scale),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ),
        )

        # polygon outline P0 -> P1 -> P2 -> P3 -> P0
        if len(self._points) >= 2:
            painter.setPen(QPen(QColor("#ffffff"), 1, Qt.PenStyle.DashLine))
            widget_pts = [self._layout_point(p, scale, ox, oy) for p in self._points]
            for i in range(len(widget_pts)):
                a = widget_pts[i]
                b = widget_pts[(i + 1) % len(widget_pts)]
                if len(widget_pts) == 2 and i == 1:
                    break
                painter.drawLine(a[0], a[1], b[0], b[1])

        for i, (px, py) in enumerate(self._points):
            wx, wy = ox + px * scale, oy + py * scale
            color = QColor(POINT_COLORS[i % len(POINT_COLORS)])
            painter.setPen(QPen(color, 2))
            painter.setBrush(color)
            painter.drawEllipse(int(wx - 6), int(wy - 6), 12, 12)
            painter.setPen(QPen(QColor("#ffffff")))
            painter.drawText(int(wx + 8), int(wy - 8), f"P{i}")

    def _layout_point(
        self, point: list[float], scale: float, ox: float, oy: float
    ) -> tuple[int, int]:
        return int(ox + point[0] * scale), int(oy + point[1] * scale)


# --------------------------------------------------------------------------- #
# Main window
# --------------------------------------------------------------------------- #
class CourtKeypointAnnotator(QMainWindow):
    def __init__(self, frames_dir: Path | str, labels_dir: Path | str) -> None:
        super().__init__()
        self.setWindowTitle("Annotazione angoli campo (4 keypoint)")
        self.resize(1400, 900)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.store = CourtAnnotationStore(frames_dir, labels_dir)
        self.frames = self.store.list_frames()
        self.index = 0
        self._loading = False

        self._build_ui()
        if self.frames:
            self.load_frame(0)
        else:
            self.status_label.setText("Nessun frame trovato in " + str(self.store.frames_dir))
            QMessageBox.warning(
                self,
                "Nessun frame",
                f"Nessuna immagine trovata in:\n{self.store.frames_dir}",
            )

    # -- UI --------------------------------------------------------------------
    def _build_ui(self) -> None:
        splitter = QSplitter(self)
        self.setCentralWidget(splitter)

        self.canvas = CourtCanvas()
        self.canvas.points_changed.connect(self.update_status)
        splitter.addWidget(self.canvas)

        panel = QWidget()
        panel_layout = QVBoxLayout(panel)

        self.frame_list = QListWidget()
        self.frame_list.currentRowChanged.connect(self._on_list_row_changed)
        panel_layout.addWidget(QLabel("Frame"))
        panel_layout.addWidget(self.frame_list, 1)

        nav_row = QHBoxLayout()
        self.prev_btn = QPushButton("◀ Precedente")
        self.prev_btn.clicked.connect(self.prev_frame)
        self.next_btn = QPushButton("Successiva ▶")
        self.next_btn.clicked.connect(self.next_frame)
        nav_row.addWidget(self.prev_btn)
        nav_row.addWidget(self.next_btn)
        panel_layout.addLayout(nav_row)

        self.save_btn = QPushButton("Salva e successiva (S)")
        self.save_btn.clicked.connect(self.save_and_next)
        panel_layout.addWidget(self.save_btn)

        self.jump_btn = QPushButton("Vai al prossimo da annotare")
        self.jump_btn.clicked.connect(self.jump_to_unannotated)
        panel_layout.addWidget(self.jump_btn)

        self.status_label = QLabel("Pronto")
        self.status_label.setWordWrap(True)
        panel_layout.addWidget(self.status_label)

        info = QLabel(
            "Click: P0 alto-sinistra → P1 alto-destra → P2 basso-destra → P3 basso-sinistra\n"
            "Trascina un punto per rifinirlo · Right-click su un punto o R: riparti\n"
            "Del: rimuovi ultimo punto · S: salva e vai alla successiva\n"
            "←/→: frame precedente/successivo · Esc: esci"
        )
        info.setWordWrap(True)
        panel_layout.addWidget(info)

        splitter.addWidget(panel)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)

        for frame in self.frames:
            self.frame_list.addItem(frame.name)

    # -- state -----------------------------------------------------------------
    def current_frame(self) -> Path | None:
        if 0 <= self.index < len(self.frames):
            return self.frames[self.index]
        return None

    def load_frame(self, index: int) -> None:
        if not self.frames or self._loading:
            return
        index = max(0, min(index, len(self.frames) - 1))
        self._loading = True
        try:
            self.index = index
            frame_path = self.frames[index]
            image = QImage(str(frame_path))
            if image.isNull():
                self.status_label.setText(f"Impossibile leggere: {frame_path.name}")
                return
            self.canvas.set_image(image)
            w, h = self.canvas.image_size()
            points = self.store.load_points_px(frame_path, w, h)
            self.canvas.set_points(points)
            if self.frame_list.currentRow() != index:
                self.frame_list.setCurrentRow(index)
            self.update_status()
        finally:
            self._loading = False

    def set_points_normalized(self, frac_points: list[list[float]]) -> None:
        """Programmatic helper (tests): set points from fractional coordinates."""
        w, h = self.canvas.image_size()
        self.canvas.set_points([[fx * w, fy * h] for fx, fy in frac_points])

    def save_current(self) -> bool:
        frame_path = self.current_frame()
        if frame_path is None:
            return False
        points = self.canvas.points()
        if not points:
            self.status_label.setText("Nessun punto da salvare: clicca i 4 angoli")
            return False
        w, h = self.canvas.image_size()
        entries = [[p[0], p[1], 2] for p in points]
        self.store.save_label(frame_path, entries, w, h)
        self.update_status()
        return True

    def save_and_next(self) -> None:
        if self.save_current():
            if self.index < len(self.frames) - 1:
                self.load_frame(self.index + 1)
            else:
                self.update_status()

    def next_frame(self) -> None:
        if self.index < len(self.frames) - 1:
            self.load_frame(self.index + 1)

    def prev_frame(self) -> None:
        if self.index > 0:
            self.load_frame(self.index - 1)

    def jump_to_unannotated(self) -> None:
        total = len(self.frames)
        for step in range(1, total + 1):
            idx = (self.index + step) % total
            if not self.store.is_annotated(self.frames[idx]):
                self.load_frame(idx)
                return
        self.status_label.setText("Tutti i frame sono annotati")

    def restart_points(self) -> None:
        self.canvas.clear()

    def remove_last_point(self) -> None:
        self.canvas.remove_last()

    def _on_list_row_changed(self, row: int) -> None:
        if not self._loading and 0 <= row < len(self.frames):
            self.load_frame(row)

    def update_status(self) -> None:
        total = len(self.frames)
        if not total:
            return
        annotated = self.store.annotated_count(self.frames)
        frame_path = self.frames[self.index]
        state = "annotato" if self.store.is_annotated(frame_path) else "da annotare"
        n_points = len(self.canvas.points())
        self.status_label.setText(
            f"Annotati {annotated}/{total} — Frame {self.index + 1}/{total}: "
            f"{frame_path.name} [{state}] — punti: {n_points}/4"
        )

    # -- keyboard ----------------------------------------------------------------
    def keyPressEvent(self, event) -> None:  # pragma: no cover (interactive)
        key = event.key()
        if key == Qt.Key.Key_Left:
            self.prev_frame()
        elif key == Qt.Key.Key_Right:
            self.next_frame()
        elif key == Qt.Key.Key_S:
            self.save_and_next()
        elif key == Qt.Key.Key_R:
            self.restart_points()
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.remove_last_point()
        elif key == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Annotatore dei 4 angoli del campo (label YOLO pose)"
    )
    parser.add_argument(
        "--frames-dir", default="data/court_keypoints/raw_frames",
        help="Cartella dei frame estratti (default: data/court_keypoints/raw_frames)",
    )
    parser.add_argument(
        "--labels-dir", default="data/court_keypoints/labels/all",
        help="Cartella delle label YOLO pose (default: data/court_keypoints/labels/all)",
    )
    args = parser.parse_args()

    app = QApplication(sys.argv)
    window = CourtKeypointAnnotator(args.frames_dir, args.labels_dir)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
