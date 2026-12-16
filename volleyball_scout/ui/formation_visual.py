"""Visual starting-formation editor: half court 3x2 + libero slot + bench, drag & drop.

DataProject Click&Scout style input surface used by the scout wizard. The editor
is an input surface only: the wizard keeps its combo boxes as source of truth
and re-reads state() through the ``changed`` signal.
"""

from __future__ import annotations

from PyQt6.QtCore import QMimeData, QPoint, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QDrag
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QGroupBox,
    QLabel,
    QVBoxLayout,
    QWidget,
)

try:
    from volleyball_scout.ui import theme
except ImportError:
    from . import theme

from .painted_court import VISUAL_GRID_AWAY, VISUAL_GRID_HOME

POSITIONS = ("P1", "P2", "P3", "P4", "P5", "P6")
LIBERO_TARGET = "LIBERO"
BENCH_TARGET = "BENCH"

HINT_LIBERO_ON_COURT = "Il libero non può essere in campo nella formazione iniziale"
HINT_ONLY_LIBERO = "Solo un libero può occupare questo posto"

_ROLE_CODES = {
    "palleggiatore": "P",
    "opposto": "O",
    "schiacciatore": "S",
    "centrale": "C",
    "libero": "L",
}


def _role_code(role) -> str:
    # Short role code from a full Italian role word ("Palleggiatore" -> "P").
    text = str(role or "").strip()
    if not text:
        return ""
    return _ROLE_CODES.get(text.lower(), text[0].upper())


def chip_text(entry: dict) -> str:
    # Chip label "#4 Rossi M. (P)" for a roster entry; tolerates legacy
    # entries that only carry "number"/"name".
    try:
        number = int(entry["number"])
    except (KeyError, TypeError, ValueError):
        return ""
    last = str(entry.get("last_name") or "").strip()
    if not last:
        name = str(entry.get("name") or "").strip()
        last = name.split()[0] if name.split() else ""
    if not last:
        return f"#{number}"
    text = f"#{number} {last}"
    first = str(entry.get("first_name") or "").strip()
    if first:
        text += f" {first[0].upper()}."
    code = _role_code(entry.get("role"))
    if code:
        text += f" ({code})"
    return text


def _clear_layout(layout) -> None:
    # Remove and destroy all child widgets of a layout.
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()


