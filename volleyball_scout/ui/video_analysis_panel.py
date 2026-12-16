"""Frame-precise manual video analysis panel (Analisi Visiva)."""

from __future__ import annotations

import csv
import json
from collections import deque
from pathlib import Path
from threading import Condition

import numpy as np

from PyQt6.QtCore import QEvent, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QImage, QKeyEvent, QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

try:
    import cv2
except Exception:
    cv2 = None

try:
    from volleyball_scout.ui.zoomable_video_label import ZoomableVideoLabel
except ImportError:  # package imported as a relative sibling module
    from .zoomable_video_label import ZoomableVideoLabel

# Pose model for the biomechanical lines overlay (repo-root relative,
# never CWD-dependent).
POSE_MODEL_PATH = Path(__file__).resolve().parents[2] / "models" / "yolov8n-pose.pt"

# Biomech overlay tuning
KPT_CONF_THRESHOLD = 0.4  # joints/segments below this confidence are skipped
EMA_ALPHA = 0.55          # temporal smoothing: new*detect + (1-new)*previous
TRAJ_MATCH_DIST = 120.0   # max px distance for nearest-neighbor slot matching

from volleyball_scout.core.video_analysis import (
    VideoMarker,
    compute_clip_bounds,
    format_timestamp_ms,
    frame_to_ms,
    ms_to_frame,
    write_clip,
)

DEFAULT_GESTURES = [
    "Servizio",
    "Ricezione",
    "Alzata",
    "Attacco",
    "Muro",
    "Difesa",
    "Free ball",
]

PLAYBACK_SPEEDS = [
    ("0.25x", 0.25),
    ("0.5x", 0.5),
    ("1x", 1.0),
    ("2x", 2.0),
    ("3x", 3.0),
    ("5x", 5.0),
]


def playback_params(fps: float, speed: float) -> tuple[int, int]:
    fps = max(1.0, float(fps))
    if speed >= 1.0:
        return max(1, round(1000.0 / fps)), max(1, round(speed))
    return max(1, round(1000.0 / fps / speed)), 1


class AnalysisFrameWorker(QThread):
    """Sequential frame reader for one file capture, mirroring CaptureWorker."""

    frame_captured = pyqtSignal(object, int)
    worker_error = pyqtSignal(str)

    def __init__(self, capture, fps: float, parent=None):
        super().__init__(parent)
        self.capture = capture
        self.fps = float(fps) if fps and fps > 0 else 25.0
        self._condition = Condition()
        self._stop_requested = False
        self._seek_frame: int | None = None
        self._speed = 1.0
        self._last_frame_index: int | None = None

    def request_stop(self):
        with self._condition:
            self._stop_requested = True
            self._condition.notify()

    def request_seek(self, frame_index: int):
        with self._condition:
            self._seek_frame = max(0, int(frame_index))
            self._condition.notify()

    def set_speed(self, speed: float):
        with self._condition:
            self._speed = float(max(0.05, speed))

    def run(self):
        if cv2 is None or self.capture is None:
            return
        while True:
            with self._condition:
                while not self._stop_requested and self._seek_frame is None:
                    self._condition.wait(timeout=0.1)
                stop = self._stop_requested
                seek = self._seek_frame
                self._seek_frame = None
            if stop:
                break
            if seek is None:
                continue
            if self._last_frame_index is not None and seek == self._last_frame_index + 1:
                try:
                    ok, frame = self.capture.read()
                except Exception:
                    ok, frame = False, None
            else:
                try:
                    self.capture.set(cv2.CAP_PROP_POS_FRAMES, int(seek))
                except Exception:
                    self.worker_error.emit("Seek failed")
                ok, frame = self.capture.read()
            if not ok or frame is None:
                self.request_stop()
                try:
                    pos = int(self.capture.get(cv2.CAP_PROP_FRAME_COUNT))
                    self.frame_captured.emit(None, max(0, pos - 1))
                except Exception:
                    self.frame_captured.emit(None, 0)
                break
            try:
                frame_index = int(self.capture.get(cv2.CAP_PROP_POS_FRAMES)) - 1
            except Exception:
                frame_index = 0
            self._last_frame_index = frame_index
            self.frame_captured.emit(frame, max(0, frame_index))


