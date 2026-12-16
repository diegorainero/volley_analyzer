"""Reusable zoomable video display widget.

A compact toolbar (zoom out / fit / zoom in / zoom %) on top of a scrollable
video label. At zoom 1.0 the frame fits the available viewport exactly; zooming
in enlarges it and QScrollArea provides scrollbars.

Self-contained: only PyQt6, importable from any module.
"""
from __future__ import annotations

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

ZOOM_MIN = 0.25
ZOOM_MAX = 4.0
ZOOM_STEP = 1.25
FIT_ZOOM = 1.0


class ZoomableVideoLabel(QWidget):
    """Video frame display with fit-to-view default and +/- zoom controls."""

    def __init__(self, placeholder_text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._original: QPixmap | None = None
        self._zoom: float = FIT_ZOOM
        self._placeholder = placeholder_text

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # --- Compact toolbar ------------------------------------------------
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(2, 0, 2, 0)
        toolbar.setSpacing(2)

        self.zoom_out_btn = QPushButton("−")
        self.zoom_out_btn.setToolTip("Riduci")
        self.zoom_in_btn = QPushButton("+")
        self.zoom_in_btn.setToolTip("Ingrandisci")
        self.fit_btn = QPushButton("Adatta")
        self.fit_btn.setToolTip("Adatta alla finestra")
        self.zoom_label = QLabel("100%")
        self.zoom_label.setStyleSheet("color: #94A3B8; padding: 0 4px;")

        for btn in (self.zoom_out_btn, self.fit_btn, self.zoom_in_btn):
            btn.setFlat(True)
            btn.setMaximumHeight(24)

        toolbar.addWidget(self.zoom_out_btn)
        toolbar.addWidget(self.fit_btn)
        toolbar.addWidget(self.zoom_in_btn)
        toolbar.addWidget(self.zoom_label)
        toolbar.addStretch(1)
        layout.addLayout(toolbar)

        # --- Scrollable video label ----------------------------------------
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setWidgetResizable(False)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.label = QLabel(self._placeholder)
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setScaledContents(False)
        self.label.setStyleSheet("background-color: #0F172A; color: #64748B;")
        self.scroll.setWidget(self.label)

        layout.addWidget(self.scroll, 1)

        self.zoom_out_btn.clicked.connect(self._zoom_out)
        self.zoom_in_btn.clicked.connect(self._zoom_in)
        self.fit_btn.clicked.connect(self._fit)

        # Re-render whenever the scroll viewport changes size (widget resize,
        # layout activation): the label itself does not emit resize events then.
        self.scroll.viewport().installEventFilter(self)

        self._update_buttons_enabled()

    # ------------------------------------------------------------------ API
    def set_frame(self, pixmap: QPixmap) -> None:
        """Display a frame at the current zoom level."""
        if pixmap is None or pixmap.isNull():
            return
        self._original = pixmap
        self._render()

    def set_message(self, text: str) -> None:
        """Clear the frame and show a centered placeholder message."""
        self._original = None
        self._update_buttons_enabled()
        self.label.setFixedSize(self.scroll.viewport().size())
        self.label.clear()
        self.label.setText(text)

    def zoom_factor(self) -> float:
        """Current zoom factor relative to fit (1.0 = fit)."""
        return self._zoom

    # -------------------------------------------------------------- Internal
    def _zoom_out(self) -> None:
        self._set_zoom(self._zoom / ZOOM_STEP)

    def _zoom_in(self) -> None:
        self._set_zoom(self._zoom * ZOOM_STEP)

    def _fit(self) -> None:
        self._set_zoom(FIT_ZOOM)

    def _set_zoom(self, zoom: float) -> None:
        clamped = max(ZOOM_MIN, min(ZOOM_MAX, zoom))
        if clamped == self._zoom:
            return
        self._zoom = clamped
        self._render()

    def _render(self) -> None:
        if self._original is None or self._original.isNull():
            return
        viewport = self.scroll.viewport().size()
        target = self._original.size()
        target.scale(
            int(viewport.width() * self._zoom),
            int(viewport.height() * self._zoom),
            Qt.AspectRatioMode.KeepAspectRatio,
        )
        self.label.setFixedSize(target)
        self.label.setPixmap(
            self._original.scaled(
                target,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        self.zoom_label.setText(f"{round(self._zoom * 100)}%")
        self._update_buttons_enabled()

    def _update_buttons_enabled(self) -> None:
        has_frame = self._original is not None
        self.zoom_out_btn.setEnabled(has_frame and self._zoom > ZOOM_MIN)
        self.zoom_in_btn.setEnabled(has_frame and self._zoom < ZOOM_MAX)
        self.fit_btn.setEnabled(has_frame)

    def eventFilter(self, obj, event):  # noqa: N802 (Qt naming)
        """Re-render on viewport resize so fit always follows available space."""
        if (
            obj is self.scroll.viewport()
            and event.type() == QEvent.Type.Resize
        ):
            if self._original is None:
                self.label.setFixedSize(self.scroll.viewport().size())
            else:
                self._render()
        return super().eventFilter(obj, event)