class _ChipLabel(QLabel):
    """Draggable player chip (mime text = player number)."""

    def __init__(self, number: int, text: str, is_libero: bool, parent=None):
        super().__init__(text, parent)
        self.player_number = int(number)
        bg = theme.LIBERO_BG if is_libero else theme.PLAYER_BG
        border = theme.LIBERO_BORDER if is_libero else theme.PLAYER_BORDER
        fg = "#0F172A" if is_libero else theme.TEXT
        self.setStyleSheet(
            "QLabel {"
            f" background-color: {bg};"
            f" border: 1px solid {border};"
            " border-radius: 6px;"
            f" color: {fg};"
            " padding: 2px 6px;"
            " font-weight: bold;"
            " }"
        )
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        mime = QMimeData()
        mime.setText(str(self.player_number))
        drag = QDrag(self)
        drag.setMimeData(mime)
        try:
            pixmap = self.grab()
            if not pixmap.isNull():
                drag.setPixmap(pixmap)
                drag.setHotSpot(QPoint(pixmap.width() // 2, pixmap.height() // 2))
        except Exception:
            pass
        drag.exec(Qt.DropAction.MoveAction)


class _DropFrame(QFrame):
    """Frame that accepts player-chip drops and forwards them to the editor."""

    def __init__(self, editor: "VisualFormationEditor", target: str, parent=None):
        super().__init__(parent)
        self._editor = editor
        self.drop_target = target
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        if self._editor._handle_drop(self.drop_target, event.mimeData().text()):
            event.acceptProposedAction()
        else:
            event.ignore()


class _SlotFrame(_DropFrame):
    """Court slot (P1..P6 / LIBERO) showing its code and an optional chip."""

    def __init__(self, editor, code: str, parent=None):
        super().__init__(editor, code, parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(5, 3, 5, 3)
        v.setSpacing(2)
        self.code_label = QLabel(
            "Libero" if code == LIBERO_TARGET else code
        )
        self.code_label.setStyleSheet(
            f"color: {theme.COURT_ZONE_LABEL}; font-size: 10px;"
            " font-weight: bold; background: transparent; border: none;"
        )
        v.addWidget(self.code_label)
        self.content = QWidget(self)
        self.content_layout = QHBoxLayout(self.content)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self.content, 1)


class VisualFormationEditor(QWidget):
    """Visual editor of an initial formation for one side (home/away)."""

    changed = pyqtSignal()

    def __init__(self, side: str, team_name: str = "", parent=None):
        super().__init__(parent)
        self._side = "away" if side == "away" else "home"
        self._grid = VISUAL_GRID_AWAY if self._side == "away" else VISUAL_GRID_HOME
        # In VISUAL_GRID_HOME the front (net) column is col 1; away is mirrored.
        front_col = 1 if self._side == "home" else 0

        self._roster: list[dict] = []
        self._by_number: dict[int, dict] = {}
        self._lineup: dict[str, int | None] = {p: None for p in POSITIONS}
        self._libero: int | None = None

        self.setMinimumSize(340, 300)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        body = QHBoxLayout()
        outer.addLayout(body, 1)

        court_box = QGroupBox(team_name or ("Ospiti" if self._side == "away" else "Casa"))
        court_col = QVBoxLayout(court_box)

        grid_row = QHBoxLayout()
        net_label = QLabel("R\nE\nT\nE")
        net_label.setFixedWidth(14)
        net_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        net_label.setStyleSheet(
            f"color: {theme.NET_COLOR}; font-size: 9px; font-weight: bold;"
            " background: transparent; border: none;"
        )
        grid_host = QWidget()
        grid_layout = QGridLayout(grid_host)
        grid_layout.setContentsMargins(0, 0, 0, 0)
        grid_layout.setSpacing(4)
        self._slot_frames: dict[str, _SlotFrame] = {}
        for row in range(3):
            for col in range(2):
                code = self._grid[row][col]
                slot = _SlotFrame(self, code)
                slot.setMinimumSize(104, 56)
                slot.setStyleSheet(
                    f"_SlotFrame {{ background-color: {theme.COURT_SURFACE_DARK};"
                    f" border: 1px solid {theme.COURT_LINE}; border-radius: 4px; }}"
                )
                grid_layout.addWidget(slot, row, col)
                self._slot_frames[code] = slot
        if front_col == 0:
            grid_row.addWidget(net_label)
        grid_row.addWidget(grid_host, 1)
        if front_col == 1:
            grid_row.addWidget(net_label)
        court_col.addLayout(grid_row, 1)

        libero_row = QHBoxLayout()
        self._libero_frame = _SlotFrame(self, LIBERO_TARGET)
        self._libero_frame.setMinimumSize(120, 56)
        self._libero_frame.setMaximumWidth(160)
        self._libero_frame.setStyleSheet(
            f"_SlotFrame {{ background-color: {theme.BG_PANEL};"
            f" border: 2px solid {theme.LIBERO_BORDER}; border-radius: 4px; }}"
        )
        libero_row.addWidget(self._libero_frame)
        libero_row.addStretch()
        court_col.addLayout(libero_row)
        body.addWidget(court_box, 3)

        bench_col = QVBoxLayout()
        bench_title = QLabel("Panchina")
        bench_title.setStyleSheet(
            f"color: {theme.TEXT_SOFT}; font-weight: bold; background: transparent;"
            " border: none;"
        )
        bench_col.addWidget(bench_title)
        self._bench_frame = _DropFrame(self, BENCH_TARGET)
        self._bench_frame.setStyleSheet(
            f"_DropFrame {{ background-color: {theme.BG_PANEL};"
            f" border: 1px solid {theme.BORDER}; border-radius: 4px; }}"
        )
        self._bench_layout = QVBoxLayout(self._bench_frame)
        self._bench_layout.setContentsMargins(5, 5, 5, 5)
        self._bench_layout.setSpacing(3)
        bench_col.addWidget(self._bench_frame, 1)
        body.addLayout(bench_col, 2)

        self._hint = QLabel("")
        self._hint.setWordWrap(True)
        self._hint.setVisible(False)
        self._hint.setStyleSheet(
            f"color: {theme.LIBERO_BG}; font-size: 11px; background: transparent;"
            " border: none;"
        )
        outer.addWidget(self._hint)

    # ---- Public API ----
    def set_roster(self, players: list[dict]) -> None:
        # Full roster for this side: rebuild lookup tables and re-render.
        self._roster = []
        self._by_number = {}
        for p in list(players or []):
            try:
                num = int(p["number"])
            except (KeyError, TypeError, ValueError):
                continue
            entry = dict(p)
            entry["number"] = num
            self._roster.append(entry)
            self._by_number[num] = entry
        self._render()

    def set_state(self, lineup: dict | None, libero) -> None:
        # Render an explicit state without emitting ``changed``.
        self._lineup = {p: None for p in POSITIONS}
        for key, value in dict(lineup or {}).items():
            if key not in self._lineup or value is None:
                continue
            try:
                self._lineup[key] = int(value)
            except (TypeError, ValueError):
                continue
        self._libero = None
        if libero is not None:
            try:
                self._libero = int(libero)
            except (TypeError, ValueError):
                self._libero = None
        self._render()

    def state(self) -> tuple[dict, int | None]:
        return dict(self._lineup), self._libero

    # ---- Drag & drop core (also the drop target handler) ----
    def _handle_drop(self, target: str, raw_number) -> bool:
        # Apply one drop of ``raw_number`` (player number as text) onto
        # ``target`` ("P1".."P6", LIBERO or BENCH). Returns True if accepted.
        try:
            num = int(str(raw_number).strip())
        except (TypeError, ValueError):
            return False
        if num not in self._by_number:
            return False
        is_libero = bool(self._by_number[num].get("is_libero"))
        if target in POSITIONS and is_libero:
            self._show_hint(HINT_LIBERO_ON_COURT)
            return False
        if target == LIBERO_TARGET and not is_libero:
            self._show_hint(HINT_ONLY_LIBERO)
            return False

        origin: str | None = None
        if self._libero == num:
            origin = LIBERO_TARGET
        else:
            for code, value in self._lineup.items():
                if value == num:
                    origin = code
                    break
        if origin == target:
            return False

        if target in POSITIONS:
            occupant = self._lineup[target]
            self._clear_origin(origin)
            self._lineup[target] = num
            if occupant is not None and occupant != num and origin in POSITIONS:
                # slot -> slot swaps; bench -> slot sends the occupant to bench
                self._lineup[origin] = occupant
        elif target == LIBERO_TARGET:
            self._clear_origin(origin)
            self._libero = num
        else:
            if origin is None:
                return False
            self._clear_origin(origin)
        self._render()
        self.changed.emit()
        return True

    def _clear_origin(self, origin: str | None) -> None:
        if origin in POSITIONS:
            self._lineup[origin] = None
        elif origin == LIBERO_TARGET:
            self._libero = None

    def _show_hint(self, text: str) -> None:
        self._hint.setText(text)
        self._hint.setVisible(True)
        QTimer.singleShot(2000, self._hide_hint)

    def _hide_hint(self) -> None:
        self._hint.clear()
        self._hint.setVisible(False)

    # ---- Rendering ----
    def _render(self) -> None:
        for code in POSITIONS:
            self._fill_slot(self._slot_frames[code], self._lineup[code])
        self._fill_slot(self._libero_frame, self._libero)
        _clear_layout(self._bench_layout)
        used = {v for v in self._lineup.values() if v is not None}
        if self._libero is not None:
            used.add(self._libero)
        for entry in self._roster:
            if entry["number"] in used:
                continue
            self._bench_layout.addWidget(self._make_chip(entry))
        self._bench_layout.addStretch()

    def _fill_slot(self, frame: _SlotFrame, number: int | None) -> None:
        _clear_layout(frame.content_layout)
        if number is None:
            placeholder = QLabel("—")
            placeholder.setStyleSheet(
                f"color: {theme.TEXT_MUTED}; background: transparent; border: none;"
            )
            frame.content_layout.addWidget(placeholder)
            return
        entry = self._by_number.get(number)
        if entry is None:
            entry = {"number": number, "name": "", "is_libero": False}
        frame.content_layout.addWidget(self._make_chip(entry))

    def _make_chip(self, entry: dict) -> _ChipLabel:
        return _ChipLabel(
            int(entry["number"]), chip_text(entry), bool(entry.get("is_libero"))
        )