class VideoAnalysisPanel(QWidget):
    """Manual frame-by-frame analysis of technical gestures."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.video_path: str | None = None
        self.total_frames = 0
        self.fps = 25.0
        self.playing = False
        self.speed = 1.0
        self.current_frame = 0
        self._next_request_frame = 0
        self.markers_by_video: dict[str, list[VideoMarker]] = {}

        self.capture = None
        self.worker: AnalysisFrameWorker | None = None

        # Biomechanical lines overlay state (lazy pose engine)
        self._pose_model = None
        self._pose_unavailable = False
        # Per-slot state: raw center history (trajectories) + EMA-smoothed
        # 17-keypoint array of the last detection.
        self._pose_history: dict[int, dict] = {}

        self.playback_timer = QTimer(self)
        self.playback_timer.timeout.connect(self._on_playback_tick)

        self._space_shortcut = QShortcut(
            QKeySequence(Qt.Key.Key_Space), self
        )
        self._space_shortcut.setContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self._space_shortcut.activated.connect(self._on_space_activated)

        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._shutdown_worker_and_release)

        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        top_bar = QHBoxLayout()
        self.open_button = QPushButton("Apri video...")
        self.open_button.clicked.connect(self._open_video)
        self.video_label = QLabel("Nessun video aperto")
        self.video_label.setStyleSheet("color: #94A3B8;")
        top_bar.addWidget(self.open_button)
        top_bar.addWidget(self.video_label, 1)
        layout.addLayout(top_bar)

        self.frame_label = QLabel("Frame 0/0 — 00:00:00.000 — 0.000 fps")
        layout.addWidget(self.frame_label)

        self.video_view = ZoomableVideoLabel("Apri un video per iniziare l'analisi.")
        self.video_view.setMinimumHeight(400)
        self.video_view.setStyleSheet("background-color: #0F172A; color: #64748B;")
        layout.addWidget(self.video_view, 5)

        self.timeline_slider = QSlider(Qt.Orientation.Horizontal)
        self.timeline_slider.setRange(0, 0)
        self.timeline_slider.setEnabled(False)
        self.timeline_slider.sliderMoved.connect(self._on_slider_moved)
        self.timeline_slider.sliderPressed.connect(self._pause_for_scrub)
        layout.addWidget(self.timeline_slider)

        controls = QHBoxLayout()
        self.btn_back10 = QPushButton("⟨⟨ -10")
        self.btn_back1 = QPushButton("⟨ -1")
        self.btn_play = QPushButton("▶ Play")
        self.btn_fwd1 = QPushButton("+1 ⟩")
        self.btn_fwd10 = QPushButton("+10 ⟩⟩")
        for b in (
            self.btn_back10,
            self.btn_back1,
            self.btn_play,
            self.btn_fwd1,
            self.btn_fwd10,
        ):
            b.setEnabled(False)
            controls.addWidget(b)
        self.btn_back10.clicked.connect(lambda: self._step_frame(-10))
        self.btn_back1.clicked.connect(lambda: self._step_frame(-1))
        self.btn_play.clicked.connect(self._toggle_play)
        self.btn_fwd1.clicked.connect(lambda: self._step_frame(1))
        self.btn_fwd10.clicked.connect(lambda: self._step_frame(10))
        controls.addWidget(QLabel("Vai a frame:"))
        self.jump_spin = QSpinBox()
        self.jump_spin.setRange(0, 0)
        self.jump_spin.setEnabled(False)
        self.jump_spin.editingFinished.connect(self._on_jump_spin)
        controls.addWidget(self.jump_spin)
        self.speed_combo = QComboBox()
        for label, value in PLAYBACK_SPEEDS:
            self.speed_combo.addItem(label, value)
        self.speed_combo.setCurrentIndex(2)
        self.speed_combo.setEnabled(False)
        self.speed_combo.currentIndexChanged.connect(self._on_speed_changed)
        controls.addWidget(QLabel("Velocità:"))
        controls.addWidget(self.speed_combo)

        self.biomech_btn = QPushButton("Linee biomeccaniche")
        self.biomech_btn.setCheckable(True)
        self.biomech_btn.setChecked(False)
        self.biomech_btn.setEnabled(False)
        self.biomech_btn.setToolTip(
            "Mostra scheletro biomeccanico e traiettoria di movimento sul frame"
        )
        self.biomech_btn.toggled.connect(self._on_biomech_toggled)
        controls.addWidget(self.biomech_btn)

        controls.addStretch()
        layout.addLayout(controls)

        marker_row = QHBoxLayout()
        marker_row.addWidget(QLabel("Gestione:"))
        self.gesture_combo = QComboBox()
        self.gesture_combo.setEditable(True)
        for g in DEFAULT_GESTURES:
            self.gesture_combo.addItem(g)
        marker_row.addWidget(self.gesture_combo)
        self.btn_add_marker = QPushButton("Aggiungi marker")
        self.btn_add_marker.clicked.connect(self._add_marker)
        self.btn_delete_marker = QPushButton("Elimina marker")
        self.btn_delete_marker.clicked.connect(self._delete_marker)
        marker_row.addWidget(self.btn_add_marker)
        marker_row.addWidget(self.btn_delete_marker)
        marker_row.addStretch()
        layout.addLayout(marker_row)

        clip_row = QHBoxLayout()
        clip_row.addWidget(QLabel("Clip:"))
        clip_row.addWidget(QLabel("Pre (s)"))
        self.pre_spin = QDoubleSpinBox()
        self.pre_spin.setRange(0.1, 10.0)
        self.pre_spin.setSingleStep(0.5)
        self.pre_spin.setValue(2.0)
        clip_row.addWidget(self.pre_spin)
        clip_row.addWidget(QLabel("Post (s)"))
        self.post_spin = QDoubleSpinBox()
        self.post_spin.setRange(0.1, 10.0)
        self.post_spin.setSingleStep(0.5)
        self.post_spin.setValue(2.0)
        clip_row.addWidget(self.post_spin)
        self.btn_export_clip = QPushButton("Esporta clip")
        self.btn_export_clip.clicked.connect(self._export_clip)
        clip_row.addWidget(self.btn_export_clip)
        self.btn_export_json = QPushButton("Esporta marker JSON")
        self.btn_export_json.clicked.connect(self._export_markers_json)
        clip_row.addWidget(self.btn_export_json)
        self.btn_export_csv = QPushButton("Esporta marker CSV")
        self.btn_export_csv.clicked.connect(self._export_markers_csv)
        clip_row.addWidget(self.btn_export_csv)
        clip_row.addStretch()
        layout.addLayout(clip_row)

        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("Marker (per frame):"))
        self.markers_list = QListWidget()
        self.markers_list.itemClicked.connect(self._on_marker_clicked)
        self.markers_list.setMaximumHeight(160)
        bottom.addWidget(self.markers_list, 1)

        info = QVBoxLayout()
        info.addWidget(QLabel("Marker corrente:"))
        self.marker_info_label = QLabel("—")
        info.addWidget(self.marker_info_label)
        info.addStretch()
        bottom.addLayout(info, 1)
        layout.addLayout(bottom, 1)

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    # --- video loading -------------------------------------------------

    def _open_video(self):
        if cv2 is None:
            QMessageBox.warning(self, "Analisi Visiva", "OpenCV non disponibile.")
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Apri video",
            "",
            "Video files (*.mp4 *.avi *.mov *.mkv *.webm);;Tutti i file (*)",
        )
        if not path:
            return
        capture = cv2.VideoCapture(path)
        if not capture.isOpened():
            QMessageBox.warning(self, "Analisi Visiva", f"Impossibile aprire: {path}")
            return
        self._stop_worker()
        if self.capture is not None:
            self.capture.release()
        self.capture = capture
        self.video_path = str(Path(path).resolve())
        self.fps = float(capture.get(cv2.CAP_PROP_FPS) or 25.0) or 25.0
        self.total_frames = max(
            0, int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        )
        self.current_frame = 0
        self._next_request_frame = 0
        self.playing = False
        self._pose_history.clear()  # new video = new trajectories
        self.btn_play.setText("▶ Play")
        self.video_label.setText(self.video_path)

        self.timeline_slider.blockSignals(True)
        self.timeline_slider.setRange(0, max(0, self.total_frames - 1))
        self.timeline_slider.setValue(0)
        self.timeline_slider.blockSignals(False)
        self.jump_spin.setRange(0, max(0, self.total_frames - 1))
        for w in (
            self.timeline_slider,
            self.jump_spin,
            self.speed_combo,
            self.biomech_btn,
            self.btn_back10,
            self.btn_back1,
            self.btn_play,
            self.btn_fwd1,
            self.btn_fwd10,
            self.btn_add_marker,
            self.btn_export_clip,
        ):
            w.setEnabled(True)

        markers = self.markers_by_video.setdefault(self.video_path, [])
        self._refresh_marker_list(markers)
        self._start_worker()
        self._request_seek(0)

    def _start_worker(self):
        if cv2 is None or self.capture is None:
            return
        self.worker = AnalysisFrameWorker(self.capture, self.fps)
        self.worker.frame_captured.connect(self._on_frame_captured)
        self.worker.worker_error.connect(
            lambda msg: QMessageBox.warning(self, "Analisi Visiva", msg)
        )
        self.worker.start()

    def _stop_worker(self):
        if self.worker is not None:
            self.worker.request_stop()
            self.worker.wait(2000)
            self.worker = None

    def _shutdown_worker_and_release(self):
        self._stop_worker()
        if self.capture is not None:
            self.capture.release()
            self.capture = None

    # --- playback -------------------------------------------------------

    def _on_frame_captured(self, frame, frame_index: int):
        if frame is not None:
            self._show_frame(frame)
        self.current_frame = int(frame_index)
        self._next_request_frame = max(
            self._next_request_frame, int(frame_index) + 1
        )
        self._update_position_ui()
        if (
            self.playing
            and self.total_frames > 0
            and int(frame_index) >= self.total_frames - 1
        ):
            self._toggle_play()

    def _show_frame(self, frame):
        if cv2 is None:
            return
        if self.biomech_btn.isChecked():
            # Whole draw guarded: a pose failure must never break display.
            try:
                self._draw_biomech_lines(frame)
            except Exception as exc:
                print(f"[WARN] Linee biomeccaniche disattivate: {exc}")
                self.biomech_btn.setChecked(False)
                self._pose_history.clear()
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        height, width, _ = rgb.shape
        image = QImage(
            rgb.data,
            width,
            height,
            width * 3,
            QImage.Format.Format_RGB888,
        )
        pixmap = QPixmap.fromImage(image)
        self.video_view.set_frame(pixmap)

    # --- biomechanical lines --------------------------------------------

    def _on_biomech_toggled(self, checked: bool) -> None:
        """Enable/disable the biomechanical lines overlay."""
        if not checked:
            self._pose_history.clear()
            return
        if self._ensure_pose_model() is None:
            self.biomech_btn.setChecked(False)

    def _ensure_pose_model(self):
        """Lazily load the pose model; returns None when unavailable."""
        if self._pose_unavailable:
            return None
        if self._pose_model is None:
            if not POSE_MODEL_PATH.exists():
                self._pose_unavailable = True
                QMessageBox.warning(
                    self,
                    "Linee biomeccaniche",
                    f"Modello pose non disponibile: {POSE_MODEL_PATH} non trovato.",
                )
                return None
            try:
                from ultralytics import YOLO

                self._pose_model = YOLO(str(POSE_MODEL_PATH))
            except Exception as exc:
                self._pose_unavailable = True
                QMessageBox.warning(
                    self,
                    "Linee biomeccaniche",
                    f"Modello pose non disponibile: {exc}",
                )
                return None
        return self._pose_model

    def _draw_biomech_lines(self, frame) -> None:
        """Overlay biomechanical skeletons and movement trajectories in-place."""
        model = self._ensure_pose_model()
        if model is None:
            return
        # imgsz 960: ~2x CPU vs 640, but only on user-stepped/displayed frames
        # here — steadier joints on fast action are worth the cost.
        results = model.predict(frame, imgsz=960, conf=0.25, verbose=False)
        persons: list[
            tuple[
                list[tuple[float, float]],
                list[float] | None,
                tuple[float, float] | None,
            ]
        ] = []
        for result in results:
            keypoints = getattr(result, "keypoints", None)
            if keypoints is None or keypoints.xy is None:
                continue
            confs = getattr(keypoints, "conf", None)
            for i, row in enumerate(keypoints.xy):
                pts = [(float(p[0]), float(p[1])) for p in row]
                conf_list: list[float] | None = None
                if confs is not None:
                    try:
                        conf_list = [float(c) for c in confs[i]]
                    except Exception:
                        conf_list = None  # defensive: fall back to draw-all
                center = self._person_center(pts, conf_list)
                persons.append((pts, conf_list, center))

        # Trajectories: match RAW body centers to history slots, then smooth
        # the 17 keypoints of every matched slot with an EMA.
        prev_centers = {
            key: slot["centers"][-1]
            for key, slot in self._pose_history.items()
            if slot["centers"]
        }
        used_keys: set[int] = set()
        matched_keys: set[int] = set()
        assigned: list[tuple[list[tuple[float, float]], list[float] | None]] = []
        for pts, confs, center in persons:
            if center is None:
                # No reliable torso: skeleton only, no trajectory/slot work.
                assigned.append((pts, confs))
                continue
            best_key: int | None = None
            best_dist = TRAJ_MATCH_DIST * TRAJ_MATCH_DIST
            for key, prev in prev_centers.items():
                if key in used_keys:
                    continue
                dist = (prev[0] - center[0]) ** 2 + (prev[1] - center[1]) ** 2
                if dist < best_dist:
                    best_dist = dist
                    best_key = key
            if best_key is None:
                free = 0
                while free in self._pose_history:
                    free += 1
                self._pose_history[free] = {
                    "centers": deque(maxlen=15),
                    "smoothed": None,
                }
                best_key = free
            slot = self._pose_history[best_key]
            used_keys.add(best_key)
            matched_keys.add(best_key)
            slot["centers"].append(center)
            slot["smoothed"] = self._smooth_keypoints(
                slot["smoothed"], pts, EMA_ALPHA
            )
            assigned.append((slot["smoothed"], confs))
        # Drop slots whose person disappeared (no ghost trails)
        for key in list(self._pose_history.keys()):
            if key not in matched_keys:
                del self._pose_history[key]

        # Skeletons: drawn from the smoothed keypoints with the NEW frame's
        # confidence gating.
        for smooth_pts, confs in assigned:
            self._draw_skeleton(frame, smooth_pts, confs)

        # Draw trajectory polylines (white) through recent raw centers
        for slot in self._pose_history.values():
            hist = slot["centers"]
            if len(hist) < 2:
                continue
            points = np.array([(int(x), int(y)) for x, y in hist], dtype=np.int32)
            cv2.polylines(frame, [points], False, (255, 255, 255), 3, cv2.LINE_AA)
            cv2.circle(
                frame, (int(hist[-1][0]), int(hist[-1][1])), 3,
                (255, 255, 255), -1, cv2.LINE_AA,
            )

    @staticmethod
    def _smooth_keypoints(previous, current, alpha: float):
        """EMA-smooth per joint: new*alpha + prev*(1-alpha); first frame = raw."""
        if previous is None:
            return current
        return [
            (
                alpha * cx + (1.0 - alpha) * px,
                alpha * cy + (1.0 - alpha) * py,
            )
            for (cx, cy), (px, py) in zip(current, previous)
        ]

    @staticmethod
    def _mid(a, b):
        """Midpoint of two points, or None when either is invisible (0,0)."""
        if (a[0] == 0.0 and a[1] == 0.0) or (b[0] == 0.0 and b[1] == 0.0):
            return None
        return ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)

    @classmethod
    def _person_center(cls, pts, confs=None):
        """Body center = midpoint of (mid-shoulder, mid-hip).

        With confidences available, requires all four torso joints (L/R
        shoulder + L/R hip) above KPT_CONF_THRESHOLD and visible; otherwise
        returns None (no trajectory update for this person).
        """
        idxs = (5, 6, 11, 12)
        if confs is not None:
            if any(float(confs[i]) < KPT_CONF_THRESHOLD for i in idxs):
                return None
        if any(pts[i][0] == 0.0 and pts[i][1] == 0.0 for i in idxs):
            return None
        sho = cls._mid(pts[5], pts[6])
        hip = cls._mid(pts[11], pts[12])
        if sho is None or hip is None:
            return None
        return ((sho[0] + hip[0]) / 2.0, (sho[1] + hip[1]) / 2.0)

    def _draw_skeleton(self, frame, pts, confs=None) -> None:
        """Draw one person's kinetic-chain skeleton (COCO indices).

        When ``confs`` is provided, joints/segments are drawn only when the
        involved keypoint confidences are >= KPT_CONF_THRESHOLD; None falls
        back to visibility-only (draw everything).
        """
        WHITE = (255, 255, 255)
        CYAN = (255, 255, 0)
        ORANGE = (0, 165, 255)
        YELLOW = (0, 255, 255)
        GREEN = (0, 255, 0)
        MAGENTA = (255, 0, 255)

        def endpoint(idx):
            """(point, conf) for a joint index; conf None = no gating info."""
            conf = None if confs is None else float(confs[idx])
            return (pts[idx][0], pts[idx][1]), conf

        def midpoint_ep(i, j):
            """(midpoint, conf=min(i,j)) or None when a source is invisible."""
            mid = self._mid(pts[i], pts[j])
            if mid is None:
                return None
            conf = None
            if confs is not None:
                conf = min(float(confs[i]), float(confs[j]))
            return mid, conf

        def usable(ep):
            if ep is None:
                return False
            (x, y), conf = ep
            if x == 0.0 and y == 0.0:
                return False
            return conf is None or conf >= KPT_CONF_THRESHOLD

        def segment(ea, eb, color):
            if not (usable(ea) and usable(eb)):
                return
            (ax, ay), _ = ea
            (bx, by), _ = eb
            cv2.line(
                frame,
                (int(ax), int(ay)),
                (int(bx), int(by)),
                color, 3, cv2.LINE_AA,
            )

        def joint(ep, color):
            if not usable(ep):
                return
            (x, y), _ = ep
            cv2.circle(
                frame, (int(x), int(y)), 4, color, -1, cv2.LINE_AA
            )

        sho_ep = midpoint_ep(5, 6)
        hip_ep = midpoint_ep(11, 12)
        # Spine + head line: white
        if sho_ep is not None and hip_ep is not None:
            segment(sho_ep, hip_ep, WHITE)
        if sho_ep is not None:
            segment(endpoint(0), sho_ep, WHITE)
            joint(sho_ep, WHITE)
        # Shoulders / hips lines: cyan
        segment(endpoint(5), endpoint(6), CYAN)
        segment(endpoint(11), endpoint(12), CYAN)
        # Arm chains: left orange, right yellow
        segment(endpoint(5), endpoint(7), ORANGE)
        segment(endpoint(7), endpoint(9), ORANGE)
        segment(endpoint(6), endpoint(8), YELLOW)
        segment(endpoint(8), endpoint(10), YELLOW)
        # Leg chains: left green, right magenta
        segment(endpoint(11), endpoint(13), GREEN)
        segment(endpoint(13), endpoint(15), GREEN)
        segment(endpoint(12), endpoint(14), MAGENTA)
        segment(endpoint(14), endpoint(16), MAGENTA)
        # Joint dots in chain colors
        for idx, color in (
            (5, CYAN), (6, CYAN), (11, CYAN), (12, CYAN),
            (5, ORANGE), (7, ORANGE), (9, ORANGE),
            (6, YELLOW), (8, YELLOW), (10, YELLOW),
            (11, GREEN), (13, GREEN), (15, GREEN),
            (12, MAGENTA), (14, MAGENTA), (16, MAGENTA),
            (0, WHITE),
        ):
            joint(endpoint(idx), color)

    def _update_position_ui(self):
        n = self.current_frame
        self.frame_label.setText(
            f"Frame {n}/{self.total_frames} — "
            f"{format_timestamp_ms(frame_to_ms(n, self.fps))} — "
            f"{self.fps:.3f} fps"
        )
        self.timeline_slider.blockSignals(True)
        self.timeline_slider.setValue(n)
        self.timeline_slider.blockSignals(False)
        self.jump_spin.blockSignals(True)
        self.jump_spin.setValue(n)
        self.jump_spin.blockSignals(False)
        self._paint_marker_ticks()

    def _paint_marker_ticks(self):
        # Marker ticks are rendered in the markers list; the slider reflects position.
        pass

    def _toggle_play(self):
        if self.total_frames <= 0:
            return
        self.playing = not self.playing
        self.btn_play.setText("⏸ Pause" if self.playing else "▶ Play")
        if self.playing:
            interval, _ = playback_params(self.fps, self.speed)
            self._next_request_frame = self.current_frame + 1
            self.playback_timer.start(interval)
        else:
            self.playback_timer.stop()

    def _on_playback_tick(self):
        if not self.playing:
            return
        _, step = playback_params(self.fps, self.speed)
        target = self._next_request_frame
        if target >= self.total_frames:
            self._toggle_play()
            return
        self._request_seek(target)
        self._next_request_frame = target + step

    def _step_frame(self, delta: int):
        if self.total_frames <= 0:
            return
        self._pause_for_scrub()
        target = max(0, min(self.total_frames - 1, self.current_frame + delta))
        self._request_seek(target)
        self._next_request_frame = target + 1

    def _pause_for_scrub(self):
        if self.playing:
            self._toggle_play()

    def _request_seek(self, frame_index: int):
        target = max(0, min(self.total_frames - 1, int(frame_index)))
        if self.worker is not None:
            self.worker.request_seek(target)

    def _on_slider_moved(self, value: int):
        self._request_seek(int(value))
        self._next_request_frame = int(value) + 1

    def _on_jump_spin(self):
        self._request_seek(self.jump_spin.value())
        self._next_request_frame = int(self.jump_spin.value()) + 1

    def _on_speed_changed(self, index: int):
        value = self.speed_combo.itemData(index)
        self.speed = float(value) if value else 1.0
        if self.playing:
            interval, _ = playback_params(self.fps, self.speed)
            self.playback_timer.setInterval(interval)

    # --- markers ---------------------------------------------------------

    def _sorted_markers(self) -> list[VideoMarker]:
        if not self.video_path:
            return []
        return self.markers_by_video.setdefault(self.video_path, [])

    def _add_marker(self):
        if not self.video_path:
            return
        label = (self.gesture_combo.currentText() or "Marker").strip()
        ms = frame_to_ms(self.current_frame, self.fps)
        marker = VideoMarker(
            frame_index=self.current_frame, timestamp_ms=ms, label=label
        )
        markers = self._sorted_markers()
        markers = [m for m in markers if m.frame_index != marker.frame_index]
        markers.append(marker)
        markers.sort(key=lambda m: m.frame_index)
        self.markers_by_video[self.video_path] = markers
        self._refresh_marker_list(markers)

    def _delete_marker(self):
        items = self.markers_list.selectedItems()
        if not items or not self.video_path:
            return
        frame_index = items[0].data(Qt.ItemDataRole.UserRole)
        markers = [
            m for m in self._sorted_markers() if m.frame_index != frame_index
        ]
        self.markers_by_video[self.video_path] = markers
        self._refresh_marker_list(markers)
        self.marker_info_label.setText("—")

    def _refresh_marker_list(self, markers: list[VideoMarker]):
        self.markers_list.clear()
        for m in sorted(markers, key=lambda x: x.frame_index):
            item = QListWidgetItem(
                f"#{m.frame_index} — {format_timestamp_ms(m.timestamp_ms)} — {m.label}"
            )
            item.setData(Qt.ItemDataRole.UserRole, m.frame_index)
            self.markers_list.addItem(item)

    def _on_marker_clicked(self, item: QListWidgetItem):
        frame_index = item.data(Qt.ItemDataRole.UserRole)
        if frame_index is None:
            return
        self._pause_for_scrub()
        self._request_seek(int(frame_index))
        self._next_request_frame = int(frame_index) + 1
        for m in self._sorted_markers():
            if m.frame_index == int(frame_index):
                self.marker_info_label.setText(
                    f"#{m.frame_index} — {format_timestamp_ms(m.timestamp_ms)} — {m.label}"
                )
                break

    # --- export -----------------------------------------------------------

    def _markers_for_export(self) -> list[VideoMarker] | None:
        if not self.video_path:
            QMessageBox.information(
                self, "Analisi Visiva", "Apri prima un video."
            )
            return None
        markers = self._sorted_markers()
        if not markers:
            QMessageBox.information(
                self, "Analisi Visiva", "Nessun marker da esportare."
            )
            return None
        return markers

    def _export_markers_json(self):
        markers = self._markers_for_export()
        if markers is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Esporta marker JSON", "markers.json", "JSON (*.json)"
        )
        if not path:
            return
        payload = {
            "video": self.video_path,
            "fps": self.fps,
            "markers": [
                {
                    "frame_index": m.frame_index,
                    "timestamp_ms": m.timestamp_ms,
                    "label": m.label,
                }
                for m in sorted(markers, key=lambda x: x.frame_index)
            ],
        }
        try:
            Path(path).write_text(
                json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except Exception as exc:
            QMessageBox.warning(self, "Analisi Visiva", f"Export failed:\n{exc}")
            return

    def _export_markers_csv(self):
        markers = self._markers_for_export()
        if markers is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Esporta marker CSV", "markers.csv", "CSV (*.csv)"
        )
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(
                    ["frame_index", "timestamp_ms", "timestamp", "label"]
                )
                for m in sorted(markers, key=lambda x: x.frame_index):
                    writer.writerow(
                        [
                            m.frame_index,
                            m.timestamp_ms,
                            format_timestamp_ms(m.timestamp_ms),
                            m.label,
                        ]
                    )
        except Exception as exc:
            QMessageBox.warning(self, "Analisi Visiva", f"Export failed:\n{exc}")
            return

    def _export_clip(self):
        if not self.video_path or cv2 is None:
            QMessageBox.information(self, "Analisi Visiva", "Apri prima un video.")
            return
        anchor = self.current_frame
        selected = self.markers_list.selectedItems()
        if selected:
            anchor = int(selected[0].data(Qt.ItemDataRole.UserRole))
        start, end = compute_clip_bounds(
            anchor,
            self.total_frames,
            self.pre_spin.value(),
            self.post_spin.value(),
            self.fps,
        )
        default_name = f"clip_frame_{anchor}.mp4"
        path, _ = QFileDialog.getSaveFileName(
            self, "Esporta clip", default_name, "Video (*.mp4 *.avi)"
        )
        if not path:
            return
        try:
            write_clip(self.video_path, path, start, end, self.fps)
        except Exception as exc:
            QMessageBox.warning(
                self, "Analisi Visiva", f"Esportazione clip fallita:\n{exc}"
            )
            return
        QMessageBox.information(
            self,
            "Analisi Visiva",
            f"Clip esportata: {path}\nFrame {start}–{end}",
        )

    # --- keyboard -----------------------------------------------------------

    def _on_space_activated(self):
        fw = QApplication.focusWidget()
        if fw is None:
            self._toggle_play()
            return
        if isinstance(fw, QLineEdit):
            ev = QKeyEvent(
                QEvent.Type.KeyPress,
                Qt.Key.Key_Space,
                Qt.KeyboardModifier.NoModifier,
                text=" ",
            )
            QApplication.sendEvent(fw, ev)
            return
        if isinstance(fw, QComboBox) and fw.lineEdit() is fw:
            return
        self._toggle_play()

    def keyPressEvent(self, a0):  # noqa: N802 - Qt override signature
        if a0 is None:
            return
        key = a0.key()
        if key == Qt.Key.Key_Left:
            self._step_frame(
                -10 if a0.modifiers() & Qt.KeyboardModifier.ShiftModifier else -1
            )
            a0.accept()
            return
        if key == Qt.Key.Key_Right:
            self._step_frame(
                10 if a0.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            )
            a0.accept()
            return
        super().keyPressEvent(a0)

    def closeEvent(self, a0):  # noqa: N802 - Qt override signature
        self._stop_worker()
        if self.capture is not None:
            self.capture.release()
            self.capture = None
        super().closeEvent(a0)
