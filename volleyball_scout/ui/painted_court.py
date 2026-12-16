from __future__ import annotations

from PyQt6.QtCore import Qt, QPoint, QRectF, QPointF, QSize, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPen,
    QPolygonF,
)
from PyQt6.QtWidgets import (
    QApplication,
    QLabel,
    QSizePolicy,
    QWidget,
)

try:
    from volleyball_scout.ui import theme
except ImportError:
    from . import theme

# Old TeamCourtWidget visual grids — maps (row, col) to position code
# Row 0 = top (left sideline area), Row 2 = bottom (right sideline area)
# Col 0 = back of court, Col 1 = front (net side)
VISUAL_GRID_HOME = (("P5", "P4"), ("P6", "P3"), ("P1", "P2"))
# Col 0 = front (net side), Col 1 = back of court
VISUAL_GRID_AWAY = (("P2", "P1"), ("P3", "P6"), ("P4", "P5"))

# Normalized (x, y) center for each position in the 3×2 grid (home).
# x: 0=back, 1=front(net side) — y: 0=left-sideline, 1=right-sideline
_HOME_POSITIONS: dict[str, tuple[float, float]] = {
    "P1": (0.25, 0.83),  # back, right-sideline  ← VISUAL_GRID_HOME row 2 col 0
    "P2": (0.75, 0.83),  # front, right-sideline ← VISUAL_GRID_HOME row 2 col 1
    "P3": (0.75, 0.50),  # front, center         ← VISUAL_GRID_HOME row 1 col 1
    "P4": (0.75, 0.17),  # front, left-sideline  ← VISUAL_GRID_HOME row 0 col 1
    "P5": (0.25, 0.17),  # back, left-sideline   ← VISUAL_GRID_HOME row 0 col 0
    "P6": (0.25, 0.50),  # back, center          ← VISUAL_GRID_HOME row 1 col 0
}

_AWAY_POSITIONS: dict[str, tuple[float, float]] = {
    "P1": (0.75, 0.17),  # back, left-sideline  ← VISUAL_GRID_AWAY row 0 col 1
    "P2": (0.25, 0.17),  # front, left-sideline ← VISUAL_GRID_AWAY row 0 col 0
    "P3": (0.25, 0.50),  # front, center        ← VISUAL_GRID_AWAY row 1 col 0
    "P4": (0.25, 0.83),  # front, right-sideline← VISUAL_GRID_AWAY row 2 col 0
    "P5": (0.75, 0.83),  # back, right-sideline ← VISUAL_GRID_AWAY row 2 col 1
    "P6": (0.75, 0.50),  # back, center         ← VISUAL_GRID_AWAY row 1 col 1
}

POSITION_ORDER = ["P5", "P4", "P6", "P3", "P1", "P2"]


class _DragLabel(QLabel):
    def __init__(self, text: str, color: str = theme.LIBERO_BG, parent=None):
        super().__init__(parent)
        self._drag_color = color
        self._press_global: QPoint | None = None
        self.setText(text)
        self.setFixedSize(40, 40)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        f = QFont("Segoe UI", 10, QFont.Weight.Bold)
        self.setFont(f)
        self.setStyleSheet(f"""
            QLabel {{
                background-color: {color};
                color: #FFFFFF;
                border: 2px solid {theme.LIBERO_BORDER};
                border-radius: 20px;
                font-weight: bold;
            }}
        """)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseReleaseEvent(self, event: QMouseEvent):
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        parent = self.parent()
        if parent and hasattr(parent, '_handle_libero_release'):
            press = self._press_global
            self._press_global = None
            parent._handle_libero_release(
                self, event.globalPosition().toPoint(), press
            )
        elif parent and hasattr(parent, '_handle_libero_drop'):
            parent._handle_libero_drop(self, event.globalPosition().toPoint())

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        # Doppio-click sul pallino del libero: rimanda il sostituto in campo
        if event.button() == Qt.MouseButton.LeftButton:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self._press_global = None
            parent = self.parent()
            if parent and hasattr(parent, '_cancel_libero_click'):
                parent._cancel_libero_click()
            if parent and hasattr(parent, '_request_libero_revert'):
                parent._request_libero_revert()
                return
        super().mouseDoubleClickEvent(event)


class PaintedCourt(QWidget):
    cellClicked = pyqtSignal(str, str, str, float, float)
    liberoDropped = pyqtSignal(str, str, str, str)
    liberoRevertRequested = pyqtSignal(str)

    # Strict hit-test radius around a cell center (no nearest-cell snapping)
    HIT_RADIUS = 22.0
    # Half the painted reception chip size: hit radius around payload chips
    RECEPTION_CHIP_RADIUS = 14.0

    def __init__(self, side: str = "home", parent=None):
        super().__init__(parent)
        self._side = side
        self._lineup: dict[str, str] = {}
        self._libero_number: str | None = None
        self._highlight_number: str | None = None
        self._setter_number: str | None = None
        self._hover_pos: str | None = None
        self._serving = False
        self._clickable = False
        self._reception_positions: dict[str, tuple[float, float]] | None = None
        self._active_player: str | None = None
        self._timeout_used: int = 0
        self._timeout_limit: int = 2
        self._movement_start: str | None = None
        self._movement_end: str | None = None
        self._movement_label: str | None = None

        self._drag_label: _DragLabel | None = None
        self._flash_pos: str | None = None
        self._timeout_flash: bool = False
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(self._clear_flash)

        # Click on the libero chip (deferred so a double click can cancel it)
        self._libero_pending_click: QPoint | None = None
        self._libero_click_timer = QTimer(self)
        self._libero_click_timer.setSingleShot(True)
        self._libero_click_timer.timeout.connect(self._emit_libero_click)

        self.setMinimumSize(140, 160)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.setMouseTracking(True)

    # ---- Public API ----

    def update_lineup(
        self,
        team_name: str,
        positions: dict,
        libero=None,
        replaced_player: str | None = None,
        serving=False,
        setter_number: str | None = None,
        timeout_used: int = 0,
        timeout_limit: int = 2,
    ):
        self._lineup = dict(positions or {})
        self._libero_number = self._clean(libero)
        self._serving = serving
        self._setter_number = self._clean(setter_number)
        self._active_player = self._clean(replaced_player)
        self._timeout_used = int(timeout_used)
        self._timeout_limit = max(1, int(timeout_limit))
        # Stale reception styling must not survive a lineup update: callers
        # re-apply reception positions afterwards (_refresh_view does).
        self._reception_positions = None
        self._hover_pos = None
        self._update_libero_label()
        self.update()

    def set_highlight_player(self, number: str | None):
        self._highlight_number = self._clean(number)
        self.update()

    def clear_highlight(self):
        self._highlight_number = None
        self.update()

    def flash_position(self, pos_code: str):
        self._flash_pos = pos_code
        self.update()
        # Rearm the same timer: rapid consecutive flashes must not turn off
        # the current one prematurely.
        self._flash_timer.stop()
        self._flash_timer.start(1000)

    def _clear_flash(self):
        self._flash_pos = None
        self.update()

    def flash_timeout(self):
        self._timeout_flash = True
        self.update()
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(2500, self._clear_timeout_flash)

    def _clear_timeout_flash(self):
        self._timeout_flash = False
        self.update()

    def setClickable(self, clickable: bool):
        self.set_clickable(clickable)

    def set_clickable(self, clickable: bool):
        self._clickable = clickable
        self.setCursor(
            Qt.CursorShape.PointingHandCursor if clickable else Qt.CursorShape.ArrowCursor
        )
        self.update()

    def set_reception_positions(self, positions: dict | None):
        self._reception_positions = positions
        # Keep the libero drag chip glued to its painted position
        self._update_libero_label()
        self.update()

    def set_libero_number(self, number: str | None):
        self._libero_number = self._clean(number)
        self._update_libero_label()

    def get_cell_center(self, pos_code: str) -> QPointF | None:
        return self._cell_center(pos_code)

    def clear_highlights(self):
        self.clear_highlight()

    def set_movement(self, start_zone, end_zone, label: str | None = None):
        """Mostra il movimento dell'evento selezionato (zone 1-6)."""
        self._movement_start = self._clean(start_zone)
        self._movement_end = self._clean(end_zone)
        self._movement_label = self._clean(label)
        self.update()

    def clear_movement(self):
        self.set_movement(None, None, None)

    # ---- Internal helpers ----

    @staticmethod
    def _clean(val) -> str | None:
        if val is None:
            return None
        s = str(val).strip()
        return s if s and s not in ("-", "", "None") else None

    def _zone_for_pos(self, pos_code: str) -> str:
        return pos_code.replace("P", "")

    def _zone_center(self, zone: str) -> QPointF | None:
        if zone not in ("1", "2", "3", "4", "5", "6"):
            return None
        return self._cell_center(f"P{zone}")

    def _draw_rect(self) -> QRectF:
        m = 4
        return QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)

    def _cell_center(self, pos_code: str) -> QPointF | None:
        grid = _HOME_POSITIONS if self._side == "home" else _AWAY_POSITIONS
        if pos_code not in grid:
            return None
        nx, ny = grid[pos_code]
        dr = self._draw_rect()
        return QPointF(dr.x() + nx * dr.width(), dr.y() + ny * dr.height())

    def _reception_chip_targets(self) -> list[tuple[str, QPointF]]:
        """Chip centers as painted, mapped back to their rotation cell.

        While the reception payload is shown, players are drawn at payload
        coordinates (already normalized/mirrored by the caller), NOT on the
        grid: clicks and hover must resolve the VISIBLE chip, not the cell
        underneath it. Reuses exactly the mapping `_draw_reception` uses.
        """
        if not self._reception_positions:
            return []
        dr = self._draw_rect()
        targets: list[tuple[str, QPointF]] = []
        placed: set[str] = set()
        for key, xy in self._reception_positions.items():
            num = self._clean(key)
            if num is None:
                continue
            try:
                nx = min(1.0, max(0.0, float(xy[0])))
                ny = min(1.0, max(0.0, float(xy[1])))
            except (TypeError, ValueError, IndexError):
                continue
            placed.add(num)
            pos_code = self._find_pos_code_for_player(num)
            if pos_code is None:
                continue
            targets.append(
                (
                    pos_code,
                    QPointF(dr.x() + nx * dr.width(), dr.y() + ny * dr.height()),
                )
            )
        # Players missing from the payload stay (and are hit-testable) on
        # their rotation cell, exactly as painted.
        for pos_code in POSITION_ORDER:
            num = self._clean(self._lineup.get(pos_code))
            if num is None or num in placed:
                continue
            center = self._cell_center(pos_code)
            if center is not None:
                targets.append((pos_code, center))
        return targets

    def _chip_center_for_pos(self, pos_code: str) -> QPointF | None:
        """Center of the visible chip that currently resolves to pos_code."""
        for code, center in self._reception_chip_targets():
            if code == pos_code:
                return center
        return None

    def _find_pos_at(self, pos: QPointF) -> str | None:
        # 0) Reception mode: resolve the chip actually drawn (the payload has
        #    moved players off their rotation cells) before any grid geometry.
        chips = self._reception_chip_targets()
        if chips:
            r_chip = self.RECEPTION_CHIP_RADIUS
            for pos_code, center in chips:
                dx = pos.x() - center.x()
                dy = pos.y() - center.y()
                if dx * dx + dy * dy <= r_chip * r_chip:
                    return pos_code
            # Nearest chip within the generous hit radius
            best_pos = None
            best_dist = None
            for pos_code, center in chips:
                dist = (pos.x() - center.x()) ** 2 + (pos.y() - center.y()) ** 2
                if best_dist is None or dist < best_dist:
                    best_dist = dist
                    best_pos = pos_code
            if best_pos is not None and best_dist <= self.HIT_RADIUS * self.HIT_RADIUS:
                return best_pos

        # 1) Hit diretto entro il raggio del pallino
        r = self.HIT_RADIUS
        for pos_code in POSITION_ORDER:
            center = self._cell_center(pos_code)
            if center is None:
                continue
            dx = pos.x() - center.x()
            dy = pos.y() - center.y()
            if dx * dx + dy * dy <= r * r:
                return pos_code

        # 2) Fallback: click altrove sul campo -> cella più vicina
        #    (il campo disegnato invita a cliccare sulle zone, non solo sui pallini)
        dr = self._draw_rect()
        if dr.contains(pos):
            best_pos = None
            best_dist = None
            for pos_code in POSITION_ORDER:
                center = self._cell_center(pos_code)
                if center is None:
                    continue
                dist = (pos.x() - center.x()) ** 2 + (pos.y() - center.y()) ** 2
                if best_dist is None or dist < best_dist:
                    best_dist = dist
                    best_pos = pos_code
            return best_pos
        return None

    def _find_pos_code_for_player(self, number: str) -> str | None:
        for pos_code, num in self._lineup.items():
            if self._clean(num) == number:
                return pos_code
        return None

    # ---- Libero drag support ----

    def _update_libero_label(self):
        if self._libero_number:
            if self._drag_label is None:
                self._drag_label = _DragLabel(self._libero_number, parent=self)
            else:
                self._drag_label.setText(self._libero_number)
            if self._active_player:
                self._drag_label.setToolTip(
                    f"Libero #{self._libero_number} — dentro per #{self._active_player}\n"
                    "Trascina su un altro giocatore per sostituirlo\n"
                    "Doppio-click per far rientrare il sostituto"
                )
            else:
                self._drag_label.setToolTip(
                    f"Libero #{self._libero_number}\n"
                    "Trascina su un giocatore per sostituirlo"
                )
            pos_code = self._find_pos_code_for_player(self._libero_number)
            center = (
                self._chip_center_for_pos(pos_code) if pos_code is not None else None
            )
            if center is None and pos_code is not None:
                center = self._cell_center(pos_code)
            if center:
                self._drag_label.move(
                    int(center.x() - 20), int(center.y() - 20)
                )
                self._drag_label.show()
            else:
                # Libero not in the lineup (e.g. on the bench): do not leave
                # the chip floating at the widget origin.
                self._drag_label.hide()
        else:
            if self._drag_label:
                self._drag_label.hide()

    def _handle_libero_drop(self, label: _DragLabel, global_pos):
        local = self.mapFromGlobal(global_pos)
        pos_code = self._find_pos_at(QPointF(local))
        if pos_code and self._libero_number:
            player_num = self._clean(self._lineup.get(pos_code))
            if player_num and player_num != self._libero_number:
                self.liberoDropped.emit(self._side, pos_code, player_num, self._libero_number)

    def _handle_libero_release(self, label: _DragLabel, global_pos, press_global):
        """Release on the libero chip: a drag swaps players, a click selects."""
        moved = (
            press_global is not None
            and (global_pos - press_global).manhattanLength() > 8
        )
        if moved:
            self._cancel_libero_click()
            self._handle_libero_drop(label, global_pos)
            return
        # Click in place: defer the court-click emission so a double click
        # keeps the revert gesture exclusive.
        self._libero_pending_click = global_pos
        app = QApplication.instance()
        interval = app.doubleClickInterval() if app is not None else 400
        self._libero_click_timer.start(max(100, int(interval)))

    def _cancel_libero_click(self):
        self._libero_pending_click = None
        self._libero_click_timer.stop()

    def _emit_libero_click(self):
        pending = self._libero_pending_click
        self._libero_pending_click = None
        if pending is None or not self._clickable or not self._libero_number:
            return
        local = self.mapFromGlobal(pending)
        pos_code = self._find_pos_at(QPointF(local))
        if pos_code is None:
            return
        if self._clean(self._lineup.get(pos_code)) != self._libero_number:
            return
        zone = self._zone_for_pos(pos_code)
        self.cellClicked.emit(
            self._side, pos_code, zone, float(local.x()), float(local.y())
        )

    def _request_libero_revert(self):
        # Rimanda in campo il giocatore sostituito dal libero
        if self._active_player:
            self.liberoRevertRequested.emit(self._active_player)

    def mouseDoubleClickEvent(self, event):
        # Doppio-click sul pallino/cella del libero: annulla la sostituzione
        pos = event.position()
        pos_code = self._find_pos_at(pos)
        if pos_code and self._libero_number and self._active_player:
            player_num = self._clean(self._lineup.get(pos_code))
            if player_num == self._libero_number:
                self._request_libero_revert()
                return
        super().mouseDoubleClickEvent(event)

    # ---- Event handling ----

    def mousePressEvent(self, event):
        if not self._clickable:
            super().mousePressEvent(event)
            return
        pos = event.position()
        pos_code = self._find_pos_at(pos)
        if pos_code:
            zone = self._zone_for_pos(pos_code)
            self.cellClicked.emit(self._side, pos_code, zone, float(pos.x()), float(pos.y()))
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not self._clickable:
            super().mouseMoveEvent(event)
            return
        pos = event.position()
        found = self._find_pos_at(pos)
        if found != self._hover_pos:
            self._hover_pos = found
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self._hover_pos is not None:
            self._hover_pos = None
            self.update()
        super().leaveEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_libero_label()

    # ---- Painting ----

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        self._draw_background(p)

        if self._reception_positions:
            self._draw_reception(p)
        else:
            self._draw_positions(p)

        if self._serving:
            self._draw_serve_indicator(p)

        self._draw_timeout_indicator(p)

        if self._timeout_flash:
            self._draw_timeout_flash(p)

        if self._movement_start:
            self._draw_movement(p)

        p.end()

    def _draw_background(self, p: QPainter):
        dr = self._draw_rect()

        # Pannello esterno scuro
        p.setBrush(QBrush(QColor(theme.BG_PANEL)))
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.drawRoundedRect(dr, 10, 10)

        # Superficie di gioco con leggero gradiente blu
        inset = 6.0
        court = dr.adjusted(inset, inset, -inset, -inset)
        gradient = QLinearGradient(court.topLeft(), court.bottomRight())
        gradient.setColorAt(0.0, QColor(theme.COURT_SURFACE_DARK))
        gradient.setColorAt(1.0, QColor("#16275B"))
        p.setBrush(QBrush(gradient))
        p.setPen(QPen(QColor(theme.COURT_LINE), 1))
        p.drawRoundedRect(court, 6, 6)

        # Linea dei 3 metri (tratteggiata) a un terzo dalla rete
        net_on_left = self._side == "away"
        attack_x = (
            court.left() + court.width() / 3.0
            if net_on_left
            else court.right() - court.width() / 3.0
        )
        dash_pen = QPen(QColor(theme.COURT_LINE), 1)
        dash_pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(dash_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(
            QPointF(attack_x, court.top() + 2),
            QPointF(attack_x, court.bottom() - 2),
        )

    def _draw_positions(self, p: QPainter):
        # No lineup (e.g. imported opponent without roster): paint nothing,
        # the bare court background stays visible.
        if not self._lineup:
            return
        for pos_code in POSITION_ORDER:
            center = self._cell_center(pos_code)
            if center is None:
                continue

            player_num = self._clean(self._lineup.get(pos_code))
            is_libero = (
                player_num is not None
                and self._libero_number is not None
                and player_num == self._libero_number
            )
            is_highlighted = (
                player_num is not None
                and self._highlight_number is not None
                and player_num == self._highlight_number
            )
            is_setter = (
                player_num is not None
                and self._setter_number is not None
                and player_num == self._setter_number
            )

            radius = 18

            if is_libero:
                bg = QColor(theme.LIBERO_BG)
                border = QPen(QColor(theme.LIBERO_BORDER), 2)
            elif is_highlighted:
                bg = QColor(theme.HIGHLIGHT_BG)
                border = QPen(QColor(theme.HIGHLIGHT_BORDER), 2)
            elif self._clickable and pos_code == self._hover_pos:
                bg = QColor(theme.PLAYER_HOVER_BG)
                border = QPen(QColor(theme.ACCENT), 2)
            else:
                bg = QColor(theme.PLAYER_BG)
                border = QPen(QColor(theme.PLAYER_BORDER), 2)

            is_flash = pos_code == self._flash_pos

            if is_setter and not is_libero:
                border = QPen(QColor(theme.SETTER_BORDER), 2)

            p.setBrush(QBrush(bg))
            p.setPen(border)
            p.drawEllipse(center, radius, radius)

            if is_flash:
                p.setPen(QPen(QColor(theme.FLASH_RING), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(center, radius + 3, radius + 3)

            display = player_num or "-"
            if is_setter and player_num:
                display = f"{player_num}P"

            f = QFont("Segoe UI", 9, QFont.Weight.Bold)
            p.setFont(f)
            p.setPen(QColor(theme.TEXT))
            p.drawText(
                QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2),
                Qt.AlignmentFlag.AlignCenter,
                display,
            )

            zone = self._zone_for_pos(pos_code)
            f_small = QFont("Segoe UI", 5)
            p.setFont(f_small)
            p.setPen(QColor(theme.COURT_ZONE_LABEL))
            p.drawText(
                QRectF(center.x() - 16, center.y() + radius + 8, 32, 10),
                Qt.AlignmentFlag.AlignCenter,
                f"Z{zone}",
            )

            # Chip con il numero del giocatore sostituito, accanto al pallino del libero
            if is_libero and self._active_player:
                self._draw_replaced_chip(p, center, radius)

    def _draw_replaced_chip(self, p: QPainter, center: QPointF, radius: float):
        """Disegna accanto al pallino del libero il numero di chi è fuori."""
        chip_w, chip_h = 22.0, 14.0
        cx = center.x() + radius - 4.0
        cy = center.y() - radius - 2.0

        chip_rect = QRectF(cx - chip_w / 2.0, cy - chip_h / 2.0, chip_w, chip_h)
        p.setBrush(QBrush(QColor("#0F172A")))
        ring = QPen(QColor(theme.ACCENT), 1)
        p.setPen(ring)
        p.drawRoundedRect(chip_rect, 5.0, 5.0)

        f_chip = QFont("Segoe UI", 6, QFont.Weight.Bold)
        p.setFont(f_chip)
        p.setPen(QColor(theme.ACCENT_TEXT))
        p.drawText(chip_rect, Qt.AlignmentFlag.AlignCenter, str(self._active_player))

    def _draw_reception(self, p: QPainter):
        payload = self._reception_positions or {}
        dr = self._draw_rect()
        placed: set[str] = set()

        chip_targets = self._reception_chip_targets()
        chip_codes = {pos_code for pos_code, _ in chip_targets}

        # Flash ring stays on the standard grid; the hover ring follows the
        # visible chips below: clicks resolve chips, not the cell underneath.
        for pos_code in POSITION_ORDER:
            center = self._cell_center(pos_code)
            if center is None:
                continue
            if (
                self._clickable
                and pos_code == self._hover_pos
                and pos_code not in chip_codes
            ):
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(theme.ACCENT), 2))
                p.drawEllipse(center, 18, 18)
            if pos_code == self._flash_pos:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(theme.FLASH_RING), 2))
                p.drawEllipse(center, 17, 17)

        # Players placed by the reception payload (normalized 0..1 court space)
        for key, xy in payload.items():
            num = self._clean(key)
            if num is None:
                continue
            try:
                nx = min(1.0, max(0.0, float(xy[0])))
                ny = min(1.0, max(0.0, float(xy[1])))
            except (TypeError, ValueError, IndexError):
                continue
            center = QPointF(dr.x() + nx * dr.width(), dr.y() + ny * dr.height())
            placed.add(num)
            self._draw_reception_player(p, num, center)

        # Players missing from the payload stay on their rotation cell
        for pos_code in POSITION_ORDER:
            num = self._clean(self._lineup.get(pos_code))
            if num is None or num in placed:
                continue
            center = self._cell_center(pos_code)
            if center is not None:
                self._draw_reception_player(p, num, center)

        # Hover ring follows the visible chip (hover resolves like clicks)
        if self._clickable and self._hover_pos is not None:
            for pos_code, center in chip_targets:
                if pos_code == self._hover_pos:
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.setPen(QPen(QColor(theme.ACCENT), 2))
                    p.drawEllipse(
                        center,
                        self.RECEPTION_CHIP_RADIUS + 2,
                        self.RECEPTION_CHIP_RADIUS + 2,
                    )

        # Zone labels for the clickable rotation grid
        f_small = QFont("Segoe UI", 5)
        p.setFont(f_small)
        p.setPen(QColor(theme.COURT_ZONE_LABEL))
        for pos_code in POSITION_ORDER:
            center = self._cell_center(pos_code)
            if center is None:
                continue
            p.drawText(
                QRectF(center.x() - 16, center.y() + 18, 32, 10),
                Qt.AlignmentFlag.AlignCenter,
                f"Z{self._zone_for_pos(pos_code)}",
            )

    def _draw_reception_player(self, p: QPainter, number: str, center: QPointF):
        """Renders one player during reception, keeping libero/setter/highlight cues."""
        radius = self.RECEPTION_CHIP_RADIUS
        is_libero = self._libero_number is not None and number == self._libero_number
        is_highlighted = (
            self._highlight_number is not None and number == self._highlight_number
        )
        is_setter = self._setter_number is not None and number == self._setter_number

        if is_libero:
            bg = QColor(theme.LIBERO_BG)
            border = QPen(QColor(theme.LIBERO_BORDER), 2)
        elif is_highlighted:
            bg = QColor(theme.HIGHLIGHT_BG)
            border = QPen(QColor(theme.HIGHLIGHT_BORDER), 2)
        else:
            bg = QColor("#0B1E36")
            border = QPen(QColor(theme.ACCENT), 2)
        if is_setter and not is_libero:
            border = QPen(QColor(theme.SETTER_BORDER), 2)

        p.setBrush(QBrush(bg))
        p.setPen(border)
        p.drawEllipse(center, radius, radius)

        display = f"{number}P" if is_setter else number
        f = QFont("Segoe UI", 7, QFont.Weight.Bold)
        p.setFont(f)
        p.setPen(QColor(theme.TEXT))
        p.drawText(
            QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2),
            Qt.AlignmentFlag.AlignCenter,
            display,
        )

        if is_libero and self._active_player:
            self._draw_replaced_chip(p, center, radius)

    def _draw_serve_indicator(self, p: QPainter):
        p1_center = self._cell_center("P1")
        if p1_center is None:
            return
        # Offset left so the ball never overlaps the replaced-player chip
        # anchored on the P1 ball.
        ball_c = QPointF(p1_center.x() - 16, p1_center.y() - 26)
        ball_color = QColor("#FCD34D")
        p.setBrush(QBrush(ball_color))
        p.setPen(QPen(QColor("#B45309"), 1))
        p.drawEllipse(ball_c, 7, 7)
        f = QFont("Segoe UI", 6, QFont.Weight.Bold)
        p.setFont(f)
        p.setPen(QColor("#7C2D12"))
        p.drawText(
            QRectF(ball_c.x() - 7, ball_c.y() - 7, 14, 14),
            Qt.AlignmentFlag.AlignCenter,
            "S",
        )

    def _draw_timeout_indicator(self, p: QPainter):
        dr = self._draw_rect()
        cx = dr.x() + dr.width() / 2
        y = dr.y() + dr.height() - 20
        p.setPen(QPen(QColor(theme.TEXT_MUTED), 1))
        f = QFont("Segoe UI", 6, QFont.Weight.Bold)
        p.setFont(f)
        p.drawText(
            QRectF(dr.x(), y - 8, dr.width(), 10),
            Qt.AlignmentFlag.AlignCenter,
            "TO",
        )
        dot_radius = 4
        spacing = 14
        total_w = self._timeout_limit * spacing
        start_x = cx - total_w / 2 + spacing / 2
        for i in range(self._timeout_limit):
            used = i < self._timeout_used
            dot_x = start_x + i * spacing
            if used:
                p.setBrush(QBrush(QColor("#EF4444")))
                p.setPen(Qt.PenStyle.NoPen)
            else:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(theme.BORDER_STRONG), 1))
            p.drawEllipse(QPointF(dot_x, y + 6), dot_radius, dot_radius)

    def _draw_timeout_flash(self, p: QPainter):
        dr = self._draw_rect()
        p.setBrush(QBrush(QColor(8, 15, 30, 160)))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(dr, 10, 10)
        f = QFont("Segoe UI", 14, QFont.Weight.Bold)
        p.setFont(f)
        p.setPen(QColor("#F97316"))
        p.drawText(
            dr,
            Qt.AlignmentFlag.AlignCenter,
            "TIME OUT",
        )

    def _draw_movement(self, p: QPainter):
        """Evidenzia partenza e direzione dell'evento selezionato in cronologia."""
        start = self._zone_center(self._movement_start)
        if start is None:
            return

        accent = QColor(theme.ACCENT)
        fill = QColor(accent)
        fill.setAlpha(70)

        radius = 14.0
        p.setBrush(QBrush(fill))
        p.setPen(QPen(accent, 2))
        p.drawEllipse(start, radius, radius)

        end = self._zone_center(self._movement_end) if self._movement_end else None
        if end is None:
            # Direzione sconosciuta: freccia verso la rete, accorciata al 70%
            court = self._draw_rect().adjusted(6.0, 6.0, -6.0, -6.0)
            net_x = court.right() if self._side == "home" else court.left()
            end = QPointF(
                start.x() + (net_x - start.x()) * 0.7,
                start.y(),
            )
        self._draw_movement_arrow(p, start, end, accent)

        if self._movement_label:
            self._draw_movement_label(p, start, radius)

    @staticmethod
    def _draw_movement_arrow(p: QPainter, start: QPointF, end: QPointF, color: QColor):
        dx = end.x() - start.x()
        dy = end.y() - start.y()
        length = (dx * dx + dy * dy) ** 0.5
        if length < 2.0:
            return
        ux, uy = dx / length, dy / length
        head_len, head_w = 9.0, 7.0
        base = QPointF(end.x() - ux * head_len, end.y() - uy * head_len)
        p.setBrush(QBrush(color))
        p.setPen(QPen(color, 2))
        p.drawLine(start, base)
        left = QPointF(base.x() - uy * head_w / 2.0, base.y() + ux * head_w / 2.0)
        right = QPointF(base.x() + uy * head_w / 2.0, base.y() - ux * head_w / 2.0)
        p.drawPolygon(QPolygonF([end, left, right]))

    def _draw_movement_label(self, p: QPainter, start: QPointF, radius: float):
        # Chip sopra il cerchio, per non coprire le maglie dei giocatori
        f = QFont("Segoe UI", 6, QFont.Weight.Bold)
        p.setFont(f)
        fm = p.fontMetrics()
        text = self._movement_label
        tw = fm.horizontalAdvance(text) + 8.0
        th = fm.height() + 3.0
        rect = QRectF(
            start.x() - tw / 2.0,
            start.y() - radius - th - 6.0,
            tw,
            th,
        )
        p.setBrush(QBrush(QColor(theme.ACCENT_DEEP)))
        p.setPen(QPen(QColor(theme.ACCENT), 1))
        p.drawRoundedRect(rect, 4, 4)
        p.setPen(QColor(theme.ACCENT_TEXT))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def sizeHint(self):
        return QSize(180, 220)

    def minimumSizeHint(self):
        return QSize(140, 160)
