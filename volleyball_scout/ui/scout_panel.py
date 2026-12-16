import json
import logging
import re
from copy import deepcopy

logger = logging.getLogger(__name__)

# ---- Post-serve tactical positions (view-only remap) ----

_TACTICAL_FRONT_ROW = {"P2", "P3", "P4"}


def _tactical_role_family(role_text) -> str | None:
    # Role family from the Italian role word ("Palleggiatore" -> "setter").
    text = str(role_text or "").strip().lower()
    if not text:
        return None
    if "liber" in text or text == "l":
        return "libero"
    if "pallegg" in text or text == "p":
        return "setter"
    if "oppost" in text or text == "o":
        return "opposite"
    if "central" in text or text == "c":
        return "middle"
    if (
        "schiacc" in text
        or "laterale" in text
        or "ala" in text
        or text == "s"
        or text == "a"
    ):
        return "outside"
    return None


def _tactical_zone_for(role_family, pos_code) -> str | None:
    # Tactical zone after the serve: front row P2/P3/P4, back row P1/P5/P6.
    front = str(pos_code) in _TACTICAL_FRONT_ROW
    if role_family in ("setter", "opposite"):
        return "P2" if front else "P1"
    if role_family == "middle":
        return "P3" if front else "P5"
    if role_family == "libero":
        return "P5"
    if role_family == "outside":
        return "P4" if front else "P6"
    return None  # unknown role: keep the rotation cell


def _build_tactical_lineup(lineup: dict, roles_by_number: dict) -> dict:
    # Remap rotation cells to tactical zones (display only: the canonical
    # lineup is never mutated). Conflict-safe two-pass assignment: players
    # whose target zone is taken fall back to their rotation cell, then to
    # any free cell, so nobody is ever dropped from the court.
    lineup = lineup or {}
    tactical: dict = {}
    taken: set = set()
    assigned: set = set()

    # Pass 1: desired tactical zones
    for pos_code, num in lineup.items():
        key = normalize_lineup_number(num)
        if key is None:
            continue
        zone = _tactical_zone_for(
            _tactical_role_family(roles_by_number.get(key, "")),
            str(pos_code),
        )
        if zone is not None and zone not in taken:
            tactical[zone] = num
            taken.add(zone)
            assigned.add(key)

    # Pass 2: leftovers keep their rotation cell, then any free cell
    for pos_code, num in lineup.items():
        key = normalize_lineup_number(num)
        if key is None or key in assigned:
            continue
        target = str(pos_code) if str(pos_code) not in taken else None
        if target is None:
            for free_pos in ("P1", "P2", "P3", "P4", "P5", "P6"):
                if free_pos not in taken:
                    target = free_pos
                    break
        if target is not None:
            tactical[target] = num
            taken.add(target)
            assigned.add(key)
    return tactical

try:
    from volleyball_scout.core.rotation import (
        ROTATION_POSITION_MAP,
        rotate_lineup_clockwise,
    )
except ImportError:
    from ..core.rotation import ROTATION_POSITION_MAP, rotate_lineup_clockwise

from PyQt6.QtCore import (
    QEvent,
    QPoint,
    QPointF,
    QRectF,
    QSettings,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QKeySequence,
    QPainter,
    QPen,
    QCursor,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QProgressDialog,
    QRadioButton,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from .court_widgets import ServeTrajectoryOverlay
from .painted_court import PaintedCourt
from .formation_widget import FormationWidget
from .formation_editor import FormationCourtWidget
from .formation_visual import VisualFormationEditor
from . import theme
from .datavolley_codes import (
    parse_datavolley_code,
    resolve_point_team_from_evaluation,
    decode_point_outcome_map,
    point_outcome_map_to_text,
    parse_point_outcome_map_text,
    normalize_lineup_number,
    lineup_numbers_for_side,
    find_player_position_in_lineup,
)
from src.volley_analizer.core.dv_codes import describe_trajectory
from .formation_manager import FormationManager


class ReceptionCourtEditor(QWidget):
    """Editor visuale per posizionare manualmente i giocatori in ricezione."""

    MARKER_RADIUS = 18.0

    def __init__(self, team_side: str, parent=None):
        """Inizializza l'editor di ricezione con il lato squadra."""
        super().__init__(parent)
        self.team_side = "away" if team_side == "away" else "home"
        self.selected_player: str | None = None
        self._dragging_player: str | None = None
        self._positions: dict[str, tuple[float, float]] = {}
        self.setMinimumSize(520, 280)

    def set_selected_player(self, player_number: str | None):
        """Imposta il giocatore selezionato da evidenziare."""
        self.selected_player = str(player_number) if player_number else None
        self.update()

    def set_positions(self, positions: dict | None):
        """Imposta le posizioni dei giocatori sul campo."""
        self._positions = {}
        for key, value in dict(positions or {}).items():
            try:
                x, y = value
                self._positions[str(key)] = (
                    min(1.0, max(0.0, float(x))),
                    min(1.0, max(0.0, float(y))),
                )
            except Exception:
                continue
        self.update()

    def positions(self) -> dict[str, tuple[float, float]]:
        """Restituisce le posizioni correnti dei giocatori."""
        return dict(self._positions)

    def clear_positions(self):
        """Pulisce tutte le posizioni dei giocatori."""
        self._positions = {}
        self.update()

    def _outer_rect(self) -> QRectF:
        # Calcola il rettangolo esterno con margine
        # Calcola il rettangolo esterno con margine
        margin = 12.0
        return QRectF(
            margin,
            margin,
            max(10.0, self.width() - margin * 2),
            max(10.0, self.height() - margin * 2),
        )

    def _team_half_rect(self) -> QRectF:
        # Restituisce la metà campo della squadra
        # Restituisce la metà campo della squadra
        outer = self._outer_rect()
        half_w = outer.width() / 2.0
        if self.team_side == "home":
            return QRectF(outer.left(), outer.top(), half_w, outer.height())
        return QRectF(outer.left() + half_w, outer.top(), half_w, outer.height())

    def _canvas_point(self, player_number: str) -> tuple[float, float] | None:
        # Converte coordinate normalizzate in pixel del canvas
        # Converte coordinate normalizzate in pixel del canvas
        value = self._positions.get(str(player_number))
        if value is None:
            return None

        half = self._team_half_rect()
        nx, ny = value
        return (
            float(half.left() + nx * half.width()),
            float(half.top() + ny * half.height()),
        )

    def _player_at_point(self, px: float, py: float) -> str | None:
        # Trova il giocatore alle coordinate pixel date
        # Trova il giocatore alle coordinate pixel date
        radius_sq = self.MARKER_RADIUS * self.MARKER_RADIUS
        for number in reversed(list(self._positions.keys())):
            center = self._canvas_point(number)
            if center is None:
                continue
            cx, cy = center
            dx = px - cx
            dy = py - cy
            if dx * dx + dy * dy <= radius_sq:
                return number
        return None

    def _set_player_position_from_canvas(
        self, player_number: str, px: float, py: float
    ):
        # Imposta posizione normalizzata da coordinate canvas
        half = self._team_half_rect()
        clamped_x = min(half.right(), max(half.left(), px))
        clamped_y = min(half.bottom(), max(half.top(), py))

        nx = (clamped_x - half.left()) / max(1.0, half.width())
        ny = (clamped_y - half.top()) / max(1.0, half.height())

        self._positions[str(player_number)] = (
            min(1.0, max(0.0, float(nx))),
            min(1.0, max(0.0, float(ny))),
        )

    def mousePressEvent(self, event):
        """Gestisce l'evento di pressione del mouse."""
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)

        pos = event.position()
        px = float(pos.x())
        py = float(pos.y())
        half = self._team_half_rect()

        clicked_player = self._player_at_point(px, py)
        if clicked_player is not None:
            self.selected_player = clicked_player
            self._dragging_player = clicked_player
            self.update()
            return

        if self.selected_player is None or not half.contains(pos):
            return super().mousePressEvent(event)

        self._dragging_player = self.selected_player
        self._set_player_position_from_canvas(self.selected_player, px, py)
        self.update()

    def mouseMoveEvent(self, event):
        """Gestisce l'evento di movimento del mouse."""
        if self._dragging_player is None:
            return super().mouseMoveEvent(event)

        pos = event.position()
        self._set_player_position_from_canvas(
            self._dragging_player,
            float(pos.x()),
            float(pos.y()),
        )
        self.update()

    def mouseReleaseEvent(self, event):
        """Gestisce l'evento di rilascio del mouse."""
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging_player = None
            self.update()
            return
        return super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        """Disegna il campo e i marcatori dei giocatori."""
        super().paintEvent(event)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        outer = self._outer_rect()
        half = self._team_half_rect()

        painter.setPen(QPen(QColor(theme.BORDER), 1))
        painter.setBrush(QColor(theme.BG_PANEL))
        painter.drawRoundedRect(outer, 8, 8)

        painter.setPen(QPen(QColor(theme.NET_COLOR), 4))
        net_x = outer.left() + outer.width() / 2.0
        painter.drawLine(int(net_x), int(outer.top()), int(net_x), int(outer.bottom()))

        painter.setPen(QPen(QColor(theme.HOME_BORDER), 1))
        painter.setBrush(QColor(theme.COURT_SURFACE_DARK))
        painter.drawRect(half)

        painter.setPen(QPen(QColor(theme.COURT_ZONE_LABEL), 1, Qt.PenStyle.DashLine))
        for i in (1, 2):
            y = half.top() + (half.height() / 3.0) * i
            painter.drawLine(int(half.left()), int(y), int(half.right()), int(y))
        for i in (1, 2):
            x = half.left() + (half.width() / 3.0) * i
            painter.drawLine(int(x), int(half.top()), int(x), int(half.bottom()))

        painter.setPen(QPen(QColor("#0F172A"), 1))
        for number, pos in self._positions.items():
            nx, ny = pos
            cx = half.left() + nx * half.width()
            cy = half.top() + ny * half.height()

            radius = int(self.MARKER_RADIUS)
            is_selected = self.selected_player == number
            color = QColor("#FACC15") if is_selected else QColor("#F8FAFC")
            painter.setBrush(color)
            painter.drawEllipse(
                int(cx - radius), int(cy - radius), radius * 2, radius * 2
            )
            painter.drawText(
                QRectF(cx - radius, cy - radius, radius * 2, radius * 2),
                Qt.AlignmentFlag.AlignCenter,
                str(number),
            )


class ReceptionPositionDialog(QDialog):
    def __init__(
        self,
        team_name: str,
        team_side: str,
        players: list[str],
        initial_positions: dict | None = None,
        lineup_positions: dict | None = None,
        parent=None,
    ):
        """Inizializza il dialogo di posizionamento ricezione."""
        super().__init__(parent)
        self.team_side = "away" if team_side == "away" else "home"
        self._lineup_positions = dict(lineup_positions or {})
        self.setWindowTitle(f"Posizionamento ricezione - {team_name}")
        self.setMinimumSize(680, 430)

        self.editor = ReceptionCourtEditor(team_side, self)
        self.editor.set_positions(initial_positions)

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        hint = QLabel(
            "Seleziona il giocatore e clicca/trascina sul campo per posizionare il pallino."
        )
        hint.setStyleSheet("font-size: 11px;")
        layout.addWidget(hint)

        select_row = QHBoxLayout()
        select_row.addWidget(QLabel("Giocatore:"))
        self.player_selector = QComboBox()
        for number in players:
            self.player_selector.addItem(str(number), str(number))
        self.player_selector.currentIndexChanged.connect(self._on_player_changed)
        select_row.addWidget(self.player_selector)

        self.btn_preset_rotation = QPushButton("Preset rotazione")
        self.btn_preset_rotation.clicked.connect(self._apply_rotation_preset)
        select_row.addWidget(self.btn_preset_rotation)

        self.btn_clear_positions = QPushButton("Reset posizioni")
        self.btn_clear_positions.clicked.connect(self.editor.clear_positions)
        select_row.addWidget(self.btn_clear_positions)
        select_row.addStretch()
        layout.addLayout(select_row)

        layout.addWidget(self.editor, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._on_player_changed(0)

    def _on_player_changed(self, _index: int):
        # Aggiorna il giocatore selezionato nell'editor
        # Aggiorna il giocatore selezionato nell'editor
        current = self.player_selector.currentData()
        self.editor.set_selected_player(str(current) if current is not None else None)

    def _apply_rotation_preset(self):
        # Applica il preset di rotazione per il posizionamento
        # Applica il preset di rotazione per il posizionamento
        base_home = {
            "P4": (0.74, 0.20),
            "P3": (0.74, 0.50),
            "P2": (0.74, 0.80),
            "P5": (0.26, 0.20),
            "P6": (0.26, 0.50),
            "P1": (0.26, 0.80),
        }

        preset = {}
        for pos_code, number in self._lineup_positions.items():
            if number is None:
                continue
            code = str(pos_code).strip().upper()
            if code not in base_home:
                continue

            x, y = base_home[code]
            if self.team_side == "away":
                x = 1.0 - x
            preset[str(number)] = (x, y)

        if preset:
            self.editor.set_positions(preset)

    def positions(self) -> dict[str, tuple[float, float]]:
        """Restituisce le posizioni inserite dall'utente."""
        return self.editor.positions()


class SubstitutionDialog(QDialog):
    """Dialog rapido di sostituzione: click su uscente, poi click su entrante."""

    OUT_STYLE = "border: 2px solid #F59E0B; font-weight: bold;"
    NORMAL_STYLE = ""

    def __init__(
        self,
        team_name: str,
        remaining_subs: int,
        on_court: list[tuple[str, str]],
        bench: list[tuple[str, str]],
        parent=None,
    ):
        """on_court e bench: liste di (numero, etichetta)."""
        super().__init__(parent)
        self.setWindowTitle(f"Sostituzione - {team_name}")
        self.setMinimumSize(520, 420)
        self._out_number: str | None = None
        self._bench_buttons: dict[str, QPushButton] = {}

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        title = QLabel(
            f"{team_name} — Sostituzioni rimanenti: {remaining_subs}\n"
            "1) Clicca il giocatore uscente  2) Clicca il giocatore entrante"
        )
        title.setStyleSheet("font-size: 12px; font-weight: bold;")
        layout.addWidget(title)

        layout.addWidget(QLabel("In campo:"))
        court_grid = QGridLayout()
        court_grid.setSpacing(8)
        self._court_buttons: dict[str, QPushButton] = {}
        for idx, (number, label) in enumerate(on_court):
            btn = QPushButton(f"#{number}\n{label}")
            btn.setMinimumHeight(56)
            btn.setMinimumWidth(72)
            btn.clicked.connect(lambda _=False, n=number: self._select_out(n))
            self._court_buttons[number] = btn
            court_grid.addWidget(btn, idx // 3, idx % 3)
        layout.addLayout(court_grid)

        layout.addWidget(QLabel("Panchina:"))
        bench_grid = QGridLayout()
        bench_grid.setSpacing(8)
        for idx, (number, label) in enumerate(bench):
            btn = QPushButton(f"#{number}\n{label}")
            btn.setMinimumHeight(56)
            btn.setMinimumWidth(72)
            btn.setEnabled(False)
            btn.clicked.connect(lambda _=False, n=number: self._select_in(n))
            self._bench_buttons[number] = btn
            bench_grid.addWidget(btn, idx // 3, idx % 3)
        layout.addLayout(bench_grid)

        self._hint_label = QLabel("Seleziona prima il giocatore uscente.")
        self._hint_label.setStyleSheet("font-size: 11px; color: #94A3B8;")
        layout.addWidget(self._hint_label)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _select_out(self, number: str):
        # Seleziona il giocatore uscente e abilita la panchina
        self._out_number = number
        for num, btn in self._court_buttons.items():
            btn.setStyleSheet(self.OUT_STYLE if num == number else self.NORMAL_STYLE)
        for btn in self._bench_buttons.values():
            btn.setEnabled(True)
        self._hint_label.setText(
            f"Uscente: #{number}. Ora clicca il giocatore entrante."
        )

    def _select_in(self, number: str):
        # Completa la sostituzione con il giocatore entrante scelto
        if self._out_number is None or number == self._out_number:
            return
        self._in_number = number
        self.accept()

    def result_pair(self) -> tuple[str, str] | None:
        # Ritorna (numero uscente, numero entrante) se confermato
        out = self._out_number
        inn = getattr(self, "_in_number", None)
        if out is None or inn is None:
            return None
        return out, inn


class LineupSetupDialog(QDialog):
    """Imposta titolari (P1..P6) e libero per entrambe le squadre."""

    POSITION_CODES = ("P1", "P2", "P3", "P4", "P5", "P6")

    def __init__(
        self,
        home_name: str,
        away_name: str,
        home_players: list[dict],
        away_players: list[dict],
        home_lineup: dict,
        away_lineup: dict,
        home_libero=None,
        away_libero=None,
        parent=None,
    ):
        """players: liste di {number, name, is_libero}; lineup: {"P1": "12", ...}."""
        super().__init__(parent)
        self.setWindowTitle("Formazioni titolari")
        self.setMinimumSize(620, 420)
        self._side_names = {"home": home_name, "away": away_name}
        self._initial_lineups = {
            "home": dict(home_lineup or {}),
            "away": dict(away_lineup or {}),
        }
        self._initial_liberos = {"home": home_libero, "away": away_libero}
        self._position_combos: dict[str, dict[str, QComboBox]] = {
            "home": {},
            "away": {},
        }
        self._libero_combos: dict[str, QComboBox] = {}

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        sides_row = QHBoxLayout()
        sides_row.addWidget(
            self._build_side_group("home", home_players), 1
        )
        sides_row.addWidget(
            self._build_side_group("away", away_players), 1
        )
        layout.addLayout(sides_row)

        hint = QLabel(
            "Seleziona i titolari P1..P6 e il libero. "
            "'(vuoto)' lascia il posto scoperto; squadre senza roster restano vuote."
        )
        hint.setStyleSheet("font-size: 11px; color: #94A3B8;")
        layout.addWidget(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _build_side_group(self, side: str, players: list[dict]) -> QGroupBox:
        group = QGroupBox(
            self._side_names.get(side, "Casa" if side == "home" else "Ospiti")
        )
        form = QFormLayout(group)
        form.setSpacing(6)
        if not players:
            info = QLabel("Nessuna giocatrice in roster")
            info.setEnabled(False)
            form.addRow(info)
            return group

        initial_lineup = self._initial_lineups.get(side, {})
        for pos_code in self.POSITION_CODES:
            combo = QComboBox()
            combo.addItem("(vuoto)", None)
            for player in players:
                number = str(player["number"])
                label = f"#{number} {(player.get('name') or '').strip()}".strip()
                combo.addItem(label, number)
            self._select_combo_by_data(
                combo, normalize_lineup_number(initial_lineup.get(pos_code))
            )
            self._position_combos[side][pos_code] = combo
            form.addRow(pos_code, combo)

        libero_combo = QComboBox()
        libero_combo.addItem("(nessuno)", None)
        liberos = [p for p in players if p.get("is_libero")]
        for player in (liberos or players):
            number = str(player["number"])
            label = f"#{number} {(player.get('name') or '').strip()}".strip()
            libero_combo.addItem(label, number)
        self._select_combo_by_data(
            libero_combo, normalize_lineup_number(self._initial_liberos.get(side))
        )
        self._libero_combos[side] = libero_combo
        form.addRow("Libero", libero_combo)
        return group

    @staticmethod
    def _select_combo_by_data(combo: QComboBox, value: str | None):
        if value is None:
            return
        index = combo.findData(value)
        if index < 0:
            try:
                index = combo.findData(str(int(str(value).strip())))
            except Exception:
                index = -1
        if index >= 0:
            combo.setCurrentIndex(index)

    def _side_lineup(self, side: str) -> dict[str, str]:
        lineup: dict[str, str] = {}
        for pos_code, combo in self._position_combos.get(side, {}).items():
            value = combo.currentData()
            if value:
                lineup[pos_code] = str(value)
        return lineup

    def _side_libero(self, side: str) -> str | None:
        combo = self._libero_combos.get(side)
        if combo is None:
            return None
        value = combo.currentData()
        return str(value) if value else None

    def home_lineup(self) -> dict[str, str]:
        return self._side_lineup("home")

    def away_lineup(self) -> dict[str, str]:
        return self._side_lineup("away")

    def home_libero(self) -> str | None:
        return self._side_libero("home")

    def away_libero(self) -> str | None:
        return self._side_libero("away")

    def accept(self):
        # Rifiuta duplicati nella stessa squadra (squadre diverse possono condividere i numeri)
        for side in ("home", "away"):
            numbers = list(self._side_lineup(side).values())
            if len(numbers) != len(set(numbers)):
                QMessageBox.warning(
                    self,
                    "Formazioni",
                    f"Numeri duplicati nella formazione di "
                    f"{self._side_names.get(side, side)}.",
                )
                return
        super().accept()


class _TeamRosterDialog(QDialog):
    """Gestione rosa squadra dal wizard: lista giocatori + aggiunta rapida."""

    def __init__(self, db_manager, team_id: int, parent=None):
        super().__init__(parent)
        self.db = db_manager
        self.team_id = int(team_id)
        self.setWindowTitle("Rosa squadra")
        self.setMinimumSize(520, 460)
        self._dirty = False

        v = QVBoxLayout(self)
        self.roster_list = QListWidget()
        v.addWidget(QLabel("Giocatori:"))
        v.addWidget(self.roster_list, 1)

        add_box = QGroupBox("Aggiungi giocatore")
        form = QFormLayout(add_box)
        self.num_edit = QLineEdit()
        self.num_edit.setPlaceholderText("Numero maglia")
        self.first_edit = QLineEdit()
        self.first_edit.setPlaceholderText("Nome")
        self.last_edit = QLineEdit()
        self.last_edit.setPlaceholderText("Cognome")
        self.role_edit = QLineEdit()
        self.role_edit.setPlaceholderText("Ruolo (es. Opposto)")
        self.chk_libero = QCheckBox("Libero")
        form.addRow("Numero:", self.num_edit)
        form.addRow("Nome:", self.first_edit)
        form.addRow("Cognome:", self.last_edit)
        form.addRow("Ruolo:", self.role_edit)
        form.addRow("", self.chk_libero)
        btn_add = QPushButton("Aggiungi alla rosa")
        btn_add.clicked.connect(self._on_add_player)
        form.addRow(btn_add)
        v.addWidget(add_box)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)

        self._reload()

    def _reload(self):
        self.roster_list.clear()
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import Player, Team

                team = session.query(Team).filter_by(id=self.team_id).first()
                if team:
                    self.setWindowTitle(f"Rosa — {team.name}")
                players = (
                    session.query(Player)
                    .filter_by(team_id=self.team_id)
                    .order_by(Player.number.asc())
                    .all()
                )
                for p in players:
                    libero = " (L)" if p.is_libero else ""
                    self.roster_list.addItem(
                        f"#{int(p.number or 0)} {p.last_name or ''} "
                        f"{p.first_name or ''}{libero}".strip()
                    )
        except Exception:
            logger.exception("Roster dialog: errore caricamento")

    def _on_add_player(self):
        num_text = self.num_edit.text().strip()
        try:
            number = int(num_text)
        except ValueError:
            QMessageBox.warning(self, "Rosa", "Numero maglia non valido.")
            return
        if number < 0 or number > 99:
            QMessageBox.warning(self, "Rosa", "Il numero deve essere tra 0 e 99.")
            return
        if not self.last_edit.text().strip() and not self.first_edit.text().strip():
            QMessageBox.warning(
                self, "Rosa", "Inserisci almeno nome o cognome."
            )
            return

        add_fn = getattr(self.parent(), "add_player_to_squad", None)
        added = False
        if callable(add_fn):
            added = bool(
                add_fn(
                    self._side_from_team(),
                    number,
                    self.first_edit.text(),
                    self.last_edit.text(),
                    self.role_edit.text(),
                    self.chk_libero.isChecked(),
                )
            )
        if not added:
            QMessageBox.warning(
                self,
                "Rosa",
                "Numero già presente nella rosa o squadra non valida.",
            )
            return
        self._dirty = True
        self._reload()
        self.num_edit.clear()
        self.first_edit.clear()
        self.last_edit.clear()
        self.role_edit.clear()
        self.chk_libero.setChecked(False)

    def _side_from_team(self) -> str:
        # Risolve il lato (home/away) della squadra gestita dal dialog
        wizard = self.parent()
        for side, team_id in (
            ("home", getattr(wizard, "_team_ids", {}).get("home")),
            ("away", getattr(wizard, "_team_ids", {}).get("away")),
        ):
            if team_id is not None and int(team_id) == self.team_id:
                return side
        return "home"


class ScoutWizardDialog(QDialog):
    """Wizard setup scouting: incontro -> formazioni -> video -> rotazione."""

    new_match_requested = pyqtSignal()

    def __init__(self, db_manager, parent=None):
        super().__init__(parent)
        self.db = db_manager
        self.setWindowTitle("Setup Scouting Live")
        self.setMinimumSize(760, 540)
        self._match_id: int | None = None
        self._match_label = ""
        self._team_ids: dict[str, int | None] = {"home": None, "away": None}
        self._team_names: dict[str, str] = {"home": "Casa", "away": "Ospiti"}
        self._rosters: dict[str, list[dict]] = {"home": [], "away": []}

        outer = QVBoxLayout(self)
        self._stack = QStackedWidget()
        outer.addWidget(self._stack, 1)
        self._stack.addWidget(self._build_match_page())
        self._stack.addWidget(self._build_formations_page())
        self._stack.addWidget(self._build_video_page())
        self._stack.addWidget(self._build_rotation_page())

        nav = QHBoxLayout()
        nav.addStretch()
        self.btn_back = QPushButton("← Indietro")
        self.btn_back.clicked.connect(self._go_back)
        self.btn_next = QPushButton("Avanti →")
        self.btn_next.clicked.connect(self._go_next)
        self.btn_cancel = QPushButton("Annulla")
        self.btn_cancel.clicked.connect(self.reject)
        nav.addWidget(self.btn_back)
        nav.addWidget(self.btn_next)
        nav.addWidget(self.btn_cancel)
        outer.addLayout(nav)

        self._update_nav()
        self._load_matches()

    # ---- Page 1: match ----
    def _build_match_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(QLabel("<b>1) Seleziona l'incontro</b>"))
        self.match_list = QListWidget()
        self.match_list.itemSelectionChanged.connect(self._on_match_picked)
        v.addWidget(self.match_list, 1)
        row = QHBoxLayout()
        btn_refresh = QPushButton("Aggiorna")
        btn_refresh.clicked.connect(self._load_matches)
        row.addWidget(btn_refresh)
        row.addStretch()
        btn_new = QPushButton("Nuovo incontro…")
        btn_new.clicked.connect(self._on_new_match)
        row.addWidget(btn_new)
        v.addLayout(row)
        return page

    def _on_new_match(self):
        """Crea un nuovo incontro senza uscire dal wizard."""
        try:
            from volleyball_scout.ui.new_match_dialog import NewMatchDialog
        except Exception:
            logger.exception("Wizard: NewMatchDialog non disponibile")
            QMessageBox.warning(
                self,
                "Nuovo incontro",
                "Componente Nuovo incontro non disponibile.",
            )
            return
        dialog = NewMatchDialog(self.db, self)
        dialog.match_created.connect(self._on_wizard_match_created)
        dialog.exec()

    def open_on_formations(self, match_id: int) -> bool:
        """Preselect an existing match and open the wizard on the formations page."""
        self._load_matches()
        for i in range(self.match_list.count()):
            item = self.match_list.item(i)
            if item and int(item.data(Qt.ItemDataRole.UserRole)) == int(match_id):
                self.match_list.setCurrentItem(item)  # triggers _on_match_picked -> rosters
                break
        else:
            return False
        self._stack.setCurrentIndex(1)
        self._update_nav()
        return True

    def _on_wizard_match_created(self, match_id: int):
        """Seleziona il nuovo incontro e passa direttamente alle formazioni."""
        if not self.open_on_formations(match_id):
            # Item missing from the refreshed list: keep a previously selected match.
            if self._match_id is not None:
                self._stack.setCurrentIndex(1)
                self._update_nav()

    def _load_matches(self):
        self.match_list.clear()
        if self.db is None:
            return
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import Match, Team

                rows = (
                    session.query(Match)
                    .order_by(Match.date.desc())
                    .limit(100)
                    .all()
                )
                for m in rows:
                    home = m.home_team.name if m.home_team else "Casa"
                    away = m.away_team.name if m.away_team else "Ospiti"
                    date_str = m.date.strftime("%d/%m/%Y") if m.date else ""
                    comp = m.competition or ""
                    label = f"{home} vs {away} — {date_str} {comp}".strip()
                    item = QListWidgetItem(label)
                    item.setData(Qt.ItemDataRole.UserRole, int(m.id))
                    self.match_list.addItem(item)
        except Exception:
            logger.exception("Wizard: errore caricamento incontri")

    def _on_match_picked(self):
        items = self.match_list.selectedItems()
        if not items:
            self._match_id = None
            return
        self._match_id = int(items[0].data(Qt.ItemDataRole.UserRole))
        self._match_label = items[0].text()
        self._load_rosters()
        self._update_nav()

    def _load_rosters(self):
        # Carica i roster delle due squadre dal match selezionato
        self._rosters = {"home": [], "away": []}
        if self.db is None or self._match_id is None:
            return
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import Match, MatchPlayer, Player

                match = session.query(Match).filter_by(id=self._match_id).first()
                if match is None:
                    return
                self._team_ids = {
                    "home": match.home_team_id,
                    "away": match.away_team_id,
                }
                self._team_names = {
                    "home": match.home_team.name if match.home_team else "Casa",
                    "away": match.away_team.name if match.away_team else "Ospiti",
                }
                rows = (
                    session.query(MatchPlayer)
                    .filter_by(match_id=self._match_id)
                    .order_by(MatchPlayer.number.asc())
                    .all()
                )
                if rows:
                    for r in rows:
                        player = (
                            session.query(Player).filter_by(id=r.player_id).first()
                            if r.player_id
                            else None
                        )
                        name = (
                            f"{player.last_name} {player.first_name or ''}".strip()
                            if player
                            else ""
                        )
                        self._rosters[
                            "home" if r.team_id == match.home_team_id else "away"
                        ].append(
                            {
                                "player_id": r.player_id,
                                "number": int(r.number or 0),
                                "name": name,
                                "first_name": (player.first_name or "") if player else "",
                                "role": (player.role or "") if player else "",
                                "is_libero": bool(r.is_libero),
                                "is_starter": bool(r.is_starter),
                            }
                        )
                else:
                    # Nuovo incontro senza roster: usa la rosa delle squadre
                    num_default_starters = {"home": 0, "away": 0}
                    for side_key, team_id in (
                        ("home", match.home_team_id),
                        ("away", match.away_team_id),
                    ):
                        if team_id is None:
                            continue
                        squad = (
                            session.query(Player)
                            .filter_by(team_id=team_id)
                            .order_by(Player.number.asc())
                            .all()
                        )
                        for p in squad:
                            num = int(p.number or 0)
                            self._rosters[side_key].append(
                                {
                                    "player_id": int(p.id),
                                    "number": num,
                                    "name": f"{p.last_name} {p.first_name or ''}".strip(),
                                    "first_name": p.first_name or "",
                                    "role": p.role or "",
                                    "is_libero": bool(p.is_libero),
                                    "is_starter": (num_default_starters[side_key] < 6),
                                }
                            )
                            if not p.is_libero:
                                num_default_starters[side_key] += 1
        except Exception:
            logger.exception("Wizard: errore caricamento roster")
        self._fill_formation_combos()

    def _fill_formation_combos(self):
        # Popola le combo formazioni: titolari se esistono, altrimenti auto-assegnazione
        for side in ("home", "away"):
            roster = self._rosters[side]
            entries = [f"#{p['number']} {p['name']}".strip() for p in roster]
            starters = [p for p in roster if p["is_starter"]]
            start_nums = [p for p in starters if not p["is_libero"]][:6]
            liberos = [p for p in roster if p["is_libero"]]
            for idx, combo in enumerate(self._team_combos[side]):
                combo.blockSignals(True)
                combo.clear()
                for p in roster:
                    combo.addItem(
                        f"#{p['number']} {p['name']}".strip(),
                        int(p["number"]),
                    )
                chosen = None
                if idx < len(start_nums):
                    chosen = start_nums[idx]["number"]
                combo.setCurrentIndex(
                    max(0, combo.findData(chosen)) if chosen is not None else -1
                )
                combo.blockSignals(False)
            libero_combo = self._libero_combos[side]
            libero_combo.blockSignals(True)
            libero_combo.clear()
            libero_combo.addItem("—", None)
            for p in roster:
                libero_combo.addItem(
                    f"#{p['number']} {p['name']}".strip(), int(p["number"])
                )
            if liberos:
                libero_combo.setCurrentIndex(
                    max(0, libero_combo.findData(int(liberos[0]["number"])))
                )
            libero_combo.blockSignals(False)
        self._update_rotation_preview()
        self._push_formations_to_visual()

    def _manage_roster(self, side: str):
        """Apre la gestione rosa: aggiunta giocatori on-the-fly."""
        team_id = self._team_ids.get(side)
        if self.db is None or team_id is None:
            QMessageBox.information(
                self,
                "Rosa",
                "Seleziona prima un incontro.",
            )
            return
        dialog = _TeamRosterDialog(self.db, team_id, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._load_rosters()
            self._update_rotation_preview()

    def add_player_to_squad(
        self, side: str, number: int, first_name: str, last_name: str,
        role: str = "", is_libero: bool = False,
    ) -> bool:
        """Aggiunge un giocatore alla rosa della squadra (usato da _TeamRosterDialog)."""
        team_id = self._team_ids.get(side)
        if self.db is None or team_id is None:
            return False
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import Player

                exists = (
                    session.query(Player)
                    .filter_by(team_id=team_id, number=int(number))
                    .first()
                )
                if exists is not None:
                    return False
                session.add(
                    Player(
                        team_id=team_id,
                        number=int(number),
                        first_name=first_name.strip() or None,
                        last_name=last_name.strip() or None,
                        role=role.strip() or None,
                        is_libero=bool(is_libero),
                    )
                )
            return True
        except Exception:
            logger.exception("Wizard: errore aggiunta giocatore")
            return False

    # ---- Page 2: formations ----
    def _build_formations_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(QLabel("<b>2) Formazioni iniziali</b>"))

        mode_row = QHBoxLayout()
        self._formation_mode_btn = QPushButton("Passa a modalità testuale")
        self._formation_mode_btn.clicked.connect(self._toggle_formation_mode)
        mode_row.addWidget(self._formation_mode_btn)
        mode_row.addStretch()
        v.addLayout(mode_row)

        h = QHBoxLayout()
        self._team_combos: dict[str, list[QComboBox]] = {"home": [], "away": []}
        self._libero_combos: dict[str, QComboBox] = {}
        self._visual_editors: dict[str, VisualFormationEditor] = {}
        self._formation_stacks: dict[str, QStackedWidget] = {}
        for side, title in (("home", "Casa"), ("away", "Ospiti")):
            stack = QStackedWidget()
            editor = VisualFormationEditor(
                side, self._team_names.get(side, title)
            )
            editor.changed.connect(
                lambda _checked=False, s=side: self._on_visual_changed(s)
            )
            self._visual_editors[side] = editor
            stack.addWidget(editor)

            box = QGroupBox(title)
            form = QFormLayout(box)
            for i in range(6):
                combo = QComboBox()
                self._team_combos[side].append(combo)
                form.addRow(f"P{i + 1}", combo)
            libero = QComboBox()
            self._libero_combos[side] = libero
            form.addRow("Libero", libero)
            stack.addWidget(box)
            self._formation_stacks[side] = stack
            h.addWidget(stack, 1)
        v.addLayout(h, 1)

        hint = QLabel(
            "Modalità visuale: trascina i giocatori sul campo e sul posto "
            "\"Libero\"; usa il pulsante \"Passa a modalità testuale\" per i menu "
            "a tendina. I titolari vengono preimpostati dal roster; modifica con "
            "i menu a tendina. Se la rosa è vuota, aggiungi i giocatori con i "
            "pulsanti 'Rosa Casa…' / 'Rosa Ospiti…'."
        )
        hint.setWordWrap(True)
        v.addWidget(hint)

        roster_row = QHBoxLayout()
        roster_row.addStretch()
        btn_roster_home = QPushButton("Rosa Casa…")
        btn_roster_home.clicked.connect(
            lambda _checked=False: self._manage_roster("home")
        )
        btn_roster_away = QPushButton("Rosa Ospiti…")
        btn_roster_away.clicked.connect(
            lambda _checked=False: self._manage_roster("away")
        )
        roster_row.addWidget(btn_roster_home)
        roster_row.addWidget(btn_roster_away)
        v.addLayout(roster_row)
        return page

    def _toggle_formation_mode(self):
        # Switch every side between the visual editor (index 0) and the
        # textual combos (index 1); combos stay the source of truth.
        going_visual = self._formation_stacks["home"].currentIndex() != 0
        if going_visual:
            self._push_formations_to_visual()
        for stack in self._formation_stacks.values():
            stack.setCurrentIndex(0 if going_visual else 1)
        self._formation_mode_btn.setText(
            "Passa a modalità testuale" if going_visual
            else "Passa a modalità visuale"
        )

    def _on_visual_changed(self, side: str):
        # Mirror the visual editor state into the combos, then re-validate.
        editor = self._visual_editors[side]
        lineup, libero = editor.state()
        for idx, combo in enumerate(self._team_combos[side]):
            num = lineup.get(f"P{idx + 1}")
            combo.blockSignals(True)
            combo.setCurrentIndex(
                max(0, combo.findData(num)) if num is not None else -1
            )
            combo.blockSignals(False)
        libero_combo = self._libero_combos[side]
        libero_combo.blockSignals(True)
        if libero is None:
            libero_combo.setCurrentIndex(max(0, libero_combo.findData(None)))
        else:
            libero_combo.setCurrentIndex(max(0, libero_combo.findData(libero)))
        libero_combo.blockSignals(False)
        self._update_nav()

    def _push_formations_to_visual(self):
        # Re-seed the visual editors from roster + combos (source of truth).
        if not getattr(self, "_visual_editors", None):
            return
        for side in ("home", "away"):
            editor = self._visual_editors[side]
            editor.set_roster(self._rosters.get(side, []))
            editor.set_state(
                self._current_lineup(side),
                self._libero_combos[side].currentData(),
            )

    # ---- Page 3: video ----
    def _build_video_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(QLabel("<b>3) Sorgente video</b>"))
        self.radio_no_video = QRadioButton("Nessun video")
        self.radio_file = QRadioButton("Video salvato")
        self.radio_webcam = QRadioButton("Webcam locale")
        self.radio_ip = QRadioButton("Stream IP")
        self.radio_no_video.setChecked(True)
        for r in (
            self.radio_no_video,
            self.radio_file,
            self.radio_webcam,
            self.radio_ip,
        ):
            v.addWidget(r)
        path_row = QHBoxLayout()
        self.video_path_edit = QLineEdit()
        self.video_path_edit.setEnabled(False)
        btn_browse = QPushButton("Sfoglia…")
        btn_browse.clicked.connect(self._browse_video)
        path_row.addWidget(QLabel("File:"), 0)
        path_row.addWidget(self.video_path_edit, 1)
        path_row.addWidget(btn_browse)
        v.addLayout(path_row)
        url_row = QHBoxLayout()
        self.stream_url_edit = QLineEdit()
        self.stream_url_edit.setEnabled(False)
        url_row.addWidget(QLabel("URL:"), 0)
        url_row.addWidget(self.stream_url_edit, 1)
        v.addLayout(url_row)
        self.radio_file.toggled.connect(
            lambda on: self.video_path_edit.setEnabled(on)
        )
        self.radio_ip.toggled.connect(
            lambda on: self.stream_url_edit.setEnabled(on)
        )
        v.addStretch()
        return page

    def _browse_video(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Seleziona video", "", "Video (*.mp4 *.avi *.mkv *.mov *.m4v *.webm)"
        )
        if path:
            self.video_path_edit.setText(path)
            self.radio_file.setChecked(True)

    # ---- Page 4: rotation ----
    def _build_rotation_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(QLabel("<b>4) Rotazione del set e squadra al servizio</b>"))
        serve_row = QHBoxLayout()
        serve_row.addWidget(QLabel("Servono:"))
        self.radio_serve_home = QRadioButton(self._team_names.get("home", "Casa"))
        self.radio_serve_away = QRadioButton(self._team_names.get("away", "Ospiti"))
        self.radio_serve_home.setChecked(True)
        serve_row.addWidget(self.radio_serve_home)
        serve_row.addWidget(self.radio_serve_away)
        serve_row.addStretch()
        v.addLayout(serve_row)
        rot_row = QHBoxLayout()
        rot_row.addWidget(QLabel("Rotazione:"))
        self.rotation_combo = QComboBox()
        for n in range(1, 7):
            self.rotation_combo.addItem(str(n), n)
        rot_row.addWidget(self.rotation_combo)
        self.chk_skip_rotation = QCheckBox("Salta (usa rotazione 1)")
        self.chk_skip_rotation.toggled.connect(self.rotation_combo.setDisabled)
        rot_row.addWidget(self.chk_skip_rotation)
        rot_row.addStretch()
        v.addLayout(rot_row)
        self.rotation_preview = QLabel("")
        self.rotation_preview.setWordWrap(True)
        v.addWidget(self.rotation_preview)
        v.addStretch()
        self.rotation_combo.currentIndexChanged.connect(
            lambda _idx: self._update_rotation_preview()
        )
        self.radio_serve_home.toggled.connect(
            lambda _on: self._update_rotation_preview()
        )
        return page

    def _current_lineup(self, side: str) -> dict[str, int]:
        # Legge la lineup dalle combo della pagina formazioni
        lineup = {}
        for idx, combo in enumerate(self._team_combos[side]):
            num = combo.currentData()
            lineup[f"P{idx + 1}"] = int(num) if num is not None else None
        return lineup

    def _update_rotation_preview(self):
        # Anteprima: chi serve e disposizione dopo la rotazione scelta
        if self._match_id is None:
            self.rotation_preview.setText("")
            return
        side = "home" if self.radio_serve_home.isChecked() else "away"
        lineup = self._current_lineup(side)
        rot = 1 if self.chk_skip_rotation.isChecked() else int(
            self.rotation_combo.currentData() or 1
        )
        rotated = dict(lineup)
        for _ in range(max(0, rot - 1)):
            rotated = rotate_lineup_clockwise(rotated)
        preview = "  ".join(
            f"P{i}:{rotated.get(f'P{i}', '?')}" for i in range(1, 7)
        )
        server = rotated.get("P1", "?")
        self.rotation_preview.setText(
            f"<b>{self._team_names[side]}</b> — Rotazione {rot}<br>"
            f"{preview}<br>Serve: <b>#{server}</b>"
        )

    # ---- Navigation ----
    def _go_back(self):
        idx = self._stack.currentIndex()
        if idx > 0:
            self._stack.setCurrentIndex(idx - 1)
        self._update_nav()

    def _go_next(self):
        idx = self._stack.currentIndex()
        if idx == 3:
            self.accept()
            return
        self._stack.setCurrentIndex(idx + 1)
        self._update_nav()

    def _update_nav(self):
        idx = self._stack.currentIndex()
        self.btn_back.setVisible(idx > 0)
        self.btn_next.setText("Fine ✓" if idx == 3 else "Avanti →")
        self.btn_next.setEnabled(
            (idx != 0 or self._match_id is not None)
            and (idx != 1 or self._formations_valid())
        )

    def _formations_valid(self) -> bool:
        for side in ("home", "away"):
            lineup = self._current_lineup(side)
            if any(v is None for v in lineup.values()):
                return False
        return True

    # ---- Payload ----
    def build_payload(self) -> dict:
        """Costruisce il payload compatibile con load_match_context."""
        if self._match_id is None:
            return {}
        serving_side = "home" if self.radio_serve_home.isChecked() else "away"
        rot = 1 if self.chk_skip_rotation.isChecked() else int(
            self.rotation_combo.currentData() or 1
        )
        lineups = {
            "home": self._current_lineup("home"),
            "away": self._current_lineup("away"),
        }
        rotated = dict(lineups[serving_side])
        for _ in range(max(0, rot - 1)):
            rotated = rotate_lineup_clockwise(rotated)
        lineups[serving_side] = rotated
        liberos = {
            side: (
                int(self._libero_combos[side].currentData())
                if self._libero_combos[side].currentData() is not None
                else None
            )
            for side in ("home", "away")
        }
        teams = {}
        for side in ("home", "away"):
            number_map = {}
            for p in self._rosters[side]:
                if p["number"] is None or p["player_id"] is None:
                    continue
                num = str(int(p["number"]))
                number_map[num] = int(p["player_id"])
                number_map[num.zfill(2)] = int(p["player_id"])
            teams[side] = {
                "id": self._team_ids[side],
                "name": self._team_names[side],
                "lineup": lineups[side],
                "libero": liberos[side],
                "number_to_player_id": number_map,
            }
        video_path = None
        video_type = "none"
        if self.radio_file.isChecked():
            video_path = self.video_path_edit.text().strip() or None
            video_type = "file"
        elif self.radio_ip.isChecked():
            video_path = self.stream_url_edit.text().strip() or None
            video_type = "ip"
        elif self.radio_webcam.isChecked():
            video_type = "webcam"
        return {
            "match_id": int(self._match_id),
            "set_number": 1,
            "score_home": 0,
            "score_away": 0,
            "status": "in_progress",
            "video_path": video_path,
            "video_type": video_type,
            "video_source": video_path,
            "video_offset_seconds": 0.0,
            "home_team": teams["home"],
            "away_team": teams["away"],
            "initial_serving_side": serving_side,
            "initial_rotation": rot,
        }


class ScoutPanel(QWidget):
    """Schermata Scouting Live con doppio campo allineato."""

    set_finished = pyqtSignal(dict)
    back_requested = pyqtSignal()
    wizard_video_requested = pyqtSignal(str, str)  # (video_type, video_source)

    SKILL_CODES = {
        "Battuta": "S",
        "Ricezione": "R",
        "Alzata": "E",
        "Attacco": "A",
        "Muro": "B",
        "Difesa": "D",
    }

    CODE_SHORTCUTS = [
        ("Battuta", "SQ"),
        ("Ricezione", "RQ"),
        ("Alzata", "SE"),
        ("Attacco", "AH"),
        ("Muro", "BH"),
        ("Difesa", "DH"),
        ("Ace", "SQ#"),
        ("Err. Servizio", "SQ="),
        ("Punto", "#"),
        ("Errore", "="),
    ]

    KEYPAD_SKILL_TOKENS = ["SQ", "RQ", "SE", "AH", "BH", "DH", "FU"]
    KEYPAD_EVAL_TOKENS = ["#", "+", "!", "-", "=", "/"]
    KEYPAD_DIGIT_ROWS = [("7", "8", "9"), ("4", "5", "6"), ("1", "2", "3"), ("0",)]
    KEYPAD_MACRO_PRESETS = [
        ("Ace", "SQ#"),
        ("Err. Battuta", "SQ="),
        ("Pipe Punto", "AH#P"),
    ]
    SHORTCUTS_SETTINGS_ORG = "VolleyballScout"
    SHORTCUTS_SETTINGS_APP = "ScoutPanel"
    SHORTCUTS_SETTINGS_KEY = "code_shortcuts"
    KEYPAD_SIZE_SETTINGS_KEY = "code_keypad_size"
    KEYBOARD_MODE_SETTINGS_KEY = "keyboard_only_mode"
    HOTKEY_MAP_SETTINGS_KEY = "keyboard_hotkey_map"
    POINT_OUTCOME_MAP_SETTINGS_KEY = "point_outcome_map"
    POINT_OUTCOME_SCOPE_SETTINGS_KEY = "point_outcome_scope"
    POINT_OUTCOME_MAP_MATCH_PREFIX = "point_outcome_map_match_"
    POINT_OUTCOME_MAP_SET_PREFIX = "point_outcome_map_set_"
    TIMER_SYNC_WITH_VIDEO_SETTINGS_KEY = "timer_sync_with_video"
    DEFAULT_ATTACK_EVAL_SETTINGS_KEY = "default_attack_eval"
    VIDEO_SCREEN_INDEX_SETTINGS_KEY = "video_screen_index"
    VIDEO_MEMORY_SETTINGS_PREFIX = "video_resume_seconds_match_"
    RECEPTION_MEMORY_SETTINGS_PREFIX = "rx_manual_match_"
    RX_FORMATION_CONFIG_KEY = "rx_formation_config"
    RX_FORMATION_TEAM_PREFIX = "rx_formation_team_"
    HOTKEY_DEFAULTS = {
        "macro_1": "F1",
        "macro_2": "F2",
        "macro_3": "F3",
        "team_a": "F7",
        "team_b": "F8",
        "clear_code": "F9",
        "submit_code": "F10",
    }

    DATA_VOLLEY_SKILL_ALIASES = {
        "SQ": "S", "SH": "S", "SM": "S", "SF": "S", "S": "S", "V": "S",
        "RQ": "R", "R": "R",
        "SE": "E", "EH": "E", "EU": "E", "EQ": "E", "EO": "E", "EM": "E", "EP": "E", "E": "E",
        "AH": "A", "AU": "A", "AM": "A", "AQ": "A", "AO": "A", "TT": "A", "A": "A",
        "BH": "B", "BM": "B", "BO": "B", "BD": "B", "B": "B",
        "DH": "D", "D": "D",
        "FU": "F", "FH": "F", "F": "F",
    }

    DATA_VOLLEY_EVALUATIONS = {"#", "+", "!", "-", "=", "/", "*"}

    HISTORY_KIND_POINT = "PT"
    HISTORY_KIND_SKILL = "SK"
    HISTORY_KIND_SYSTEM = "SY"

    def __init__(self, db_manager=None, parent=None):
        """Inizializza il pannello di scouting live."""
        super().__init__(parent)
        self.db = db_manager
        self.formation_manager = FormationManager(db_manager)
        self.current_context = {}
        self.serving_side = "home"
        self.rally_history = []
        self.current_set_id = None
        self.event_counter = 0
        self._history_target_index = None

        self.elapsed_seconds = 0
        self.elapsed_seconds_exact = 0.0
        self.timer_running = False
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._on_timer_tick)

        self.skill_buttons = []
        self.code_shortcut_buttons = []
        self.code_keypad_buttons = []
        self.code_shortcuts = self._load_shortcuts_config()
        self.keypad_size_mode = self._load_keypad_size_mode()
        self.keyboard_only_mode = self._load_keyboard_mode_enabled()
        self.hotkey_map = self._load_hotkey_map()
        self.point_outcome_scope = self._load_point_outcome_scope()
        self.point_outcome_map = self._load_point_outcome_map()
        self.default_attack_eval = self._load_default_attack_eval()
        self.sync_timer_with_video = self._load_timer_sync_with_video()
        self.preferred_video_screen_index = self._load_video_screen_index()
        self.history_records = []
        self.timeouts_used = {"home": 0, "away": 0}
        self.subs_used = {"home": 0, "away": 0}
        self.challenges_used = {"home": 0, "away": 0}
        self._compilation_worker = None
        self._compilation_progress = None
        QApplication.instance().aboutToQuit.connect(self._stop_compilation_worker)

        # Sync video -> timestamp evento
        self.video_source_info = {}
        self.video_timestamp_seconds = None
        self.video_widget = None
        self.video_detached_window: QDialog | None = None
        self._is_docking_video = False
        self.video_is_live = False
        self.video_paused = False
        self.timer_was_running_before_video_pause = False
        self._resume_video_seconds: float | None = None
        self._last_saved_video_second: int | None = None

        self.history_timestamp_role = int(Qt.ItemDataRole.UserRole) + 1
        self.active_history_event_id: int | None = None

        self.initial_service_selected = False

        self._serve_mode_active = False
        self._click_scout: dict | None = None
        self._serve_flow_engaged = False
        self._tactical_view_active = False
        self._reception_active = False
        self._serve_zone_start = None
        self._serve_zone_start_side = None
        self._serve_zone_end = None
        self._serve_zone_end_side = None
        self._serve_start_overlay_pos = None
        self._serve_start_user_set = False
        self._serve_receiver = None

        self._serve_clock_remaining = 0.0
        self._serve_clock_expired = False
        self.serve_clock = QTimer(self)
        self.serve_clock.setInterval(100)
        self.serve_clock.timeout.connect(self._on_serve_clock_tick)

        self._attack_mode_active = False
        self._attack_side = None
        self._attack_player = None
        self._attack_start_overlay_pos = None
        self._attack_start_zone = None
        self._attack_end_zone = None
        self._attack_end_side = None

        self.setter_number_by_side: dict[str, str | None] = {
            "home": None,
            "away": None,
        }
        # Per-side libero bookkeeping: None or the memorized pairing
        # {"player": <replaced number>, "pos": <original slot P1..P6>}
        self._libero_active_player: dict[str, dict | None] = {
            "home": None,
            "away": None,
        }
        self._setter_hint_shown: dict[str, bool] = {
            "home": False,
            "away": False,
        }
        self._original_libero: dict[str, str | None] = {
            "home": None,
            "away": None,
        }
        self.reception_rotation_hint: dict[str, str] = {"home": "-", "away": "-"}
        self.reception_manual_positions: dict[str, dict[str, tuple[float, float]]] = {
            "home": {},
            "away": {},
        }
        self._formations_by_rotation: dict[str, dict[int, dict[str, tuple[float, float]]]] = {
            "home": {},
            "away": {},
        }

        self._setup_ui()
        self._set_controls_enabled(False)
        self._reset_timer_ui()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def _setup_ui(self):
        # Costruisce l'interfaccia utente del pannello
        # Costruisce l'interfaccia utente del pannello
        root_layout = QHBoxLayout(self)
        root_layout.setContentsMargins(8, 8, 8, 8)
        root_layout.setSpacing(6)

        main_panel = QWidget()
        layout = QVBoxLayout(main_panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        title = QLabel("Scouting Live")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_font = QFont()
        title_font.setPointSize(16)
        title_font.setBold(True)
        title.setFont(title_font)
        title.setStyleSheet(
            f"border: none; border-radius: 8px; padding: 4px;"
        )
        layout.addWidget(title)

        self.subtitle = QLabel(
            "Conferma una formazione del primo set per iniziare lo scouting"
        )
        self.subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle.setStyleSheet("font-size: 10px;")
        layout.addWidget(self.subtitle)

        self.match_info = QLabel("Partita: -")
        self.match_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.match_info.setStyleSheet("font-weight: bold; font-size: 11px;")
        layout.addWidget(self.match_info)

        self.video_resume_badge = QLabel("")
        self.video_resume_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.video_resume_badge.setVisible(False)
        self.video_resume_badge.setStyleSheet(
            "font-size: 10px; font-weight: bold; color: #FEF3C7;"
            "background-color: #78350F; border: none;"
            "border-radius: 8px; padding: 3px 8px;"
        )
        layout.addWidget(self.video_resume_badge)

        match_mode_row = QHBoxLayout()
        match_mode_row.setSpacing(4)

        self.match_mode_badge = QLabel("")
        self.match_mode_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.match_mode_badge.setVisible(False)
        self.match_mode_badge.setStyleSheet(
            "font-size: 10px; font-weight: bold; color: #ECFDF5;"
            "background-color: #065F46; border: none;"
            "border-radius: 8px; padding: 3px 8px;"
        )
        match_mode_row.addWidget(self.match_mode_badge)

        self.btn_edit_match = QPushButton("Modifica")
        self.btn_edit_match.setVisible(False)
        self.btn_edit_match.setStyleSheet(
            f"font-size: 10px; font-weight: bold; color: {theme.ACCENT_TEXT};"
            f"background-color: {theme.ACCENT_DEEP}; border: none;"
            "border-radius: 8px; padding: 3px 8px;"
        )
        self.btn_edit_match.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_edit_match.clicked.connect(self._toggle_edit_match)
        match_mode_row.addWidget(self.btn_edit_match)

        layout.addLayout(match_mode_row)

        timer_layout = QHBoxLayout()
        timer_layout.setSpacing(8)
        self.timer_label = QLabel("00:00")
        self.timer_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.timer_label.setStyleSheet(
            f"font-size: 20px; font-weight: bold; border: none; border-radius: 6px; padding: 4px 10px;"
        )

        self.btn_timer_toggle = QPushButton("Avvia timer")
        self.btn_timer_toggle.clicked.connect(self._toggle_timer)

        self.btn_timer_reset = QPushButton("Reset timer")
        self.btn_timer_reset.clicked.connect(self._reset_timer)

        self.btn_pause_video_scout = QPushButton("Pausa video+scout")
        self.btn_pause_video_scout.setCheckable(True)
        self.btn_pause_video_scout.setEnabled(False)
        self.btn_pause_video_scout.toggled.connect(self._toggle_video_and_timer_pause)

        timer_layout.addStretch()
        timer_layout.addWidget(self.timer_label)
        timer_layout.addWidget(self.btn_timer_toggle)
        timer_layout.addWidget(self.btn_timer_reset)
        timer_layout.addWidget(self.btn_pause_video_scout)
        timer_layout.addStretch()
        layout.addLayout(timer_layout)

        self.set_scores_label = QLabel("")
        self.set_scores_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_scores_label.setStyleSheet("font-size: 11px; color: #999;")
        self.set_scores_label.setVisible(False)
        layout.addWidget(self.set_scores_label)

        scoreboard_layout = QHBoxLayout()
        scoreboard_layout.setSpacing(10)

        self.home_score = QLabel("0")
        self.home_score.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.home_score.setStyleSheet(
            f"font-size: 18px; font-weight: bold; border: none; border-radius: 6px; padding: 4px 10px;"
        )

        self.btn_prev_set = QPushButton("<")
        self.btn_prev_set.setFixedWidth(32)
        self.btn_prev_set.setToolTip("Set precedente")
        self.btn_prev_set.clicked.connect(self._go_to_prev_set)

        self.set_info = QLabel("Set 1")
        self.set_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_info.setStyleSheet("font-weight: bold; font-size: 13px;")

        self.btn_next_set = QPushButton(">")
        self.btn_next_set.setFixedWidth(32)
        self.btn_next_set.setToolTip("Set successivo")
        self.btn_next_set.clicked.connect(self._go_to_next_set)

        self.away_score = QLabel("0")
        self.away_score.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.away_score.setStyleSheet(
            f"font-size: 18px; font-weight: bold; border: none; border-radius: 6px; padding: 4px 10px;"
        )

        scoreboard_layout.addStretch()
        scoreboard_layout.addWidget(self.home_score)
        scoreboard_layout.addWidget(self.btn_prev_set)
        scoreboard_layout.addWidget(self.set_info)
        scoreboard_layout.addWidget(self.btn_next_set)
        scoreboard_layout.addWidget(self.away_score)
        scoreboard_layout.addStretch()
        layout.addLayout(scoreboard_layout)

        timeout_layout = QHBoxLayout()
        timeout_layout.setSpacing(12)
        self.timeout_home_label = QLabel("TO Casa: 0/2")
        self.timeout_home_label.setStyleSheet("font-weight: bold; font-size: 11px;")
        self.timeout_away_label = QLabel("TO Ospiti: 0/2")
        self.timeout_away_label.setStyleSheet("font-weight: bold; font-size: 11px;")
        self.subs_home_label = QLabel("SUB Casa: 0/8")
        self.subs_home_label.setStyleSheet("font-weight: bold; font-size: 11px;")
        self.subs_away_label = QLabel("SUB Ospiti: 0/8")
        self.subs_away_label.setStyleSheet("font-weight: bold; font-size: 11px;")
        self.challenges_home_label = QLabel("CH Casa: 0/2")
        self.challenges_home_label.setStyleSheet("font-weight: bold; font-size: 11px;")
        self.challenges_away_label = QLabel("CH Ospiti: 0/2")
        self.challenges_away_label.setStyleSheet("font-weight: bold; font-size: 11px;")
        self.serve_clock_label = QLabel("")
        self.serve_clock_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.serve_clock_label.setVisible(False)
        self.serve_clock_label.setStyleSheet(
            "font-weight: bold; font-size: 11px; color: #ECFDF5;"
            "background-color: #065F46; border: none;"
            "border-radius: 8px; padding: 3px 8px;"
        )
        self.court_change_label = QLabel("⚠️ Cambio campo (8 punti nel 5° set)")
        self.court_change_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.court_change_label.setVisible(False)
        self.court_change_label.setStyleSheet(
            "font-weight: bold; font-size: 12px; color: #FEE2E2;"
            "background-color: #7F1D1D; border: none;"
            "border-radius: 8px; padding: 3px 10px;"
        )
        timeout_layout.addStretch()
        timeout_layout.addWidget(self.timeout_home_label)
        timeout_layout.addWidget(self.timeout_away_label)
        timeout_layout.addWidget(self.subs_home_label)
        timeout_layout.addWidget(self.subs_away_label)
        timeout_layout.addWidget(self.challenges_home_label)
        timeout_layout.addWidget(self.challenges_away_label)
        timeout_layout.addWidget(self.serve_clock_label)
        timeout_layout.addWidget(self.court_change_label)
        timeout_layout.addStretch()
        layout.addLayout(timeout_layout)

        score_buttons_layout = QHBoxLayout()
        score_buttons_layout.setSpacing(8)

        self.btn_point_home = QPushButton("+ Punto Casa")
        self.btn_point_home.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowUp)
        )
        self.btn_point_home.clicked.connect(lambda: self._register_point("home"))

        self.btn_point_away = QPushButton("+ Punto Ospiti")
        self.btn_point_away.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowUp)
        )
        self.btn_point_away.clicked.connect(lambda: self._register_point("away"))

        self.btn_undo = QPushButton("Undo rally")
        self.btn_undo.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowBack)
        )
        self.btn_undo.clicked.connect(self._undo_last_rally)

        self.shortcut_undo = QShortcut(QKeySequence("Ctrl+Z"), self)
        self.shortcut_undo.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.shortcut_undo.activated.connect(self._undo_last_rally)

        self.btn_finish_set = QPushButton("Fine Set")
        self.btn_finish_set.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogApplyButton)
        )
        self.btn_finish_set.clicked.connect(self._finish_set)

        self.btn_finish_match = QPushButton("Fine Incontro")
        self.btn_finish_match.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogCloseButton)
        )
        self.btn_finish_match.clicked.connect(self._finish_match)

        self.btn_back_to_scouts = QPushButton("Indietro agli scout")
        self.btn_back_to_scouts.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowLeft)
        )
        self.btn_back_to_scouts.clicked.connect(self._request_back_to_scouts)

        self.btn_set_actions = QToolButton()
        self.btn_set_actions.setText("Azioni Set")
        self.btn_set_actions.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_set_actions.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.btn_set_actions.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView)
        )

        self.set_actions_menu = QMenu(self)
        self.action_timeout_home = self.set_actions_menu.addAction("Timeout Casa")
        self.action_timeout_away = self.set_actions_menu.addAction("Timeout Ospiti")
        self.set_actions_menu.addSeparator()
        self.action_sub_home = self.set_actions_menu.addAction("Sostituzione Casa")
        self.action_sub_away = self.set_actions_menu.addAction("Sostituzione Ospiti")

        self.action_timeout_home.triggered.connect(
            lambda: self._register_timeout("home")
        )
        self.action_timeout_away.triggered.connect(
            lambda: self._register_timeout("away")
        )
        self.action_sub_home.triggered.connect(
            lambda: self._register_substitution("home")
        )
        self.action_sub_away.triggered.connect(
            lambda: self._register_substitution("away")
        )
        self.set_actions_menu.addSeparator()
        self.action_challenge_home = self.set_actions_menu.addAction(
            "Challenge Casa"
        )
        self.action_challenge_away = self.set_actions_menu.addAction(
            "Challenge Ospiti"
        )
        self.action_challenge_home.triggered.connect(
            lambda: self._register_challenge("home")
        )
        self.action_challenge_away.triggered.connect(
            lambda: self._register_challenge("away")
        )
        self.action_court_change = self.set_actions_menu.addAction(
            "Cambio campo"
        )
        self.action_court_change.triggered.connect(
            lambda: self._register_court_change()
        )

        self.set_actions_menu.addSeparator()
        self.action_export_dvw = self.set_actions_menu.addAction(
            "Esporta DVW (partita completa)"
        )
        self.action_export_dvw.triggered.connect(
            lambda: self._export_dvw(None)
        )
        menu_export_skill = self.set_actions_menu.addMenu("Esporta per fondamentale")
        for label, skill_letter in (
            ("Servizio", "S"),
            ("Ricezione", "R"),
            ("Alzata", "E"),
            ("Attacco", "A"),
            ("Muro", "B"),
            ("Difesa", "D"),
            ("Free ball", "F"),
        ):
            action_skill = menu_export_skill.addAction(label)
            action_skill.triggered.connect(
                lambda _checked=False, letter=skill_letter: self._export_dvw([letter])
            )

        self.set_actions_menu.addSeparator()
        self.menu_export_video_skill = self.set_actions_menu.addMenu(
            "Esporta video per fondamentale"
        )
        for label, skill_letter in (
            ("Servizio", "S"),
            ("Ricezione", "R"),
            ("Alzata", "E"),
            ("Attacco", "A"),
            ("Muro", "B"),
            ("Difesa", "D"),
            ("Free ball", "F"),
        ):
            action_video_skill = self.menu_export_video_skill.addAction(label)
            action_video_skill.triggered.connect(
                lambda _checked=False, letter=skill_letter: self._export_skill_video(
                    letter
                )
            )

        self.btn_set_actions.setMenu(self.set_actions_menu)

        score_buttons_layout.addWidget(self.btn_point_home)
        score_buttons_layout.addWidget(self.btn_point_away)
        score_buttons_layout.addWidget(self.btn_undo)
        score_buttons_layout.addWidget(self.btn_set_actions)
        score_buttons_layout.addWidget(self.btn_finish_set)
        score_buttons_layout.addWidget(self.btn_finish_match)
        score_buttons_layout.addWidget(self.btn_back_to_scouts)
        layout.addLayout(score_buttons_layout)

        hint = QLabel(
            "Imposta la battuta iniziale a inizio set. Poi servizio/rotazioni vengono gestiti automaticamente."
        )
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setStyleSheet(f"font-size: 9px; color: {theme.TEXT_MUTED};")
        layout.addWidget(hint)

        initial_service_row = QHBoxLayout()
        initial_service_row.setSpacing(8)
        initial_service_row.addWidget(QLabel("Battuta iniziale:"))

        self.btn_initial_service_home = QPushButton("Casa")
        self.btn_initial_service_home.clicked.connect(
            lambda: self._set_initial_service("home")
        )
        initial_service_row.addWidget(self.btn_initial_service_home)

        self.btn_initial_service_away = QPushButton("Ospiti")
        self.btn_initial_service_away.clicked.connect(
            lambda: self._set_initial_service("away")
        )
        initial_service_row.addWidget(self.btn_initial_service_away)

        self.initial_service_status = QLabel("Seleziona chi batte ad inizio set")
        self.initial_service_status.setStyleSheet(f"font-size: 10px; color: {theme.TEXT_SOFT};")
        initial_service_row.addWidget(self.initial_service_status, 1)
        layout.addLayout(initial_service_row)

        self.home_court = PaintedCourt("home")
        self.home_court.cellClicked.connect(self._on_court_cell_clicked)
        self.home_court.liberoDropped.connect(self._on_libero_dropped)
        self.home_court.liberoRevertRequested.connect(self._on_libero_revert_requested)
        self.away_court = PaintedCourt("away")
        self.away_court.cellClicked.connect(self._on_court_cell_clicked)
        self.away_court.liberoDropped.connect(self._on_libero_dropped)
        self.away_court.liberoRevertRequested.connect(self._on_libero_revert_requested)

        # Nomi squadre e stato sopra i campi
        team_names_row = QHBoxLayout()
        team_names_row.setContentsMargins(0, 0, 0, 0)
        team_names_row.setSpacing(0)

        self.home_team_label = QPushButton("CASA")
        self.home_team_label.setFlat(True)
        self.home_team_label.setEnabled(False)
        self.home_team_label.setStyleSheet(
            f"font-size: 13px; font-weight: bold; color: {theme.TEXT};"
            f"border: none; border-radius: 8px; padding: 6px 4px;"
            f"background-color: {theme.HOME_BG};"
        )

        self.away_team_label = QPushButton("OSPITI")
        self.away_team_label.setFlat(True)
        self.away_team_label.setEnabled(False)
        self.away_team_label.setStyleSheet(
            f"font-size: 13px; font-weight: bold; color: {theme.TEXT};"
            f"border: none; border-radius: 8px; padding: 6px 4px;"
            f"background-color: {theme.AWAY_BG};"
        )

        team_names_row.addWidget(self.home_team_label, 1)
        # Spazio per la rete al centro
        net_spacer = QFrame()
        net_spacer.setFixedWidth(3)
        net_spacer.setStyleSheet("background: transparent;")
        team_names_row.addWidget(net_spacer)
        team_names_row.addWidget(self.away_team_label, 1)
        layout.addLayout(team_names_row)

        courts_container = QWidget()
        self.courts_container = courts_container
        courts_container.setStyleSheet(
            "QWidget { background-color: transparent; }"
        )
        courts_container.setLayout(QHBoxLayout())
        courts_container.layout().setContentsMargins(0, 0, 0, 0)
        courts_container.layout().setSpacing(0)

        # Contenitore fisso per pulsante BATTUTA (largo 60px, sempre visibile)
        home_battuta_container = QWidget()
        home_battuta_container.setFixedWidth(60)
        home_battuta_container.setStyleSheet("background: transparent;")
        home_battuta_layout = QVBoxLayout(home_battuta_container)
        home_battuta_layout.setContentsMargins(0, 0, 0, 0)

        self.home_battuta_btn = QPushButton("BATTUTA")
        self.home_battuta_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.home_battuta_btn.setVisible(False)
        self.home_battuta_btn.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.home_battuta_btn.clicked.connect(
            lambda: self._on_battuta_badge_clicked("home")
        )
        home_battuta_layout.addWidget(self.home_battuta_btn)
        courts_container.layout().addWidget(home_battuta_container)

        courts_container.layout().addWidget(self.home_court, 1)
        # Riga di rete (linea bianca sottile)
        net_line = QFrame()
        net_line.setFixedWidth(2)
        net_line.setStyleSheet(f"background-color: {theme.NET_COLOR};")
        courts_container.layout().addWidget(net_line)
        # Piccola ombreggiatura per effetto rete
        net_shadow = QFrame()
        net_shadow.setFixedWidth(1)
        net_shadow.setStyleSheet("background-color: rgba(255,255,255,80);")
        courts_container.layout().addWidget(net_shadow)
        courts_container.layout().addWidget(self.away_court, 1)

        away_battuta_container = QWidget()
        away_battuta_container.setFixedWidth(60)
        away_battuta_container.setStyleSheet("background: transparent;")
        away_battuta_layout = QVBoxLayout(away_battuta_container)
        away_battuta_layout.setContentsMargins(0, 0, 0, 0)

        self.away_battuta_btn = QPushButton("BATTUTA")
        self.away_battuta_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.away_battuta_btn.setVisible(False)
        self.away_battuta_btn.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.away_battuta_btn.clicked.connect(
            lambda: self._on_battuta_badge_clicked("away")
        )
        away_battuta_layout.addWidget(self.away_battuta_btn)
        courts_container.layout().addWidget(away_battuta_container)

        self.serve_overlay = ServeTrajectoryOverlay(courts_container)
        self.serve_overlay.setGeometry(courts_container.rect())
        courts_container.installEventFilter(self)

        self._court_stack = QStackedWidget()
        self._court_stack.addWidget(courts_container)
        self._formation_view = FormationWidget()
        self._court_stack.addWidget(self._formation_view)
        self._court_stack.setCurrentIndex(0)
        layout.addWidget(self._court_stack, 1)

        reception_row = QHBoxLayout()
        reception_row.addStretch()
        self.btn_position_reception = QPushButton("Posiziona ricezione")
        self.btn_position_reception.setToolTip(
            "Scegli la squadra da posizionare in ricezione (Auto/Casa/Ospiti)"
        )
        self.btn_position_reception.clicked.connect(
            self._position_reception_with_prompt
        )
        reception_row.addWidget(self.btn_position_reception)
        self.btn_formazioni = QPushButton("Formazioni ricezione")
        self.btn_formazioni.setToolTip(
            "Apri l'editor formazioni per rotazione (drag-and-drop)"
        )
        self.btn_formazioni.clicked.connect(self._open_formation_editor)
        reception_row.addWidget(self.btn_formazioni)
        self.btn_edit_lineups = QPushButton("Formazioni")
        self.btn_edit_lineups.setToolTip("Imposta titolari e libero del set corrente")
        self.btn_edit_lineups.clicked.connect(self._edit_lineups)
        reception_row.addWidget(self.btn_edit_lineups)

        self.btn_toggle_court_view = QPushButton("Vista formazione")
        self.btn_toggle_court_view.setCheckable(True)
        self.btn_toggle_court_view.setToolTip(
            "Alterna tra vista campo e vista formazione compatta"
        )
        self.btn_toggle_court_view.toggled.connect(self._toggle_court_view)
        reception_row.addWidget(self.btn_toggle_court_view)

        self._reception_eval_buttons = []
        self._eval_label = QLabel("  R:")
        self._eval_label.setVisible(False)
        self._eval_label.setStyleSheet(f"font-weight: bold; color: {theme.TEXT};")
        reception_row.addWidget(self._eval_label)
        for eval_code in ["#", "+", "!", "/", "-", "="]:
            btn = QPushButton(eval_code)
            btn.setFixedSize(34, 34)
            btn.setVisible(False)
            btn.setStyleSheet(theme.eval_button_qss(eval_code))
            btn.setToolTip(self.EVAL_LABELS.get(eval_code, ""))
            btn.clicked.connect(lambda checked, e=eval_code: self._on_reception_eval_clicked(e))
            reception_row.addWidget(btn)
            self._reception_eval_buttons.append(btn)

        self._attack_eval_buttons = []
        self._attack_eval_label = QLabel("  Attacco:")
        self._attack_eval_label.setVisible(False)
        self._attack_eval_label.setStyleSheet(f"font-weight: bold; color: {theme.TEXT};")
        reception_row.addWidget(self._attack_eval_label)
        for eval_code in ["*", "#", "+", "!", "/", "-", "="]:
            btn = QPushButton(eval_code)
            btn.setFixedSize(34, 34)
            btn.setVisible(False)
            btn.setStyleSheet(theme.eval_button_qss(eval_code))
            btn.setToolTip(self.EVAL_LABELS.get(eval_code, ""))
            btn.clicked.connect(lambda checked, e=eval_code: self._on_attack_eval_clicked(e))
            reception_row.addWidget(btn)
            self._attack_eval_buttons.append(btn)

        # Click & Scout: generic evaluation bar (hidden at rest)
        self._click_scout_eval_bar = QWidget()
        cs_eval_layout = QHBoxLayout(self._click_scout_eval_bar)
        cs_eval_layout.setContentsMargins(0, 0, 0, 0)
        cs_eval_layout.setSpacing(4)
        self._click_scout_eval_label = QLabel("")
        self._click_scout_eval_label.setStyleSheet("font-weight: bold;")
        cs_eval_layout.addWidget(self._click_scout_eval_label)
        self._click_scout_eval_buttons = []
        for eval_code in ("#", "+", "!", "-", "=", "/"):
            cs_btn = QPushButton(eval_code)
            cs_btn.setFixedSize(34, 34)
            cs_btn.setStyleSheet(theme.eval_button_qss(eval_code))
            cs_btn.setToolTip(self.EVAL_LABELS.get(eval_code, ""))
            cs_btn.clicked.connect(
                lambda _checked=False, code=eval_code: self._on_click_scout_eval_selected(code)
            )
            cs_eval_layout.addWidget(cs_btn)
            self._click_scout_eval_buttons.append(cs_btn)
        reception_row.addWidget(self._click_scout_eval_bar)
        self._click_scout_eval_bar.setVisible(False)

        self._serve_zone_buttons = []
        self._serve_zone_label = QLabel("  Zona battuta:")
        self._serve_zone_label.setVisible(False)
        self._serve_zone_label.setStyleSheet(f"font-weight: bold; color: {theme.ACCENT};")
        reception_row.addWidget(self._serve_zone_label)
        for z in ("1", "5", "6"):
            btn = QPushButton(f"Z{z}")
            btn.setFixedSize(42, 34)
            btn.setVisible(False)
            btn.setStyleSheet(
                f"font-weight: bold; font-size: 13px; background-color: {theme.ACCENT_DEEP};"
                f"color: {theme.ACCENT_TEXT}; border: none; border-radius: 6px;"
            )
            btn.clicked.connect(lambda checked, zone=z: self._on_serve_zone_selected(zone))
            reception_row.addWidget(btn)
            self._serve_zone_buttons.append(btn)

        reception_row.addStretch()
        layout.addLayout(reception_row)

        self.trajectory_desc_label = QLabel("")
        self.trajectory_desc_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.trajectory_desc_label.setVisible(False)
        self.trajectory_desc_label.setStyleSheet(
            f"font-size: 12px; font-weight: bold; color: #FDE68A;"
            f"background-color: {theme.ACCENT_BG}; border: none;"
            "border-radius: 6px; padding: 4px 12px;"
        )
        traj_row = QHBoxLayout()
        traj_row.addStretch()
        traj_row.addWidget(self.trajectory_desc_label)
        traj_row.addStretch()
        layout.addLayout(traj_row)

        datavolley_group = QGroupBox("Codifica DataVolley")
        datavolley_layout = QVBoxLayout(datavolley_group)
        datavolley_layout.setSpacing(2)
        datavolley_layout.setContentsMargins(4, 4, 4, 4)

        code_input_row = QHBoxLayout()
        code_input_row.setSpacing(6)
        code_input_row.addWidget(QLabel("Squadra:"))

        self.code_team_selector = QComboBox()
        self.code_team_selector.addItem("Casa", "home")
        self.code_team_selector.addItem("Ospiti", "away")
        self.code_team_selector.setToolTip(
            "Squadra associata al codice se non indicata direttamente nel testo"
        )
        code_input_row.addWidget(self.code_team_selector)

        self.code_input = QLineEdit()
        self.code_input.setPlaceholderText("Inserisci codice DataVolley (es: a12S#61)")
        self.code_input.returnPressed.connect(self._register_datavolley_code)
        self.code_input.installEventFilter(self)
        code_input_row.addWidget(self.code_input, 1)

        self.btn_send_code = QPushButton("Invia codice")
        self.btn_send_code.clicked.connect(self._register_datavolley_code)
        code_input_row.addWidget(self.btn_send_code)

        self.btn_clear_code = QPushButton("Pulisci")
        self.btn_clear_code.clicked.connect(self.code_input.clear)
        code_input_row.addWidget(self.btn_clear_code)

        datavolley_layout.addLayout(code_input_row)

        self._create_datavolley_keypad(datavolley_layout)

        layout.addWidget(datavolley_group)

        root_layout.addWidget(main_panel, 3)

        history_panel = QWidget()
        history_side_layout = QVBoxLayout(history_panel)
        history_side_layout.setContentsMargins(0, 0, 0, 0)
        history_side_layout.setSpacing(4)

        self.btn_toggle_codes = QToolButton()
        self.btn_toggle_codes.setCheckable(True)
        self.btn_toggle_codes.setChecked(True)
        self.btn_toggle_codes.setText("Nascondi elenco codici")
        self.btn_toggle_codes.toggled.connect(self._toggle_codes_panel)
        history_side_layout.addWidget(self.btn_toggle_codes)

        self.video_group = QGroupBox("Video")
        self.video_group_layout = QVBoxLayout(self.video_group)
        self.video_group_layout.setContentsMargins(6, 6, 6, 6)
        self.video_group_layout.setSpacing(4)

        self.video_mode_badge = QLabel("Video: OFF")
        self.video_mode_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.video_mode_badge.setStyleSheet(
            f"font-size: 10px; font-weight: bold; color: {theme.TEXT};"
            f"background-color: {theme.BG_PANEL}; border: none;"
            "border-radius: 8px; padding: 3px 8px;"
        )
        self.video_group_layout.addWidget(self.video_mode_badge)

        self.video_placeholder = QLabel("Video non collegato")
        self.video_placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.video_placeholder.setStyleSheet(f"font-size: 11px; color: {theme.TEXT_MUTED};")
        self.video_group_layout.addWidget(self.video_placeholder)

        video_actions_row = QHBoxLayout()
        self.btn_video_detach = QPushButton("Finestra esterna")
        self.btn_video_detach.clicked.connect(self._detach_video_to_window)
        video_actions_row.addWidget(self.btn_video_detach)

        self.video_screen_selector = QComboBox()
        self.video_screen_selector.setToolTip("Seleziona il monitor destinazione")
        self.video_screen_selector.currentIndexChanged.connect(
            self._on_video_screen_selector_changed
        )
        video_actions_row.addWidget(self.video_screen_selector)

        self.btn_video_move_monitor = QPushButton("Sposta monitor")
        self.btn_video_move_monitor.clicked.connect(self._move_video_to_selected_screen)
        video_actions_row.addWidget(self.btn_video_move_monitor)

        self.btn_video_dock = QPushButton("Schermo diviso")
        self.btn_video_dock.clicked.connect(self._dock_video_in_panel)
        video_actions_row.addWidget(self.btn_video_dock)

        self.video_group_layout.addLayout(video_actions_row)
        history_side_layout.addWidget(self.video_group)
        self.btn_load_video = QPushButton("Carica video")
        self.btn_load_video.clicked.connect(self._load_video_file)
        history_side_layout.addWidget(self.btn_load_video)
        self._update_video_group_visibility()

        self.codes_group = QGroupBox("Cronologia")
        history_layout = QVBoxLayout(self.codes_group)

        history_filter_row = QHBoxLayout()
        history_filter_row.addWidget(QLabel("Filtro:"))
        self.history_filter = QComboBox()
        self.history_filter.addItems(["Tutti", "Punti", "Skill", "Sistema"])
        self.history_filter.currentTextChanged.connect(self._apply_history_filter)
        history_filter_row.addWidget(self.history_filter)
        history_filter_row.addSpacing(8)
        history_filter_row.addWidget(QLabel("Set:"))
        self.set_selector = QComboBox()
        self.set_selector.currentIndexChanged.connect(self._on_set_selector_changed)
        history_filter_row.addWidget(self.set_selector)
        history_filter_row.addStretch()
        history_layout.addLayout(history_filter_row)

        self.events_list = QTableWidget()
        self.events_list.setColumnCount(7)
        self.events_list.setHorizontalHeaderLabels([
            "CODICE", "FLAGS", "AZIONE", "PUNTI", "SET", "TEMPO", "ORARIO"
        ])
        self.events_list.horizontalHeader().setStretchLastSection(False)
        self.events_list.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.events_list.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.events_list.verticalHeader().setVisible(False)
        self.events_list.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.events_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.events_list.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.events_list.setAlternatingRowColors(True)
        self.events_list.verticalHeader().setDefaultSectionSize(20)
        self.events_list.setShowGrid(False)
        self.events_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.events_list.customContextMenuRequested.connect(
            self._open_events_context_menu
        )
        self.events_list.cellDoubleClicked.connect(self._on_event_cell_double_clicked)
        self.events_list.itemSelectionChanged.connect(self._on_event_selection_changed)
        font = QFont("Monospace", 8)
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.events_list.setFont(font)
        self.events_list.setStyleSheet(f"""
            QTableWidget {{
                background-color: {theme.BG_DARK};
                alternate-background-color: {theme.BG_ALT};
                border: 1px solid {theme.BORDER};
                gridline-color: {theme.BORDER_SOFT};
                color: {theme.TEXT};
            }}
            QTableWidget::item {{
                padding: 2px 6px;
                border: none;
                color: {theme.TEXT};
            }}
            QTableWidget::item:selected {{
                background-color: {theme.ACCENT_DEEP};
                color: #FFFFFF;
            }}
            QHeaderView::section {{
                background-color: {theme.BG_DARK};
                color: {theme.TEXT_SOFT};
                font-weight: bold;
                font-size: 9px;
                padding: 3px 6px;
                border: none;
                border-right: 1px solid {theme.BORDER_SOFT};
                font-family: monospace;
            }}
        """)
        history_layout.addWidget(self.events_list)

        history_side_layout.addWidget(self.codes_group, 1)
        root_layout.addWidget(history_panel, 2)

        self._refresh_screen_selector()

    def _toggle_court_view(self, use_formation: bool):
        if use_formation:
            self._court_stack.setCurrentIndex(1)
            self.btn_toggle_court_view.setText("Vista campo")
        else:
            self._court_stack.setCurrentIndex(0)
            self.btn_toggle_court_view.setText("Vista formazione")
        self._sync_formation_view()

    def _sync_formation_view(self):
        if not hasattr(self, "_formation_view"):
            return
        home = self.current_context.get("home_team", {}) if self.current_context else {}
        away = self.current_context.get("away_team", {}) if self.current_context else {}
        self._formation_view.update_lineups(
            home.get("lineup", {}),
            away.get("lineup", {}),
            rotation=self._get_current_rotation_for_sync(),
        )
        self._formation_view.set_libero(
            home.get("libero"),
            away.get("libero"),
        )
        self._formation_view.set_setter(
            self.setter_number_by_side.get("home"),
            self.setter_number_by_side.get("away"),
        )

    def _get_current_rotation_for_sync(self):
        rot = self._get_current_rotation("home")
        if rot is None:
            rot = self._get_current_rotation("away")
        if rot is None:
            return 1
        return max(1, min(6, rot))

    def _toggle_codes_panel(self, is_visible: bool):
        # Mostra o nasconde il pannello dei codici
        # Mostra o nasconde il pannello dei codici
        self.codes_group.setVisible(is_visible)
        self.btn_toggle_codes.setText(
            "Nascondi elenco codici" if is_visible else "Mostra elenco codici"
        )

    def _toggle_keypad_panel(self, visible: bool):
        # Mostra o nasconde il tastierino DataVolley
        # Mostra o nasconde il tastierino DataVolley
        if hasattr(self, "datavolley_keypad_group"):
            self.datavolley_keypad_group.setVisible(bool(visible))
        if hasattr(self, "btn_toggle_keypad"):
            self.btn_toggle_keypad.setText(
                "Nascondi tastierino" if visible else "Mostra tastierino"
            )

    def _refresh_screen_selector(self):
        # Aggiorna la lista dei monitor disponibili
        # Aggiorna la lista dei monitor disponibili
        if not hasattr(self, "video_screen_selector"):
            return

        previous_data = self.video_screen_selector.currentData()
        self.video_screen_selector.blockSignals(True)
        self.video_screen_selector.clear()

        screens = QGuiApplication.screens()
        for idx, screen in enumerate(screens):
            try:
                name = str(screen.name() or f"Monitor {idx + 1}")
            except Exception:
                name = f"Monitor {idx + 1}"
            self.video_screen_selector.addItem(f"{idx + 1}: {name}", idx)

        if self.video_screen_selector.count() <= 0:
            self.video_screen_selector.blockSignals(False)
            return

        selected_data = previous_data
        if selected_data is None:
            selected_data = int(max(0, self.preferred_video_screen_index))

        selected_index = self.video_screen_selector.findData(selected_data)
        if selected_index < 0:
            selected_index = min(
                self.video_screen_selector.count() - 1,
                int(max(0, self.preferred_video_screen_index)),
            )
        if selected_index < 0:
            selected_index = 0

        self.video_screen_selector.setCurrentIndex(selected_index)
        selected_data_now = self.video_screen_selector.itemData(selected_index)
        try:
            self.preferred_video_screen_index = max(0, int(selected_data_now))
        except Exception:
            self.preferred_video_screen_index = 0

        self.video_screen_selector.blockSignals(False)
        self._save_video_screen_index()

    def eventFilter(self, obj, event):
        if obj is self.courts_container and event.type() == event.Type.Resize:
            self.serve_overlay.setGeometry(self.courts_container.rect())
        # Ctrl+Z: a focused QLineEdit consumes it via ShortcutOverride, so the
        # QShortcut never fires; intercept the key press before the line edit.
        # getattr guard: this filter also handles courts_container events that
        # can arrive before code_input exists during _setup_ui.
        code_input = getattr(self, "code_input", None)
        if (
            code_input is not None
            and obj is code_input
            and event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Z
            and (event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        ):
            self._undo_last_rally()
            return True
        return super().eventFilter(obj, event)

    def _on_video_screen_selector_changed(self, _index: int):
        # Salva il monitor selezionato quando cambia
        # Salva il monitor selezionato quando cambia
        if not hasattr(self, "video_screen_selector"):
            return

        raw = self.video_screen_selector.currentData()
        try:
            self.preferred_video_screen_index = max(0, int(raw))
        except Exception:
            self.preferred_video_screen_index = 0
        self._save_video_screen_index()

    def _selected_screen_index(self) -> int:
        # Restituisce l'indice del monitor selezionato
        # Restituisce l'indice del monitor selezionato
        if not hasattr(self, "video_screen_selector"):
            return 0

        raw = self.video_screen_selector.currentData()
        try:
            return max(0, int(raw))
        except Exception:
            return 0

    def _remove_video_widget_from_current_parent(self):
        # Rimuove il video widget dal suo genitore corrente
        # Rimuove il video widget dal suo genitore corrente
        if self.video_widget is None:
            return

        parent = self.video_widget.parentWidget()
        if parent is not None and parent.layout() is not None:
            parent.layout().removeWidget(self.video_widget)
        self.video_widget.setParent(None)

    def _attach_video_widget_to_panel(self):
        # Collega il video widget al pannello principale
        # Collega il video widget al pannello principale
        if self.video_widget is None:
            return

        self._remove_video_widget_from_current_parent()
        self.video_widget.setParent(self.video_group)
        self.video_group_layout.insertWidget(2, self.video_widget, 1)
        if hasattr(self, "video_placeholder"):
            self.video_placeholder.setVisible(False)

    def _on_video_detached_window_closed(self, *_args):
        # Riporta il video nel pannello quando la finestra esterna viene chiusa
        # Riporta il video nel pannello quando la finestra esterna viene chiusa
        if self._is_docking_video:
            return
        if self.video_widget is None:
            self.video_detached_window = None
            self._update_video_layout_controls()
            return
        self._dock_video_in_panel()

    def _update_video_layout_controls(self):
        # Aggiorna lo stato dei controlli di layout video
        # Aggiorna lo stato dei controlli di layout video
        has_video = self.video_widget is not None
        detached = self.video_detached_window is not None

        self._refresh_screen_selector()
        screens_count = len(QGuiApplication.screens())
        can_move_monitor = has_video and screens_count > 0

        if hasattr(self, "btn_video_detach"):
            self.btn_video_detach.setEnabled(has_video and not detached)
        if hasattr(self, "video_screen_selector"):
            self.video_screen_selector.setEnabled(can_move_monitor)
        if hasattr(self, "btn_video_move_monitor"):
            self.btn_video_move_monitor.setEnabled(can_move_monitor)
        if hasattr(self, "btn_video_dock"):
            self.btn_video_dock.setEnabled(has_video and detached)

        self._update_video_group_visibility()

    def _update_video_group_visibility(self):
        # Nasconde il box Video quando nessuna sorgente è collegata
        if not hasattr(self, "video_group"):
            return
        connected = bool(self.video_source_info.get("type"))
        self.video_group.setVisible(connected)
        if hasattr(self, "btn_load_video"):
            self.btn_load_video.setVisible(not connected)

    def _load_video_file(self):
        # Carica un file video per la partita quando nessuna sorgente è collegata
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Carica video",
            "",
            "Video (*.mp4 *.avi *.mkv *.mov *.webm *.flv *.m4v);;Tutti i file (*)",
        )
        if not path:
            return
        widget = self.video_widget
        if widget is None or not hasattr(widget, "connect_current_source"):
            QMessageBox.information(self, "Video", "Modulo video non disponibile.")
            return
        idx = widget.source_type.findData("file")
        if idx >= 0:
            widget.source_type.setCurrentIndex(idx)
        widget.source_input.setText(path)
        ok = widget.connect_current_source(force_reconnect=True)
        if not ok:
            QMessageBox.warning(
                self, "Video", "Impossibile caricare il video selezionato."
            )
            return
        self._persist_current_match_video_path(path)
        if self.current_context is not None:
            self.current_context["video_path"] = path
        self._refresh_video_mode_badge()
        self._update_video_group_visibility()

    def _detach_video_to_window(self):
        # Sposta il video in una finestra esterna
        # Sposta il video in una finestra esterna
        if self.video_widget is None:
            return

        if self.video_detached_window is not None:
            self.video_detached_window.show()
            self.video_detached_window.raise_()
            self.video_detached_window.activateWindow()
            return

        self._remove_video_widget_from_current_parent()

        window = QDialog(self)
        window.setWindowTitle("Video Scout - finestra esterna")
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        window.setModal(False)

        layout = QVBoxLayout(window)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.video_widget.setParent(window)
        layout.addWidget(self.video_widget, 1)

        window.resize(960, 540)
        window.finished.connect(self._on_video_detached_window_closed)
        self.video_detached_window = window

        window.show()
        window.raise_()
        window.activateWindow()

        self._update_video_layout_controls()
        self._update_video_pause_controls()

    def _move_video_to_selected_screen(self):
        # Sposta il video sul monitor selezionato
        # Sposta il video sul monitor selezionato
        if self.video_widget is None:
            return

        screens = QGuiApplication.screens()
        if len(screens) <= 0:
            QMessageBox.information(
                self,
                "Monitor non trovato",
                "Nessun monitor rilevato dal sistema.",
            )
            return

        selected_idx = self._selected_screen_index()
        if selected_idx >= len(screens):
            selected_idx = 0

        self._detach_video_to_window()
        if self.video_detached_window is None:
            return

        target = screens[selected_idx]
        geo = target.availableGeometry()
        margin = 20
        width = max(640, int(geo.width() - margin * 2))
        height = max(360, int(geo.height() - margin * 2))

        self.video_detached_window.setGeometry(
            int(geo.x() + margin),
            int(geo.y() + margin),
            int(width),
            int(height),
        )
        self.video_detached_window.show()
        self.video_detached_window.raise_()
        self.video_detached_window.activateWindow()

        self._update_video_layout_controls()

    def _move_video_to_secondary_screen(self):
        """Compatibilità retro: usa monitor 2 se presente, altrimenti monitor principale."""
        if hasattr(self, "video_screen_selector"):
            preferred = 1 if self.video_screen_selector.count() > 1 else 0
            self.video_screen_selector.setCurrentIndex(preferred)
        self._move_video_to_selected_screen()

    def _dock_video_in_panel(self):
        # Riporta il video dalla finestra esterna al pannello
        # Riporta il video dalla finestra esterna al pannello
        if self.video_widget is None:
            self.video_detached_window = None
            self._update_video_layout_controls()
            self._update_video_pause_controls()
            return

        self._is_docking_video = True
        try:
            window = self.video_detached_window
            self.video_detached_window = None
            if window is not None:
                try:
                    window.finished.disconnect(self._on_video_detached_window_closed)
                except Exception:
                    pass
                window.hide()
                window.deleteLater()

            self._attach_video_widget_to_panel()
        finally:
            self._is_docking_video = False

        self._update_video_layout_controls()
        self._update_video_pause_controls()

    def set_video_widget(self, widget: QWidget | None):
        """Imposta o rimuove il widget video nel pannello."""
        if not hasattr(self, "video_group_layout"):
            return

        if self.video_widget is not None:
            self._remove_video_widget_from_current_parent()
            self.video_widget = None

        if widget is None:
            if self.video_detached_window is not None:
                self._is_docking_video = True
                try:
                    self.video_detached_window.hide()
                    self.video_detached_window.deleteLater()
                finally:
                    self._is_docking_video = False
                self.video_detached_window = None
            if hasattr(self, "video_placeholder"):
                self.video_placeholder.setVisible(True)
            self._update_video_layout_controls()
            self._update_video_pause_controls()
            return

        self.video_widget = widget
        self._attach_video_widget_to_panel()
        self._update_video_layout_controls()
        self._update_video_pause_controls()

    def _request_back_to_scouts(self):
        # Richiede il ritorno alla lista scout
        # Richiede il ritorno alla lista scout
        self.back_requested.emit()

    def _set_video_mode_badge(self, text: str, color: str):
        # Imposta il badge con testo e colore per la modalità video
        if not hasattr(self, "video_mode_badge"):
            return
        self.video_mode_badge.setText(text)
        self.video_mode_badge.setStyleSheet(
            "font-size: 10px; font-weight: bold; color: #F8FAFC;"
            f"background-color: {color}; border: none;"
            "border-radius: 8px; padding: 3px 8px;"
        )

    def _refresh_video_mode_badge(self):
        # Aggiorna il badge della modalità video
        # Aggiorna il badge della modalità video
        source_type = str(self.video_source_info.get("type", "") or "").strip().lower()
        connected = bool(source_type)
        self._update_video_group_visibility()

        if not connected:
            self._set_video_mode_badge("Video: OFF", theme.BG_PANEL)
            return

        if self.video_is_live:
            self._set_video_mode_badge("Video: LIVE", "#7F1D1D")
            return

        if self.video_paused:
            self._set_video_mode_badge("Video: PAUSA", "#7C2D12")
            return

        self._set_video_mode_badge("Video: FILE", "#065F46")

    def _update_video_pause_controls(self):
        # Aggiorna lo stato del pulsante pausa video
        # Aggiorna lo stato del pulsante pausa video
        if not hasattr(self, "btn_pause_video_scout"):
            return

        can_pause = (
            self.video_widget is not None
            and not self.video_is_live
            and hasattr(self.video_widget, "set_paused")
        )
        self.btn_pause_video_scout.setEnabled(bool(can_pause))
        if not can_pause and self.btn_pause_video_scout.isChecked():
            self.btn_pause_video_scout.blockSignals(True)
            self.btn_pause_video_scout.setChecked(False)
            self.btn_pause_video_scout.blockSignals(False)
        self.btn_pause_video_scout.setText(
            "Riprendi video+scout"
            if self.btn_pause_video_scout.isChecked()
            else "Pausa video+scout"
        )

    def _toggle_video_and_timer_pause(self, paused: bool):
        # Mette in pausa o riprende video e timer insieme
        # Mette in pausa o riprende video e timer insieme
        if self.video_widget is None or self.video_is_live:
            if hasattr(self, "btn_pause_video_scout"):
                self.btn_pause_video_scout.blockSignals(True)
                self.btn_pause_video_scout.setChecked(False)
                self.btn_pause_video_scout.blockSignals(False)
            return

        if not hasattr(self.video_widget, "set_paused"):
            return

        if paused:
            self.timer_was_running_before_video_pause = bool(self.timer_running)
            if self.timer_running:
                self._toggle_timer()
        else:
            if self.timer_was_running_before_video_pause and not self.timer_running:
                self._toggle_timer()
            self.timer_was_running_before_video_pause = False

        try:
            self.video_widget.set_paused(bool(paused))
        except Exception:
            pass

        self.btn_pause_video_scout.setText(
            "Riprendi video+scout" if paused else "Pausa video+scout"
        )

    def set_video_playback_state(self, state: dict | None):
        """Aggiorna lo stato di riproduzione del video."""
        payload = dict(state or {})
        self.video_is_live = bool(payload.get("is_live", False))
        self.video_paused = bool(payload.get("paused", False))

        if "seconds" in payload:
            try:
                seconds = float(payload.get("seconds"))
                if seconds >= 0:
                    self.video_timestamp_seconds = seconds
            except Exception:
                pass

        if not self.video_is_live:
            if self.video_paused:
                if self.timer_running:
                    self.timer_was_running_before_video_pause = True
                    self._toggle_timer()
            else:
                if self.timer_was_running_before_video_pause and not self.timer_running:
                    self._toggle_timer()
                self.timer_was_running_before_video_pause = False

        self._update_video_pause_controls()
        self._refresh_video_mode_badge()

        if (
            hasattr(self, "btn_pause_video_scout")
            and self.btn_pause_video_scout.isEnabled()
        ):
            should_checked = bool(self.video_paused)
            if self.btn_pause_video_scout.isChecked() != should_checked:
                self.btn_pause_video_scout.blockSignals(True)
                self.btn_pause_video_scout.setChecked(should_checked)
                self.btn_pause_video_scout.blockSignals(False)
            self.btn_pause_video_scout.setText(
                "Riprendi video+scout" if should_checked else "Pausa video+scout"
            )

        self._highlight_history_by_current_time(scroll_to_active=False)

    def _shortcuts_settings(self) -> QSettings:
        # Restituisce le impostazioni QSettings per le scorciatoie
        return QSettings(self.SHORTCUTS_SETTINGS_ORG, self.SHORTCUTS_SETTINGS_APP)

    def _video_memory_key(self, match_id) -> str | None:
        # Genera la chiave per salvare il tempo video di ripresa
        try:
            parsed = int(match_id)
            if parsed <= 0:
                return None
            return f"{self.VIDEO_MEMORY_SETTINGS_PREFIX}{parsed}"
        except Exception:
            return None

    def _load_video_resume_seconds(self, match_id) -> float | None:
        # Carica i secondi di ripresa video salvati
        key = self._video_memory_key(match_id)
        if key is None:
            return None

        settings = self._shortcuts_settings()
        value = settings.value(key, None)
        if value is None:
            return None

        try:
            return max(0.0, float(value))
        except Exception:
            return None

    def _save_video_resume_seconds(self, seconds: float | None):
        # Salva i secondi di ripresa video correnti
        if not self.current_context or seconds is None:
            return

        key = self._video_memory_key(self.current_context.get("match_id"))
        if key is None:
            return

        try:
            value = max(0.0, float(seconds))
        except Exception:
            return

        settings = self._shortcuts_settings()
        settings.setValue(key, f"{value:.3f}")

    def get_video_resume_seconds(self) -> float | None:
        """Restituisce i secondi di ripresa video salvati."""
        return self._resume_video_seconds

    def set_video_resume_badge(self, seconds: float | None):
        """Mostra o nasconde il badge di ripresa video."""
        if not hasattr(self, "video_resume_badge"):
            return

        if seconds is None:
            self.video_resume_badge.clear()
            self.video_resume_badge.setVisible(False)
            return

        try:
            safe_seconds = max(0, int(float(seconds)))
        except Exception:
            self.video_resume_badge.clear()
            self.video_resume_badge.setVisible(False)
            return

        self.video_resume_badge.setText(
            f"Ripreso da {self._format_seconds(safe_seconds)}"
        )
        self.video_resume_badge.setVisible(True)

    def set_match_mode_badge(
        self,
        *,
        editing_completed_match: bool = False,
        match_status: str | None = None,
    ):
        """Imposta il badge della modalità partita."""
        if not hasattr(self, "match_mode_badge"):
            return

        has_btn = hasattr(self, "btn_edit_match")

        if editing_completed_match:
            self.match_mode_badge.setText("Modalità modifica match terminato")
            self.match_mode_badge.setVisible(True)
            if has_btn:
                self.btn_edit_match.setVisible(True)
                self.btn_edit_match.setText("Fine modifica")
            return

        status = str(match_status or "").strip().lower()
        if status == "completed":
            self.match_mode_badge.setText("Match terminato")
            self.match_mode_badge.setVisible(True)
            if has_btn:
                self.btn_edit_match.setVisible(True)
                self.btn_edit_match.setText("Modifica")
            return

        self.match_mode_badge.clear()
        self.match_mode_badge.setVisible(False)
        if has_btn:
            self.btn_edit_match.setVisible(False)

    def _load_keypad_size_mode(self) -> str:
        # Carica la modalità dimensione tastierino
        settings = self._shortcuts_settings()
        value = settings.value(self.KEYPAD_SIZE_SETTINGS_KEY, "compact", type=str)
        mode = str(value or "compact").strip().lower()
        return mode if mode in {"compact", "large"} else "compact"

    def _save_keypad_size_mode(self):
        # Salva la modalità dimensione tastierino
        settings = self._shortcuts_settings()
        settings.setValue(self.KEYPAD_SIZE_SETTINGS_KEY, self.keypad_size_mode)

    def _keypad_button_height(self) -> int:
        # Restituisce l'altezza dei pulsanti tastierino
        return 38 if self.keypad_size_mode == "large" else 30

    def _scale_keypad_width(self, base_width: int | None) -> int | None:
        # Scala la larghezza in base alla modalità
        if base_width is None:
            return None
        if self.keypad_size_mode == "large":
            return int(base_width * 1.2)
        return base_width

    def _apply_keypad_size_mode(self):
        # Applica la dimensione dei pulsanti tastierino
        min_h = self._keypad_button_height()
        for btn in self.code_keypad_buttons:
            btn.setMinimumHeight(min_h)
            base_width = btn.property("base_max_width")
            if isinstance(base_width, int) and base_width > 0:
                btn.setMaximumWidth(self._scale_keypad_width(base_width) or base_width)

    def _on_keypad_size_changed(self):
        # Gestisce il cambio dimensione tastierino
        if not hasattr(self, "keypad_size_selector"):
            return

        selected = self.keypad_size_selector.currentData()
        mode = "large" if selected == "large" else "compact"
        self.keypad_size_mode = mode
        self._save_keypad_size_mode()
        self._apply_keypad_size_mode()

    def _load_keyboard_mode_enabled(self) -> bool:
        # Carica se la modalità solo tastiera è attiva
        settings = self._shortcuts_settings()
        value = settings.value(self.KEYBOARD_MODE_SETTINGS_KEY, "0", type=str)
        return str(value or "0").strip() in {"1", "true", "True", "yes"}

    def _save_keyboard_mode_enabled(self):
        # Salva lo stato della modalità solo tastiera
        settings = self._shortcuts_settings()
        settings.setValue(
            self.KEYBOARD_MODE_SETTINGS_KEY, "1" if self.keyboard_only_mode else "0"
        )

    def _load_timer_sync_with_video(self) -> bool:
        # Carica l'impostazione di sincronizzazione timer con video
        settings = self._shortcuts_settings()
        value = settings.value(self.TIMER_SYNC_WITH_VIDEO_SETTINGS_KEY, "1", type=str)
        return str(value or "1").strip().lower() in {"1", "true", "yes"}

    def _save_timer_sync_with_video(self):
        # Salva l'impostazione di sincronizzazione timer con video
        settings = self._shortcuts_settings()
        settings.setValue(
            self.TIMER_SYNC_WITH_VIDEO_SETTINGS_KEY,
            "1" if self.sync_timer_with_video else "0",
        )

    def _load_default_attack_eval(self) -> str:
        # Carica la valutazione attacco predefinita
        settings = self._shortcuts_settings()
        value = settings.value(self.DEFAULT_ATTACK_EVAL_SETTINGS_KEY, "!", type=str)
        eval_code = str(value or "!").strip()
        return eval_code if eval_code in {"#", "+", "!", "/", "-", "="} else "!"

    def _save_default_attack_eval(self):
        # Salva la valutazione attacco predefinita
        settings = self._shortcuts_settings()
        settings.setValue(self.DEFAULT_ATTACK_EVAL_SETTINGS_KEY, self.default_attack_eval)

    def _load_rx_formation_config(self, scope: str | None = None) -> dict:
        # Carica la configurazione formazioni ricezione
        settings = self._shortcuts_settings()
        if scope == "global" or scope is None:
            key = self.RX_FORMATION_CONFIG_KEY
        else:
            key = f"{self.RX_FORMATION_TEAM_PREFIX}{scope}"
        raw = settings.value(key, "", type=str)
        if not raw:
            return {}
        try:
            import json
            data = json.loads(str(raw))
            if not isinstance(data, dict):
                return {}
            normalized = {}
            for k, v in data.items():
                try:
                    normalized[int(k)] = v
                except (ValueError, TypeError):
                    normalized[k] = v
            if self.formation_manager.is_old_format_config(normalized):
                normalized = self.formation_manager.convert_to_new_format(normalized)
            return normalized
        except Exception:
            return {}

    def _save_rx_formation_config(self, data: dict, scope: str | None = None):
        # Salva la configurazione formazioni ricezione
        settings = self._shortcuts_settings()
        if scope == "global" or scope is None:
            key = self.RX_FORMATION_CONFIG_KEY
        else:
            key = f"{self.RX_FORMATION_TEAM_PREFIX}{scope}"
        import json
        settings.setValue(key, json.dumps(data, ensure_ascii=False))

    def _rx_formation_for_side(self, side: str) -> dict:
        # Restituisce la configurazione ricezione per una squadra
        config = self._load_rx_formation_config("global")
        if config:
            return config
        team_id = self._team_context(side).get("id")
        if team_id:
            team_config = self._load_rx_formation_config(str(team_id))
            if team_config:
                return team_config
        return {}

    def _load_video_screen_index(self) -> int:
        # Carica l'indice del monitor preferito per il video
        settings = self._shortcuts_settings()
        value = settings.value(self.VIDEO_SCREEN_INDEX_SETTINGS_KEY, "0", type=str)
        try:
            return max(0, int(str(value or "0").strip()))
        except Exception:
            return 0

    def _save_video_screen_index(self):
        # Salva l'indice del monitor preferito per il video
        settings = self._shortcuts_settings()
        settings.setValue(
            self.VIDEO_SCREEN_INDEX_SETTINGS_KEY,
            str(max(0, int(self.preferred_video_screen_index))),
        )

    def _hotkey_action_definitions(self) -> list[tuple[str, str, bool]]:
        # Restituisce la lista delle definizioni azioni hotkey
        macro_1 = (
            self.KEYPAD_MACRO_PRESETS[0][0]
            if len(self.KEYPAD_MACRO_PRESETS) > 0
            else "Macro 1"
        )
        macro_2 = (
            self.KEYPAD_MACRO_PRESETS[1][0]
            if len(self.KEYPAD_MACRO_PRESETS) > 1
            else "Macro 2"
        )
        macro_3 = (
            self.KEYPAD_MACRO_PRESETS[2][0]
            if len(self.KEYPAD_MACRO_PRESETS) > 2
            else "Macro 3"
        )
        return [
            ("macro_1", f"Macro: {macro_1}", False),
            ("macro_2", f"Macro: {macro_2}", False),
            ("macro_3", f"Macro: {macro_3}", False),
            ("team_a", "Team prefisso A", True),
            ("team_b", "Team prefisso B", True),
            ("clear_code", "Pulisci input codice", True),
            ("submit_code", "Invia codice", True),
        ]

    def _normalize_hotkey_token(self, token: str | None) -> str | None:
        # Normalizza un token hotkey F1-F12
        value = str(token or "").strip().upper()
        if re.fullmatch(r"F([1-9]|1[0-2])", value):
            return value
        return None

    def _qt_key_to_hotkey_token(self, key: int) -> str | None:
        # Converte un tasto Qt in token hotkey
        for idx in range(1, 13):
            qt_key = getattr(Qt.Key, f"Key_F{idx}", None)
            if qt_key is not None and key == int(qt_key):
                return f"F{idx}"
        return None

    def _default_hotkey_map(self) -> dict[str, str]:
        # Restituisce la mappa hotkey predefinita
        defaults = {}
        valid_actions = {action for action, _, _ in self._hotkey_action_definitions()}
        for action, token in self.HOTKEY_DEFAULTS.items():
            if action in valid_actions:
                normalized = self._normalize_hotkey_token(token)
                if normalized:
                    defaults[action] = normalized
        return defaults

    def _load_hotkey_map(self) -> dict[str, str]:
        # Carica la mappa hotkey salvata
        settings = self._shortcuts_settings()
        serialized = settings.value(self.HOTKEY_MAP_SETTINGS_KEY, "", type=str) or ""

        result = self._default_hotkey_map()
        valid_actions = {action for action, _, _ in self._hotkey_action_definitions()}

        if serialized.strip():
            for line in serialized.splitlines():
                row = line.strip()
                if not row or "|" not in row:
                    continue
                action, token = row.split("|", 1)
                action = action.strip()
                token_norm = self._normalize_hotkey_token(token)
                if action in valid_actions and token_norm:
                    result[action] = token_norm

        return result

    def _save_hotkey_map(self):
        # Salva la mappa hotkey corrente
        settings = self._shortcuts_settings()
        lines = []
        for action, _, _ in self._hotkey_action_definitions():
            token = self.hotkey_map.get(action)
            token_norm = self._normalize_hotkey_token(token)
            if token_norm:
                lines.append(f"{action}|{token_norm}")
        settings.setValue(self.HOTKEY_MAP_SETTINGS_KEY, "\n".join(lines))

    def _hotkey_conflicts(
        self, hotkey_map: dict[str, str] | None = None
    ) -> dict[str, list[str]]:
        # Trova conflitti nella mappa hotkey
        source_map = hotkey_map or self.hotkey_map
        defaults = self._default_hotkey_map()

        token_to_actions: dict[str, list[str]] = {}
        for action, _, _ in self._hotkey_action_definitions():
            token = source_map.get(action) or defaults.get(action)
            token_norm = self._normalize_hotkey_token(token)
            if not token_norm:
                continue
            token_to_actions.setdefault(token_norm, []).append(action)

        return {
            token: actions
            for token, actions in token_to_actions.items()
            if len(actions) > 1
        }

    def _format_hotkey_conflicts(self, conflicts: dict[str, list[str]]) -> str:
        # Formatta i conflitti hotkey in testo leggibile
        if not conflicts:
            return ""

        action_labels = {
            action: label for action, label, _ in self._hotkey_action_definitions()
        }
        lines = []
        for token in sorted(conflicts.keys(), key=lambda t: int(t[1:])):
            labels = [action_labels.get(action, action) for action in conflicts[token]]
            lines.append(f"- {token}: " + ", ".join(labels))
        return "\n".join(lines)

    def _active_hotkey_bindings(self) -> dict[str, str]:
        # Restituisce le associazioni hotkey attive
        bindings = {}
        defaults = self._default_hotkey_map()
        for action, _, _ in self._hotkey_action_definitions():
            token = self.hotkey_map.get(action) or defaults.get(action)
            token_norm = self._normalize_hotkey_token(token)
            if token_norm and token_norm not in bindings:
                bindings[token_norm] = action
        return bindings

    def _hotkeys_to_text(self, hotkey_map: dict[str, str]) -> str:
        # Converte la mappa hotkey in testo modificabile
        rows = [
            "# Una riga per hotkey (formato: azione=Fx)",
            "# Esempio: macro_1=F1",
            "# IMPORTANTE: non assegnare lo stesso tasto a più azioni",
        ]

        for action, label, keyboard_only in self._hotkey_action_definitions():
            token = self._normalize_hotkey_token(hotkey_map.get(action))
            if token is None:
                token = self._default_hotkey_map().get(action, "")
            scope = "solo tastiera" if keyboard_only else "sempre"
            rows.append(f"{action}={token}   # {label} ({scope})")

        return "\n".join(rows)

    def _parse_hotkeys_text(self, text: str) -> dict[str, str]:
        # Analizza il testo della mappa hotkey
        action_aliases = {
            "macro1": "macro_1",
            "macro_1": "macro_1",
            "macro2": "macro_2",
            "macro_2": "macro_2",
            "macro3": "macro_3",
            "macro_3": "macro_3",
            "teama": "team_a",
            "team_a": "team_a",
            "teamb": "team_b",
            "team_b": "team_b",
            "clear": "clear_code",
            "clear_code": "clear_code",
            "submit": "submit_code",
            "submit_code": "submit_code",
        }

        valid_actions = {action for action, _, _ in self._hotkey_action_definitions()}
        parsed = {}

        for raw_line in str(text or "").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue

            line = re.sub(r"\s+#.*$", "", line).strip()
            if not line or "=" not in line:
                continue

            action_part, token_part = line.split("=", 1)
            action_raw = action_part.strip().lower()
            token_raw = token_part.strip()

            action = action_aliases.get(action_raw, action_raw)
            if action not in valid_actions:
                continue

            token = self._normalize_hotkey_token(token_raw)
            if not token:
                continue

            parsed[action] = token

        return parsed

    def _configure_hotkeys_map(self):
        # Mostra il dialogo di configurazione hotkey
        current_text = self._hotkeys_to_text(self.hotkey_map)
        new_text, ok = QInputDialog.getMultiLineText(
            self,
            "Mappa hotkeys",
            "Configura la mappa hotkeys (azioni -> tasti funzione):",
            current_text,
        )
        if not ok:
            return

        parsed = self._parse_hotkeys_text(new_text)
        if not parsed:
            QMessageBox.warning(
                self,
                "Mappa hotkeys non valida",
                "Nessuna associazione valida trovata. Usa formato azione=F1.",
            )
            return

        defaults = self._default_hotkey_map()
        merged = dict(defaults)
        merged.update(parsed)

        conflicts = self._hotkey_conflicts(merged)
        if conflicts:
            conflict_text = self._format_hotkey_conflicts(conflicts)
            QMessageBox.warning(
                self,
                "Conflitto hotkeys",
                "Alcuni tasti funzione sono assegnati a più azioni:\n\n"
                f"{conflict_text}\n\n"
                "Correggi la mappa assegnando un tasto univoco per azione.",
            )
            return

        self.hotkey_map = merged
        self._save_hotkey_map()
        self._update_keyboard_hotkeys_hint()
        self._update_hotkeys_map_label()

    def _reset_hotkeys_map(self):
        # Reimposta la mappa hotkey ai valori predefiniti
        self.hotkey_map = self._default_hotkey_map()
        self._save_hotkey_map()
        self._update_keyboard_hotkeys_hint()
        self._update_hotkeys_map_label()

    def _point_outcome_scope_options(self) -> list[tuple[str, str]]:
        # Restituisce le opzioni di scope per la mappa punti
        return [
            ("global", "Globale"),
            ("match", "Solo match corrente"),
            ("set", "Solo set corrente"),
        ]

    def _load_point_outcome_scope(self) -> str:
        # Carica lo scope della mappa punto
        settings = self._shortcuts_settings()
        value = settings.value(
            self.POINT_OUTCOME_SCOPE_SETTINGS_KEY, "global", type=str
        )
        scope = str(value or "global").strip().lower()
        valid = {key for key, _ in self._point_outcome_scope_options()}
        return scope if scope in valid else "global"

    def _save_point_outcome_scope(self):
        # Salva lo scope della mappa punto
        settings = self._shortcuts_settings()
        settings.setValue(
            self.POINT_OUTCOME_SCOPE_SETTINGS_KEY, self.point_outcome_scope
        )

    def _point_outcome_storage_key(self, scope: str | None = None) -> str:
        # Genera la chiave di archiviazione per la mappa punti
        chosen = str(scope or self.point_outcome_scope or "global").strip().lower()
        if chosen == "match" and self.current_context:
            match_id = self.current_context.get("match_id")
            if match_id is not None:
                return f"{self.POINT_OUTCOME_MAP_MATCH_PREFIX}{match_id}"
        if chosen == "set" and self.current_context:
            match_id = self.current_context.get("match_id")
            set_number = self.current_context.get("set_number")
            if match_id is not None and set_number is not None:
                return f"{self.POINT_OUTCOME_MAP_SET_PREFIX}{match_id}_{set_number}"
        return self.POINT_OUTCOME_MAP_SETTINGS_KEY

    def _load_point_outcome_map(self, scope: str | None = None) -> dict[str, str]:
        # Carica la mappa punto vinto/perso
        settings = self._shortcuts_settings()
        key = self._point_outcome_storage_key(scope)
        serialized = settings.value(key, "", type=str)
        return decode_point_outcome_map(serialized)

    def _save_point_outcome_map(self, scope: str | None = None):
        # Salva la mappa punto vinto/perso
        settings = self._shortcuts_settings()
        lines = []
        for key in sorted(self.point_outcome_map.keys()):
            value = str(self.point_outcome_map.get(key, "none")).strip().lower()
            if value in {"self", "opponent", "none"} and re.fullmatch(
                r"[SREABDF\*][#\+!\-=/*]", key
            ):
                lines.append(f"{key}|{value}")

        storage_key = self._point_outcome_storage_key(scope)
        settings.setValue(storage_key, "\n".join(lines))

    def _configure_point_outcome_map(self):
        # Mostra il dialogo di configurazione mappa punti
        current_text = point_outcome_map_to_text(self.point_outcome_map)
        new_text, ok = QInputDialog.getMultiLineText(
            self,
            "Mappa punto vinto/perso",
            "Configura le regole punto (Skill+Valutazione -> esito)",
            current_text,
        )
        if not ok:
            return

        parsed = parse_point_outcome_map_text(new_text)
        if not parsed:
            QMessageBox.warning(
                self,
                "Mappa non valida",
                "Nessuna regola valida trovata. Usa formato S#=self o R==opponent.",
            )
            return

        self.point_outcome_map = parsed
        self._save_point_outcome_map()

    def _shortcuts_preview_text(self) -> str:
        # Restituisce il testo di anteprima delle scorciatoie
        if not self.code_shortcuts:
            return "Tasti rapidi codifica: -"
        preview = [f"{label}→{token}" for label, token in self.code_shortcuts[:6]]
        suffix = " ..." if len(self.code_shortcuts) > 6 else ""
        return "Tasti rapidi codifica: " + " | ".join(preview) + suffix

    def _hotkeys_preview_text(self) -> str:
        # Restituisce il testo di anteprima delle hotkey
        bindings = self._active_hotkey_bindings()
        if not bindings:
            return "Hotkeys: -"
        action_labels = {
            action: label for action, label, _ in self._hotkey_action_definitions()
        }
        ordered = sorted(bindings.keys(), key=lambda t: int(t[1:]))
        items = [
            f"{tok}={action_labels.get(bindings[tok], bindings[tok])}"
            for tok in ordered
        ]
        return "Hotkeys: " + " | ".join(items)

    def _point_outcome_preview_text(self) -> str:
        # Restituisce il testo di anteprima della mappa punti
        scope_label = dict(self._point_outcome_scope_options()).get(
            self.point_outcome_scope, self.point_outcome_scope
        )
        keys = sorted(self.point_outcome_map.keys())
        if not keys:
            return f"Mappa punti ({scope_label}): -"
        sample = [f"{k}={self.point_outcome_map[k]}" for k in keys[:8]]
        suffix = " ..." if len(keys) > 8 else ""
        return f"Mappa punti ({scope_label}): " + " | ".join(sample) + suffix

    def _configure_rx_formation(self):
        # Mostra il dialogo di configurazione formazioni ricezione
        dialog = QDialog(self)
        dialog.setWindowTitle("Configura formazioni ricezione")
        dialog.setMinimumWidth(750)
        dialog.setMinimumHeight(520)

        layout = QVBoxLayout(dialog)

        cfg = self._load_rx_formation_config("global")
        if not cfg and self.current_context:
            for side in ("home", "away"):
                team = self.current_context.get(f"{side}_team", {})
                tid = team.get("id")
                if tid:
                    team_cfg = self._load_rx_formation_config(str(tid))
                    if team_cfg:
                        logger.debug("migrating team config %s to global", tid)
                        cfg = team_cfg
                        break
        if not cfg:
            scheme = "P-S-C"
            if self.current_context:
                scheme = self.current_context.get("game_method", "P-S-C")
            cfg = self.formation_manager.generate_all_rotations(scheme)
        configs = dict(cfg)

        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setSpacing(8)

        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        top_row.addWidget(QLabel("Rot:"))

        rot_btns = {}
        rot_group = QButtonGroup(page)
        for r in range(1, 7):
            btn = QPushButton(str(r))
            btn.setCheckable(True)
            btn.setFixedSize(34, 30)
            btn.setStyleSheet(
                "QPushButton { font-weight: bold; border-radius: 4px; }"
                "QPushButton:checked { background-color: #3B82F6; color: white; }"
            )
            rot_btns[r] = btn
            rot_group.addButton(btn, r)
            top_row.addWidget(btn)
        rot_btns[1].setChecked(True)

        top_row.addSpacing(12)

        scheme_group = QButtonGroup(page)
        btn_psc = QRadioButton("P-S-C")
        btn_pcs = QRadioButton("P-C-S")
        btn_psc.setChecked(True)
        scheme_group.addButton(btn_psc)
        scheme_group.addButton(btn_pcs)
        top_row.addWidget(btn_psc)
        top_row.addWidget(btn_pcs)

        top_row.addStretch()

        btn_pulisci = QPushButton("Pulisci")
        btn_pulisci.setStyleSheet("QPushButton { color: #DC2626; }")
        top_row.addWidget(btn_pulisci)

        page_layout.addLayout(top_row)

        body_row = QHBoxLayout()

        court = FormationCourtWidget("home", page)
        court.setMinimumSize(280, 280)
        court.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        body_row.addWidget(court, 1)

        page_layout.addLayout(body_row, 1)

        layout.addWidget(page)

        _current_rotation = 1

        def _save_current_rotation(rotation):
            # Salva la rotazione corrente
            nonlocal _current_rotation
            _current_rotation = rotation
            configs[rotation] = court.get_positions()

        def _load_current_rotation(rotation):
            # Carica la rotazione corrente
            court.set_positions(configs.get(rotation, {}))

        def _save_config():
            # Salva la configurazione
            self._save_rx_formation_config(configs, "global")

        def on_rotation(btn_id):
            """Gestisce il cambio rotazione."""
            if btn_id >= 0:
                prev = _current_rotation
                if prev != btn_id:
                    _save_current_rotation(prev)
                _load_current_rotation(btn_id)

        rot_group.idClicked.connect(on_rotation)

        def gen_scheme(scheme):
            """Genera lo schema selezionato."""
            nonlocal _current_rotation
            new_cfg = self.formation_manager.generate_all_rotations(scheme)
            configs.clear()
            configs.update(new_cfg)
            rid = rot_group.checkedId()
            if rid >= 0:
                _current_rotation = rid
            else:
                rid = 1
            _load_current_rotation(rid)
            _save_config()

        btn_psc.clicked.connect(lambda checked: gen_scheme("P-S-C"))
        btn_pcs.clicked.connect(lambda checked: gen_scheme("P-C-S"))

        def on_positions_changed():
            """Gestisce il cambiamento posizioni."""
            rid = rot_group.checkedId()
            if rid >= 0:
                _save_current_rotation(rid)
                _save_config()

        court.positionsChanged.connect(on_positions_changed)

        def on_cell_clicked(nx, ny):
            """Gestisce il click su cella nel campo."""
            rid = rot_group.checkedId()
            if rid < 0:
                return
            menu = QMenu(court)
            for role in self.formation_manager.ROLE_CODES:
                act = menu.addAction(role)
                act.setData(role)
            menu.addSeparator()
            act_clear = menu.addAction("-")
            act_clear.setData(None)
            cx, cy = court._to_canvas(nx, ny)
            action = menu.exec(court.mapToGlobal(QPoint(int(cx), int(cy))))
            if action is None:
                return
            role_data = action.data()
            rd = configs.setdefault(rid, {})
            for old_role in list(rd.keys()):
                ox, oy = rd[old_role]
                if abs(ox - nx) < 0.05 and abs(oy - ny) < 0.05:
                    del rd[old_role]
            if role_data is not None:
                rd[role_data] = (nx, ny)
            court.set_positions(rd)
            _save_config()

        court.cellClicked.connect(on_cell_clicked)

        def on_pulisci():
            """Pulisce la rotazione corrente."""
            rid = rot_group.checkedId()
            if rid >= 0:
                court.clear_positions()
                _save_current_rotation(rid)
                _save_config()

        btn_pulisci.clicked.connect(on_pulisci)

        _load_current_rotation(1)

        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btn_box.rejected.connect(dialog.close)
        layout.addWidget(btn_box)

        dialog.exec()

    def open_settings_dialog(self):
        """Apre il dialogo delle impostazioni di scouting."""
        dialog = QDialog(self)
        dialog.setWindowTitle("Impostazioni Scouting")
        dialog.setMinimumWidth(520)

        layout = QVBoxLayout(dialog)
        layout.setSpacing(8)

        title = QLabel("Configura scorciatoie e logica punteggio")
        title.setStyleSheet("font-weight: bold;")
        layout.addWidget(title)

        lbl_shortcuts = QLabel("")
        lbl_shortcuts.setWordWrap(True)
        lbl_shortcuts.setStyleSheet(f"font-size: 10px; color: {theme.TEXT_MUTED};")
        layout.addWidget(lbl_shortcuts)

        lbl_hotkeys = QLabel("")
        lbl_hotkeys.setWordWrap(True)
        lbl_hotkeys.setStyleSheet(f"font-size: 10px; color: {theme.TEXT_MUTED};")
        layout.addWidget(lbl_hotkeys)

        scope_row = QHBoxLayout()
        scope_row.addWidget(QLabel("Scope mappa punti:"))
        cmb_scope = QComboBox()
        for scope_key, scope_label in self._point_outcome_scope_options():
            cmb_scope.addItem(scope_label, scope_key)
        idx_scope = cmb_scope.findData(self.point_outcome_scope)
        if idx_scope >= 0:
            cmb_scope.setCurrentIndex(idx_scope)
        scope_row.addWidget(cmb_scope)
        scope_row.addStretch()
        layout.addLayout(scope_row)

        chk_sync_timer = QCheckBox("Sincronizza sempre timer scouting con tempo video")
        chk_sync_timer.setChecked(bool(self.sync_timer_with_video))
        layout.addWidget(chk_sync_timer)

        copy_row = QHBoxLayout()
        copy_row.addStretch()
        btn_copy_global = QPushButton("Duplica regole globali → scope corrente")
        copy_row.addWidget(btn_copy_global)
        copy_row.addStretch()
        layout.addLayout(copy_row)

        lbl_points = QLabel("")
        lbl_points.setWordWrap(True)
        lbl_points.setStyleSheet(f"font-size: 10px; color: {theme.TEXT_MUTED};")
        layout.addWidget(lbl_points)

        def refresh_preview_labels():
            """Aggiorna le etichette di anteprima."""
            lbl_shortcuts.setText(self._shortcuts_preview_text())
            lbl_hotkeys.setText(self._hotkeys_preview_text())
            lbl_points.setText(self._point_outcome_preview_text())

            is_global_scope = self.point_outcome_scope == "global"
            btn_copy_global.setEnabled(not is_global_scope)
            btn_copy_global.setToolTip(
                "Seleziona prima scope Match o Set"
                if is_global_scope
                else "Copia la mappa globale nello scope corrente"
            )

        def on_scope_changed():
            """Gestisce il cambio scope mappa punti."""
            selected = cmb_scope.currentData()
            new_scope = str(selected or "global").strip().lower()
            self.point_outcome_scope = new_scope
            self._save_point_outcome_scope()
            self.point_outcome_map = self._load_point_outcome_map()
            refresh_preview_labels()

        def duplicate_global_rules_to_current_scope():
            """Copia le regole globali nello scope corrente."""
            if self.point_outcome_scope == "global":
                QMessageBox.information(
                    dialog,
                    "Scope globale selezionato",
                    "Seleziona prima scope Match o Set per duplicare le regole globali.",
                )
                return

            global_rules = self._load_point_outcome_map("global")
            self.point_outcome_map = dict(global_rules)
            self._save_point_outcome_map()
            refresh_preview_labels()

            scope_label = dict(self._point_outcome_scope_options()).get(
                self.point_outcome_scope, self.point_outcome_scope
            )
            QMessageBox.information(
                dialog,
                "Regole duplicate",
                f"Regole globali copiate nello scope: {scope_label}.",
            )

        cmb_scope.currentIndexChanged.connect(lambda _i: on_scope_changed())
        btn_copy_global.clicked.connect(duplicate_global_rules_to_current_scope)

        def run_and_refresh(callback):
            """Esegue un callback e aggiorna le anteprime."""
            callback()
            refresh_preview_labels()

        def on_sync_timer_changed(state: int):
            """Gestisce il cambio sincronizzazione timer."""
            self.sync_timer_with_video = state == int(Qt.CheckState.Checked)
            self._save_timer_sync_with_video()

        chk_sync_timer.stateChanged.connect(on_sync_timer_changed)

        eval_row = QHBoxLayout()
        eval_row.addWidget(QLabel("Codice attacco predefinito:"))
        cmb_attack_eval = QComboBox()
        for code in ["#", "+", "!", "/", "-", "="]:
            cmb_attack_eval.addItem(code, code)
        idx_eval = cmb_attack_eval.findData(self.default_attack_eval)
        if idx_eval >= 0:
            cmb_attack_eval.setCurrentIndex(idx_eval)
        eval_row.addWidget(cmb_attack_eval)
        eval_row.addStretch()
        layout.addLayout(eval_row)

        def on_attack_eval_changed():
            """Gestisce il cambio valutazione attacco predefinita."""
            selected = cmb_attack_eval.currentData()
            self.default_attack_eval = str(selected or "!")
            self._save_default_attack_eval()

        cmb_attack_eval.currentIndexChanged.connect(lambda _i: on_attack_eval_changed())

        btn_shortcuts = QPushButton("Configura tasti rapidi codifica")
        btn_shortcuts.clicked.connect(
            lambda: run_and_refresh(self._configure_code_shortcuts)
        )
        layout.addWidget(btn_shortcuts)

        btn_shortcuts_reset = QPushButton("Reset tasti rapidi codifica")
        btn_shortcuts_reset.clicked.connect(
            lambda: run_and_refresh(self._reset_code_shortcuts)
        )
        layout.addWidget(btn_shortcuts_reset)

        btn_hotkeys = QPushButton("Mappa hotkeys tastiera")
        btn_hotkeys.clicked.connect(
            lambda: run_and_refresh(self._configure_hotkeys_map)
        )
        layout.addWidget(btn_hotkeys)

        btn_hotkeys_reset = QPushButton("Reset hotkeys tastiera")
        btn_hotkeys_reset.clicked.connect(
            lambda: run_and_refresh(self._reset_hotkeys_map)
        )
        layout.addWidget(btn_hotkeys_reset)

        btn_points = QPushButton("Mappa punto vinto/perso")
        btn_points.clicked.connect(
            lambda: run_and_refresh(self._configure_point_outcome_map)
        )
        layout.addWidget(btn_points)

        btn_rx = QPushButton("Configura formazioni ricezione")
        btn_rx.clicked.connect(
            lambda: run_and_refresh(self._configure_rx_formation)
        )
        layout.addWidget(btn_rx)

        refresh_preview_labels()

        close_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close_box.rejected.connect(dialog.reject)
        close_box.accepted.connect(dialog.accept)
        close_box.button(QDialogButtonBox.StandardButton.Close).clicked.connect(
            dialog.accept
        )
        layout.addWidget(close_box)

        dialog.exec()

    def _update_hotkeys_map_label(self):
        # Aggiorna l'etichetta della mappa hotkey attiva
        if not hasattr(self, "hotkeys_map_label"):
            return

        bindings = self._active_hotkey_bindings()
        token_to_action = {token: action for token, action in bindings.items()}
        action_labels = {
            action: label for action, label, _ in self._hotkey_action_definitions()
        }

        entries = []
        for token in sorted(token_to_action.keys(), key=lambda t: int(t[1:])):
            action = token_to_action[token]
            label = action_labels.get(action, action)
            entries.append(f"{token} → {label}")

        base_text = "Mappa attiva: " + " | ".join(entries)
        conflicts = self._hotkey_conflicts()
        if conflicts:
            base_text += "  |  ⚠ Conflitti: " + self._format_hotkey_conflicts(
                conflicts
            ).replace("\n", " ; ")

        self.hotkeys_map_label.setText(base_text)

    def _update_keyboard_hotkeys_hint(self):
        # Aggiorna il suggerimento hotkey nella UI
        if not hasattr(self, "keyboard_hotkeys_hint"):
            return

        action_labels = {
            action: label for action, label, _ in self._hotkey_action_definitions()
        }
        bindings = self._active_hotkey_bindings()

        ordered_tokens = sorted(bindings.keys(), key=lambda t: int(t[1:]))
        preview = [
            f"{token}={action_labels.get(bindings[token], bindings[token])}"
            for token in ordered_tokens
        ]

        prefix = "Modo tastiera" if self.keyboard_only_mode else "Hotkeys"
        self.keyboard_hotkeys_hint.setText(f"{prefix}: " + " | ".join(preview))

    def _apply_keyboard_mode_ui(self):
        # Applica le modifiche UI per la modalità tastiera
        self._update_keyboard_hotkeys_hint()
        self._update_hotkeys_map_label()

        if hasattr(self, "code_input"):
            if self.keyboard_only_mode:
                self.code_input.setPlaceholderText(
                    "Modo tastiera: digita codice (Invio=Invia, F-keys=azioni)"
                )
            else:
                self.code_input.setPlaceholderText(
                    "Inserisci codice DataVolley (es: a12S#61)"
                )

        if hasattr(self, "btn_toggle_keypad"):
            self.btn_toggle_keypad.setEnabled(not self.keyboard_only_mode)
            if self.keyboard_only_mode:
                self.btn_toggle_keypad.setChecked(False)
                self._toggle_keypad_panel(False)

    def _on_keyboard_mode_changed(self):
        # Gestisce il cambio modalità input tastiera
        if not hasattr(self, "keyboard_mode_selector"):
            return

        selected = self.keyboard_mode_selector.currentData()
        self.keyboard_only_mode = selected == "keyboard"
        self._save_keyboard_mode_enabled()
        self._apply_keyboard_mode_ui()

        if self.keyboard_only_mode and hasattr(self, "code_input"):
            self.code_input.setFocus()

    def _execute_hotkey_action(self, action: str) -> bool:
        # Esegue l'azione associata a un hotkey
        if action.startswith("macro_"):
            try:
                idx = int(action.split("_", 1)[1]) - 1
            except Exception:
                return False
            if 0 <= idx < len(self.KEYPAD_MACRO_PRESETS):
                _, token = self.KEYPAD_MACRO_PRESETS[idx]
                self._apply_macro_preset(token)
                self._feedback_code_submission(True, f"Macro applicata: {token}")
                return True
            return False

        if (
            action in {"team_a", "team_b", "clear_code", "submit_code"}
            and not self.keyboard_only_mode
        ):
            return False

        if action == "team_a":
            self._set_or_replace_team_prefix("A")
            self._feedback_code_submission(True, "Team prefisso: A")
            return True

        if action == "team_b":
            self._set_or_replace_team_prefix("B")
            self._feedback_code_submission(True, "Team prefisso: B")
            return True

        if action == "clear_code":
            if hasattr(self, "code_input"):
                self.code_input.clear()
            self._clear_player_highlight()
            self._feedback_code_submission(True, "Input codice pulito")
            return True

        if action == "submit_code":
            self._register_datavolley_code()
            return True

        return False

    def _handle_function_hotkey(self, key: int) -> bool:
        # Gestisce la pressione di un tasto funzione
        token = self._qt_key_to_hotkey_token(key)
        if token is None:
            return False

        action = self._active_hotkey_bindings().get(token)
        if not action:
            return False

        return self._execute_hotkey_action(action)

    def _shortcuts_to_text(self, shortcuts: list[tuple[str, str]]) -> str:
        # Converte le scorciatoie in testo modificabile
        rows = [
            "# Una riga per bottone (formato: Etichetta=Token)",
            "# Esempio: Battuta=S",
        ]
        for label, token in shortcuts:
            rows.append(f"{label}={token}")
        return "\n".join(rows)

    def _parse_shortcuts_text(self, text: str) -> list[tuple[str, str]]:
        # Analizza il testo delle scorciatoie
        result = []
        for raw_line in str(text or "").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue

            if "=" in line:
                label_part, token_part = line.split("=", 1)
            elif "->" in line:
                label_part, token_part = line.split("->", 1)
            else:
                label_part, token_part = line, line

            label = label_part.strip()
            token = token_part.strip().upper()
            if not label or not token:
                continue

            if not re.fullmatch(r"[A-Z0-9#\+!\-=/\*]{1,4}", token):
                continue

            result.append((label, token))
            if len(result) >= 24:
                break

        return result

    def _save_shortcuts_config(self):
        # Salva la configurazione delle scorciatoie
        settings = self._shortcuts_settings()
        serialized = "\n".join(
            f"{label}|{token}" for label, token in self.code_shortcuts
        )
        settings.setValue(self.SHORTCUTS_SETTINGS_KEY, serialized)

    def _load_shortcuts_config(self) -> list[tuple[str, str]]:
        # Carica la configurazione delle scorciatoie
        settings = self._shortcuts_settings()
        serialized = settings.value(self.SHORTCUTS_SETTINGS_KEY, "", type=str) or ""
        if not serialized.strip():
            return list(self.CODE_SHORTCUTS)

        parsed = []
        for line in serialized.splitlines():
            row = line.strip()
            if not row:
                continue
            if "|" in row:
                label, token = row.split("|", 1)
                label = label.strip()
                token = token.strip().upper()
                if label and token:
                    parsed.append((label, token))

        return parsed or list(self.CODE_SHORTCUTS)

    def _rebuild_code_shortcut_buttons(self):
        # Ricostruisce i pulsanti delle scorciatoie codice
        if not hasattr(self, "shortcuts_layout"):
            return

        while self.shortcuts_layout.count():
            item = self.shortcuts_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        self.code_shortcut_buttons.clear()

        shortcuts = self.code_shortcuts or list(self.CODE_SHORTCUTS)
        for idx, (label, token) in enumerate(shortcuts):
            btn = QPushButton(f"{label} → {token}")
            btn.setMinimumHeight(34)
            btn.clicked.connect(lambda _, t=token: self._insert_code_token(t))
            self.code_shortcut_buttons.append(btn)
            self.shortcuts_layout.addWidget(btn, idx // 4, idx % 4)

    def _configure_code_shortcuts(self):
        # Mostra il dialogo di configurazione scorciatoie
        current_text = self._shortcuts_to_text(self.code_shortcuts)
        new_text, ok = QInputDialog.getMultiLineText(
            self,
            "Configura tasti rapidi",
            "Definisci i bottoni rapidi (una riga per bottone):",
            current_text,
        )
        if not ok:
            return

        parsed = self._parse_shortcuts_text(new_text)
        if not parsed:
            QMessageBox.warning(
                self,
                "Configurazione non valida",
                "Nessun bottone valido trovato. Usa formato Etichetta=Token (es. Battuta=S).",
            )
            return

        self.code_shortcuts = parsed
        self._save_shortcuts_config()
        self._rebuild_code_shortcut_buttons()

    def _reset_code_shortcuts(self):
        # Reimposta le scorciatoie ai valori predefiniti
        self.code_shortcuts = list(self.CODE_SHORTCUTS)
        self._save_shortcuts_config()
        self._rebuild_code_shortcut_buttons()

    def _create_keypad_button(
        self,
        text: str,
        on_click,
        *,
        min_h: int | None = None,
        max_w: int | None = None,
    ) -> QPushButton:
        # Crea un pulsante per il tastierino DataVolley
        btn = QPushButton(text)
        btn.setMinimumHeight(min_h or self._keypad_button_height())

        btn.setProperty("base_max_width", int(max_w or 0))
        scaled_max_w = self._scale_keypad_width(max_w)
        if scaled_max_w is not None:
            btn.setMaximumWidth(scaled_max_w)

        btn.clicked.connect(on_click)
        self.code_keypad_buttons.append(btn)
        return btn

    def _set_or_replace_team_prefix(self, prefix: str):
        # Imposta o sostituisce il prefisso squadra nel codice
        if not hasattr(self, "code_input"):
            return

        current = self.code_input.text().strip().upper()
        if current and current[0] in {"A", "B", "*"}:
            current = current[1:]

        self.code_input.setText(f"{prefix}{current}")
        self.code_input.setFocus()
        self.code_input.setCursorPosition(len(self.code_input.text()))

    def _remove_last_code_char(self):
        # Rimuove l'ultimo carattere dal campo codice
        if not hasattr(self, "code_input"):
            return
        current = self.code_input.text()
        self.code_input.setText(current[:-1])
        self.code_input.setFocus()
        self.code_input.setCursorPosition(len(self.code_input.text()))

    def _apply_macro_preset(self, token: str):
        # Applica un preset macro al campo codice
        if not hasattr(self, "code_input"):
            return

        token = str(token or "").strip().upper()
        if not token:
            return

        current = self.code_input.text().strip().upper()
        base_match = re.match(r"^([AB\*]?\d{0,2})", current)
        base_prefix = base_match.group(1) if base_match else ""

        if base_prefix and len(base_prefix) < len(current):
            self.code_input.setText(f"{base_prefix}{token}")
        elif current and current.isdigit():
            self.code_input.setText(f"{current}{token}")
        elif current and current[0] in {"A", "B", "*"} and len(current) <= 2:
            self.code_input.setText(f"{current}{token}")
        else:
            self.code_input.setText(token)

        self.code_input.setFocus()
        self.code_input.setCursorPosition(len(self.code_input.text()))

    def _create_datavolley_keypad(self, parent_layout: QVBoxLayout):
        # Crea il tastierino DataVolley nella UI
        keypad_group = QGroupBox("Tastierino DataVolley")
        self.datavolley_keypad_group = keypad_group
        keypad_layout = QVBoxLayout(keypad_group)
        keypad_layout.setSpacing(6)

        team_row = QHBoxLayout()
        team_row.addWidget(QLabel("Team:"))
        team_row.addWidget(
            self._create_keypad_button(
                "a", lambda: self._set_or_replace_team_prefix("A"), max_w=44
            )
        )
        team_row.addWidget(
            self._create_keypad_button(
                "b", lambda: self._set_or_replace_team_prefix("B"), max_w=44
            )
        )
        team_row.addWidget(
            self._create_keypad_button(
                "*", lambda: self._set_or_replace_team_prefix("*"), max_w=44
            )
        )
        team_row.addStretch()
        keypad_layout.addLayout(team_row)

        skill_row = QHBoxLayout()
        skill_row.addWidget(QLabel("Skill:"))
        for token in self.KEYPAD_SKILL_TOKENS:
            skill_row.addWidget(
                self._create_keypad_button(
                    token,
                    lambda checked=False, t=token: self._insert_code_token(t),
                    max_w=44,
                )
            )
        skill_row.addStretch()
        keypad_layout.addLayout(skill_row)

        eval_row = QHBoxLayout()
        eval_row.addWidget(QLabel("Val:"))
        for token in self.KEYPAD_EVAL_TOKENS:
            eval_row.addWidget(
                self._create_keypad_button(
                    token,
                    lambda checked=False, t=token: self._insert_code_token(t),
                    max_w=44,
                )
            )
        eval_row.addStretch()
        keypad_layout.addLayout(eval_row)

        macro_row = QHBoxLayout()
        macro_row.addWidget(QLabel("Macro:"))
        for label, token in self.KEYPAD_MACRO_PRESETS:
            btn = self._create_keypad_button(
                label,
                lambda checked=False, t=token: self._apply_macro_preset(t),
                max_w=110,
            )
            btn.setToolTip(f"Imposta codice rapido: {token}")
            macro_row.addWidget(btn)
        macro_row.addStretch()
        keypad_layout.addLayout(macro_row)

        digits_box = QHBoxLayout()
        digits_box.setSpacing(8)

        digits_grid = QGridLayout()
        digits_grid.setSpacing(4)
        for row_idx, row_tokens in enumerate(self.KEYPAD_DIGIT_ROWS):
            for col_idx, token in enumerate(row_tokens):
                btn = self._create_keypad_button(
                    token,
                    lambda checked=False, t=token: self._insert_code_token(t),
                    max_w=44,
                )
                digits_grid.addWidget(btn, row_idx, col_idx)

        digits_box.addLayout(digits_grid)

        actions_col = QVBoxLayout()
        actions_col.setSpacing(4)
        actions_col.addWidget(
            self._create_keypad_button("⌫", self._remove_last_code_char, max_w=76)
        )
        actions_col.addWidget(
            self._create_keypad_button("Pulisci", self.code_input.clear, max_w=76)
        )
        actions_col.addWidget(
            self._create_keypad_button(
                "Invia", self._register_datavolley_code, max_w=76
            )
        )
        actions_col.addStretch()

        digits_box.addLayout(actions_col)
        digits_box.addStretch()
        keypad_layout.addLayout(digits_box)

        keypad_group.setVisible(False)
        parent_layout.addWidget(keypad_group)
        self._apply_keypad_size_mode()

        if hasattr(self, "btn_toggle_keypad"):
            self.btn_toggle_keypad.setChecked(False)
            self._toggle_keypad_panel(False)

    def _insert_code_token(self, token: str):
        # Inserisce un token nel campo codice
        if not hasattr(self, "code_input"):
            return

        current = self.code_input.text().strip()
        if current:
            self.code_input.setText(f"{current}{token}")
        else:
            self.code_input.setText(token)
        self.code_input.setFocus()
        self.code_input.setCursorPosition(len(self.code_input.text()))

    def _append_code_char(self, char: str):
        # Aggiunge un carattere al campo codice
        if not hasattr(self, "code_input"):
            return

        current = self.code_input.text()
        self.code_input.setText(f"{current}{char}")
        self.code_input.setFocus()
        self.code_input.setCursorPosition(len(self.code_input.text()))

    def keyPressEvent(self, event):
        """Gestisce gli eventi di pressione tasti."""
        if not self.current_context or not hasattr(self, "code_input"):
            super().keyPressEvent(event)
            return

        key = event.key()
        if self._handle_function_hotkey(key):
            event.accept()
            return

        mods = event.modifiers()
        if mods & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            super().keyPressEvent(event)
            return

        focus_widget = self.focusWidget()
        if isinstance(focus_widget, QLineEdit) and focus_widget is not self.code_input:
            super().keyPressEvent(event)
            return

        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._register_datavolley_code()
            event.accept()
            return

        if key == Qt.Key.Key_Escape:
            if self._serve_mode_active:
                self._exit_serve_mode()
            if self._attack_mode_active:
                self._exit_attack_mode()
            self._reset_click_scout()
            self.code_input.clear()
            self._clear_player_highlight()
            event.accept()
            return

        if key == Qt.Key.Key_Backspace and focus_widget is not self.code_input:
            current = self.code_input.text()
            self.code_input.setText(current[:-1])
            self.code_input.setCursorPosition(len(self.code_input.text()))
            event.accept()
            return

        text = event.text() or ""
        if text and re.fullmatch(r"[A-Za-z0-9#\+!\-=/\*]", text):
            self._append_code_char(text.upper())
            event.accept()
            return

        super().keyPressEvent(event)

    def _selected_code_team_side(self) -> str:
        # Restituisce la squadra selezionata per il codice
        if hasattr(self, "code_team_selector"):
            selected = self.code_team_selector.currentData()
            if selected in {"home", "away"}:
                return selected
        return "home"

    def _set_code_team_side(self, side: str):
        # Imposta la squadra selezionata per il codice
        if not hasattr(self, "code_team_selector"):
            return

        idx = self.code_team_selector.findData("away" if side == "away" else "home")
        if idx >= 0:
            self.code_team_selector.setCurrentIndex(idx)

    def _persist_current_match_video_path(self, video_path: str | None):
        # Salva il percorso video nel record match
        if self.db is None or not self.current_context or not video_path:
            return

        match_id = self.current_context.get("match_id")
        if match_id is None:
            return

        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import Match

                match = session.query(Match).filter_by(id=int(match_id)).first()
                if match is not None:
                    match.video_path = str(video_path)
        except Exception as e:
            print(f"⚠️ Errore salvataggio video_path match: {e}")

    def _export_dvw(self, skills: list[str] | None = None):
        # Esporta il DVW della partita corrente, completo o filtrato per fondamentale.
        if self.db is None or not self.current_context:
            return
        match_id = self.current_context.get("match_id")
        if not match_id:
            return

        if skills:
            normalized = [s.strip().upper() for s in skills if s and s.strip()]
        else:
            normalized = []
        if normalized:
            default_name = f"partita_{'+'.join(normalized)}.dvw"
        else:
            default_name = "partita.dvw"

        path, _ = QFileDialog.getSaveFileName(
            self, "Esporta DVW", default_name, "DataVolley (*.dvw)"
        )
        if not path:
            return

        try:
            with self.db.session_scope() as session:
                from volleyball_scout.exporters.datavolley import DataVolleyExporter

                DataVolleyExporter(session).export(int(match_id), path, skills=normalized)
            QMessageBox.information(self, "Esporta DVW", f"File salvato in:\n{path}")
        except Exception as e:
            QMessageBox.warning(
                self, "Esporta DVW", f"Errore durante l'esportazione: {e}"
            )
            logger.exception("Errore esportazione DVW match %s", match_id)

    def _export_skill_video(self, skill_letter: str):
        # Crea un montaggio video con la finestra pre/post di ogni evento del fondamentale.
        if self.db is None or not self.current_context:
            return
        match_id = self.current_context.get("match_id")
        if not match_id:
            return

        label = {"S": "Servizio", "R": "Ricezione", "E": "Alzata", "A": "Attacco",
                 "B": "Muro", "D": "Difesa", "F": "Free ball"}.get(
            skill_letter, skill_letter
        )

        with self.db.session_scope() as session:
            from volleyball_scout.core.models import Match, Player, ScoutEvent

            match = session.query(Match).filter_by(id=int(match_id)).first()
            match_video_path = match.video_path if match is not None else None
            event_rows = (
                session.query(ScoutEvent, Player.last_name)
                .outerjoin(Player, ScoutEvent.player_id == Player.id)
                .filter(
                    ScoutEvent.match_id == match_id,
                    ScoutEvent.skill == skill_letter,
                    ScoutEvent.video_timestamp.isnot(None),
                )
                .order_by(ScoutEvent.video_timestamp)
                .all()
            )
            rows = [
                (
                    float(ev.video_timestamp),
                    ev.team_side,
                    int(ev.player.number) if ev.player else None,
                )
                for ev, _last_name in event_rows
            ]
            anchors = [r[0] for r in rows]

        if not match_video_path:
            QMessageBox.information(
                self, "Video fondamentale", "Nessun video impostato per la partita."
            )
            return
        if not anchors:
            QMessageBox.information(
                self,
                "Video fondamentale",
                "Nessun evento sincronizzato per il fondamentale scelto.",
            )
            return

        dialog = QDialog(self)
        dialog.setWindowTitle(f"Montaggio video — {label}")
        form_layout = QVBoxLayout(dialog)
        player_row = QHBoxLayout()
        player_row.addWidget(QLabel("Giocatore:"))
        player_combo = QComboBox()
        player_combo.addItem("Tutti i giocatori", None)
        player_last_names: dict[tuple[str, int], str | None] = {}
        for ev, last_name in event_rows:
            if ev.team_side is not None and ev.player is not None:
                player_last_names.setdefault(
                    (ev.team_side, int(ev.player.number)), last_name
                )
        for side, number in sorted(player_last_names):
            base = f"Casa #{number}" if side == "a" else f"Ospiti #{number}"
            last_name = player_last_names[(side, number)]
            player_combo.addItem(f"{base} {last_name}".strip() if last_name else base, (side, number))
        player_row.addWidget(player_combo)
        form_layout.addLayout(player_row)
        pre_row = QHBoxLayout()
        pre_row.addWidget(QLabel("Pre (s):"))
        pre_spin = QDoubleSpinBox()
        pre_spin.setRange(0.5, 10.0)
        pre_spin.setSingleStep(0.5)
        pre_spin.setValue(3.0)
        pre_row.addWidget(pre_spin)
        form_layout.addLayout(pre_row)
        post_row = QHBoxLayout()
        post_row.addWidget(QLabel("Post (s):"))
        post_spin = QDoubleSpinBox()
        post_spin.setRange(0.5, 10.0)
        post_spin.setSingleStep(0.5)
        post_spin.setValue(3.0)
        post_row.addWidget(post_spin)
        form_layout.addLayout(post_row)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form_layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        pre = pre_spin.value()
        post = post_spin.value()
        selection = player_combo.currentData()
        if selection is None:
            rows_used = rows
        else:
            sel_side, sel_num = selection
            rows_used = [r for r in rows if r[1] == sel_side and r[2] == sel_num]
            if not rows_used:
                QMessageBox.information(
                    self,
                    "Video fondamentale",
                    "Nessun evento sincronizzato per il giocatore scelto.",
                )
                return
        anchors = [r[0] for r in rows_used]

        default_name = (
            f"video_{skill_letter}.mp4"
            if selection is None
            else f"video_{skill_letter}_{sel_num}.mp4"
        )
        path, _ = QFileDialog.getSaveFileName(
            self, "Salva montaggio", default_name, "Video (*.mp4 *.avi)"
        )
        if not path:
            return

        from volleyball_scout.ui.video_compilation_worker import (
            VideoCompilationWorker,
        )

        worker = VideoCompilationWorker(match_video_path, path, anchors, pre, post)
        progress = QProgressDialog(
            f"Creazione montaggio {label}...", "Annulla", 0, 100, self
        )
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)

        def _on_progress(done: int, total: int) -> None:
            progress.setValue(int(done * 100 / total) if total else 0)

        def _on_finished_ok() -> None:
            self._compilation_worker = None
            self._compilation_progress = None
            progress.close()
            QMessageBox.information(
                self, "Video fondamentale", f"Montaggio creato:\n{path}"
            )

        def _on_cancelled() -> None:
            self._compilation_worker = None
            self._compilation_progress = None
            progress.close()

        def _on_failed(msg: str) -> None:
            self._compilation_worker = None
            self._compilation_progress = None
            progress.close()
            QMessageBox.warning(
                self, "Video fondamentale", f"Errore montaggio:\n{msg}"
            )

        worker.progress.connect(_on_progress)
        progress.canceled.connect(worker.request_stop)
        worker.finished_ok.connect(_on_finished_ok)
        worker.cancelled.connect(_on_cancelled)
        worker.failed.connect(_on_failed)

        self._compilation_worker = worker
        self._compilation_progress = progress
        worker.start()

    def _stop_compilation_worker(self):
        if self._compilation_worker is not None:
            self._compilation_worker.request_stop()
            self._compilation_worker.wait(3000)

    def set_video_source(self, source_info: dict | None):
        """Riceve info sorgente video dal player (file/webcam/ip)."""
        self.video_source_info = dict(source_info or {})

        source_type = str(self.video_source_info.get("type", "")).strip()
        source_value = str(self.video_source_info.get("value", "") or "").strip()
        self.video_is_live = source_type in {"webcam", "ip"}

        # Salva path video definitivo quando disponibile (recording) oppure file locale.
        persisted_video_path = ""
        recorded_path_raw = self.video_source_info.get("recorded_path")
        recorded_path = str(recorded_path_raw).strip() if recorded_path_raw else ""
        if recorded_path:
            persisted_video_path = recorded_path
        elif source_type == "file" and source_value:
            persisted_video_path = source_value

        if persisted_video_path:
            if self.current_context is not None:
                self.current_context["video_path"] = persisted_video_path
            self._persist_current_match_video_path(persisted_video_path)

        is_recording = bool(self.video_source_info.get("recording", False))
        if is_recording:
            self.video_timestamp_seconds = 0.0
            if self.sync_timer_with_video:
                self.elapsed_seconds_exact = 0.0
                self.elapsed_seconds = 0
                self.timer_label.setText(self._format_elapsed())
            self._resume_video_seconds = 0.0
            self._last_saved_video_second = 0

        self._update_video_pause_controls()
        self._refresh_video_mode_badge()

        source_type_label = source_type or "-"
        if hasattr(self, "video_placeholder") and self.video_widget is None:
            suffix = " (REC)" if is_recording else ""
            self.video_placeholder.setText(f"Video: {source_type_label}{suffix}")

    def set_video_time(self, seconds: float | None):
        """Aggiorna il timestamp video corrente usato per gli eventi."""
        try:
            self.video_timestamp_seconds = (
                None if seconds is None else max(0.0, float(seconds))
            )
        except Exception:
            self.video_timestamp_seconds = None

        if (
            hasattr(self, "video_placeholder")
            and self.video_widget is None
            and self.video_timestamp_seconds is not None
        ):
            self.video_placeholder.setText(
                f"Video: {self._format_seconds(int(self.video_timestamp_seconds))}"
            )

        if self.video_timestamp_seconds is not None and self.current_context:
            self._resume_video_seconds = self.video_timestamp_seconds
            if self.sync_timer_with_video:
                self.elapsed_seconds_exact = float(self.video_timestamp_seconds)
                self.elapsed_seconds = int(max(0.0, self.elapsed_seconds_exact))
                self.timer_label.setText(self._format_elapsed())

            whole_second = int(self.video_timestamp_seconds)
            if whole_second != self._last_saved_video_second:
                self._save_video_resume_seconds(self.video_timestamp_seconds)
                self._last_saved_video_second = whole_second

        self._highlight_history_by_current_time()

    def _event_video_timestamp(self) -> float:
        """Timestamp evento: preferisce il tempo video, fallback sul timer set."""
        base_time = (
            self.video_timestamp_seconds
            if self.video_timestamp_seconds is not None
            else float(self.elapsed_seconds)
        )

        offset = 0.0
        try:
            offset = float(
                self.current_context.get("video_offset_seconds", 0.0)
                if self.current_context
                else 0.0
            )
        except Exception:
            offset = 0.0

        return max(0.0, base_time + offset)

    def _reset_code_input_feedback_style(self):
        # Ripristina lo stile predefinito del campo codice
        if hasattr(self, "code_input"):
            self.code_input.setStyleSheet("")

    def _feedback_code_submission(self, success: bool, message: str | None = None):
        # Mostra feedback visivo per l'invio codice
        if hasattr(self, "code_input"):
            border_color = "#16A34A" if success else "#DC2626"
            self.code_input.setStyleSheet(
                f"border: 2px solid {border_color}; border-radius: 6px; padding: 4px;"
            )
            QTimer.singleShot(260, self._reset_code_input_feedback_style)

        if message:
            self.subtitle.setText(message)

        QApplication.beep()
        if not success:
            QTimer.singleShot(120, QApplication.beep)

    def _team_context(self, side: str) -> dict:
        # Restituisce il contesto della squadra indicata
        key = "home_team" if side == "home" else "away_team"
        return self.current_context.get(key, {}) if self.current_context else {}

    def _resolve_player_id(
        self, side: str, player_number: str | int | None
    ) -> int | None:
        # Risolve l'ID giocatore dal numero maglia
        if player_number is None:
            return None

        team_data = self._team_context(side)
        number_map = team_data.get("number_to_player_id", {})
        if not isinstance(number_map, dict) or not number_map:
            return None

        raw = str(player_number).strip()
        if not raw:
            return None

        candidates = [raw]
        try:
            as_int = int(raw)
            candidates.append(str(as_int))
            candidates.append(str(as_int).zfill(2))
        except Exception:
            pass

        for key in candidates:
            if key in number_map:
                try:
                    return int(number_map[key])
                except Exception:
                    return None
        return None

    def _clear_player_highlight(self):
        # Rimuove l'evidenziazione da tutti i campi
        if hasattr(self, "home_court"):
            self.home_court.clear_highlight()
        if hasattr(self, "away_court"):
            self.away_court.clear_highlight()

    def _highlight_player_on_courts(self, side: str, player_number: str | None):
        # Evidenzia un giocatore sul campo
        self._clear_player_highlight()
        if not player_number:
            return

        if side == "home" and hasattr(self, "home_court"):
            self.home_court.set_highlight_player(player_number)
        elif side == "away" and hasattr(self, "away_court"):
            self.away_court.set_highlight_player(player_number)

    def _populate_court_from_lineup(self):
        self._tactical_view_active = False
        import json
        match_id = self.current_context.get("match_id")
        set_number = self.current_context.get("set_number")
        if not match_id or not set_number:
            return
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import MatchSet
                ms = (
                    session.query(MatchSet)
                    .filter_by(match_id=match_id, set_number=set_number)
                    .first()
                )
                if not ms:
                    return

                home_nums = {} if not ms.home_lineup else json.loads(ms.home_lineup)
                away_nums = {} if not ms.away_lineup else json.loads(ms.away_lineup)

                home_data = self.current_context.setdefault("home_team", {})
                away_data = self.current_context.setdefault("away_team", {})
                home_name = home_data.get("name", "Casa")
                away_name = away_data.get("name", "Trasferta")

                if home_nums:
                    home_data["lineup"] = home_nums
                if away_nums:
                    away_data["lineup"] = away_nums

                logger.info("Popolamento campo: home=%s away=%s",
                           list(home_nums.values()) if home_nums else "vuoto",
                           list(away_nums.values()) if away_nums else "vuoto")
                print(f"[DEBUG] Popolamento campo: home={list(home_nums.values()) if home_nums else 'vuoto'} away={list(away_nums.values()) if away_nums else 'vuoto'}")

                if hasattr(self, "home_court"):
                    self.home_court.update_lineup(home_name, home_nums)
                if hasattr(self, "away_court"):
                    self.away_court.update_lineup(away_name, away_nums)
                self._sync_formation_view()
        except Exception as e:
            logger.exception("Errore popolamento campo da formazione")

    def _edit_lineups(self):
        """Imposta titoli e libero del set corrente per entrambe le squadre."""
        if self.db is None or not self.current_context:
            QMessageBox.information(
                self, "Formazioni", "Nessuna partita caricata: apri una partita prima."
            )
            return
        home_data = self.current_context.setdefault("home_team", {})
        away_data = self.current_context.setdefault("away_team", {})
        home_roster = self._load_roster_for_team(home_data.get("id"))
        away_roster = self._load_roster_for_team(away_data.get("id"))

        dialog = LineupSetupDialog(
            home_data.get("name", "Casa"),
            away_data.get("name", "Trasferta"),
            home_roster,
            away_roster,
            home_data.get("lineup", {}) or {},
            away_data.get("lineup", {}) or {},
            home_libero=home_data.get("libero"),
            away_libero=away_data.get("libero"),
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._apply_lineups(
            dialog.home_lineup(),
            dialog.away_lineup(),
            dialog.home_libero(),
            dialog.away_libero(),
        )

    def _load_roster_for_team(self, team_id) -> list[dict]:
        """Carica la rosa {number, name, is_libero} di una squadra dal DB."""
        if self.db is None or team_id in (None, ""):
            return []
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import Player
                players = (
                    session.query(Player)
                    .filter_by(team_id=int(team_id))
                    .order_by(Player.number.asc())
                    .all()
                )
                roster = []
                for p in players:
                    if p.number is None:
                        continue
                    roster.append(
                        {
                            "number": int(p.number),
                            "name": (p.last_name or p.first_name or "").strip(),
                            "is_libero": bool(p.is_libero),
                        }
                    )
                return roster
        except Exception:
            logger.exception("Caricamento rosa per formazioni titolari")
            return []

    @staticmethod
    def _normalized_libero_number(value) -> int | str | None:
        num = normalize_lineup_number(value)
        if num is None:
            return None
        try:
            return int(num)
        except Exception:
            return num

    def _apply_lineups(
        self,
        home_lu: dict,
        away_lu: dict,
        home_lib=None,
        away_lib=None,
    ):
        """Applica titoli e libero al contesto, salva nel set e ridipinge i campi."""
        if self.db is None or not self.current_context:
            return
        home_data = self.current_context.setdefault("home_team", {})
        away_data = self.current_context.setdefault("away_team", {})
        home_lu = dict(home_lu or {})
        away_lu = dict(away_lu or {})
        home_data["lineup"] = home_lu
        away_data["lineup"] = away_lu
        home_data["libero"] = self._normalized_libero_number(home_lib)
        away_data["libero"] = self._normalized_libero_number(away_lib)

        self._save_lineups_to_db()
        self._populate_court_from_lineup()
        # _populate_court_from_lineup non sovrascrive current_context quando
        # il DB è vuoto: ripulisce direttamente i lati azzerati.
        if not home_lu:
            self.home_court.update_lineup(
                home_data.get("name", "Casa"), {}, libero=home_data.get("libero")
            )
        if not away_lu:
            self.away_court.update_lineup(
                away_data.get("name", "Trasferta"), {}, libero=away_data.get("libero")
            )
        self._refresh_view()
        self.subtitle.setText(
            "Formazioni aggiornate: "
            f"{len(home_lu)} titolari casa, {len(away_lu)} titolari ospiti."
        )

    def _ensure_set_with_events(self):
        match_id = self.current_context.get("match_id")
        set_number = int(self.current_context.get("set_number", 1) or 1)
        if not match_id:
            return
        try:
            from sqlalchemy import func
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import ScoutEvent, MatchSet
                cnt = session.query(func.count(ScoutEvent.id)).join(
                    MatchSet, ScoutEvent.set_id == MatchSet.id,
                ).filter(
                    ScoutEvent.match_id == match_id,
                    MatchSet.set_number == set_number,
                    ScoutEvent.special_code == 'SK',
                ).scalar()
                if cnt and cnt > 0:
                    return
                first = session.query(MatchSet.set_number).join(
                    ScoutEvent, ScoutEvent.set_id == MatchSet.id,
                ).filter(
                    ScoutEvent.match_id == match_id,
                    ScoutEvent.special_code == 'SK',
                ).order_by(MatchSet.set_number).first()
                if first:
                    self.current_context["set_number"] = first[0]
                    logger.info("Reindirizzamento al set %d (il set %d non ha eventi)", first[0], set_number)
        except Exception as e:
            logger.exception("Errore _ensure_set_with_events")

    def _apply_point_logic(self, side: str) -> dict:
        # Applica la logica punto e side-out
        # Rally boundary: drop the last-actor highlight (kept during a rally,
        # must never leak into the next one).
        self._tactical_view_active = False
        self._clear_player_highlight()
        if getattr(self, "court_change_label", None) is not None and self.court_change_label.isVisible():
            self.court_change_label.setVisible(False)
        score_key = "score_home" if side == "home" else "score_away"
        self.current_context[score_key] = self.current_context.get(score_key, 0) + 1

        sideout = side != self.serving_side
        if sideout:
            self._rotate_team_lineup(side)
            self._apply_serving_side(side)
            self.subtitle.setText(
                "Side-out: cambio palla e rotazione automatica applicata."
            )
        else:
            self.subtitle.setText(
                "Punto diretto: mantiene la battuta la stessa squadra."
            )

        team_name = (
            self.current_context.get("home_team", {}).get("name", "Casa")
            if side == "home"
            else self.current_context.get("away_team", {}).get("name", "Ospiti")
        )

        set_number = int(self.current_context.get("set_number", 1) or 1)
        combined = int(self.current_context.get("score_home", 0)) + int(
            self.current_context.get("score_away", 0)
        )
        court_change = set_number == 5 and combined == 8
        if court_change:
            self._notify_court_change()

        self._autosave_live_state()

        return {
            "side": side,
            "team_name": team_name,
            "sideout": sideout,
            "score_home": int(self.current_context.get("score_home", 0)),
            "score_away": int(self.current_context.get("score_away", 0)),
            "court_change": court_change,
        }

    def _notify_court_change(self):
        # Avviso cambio campo a 8 punti combinati nel 5° set (tie-break)
        combined = int(self.current_context.get("score_home", 0)) + int(
            self.current_context.get("score_away", 0)
        )
        self.subtitle.setText(
            f"⚠️ Cambio campo (8 punti nel 5° set) — {combined} punti totali."
        )
        if hasattr(self, "court_change_label"):
            self.court_change_label.setVisible(True)
            QTimer.singleShot(5000, self.court_change_label.hide)

    def _register_datavolley_code(self):
        # Registra un codice DataVolley inserito
        if not self.current_context:
            return

        if self._is_match_readonly():
            QMessageBox.information(
                self, "Match terminato",
                "Impossibile aggiungere eventi: la partita è terminata.\n"
                "Usa il pulsante 'Modifica' per renderla modificabile."
            )
            return

        if not self._require_initial_service_selected():
            return

        raw_code = self.code_input.text().strip() if hasattr(self, "code_input") else ""
        if not raw_code:
            return

        parsed = parse_datavolley_code(raw_code, self.DATA_VOLLEY_SKILL_ALIASES, self.DATA_VOLLEY_EVALUATIONS)
        if parsed.get("team_side") is None:
            parsed["team_side"] = self._selected_code_team_side()
        if not parsed.get("valid"):
            QMessageBox.warning(
                self,
                "Codice DataVolley non valido",
                str(parsed.get("error") or "Formato non riconosciuto"),
            )
            self._feedback_code_submission(False, "Codice non valido")
            if hasattr(self, "code_input"):
                self.code_input.setFocus()
            return

        # Serve committed: stop the 8s clock (aces, service faults and hand-typed
        # S codes never pass through _exit_serve_mode)
        if parsed.get("skill") == "S":
            self._stop_serve_clock()

        side = parsed.get("team_side", "home")
        self._highlight_player_on_courts(side, parsed.get("player_number"))

        team_name = (
            self.current_context.get("home_team", {}).get("name", "Casa")
            if side == "home"
            else self.current_context.get("away_team", {}).get("name", "Ospiti")
        )

        skill = parsed.get("skill")
        evaluation = parsed.get("evaluation")
        point_side = resolve_point_team_from_evaluation(side, skill, evaluation, self.point_outcome_map, self.DATA_VOLLEY_SKILL_ALIASES)

        snapshot = self._snapshot_state()
        point_result = None
        if point_side is not None:
            point_result = self._apply_point_logic(point_side)
            self._exit_attack_mode()

        history_kind = (
            self.HISTORY_KIND_POINT
            if point_side is not None
            else self.HISTORY_KIND_SKILL
        )

        note_parts = [f"Codice DV: {raw_code}"]
        if parsed.get("player_number"):
            note_parts.append(f"Giocatore #{parsed['player_number']}")
        if point_result is not None:
            note_parts.append(
                f"Punto {point_result['team_name']} ({'side-out' if point_result['sideout'] else 'punto diretto'})"
            )

        player_id = self._resolve_player_id(side, parsed.get("player_number"))

        event_id = self._persist_event(
            team_side=side,
            player_id=player_id,
            skill=skill,
            evaluation=evaluation,
            notes=" | ".join(note_parts),
            kind=history_kind,
            zone_start=parsed.get("zone_start"),
            zone_end=parsed.get("zone_end"),
            attack_combo=parsed.get("attack_combo"),
            set_code=parsed.get("set_code"),
        )

        self.rally_history.append({"snapshot": snapshot, "event_id": event_id})

        history_text = f"{self._format_elapsed()} | {team_name} | {raw_code}"
        score_home = None
        score_away = None
        if point_result is not None:
            score_home = point_result["score_home"]
            score_away = point_result["score_away"]
            history_text = f"{history_text} -> {score_home}-{score_away}"

        set_number = self.current_context.get("set_number")
        self._append_history(
            history_text,
            event_id=event_id,
            kind=history_kind,
            score_home=score_home,
            score_away=score_away,
            set_number=set_number,
        )

        if skill == "S" and point_result is None:
            # Serve committed and rally live: show tactical positions
            self._tactical_view_active = True

        self._refresh_view()
        if event_id is not None:
            self._render_event_on_courts(event_id)
        self._feedback_code_submission(
            True,
            f"Codice registrato: {raw_code}",
        )

        self.code_input.clear()
        self.code_input.setFocus()

        if hasattr(self, "btn_toggle_keypad") and self.btn_toggle_keypad.isChecked():
            self.btn_toggle_keypad.setChecked(False)

    def _is_editing_completed_match(self) -> bool:
        # Verifica se si sta modificando un match terminato
        if not self.current_context:
            return False
        return bool(self.current_context.get("editing_completed_match", False))

    def _is_match_readonly(self) -> bool:
        """Il match è completato e non in modalità modifica."""
        if not self.current_context:
            return True
        if self._is_editing_completed_match():
            return False
        return self.current_context.get("match_status") == "completed"

    def _toggle_edit_match(self):
        """Attiva/Disattiva la modalità modifica per un match terminato."""
        if not self.current_context:
            return

        is_editing = self._is_editing_completed_match()
        if is_editing:
            self.current_context["editing_completed_match"] = False
            self._set_controls_enabled(False)
            self.set_match_mode_badge(
                editing_completed_match=False,
                match_status="completed",
            )
            self.btn_edit_match.setText("Modifica")
        else:
            self.current_context["editing_completed_match"] = True
            self._set_controls_enabled(True)
            self.set_match_mode_badge(
                editing_completed_match=True,
                match_status="completed",
            )
            self.btn_edit_match.setText("Fine modifica")

    def _set_controls_enabled(self, enabled: bool):
        # Abilita o disabilita i controlli della UI
        self.btn_point_home.setEnabled(enabled)
        self.btn_point_away.setEnabled(enabled)
        self.btn_undo.setEnabled(enabled)
        self.btn_finish_set.setEnabled(enabled)
        self.btn_finish_match.setEnabled(
            enabled and not self._is_editing_completed_match()
        )
        self.btn_set_actions.setEnabled(enabled)
        self.home_court.setEnabled(enabled)
        self.away_court.setEnabled(enabled)
        self.btn_timer_toggle.setEnabled(enabled)
        self.btn_timer_reset.setEnabled(enabled)
        if hasattr(self, "btn_pause_video_scout"):
            can_pause_video = (
                enabled
                and self.video_widget is not None
                and not self.video_is_live
                and hasattr(self.video_widget, "set_paused")
            )
            self.btn_pause_video_scout.setEnabled(can_pause_video)
            if not can_pause_video and self.btn_pause_video_scout.isChecked():
                self.btn_pause_video_scout.blockSignals(True)
                self.btn_pause_video_scout.setChecked(False)
                self.btn_pause_video_scout.blockSignals(False)
        if hasattr(self, "btn_position_reception"):
            self.btn_position_reception.setEnabled(enabled)
        if hasattr(self, "btn_formazioni"):
            self.btn_formazioni.setEnabled(enabled)
        if hasattr(self, "btn_edit_lineups"):
            self.btn_edit_lineups.setEnabled(enabled)

        if hasattr(self, "code_team_selector"):
            self.code_team_selector.setEnabled(enabled)
        if hasattr(self, "code_input"):
            self.code_input.setEnabled(enabled)
        if hasattr(self, "btn_send_code"):
            self.btn_send_code.setEnabled(enabled)
        if hasattr(self, "btn_clear_code"):
            self.btn_clear_code.setEnabled(enabled)
        if hasattr(self, "btn_config_shortcuts"):
            self.btn_config_shortcuts.setEnabled(True)
        if hasattr(self, "btn_reset_shortcuts"):
            self.btn_reset_shortcuts.setEnabled(True)
        if hasattr(self, "keypad_size_selector"):
            self.keypad_size_selector.setEnabled(True)
        if hasattr(self, "keyboard_mode_selector"):
            self.keyboard_mode_selector.setEnabled(True)
        if hasattr(self, "btn_config_hotkeys"):
            self.btn_config_hotkeys.setEnabled(True)
        if hasattr(self, "btn_reset_hotkeys"):
            self.btn_reset_hotkeys.setEnabled(True)
        if hasattr(self, "btn_toggle_keypad"):
            self.btn_toggle_keypad.setEnabled(enabled and not self.keyboard_only_mode)
            if not enabled and self.btn_toggle_keypad.isChecked():
                self.btn_toggle_keypad.setChecked(False)

        if hasattr(self, "btn_initial_service_home"):
            self.btn_initial_service_home.setEnabled(
                enabled and not self.initial_service_selected
            )
        if hasattr(self, "btn_initial_service_away"):
            self.btn_initial_service_away.setEnabled(
                enabled and not self.initial_service_selected
            )
        if hasattr(self, "btn_back_to_scouts"):
            self.btn_back_to_scouts.setEnabled(True)

        if hasattr(self, "home_team_label"):
            self.home_team_label.setEnabled(enabled)
        if hasattr(self, "away_team_label"):
            self.away_team_label.setEnabled(enabled)

        for btn in self.skill_buttons:
            btn.setEnabled(enabled)
        for btn in self.code_shortcut_buttons:
            btn.setEnabled(enabled)
        for btn in self.code_keypad_buttons:
            btn.setEnabled(enabled)

        self._update_video_layout_controls()
        self._apply_idle_court_clickability()

    def _timeout_limit_per_set(self) -> int:
        # Restituisce il limite di timeout per set
        try:
            return max(
                1, int(self.current_context.get("timeout_limit_per_set", 2) or 2)
            )
        except Exception:
            return 2

    def _update_timeout_labels(self):
        # Aggiorna le etichette dei timeout
        limit = self._timeout_limit_per_set()
        self.timeout_home_label.setText(
            f"TO Casa: {self.timeouts_used.get('home', 0)}/{limit}"
        )
        self.timeout_away_label.setText(
            f"TO Ospiti: {self.timeouts_used.get('away', 0)}/{limit}"
        )
        self._update_subs_labels()
        self._update_challenges_labels()

    def _subs_limit_per_set(self) -> int:
        # Restituisce il limite di sostituzioni per set (FIVB Rule Tests 2026)
        try:
            return max(
                0, int(self.current_context.get("subs_limit_per_set", 8) or 8)
            )
        except Exception:
            return 8

    def _update_subs_labels(self):
        # Aggiorna le etichette delle sostituzioni
        limit = self._subs_limit_per_set()
        self.subs_home_label.setText(
            f"SUB Casa: {self.subs_used.get('home', 0)}/{limit}"
        )
        self.subs_away_label.setText(
            f"SUB Ospiti: {self.subs_used.get('away', 0)}/{limit}"
        )

    def _challenges_limit_per_set(self) -> int:
        # Restituisce il limite di challenge per set (FIVB Rule Tests 2026)
        try:
            return max(
                0, int(self.current_context.get("challenges_limit_per_set", 2) or 2)
            )
        except Exception:
            return 2

    def _update_challenges_labels(self):
        # Aggiorna le etichette delle challenge
        limit = self._challenges_limit_per_set()
        self.challenges_home_label.setText(
            f"CH Casa: {self.challenges_used.get('home', 0)}/{limit}"
        )
        self.challenges_away_label.setText(
            f"CH Ospiti: {self.challenges_used.get('away', 0)}/{limit}"
        )

    def _update_court_timeouts(self, timeout_home: int, timeout_away: int):
        """Aggiorna pallini e label timeout (punto-nel-tempo nella cronologia)."""
        limit = self._timeout_limit_per_set()
        if hasattr(self, "home_court"):
            self.home_court._timeout_used = timeout_home
            self.home_court._timeout_limit = limit
            self.home_court.update()
        if hasattr(self, "away_court"):
            self.away_court._timeout_used = timeout_away
            self.away_court._timeout_limit = limit
            self.away_court.update()
        self.timeout_home_label.setText(f"TO Casa: {timeout_home}/{limit}")
        self.timeout_away_label.setText(f"TO Ospiti: {timeout_away}/{limit}")

    def _format_seconds(self, total_seconds: int) -> str:
        # Formatta i secondi in MM:SS
        minutes = max(0, int(total_seconds)) // 60
        seconds = max(0, int(total_seconds)) % 60
        return f"{minutes:02d}:{seconds:02d}"

    def _format_elapsed(self) -> str:
        # Restituisce il tempo trascorso formattato
        return self._format_seconds(int(max(0.0, float(self.elapsed_seconds_exact))))

    def _reset_timer_ui(self):
        # Reimposta l'interfaccia del timer
        self.timer_label.setText(self._format_elapsed())
        self.btn_timer_toggle.setText("Avvia timer")

    def _on_timer_tick(self):
        # Gestisce il tick del timer
        self.elapsed_seconds_exact = max(0.0, float(self.elapsed_seconds_exact) + 1.0)
        self.elapsed_seconds = int(self.elapsed_seconds_exact)
        self.timer_label.setText(self._format_elapsed())
        self._highlight_history_by_current_time()

    def _serve_clock_limit(self) -> int:
        # Secondi concessi per eseguire la battuta (FIVB 2025-2028: 8s)
        try:
            return max(1, int(self.current_context.get("serve_clock_seconds", 8)))
        except (TypeError, ValueError):
            return 8

    def _serve_clock_style(self, expired: bool) -> str:
        # Stile del countdown: verde, poi giallo sotto i 3 secondi, rosso a scadenza
        if expired:
            return (
                "font-weight: bold; font-size: 11px; color: #FEE2E2;"
                "background-color: #991B1B; border: none;"
                "border-radius: 8px; padding: 3px 8px;"
            )
        remaining = self._serve_clock_remaining
        color = "#ECFDF5" if remaining > 3.0 else "#FEF3C7"
        bg = "#065F46" if remaining > 3.0 else "#92400E"
        return (
            f"font-weight: bold; font-size: 11px; color: {color};"
            f"background-color: {bg}; border: none;"
            "border-radius: 8px; padding: 3px 8px;"
        )

    def _update_serve_clock_label(self):
        # Aggiorna il testo e lo stile del countdown di battuta
        self.serve_clock_label.setText(f"Serve: {self._serve_clock_remaining:.1f}s")
        self.serve_clock_label.setStyleSheet(
            self._serve_clock_style(self._serve_clock_expired)
        )

    def _start_serve_clock(self):
        # Avvia il countdown di 8 secondi alla battuta
        self._serve_clock_remaining = float(self._serve_clock_limit())
        self._serve_clock_expired = False
        self._update_serve_clock_label()
        self.serve_clock_label.setVisible(True)
        self.serve_clock.start()

    def _stop_serve_clock(self):
        # Ferma e nasconde il countdown di battuta
        self.serve_clock.stop()
        self._serve_clock_expired = False
        self._serve_clock_remaining = 0.0
        self.serve_clock_label.setVisible(False)

    def _on_serve_clock_tick(self):
        # Tick del countdown battuta (100ms); nessuna registrazione automatica
        self._serve_clock_remaining -= 0.1
        if self._serve_clock_remaining > 0.0:
            self._update_serve_clock_label()
            return
        self._serve_clock_remaining = 0.0
        self._serve_clock_expired = True
        self.serve_clock.stop()
        self.serve_clock_label.setText(
            f"Serve clock scaduto ({self._serve_clock_limit()}s)"
        )
        self.serve_clock_label.setStyleSheet(self._serve_clock_style(True))

    def _toggle_timer(self):
        # Avvia o mette in pausa il timer
        if self.timer_running:
            self.timer.stop()
            self.timer_running = False
            self.btn_timer_toggle.setText("Avvia timer")
        else:
            self.timer.start()
            self.timer_running = True
            self.btn_timer_toggle.setText("Pausa timer")

    def _reset_timer(self):
        # Reimposta il timer a zero
        self.elapsed_seconds_exact = 0.0
        self.elapsed_seconds = 0
        self.timer_label.setText(self._format_elapsed())
        self._highlight_history_by_current_time()

    def _refresh_setter_numbers(self):
        # Aggiorna i numeri dei palleggiatori
        for side in ("home", "away"):
            team_data = self._team_context(side)
            lineup_numbers = {
                normalize_lineup_number(v)
                for v in team_data.get("lineup", {}).values()
                if normalize_lineup_number(v) is not None
            }
            explicit = normalize_lineup_number(team_data.get("setter_number"))
            detected = self.formation_manager.detect_setter_number(
                self.current_context.get("match_id"),
                team_data.get("id"),
                lineup_numbers,
                explicit_setter=explicit,
            )
            if detected is not None:
                self.setter_number_by_side[side] = detected
                self._setter_hint_shown[side] = False
            else:
                team_id = team_data.get("id")
                if team_id:
                    settings = self._shortcuts_settings()
                    remembered = settings.value(f"setter_memory_{team_id}", "", type=str)
                    if remembered and remembered in lineup_numbers:
                        self.setter_number_by_side[side] = remembered
                        team_data["setter_number"] = remembered
                        self._setter_hint_shown[side] = False
                        continue
                # Never open a modal here: this runs on every _refresh_view.
                # Keep the last known setter, otherwise hint once without
                # blocking live scouting.
                if self.setter_number_by_side.get(side) is None:
                    self._hint_setter_unconfigured(side)

    def _hint_setter_unconfigured(self, side: str):
        """One-line non-blocking hint when the setter cannot be resolved."""
        if self._setter_hint_shown.get(side):
            return
        self._setter_hint_shown[side] = True
        team_name = self.current_context.get(f"{side}_team", {}).get(
            "name", "Casa" if side == "home" else "Ospiti"
        )
        self.subtitle.setText(
            f"Palleggiatore {team_name} non impostato: configura i ruoli "
            "(pannello Ruoli) per abilitare rotazioni e formazioni."
        )

    def _update_outer_service_hints(self):
        # Aggiorna i suggerimenti servizio esterni
        entries = {
            "home": getattr(self, "home_team_label", None),
            "away": getattr(self, "away_team_label", None),
        }
        for side, label in entries.items():
            if label is None:
                continue

            rotation = self._get_current_rotation(side)
            rotation_str = f"Rot. {rotation}" if rotation is not None else "-"

            team_name = (
                self.current_context.get(f"{side}_team", {}).get("name", "").upper()
                if self.current_context
                else ""
            )

            label.setText(f"{team_name}\n{rotation_str}")
            label.setStyleSheet(
                f"font-size: 10px; font-weight: bold; color: {theme.TEXT};"
                f"border: none;"
                "border-radius: 8px; padding: 6px 4px;"
                f"background-color: {theme.HOME_BG if side == 'home' else theme.AWAY_BG};"
            )

        # Pulsanti BATTUTA laterali
        for side in ("home", "away"):
            btn = getattr(self, f"{side}_battuta_btn", None)
            if btn is None:
                continue
            is_serving = side == self.serving_side
            if is_serving:
                btn.setText("BATTUTA")
                btn.setStyleSheet(
                    f"font-size: 10px; font-weight: bold; color: {theme.ACCENT_TEXT};"
                    f"border: none; border-radius: 8px; padding: 6px 4px;"
                    f"background-color: {theme.ACCENT_DEEP};"
                )
                btn.setVisible(True)
                self._reception_active = True
                self._serve_mode_active = True
            else:
                btn.setVisible(False)

    def _reset_serve_hint(self):
        """Nasconde il pulsante BATTUTA laterale dopo l'atterraggio."""
        side = self._serve_zone_start_side
        if side is None:
            return
        btn = getattr(self, f"{side}_battuta_btn", None)
        if btn is not None:
            btn.setVisible(False)

    def _update_initial_service_controls(self):
        # Aggiorna i controlli della battuta iniziale
        if not hasattr(self, "initial_service_status"):
            return

        enabled = bool(self.current_context)
        lock_selection = self.initial_service_selected

        if hasattr(self, "btn_initial_service_home"):
            self.btn_initial_service_home.setEnabled(enabled and not lock_selection)
        if hasattr(self, "btn_initial_service_away"):
            self.btn_initial_service_away.setEnabled(enabled and not lock_selection)

        if not enabled:
            self.initial_service_status.setText("Seleziona chi batte ad inizio set")
        elif lock_selection:
            team_name = (
                self.current_context.get("home_team", {}).get("name", "Casa")
                if self.serving_side == "home"
                else self.current_context.get("away_team", {}).get("name", "Ospiti")
            )
            self.initial_service_status.setText(
                f"Battuta iniziale impostata: {team_name}"
            )
        else:
            self.initial_service_status.setText("Seleziona chi batte ad inizio set")

    def _set_initial_service(self, side: str):
        # Imposta la squadra al servizio iniziale
        if not self.current_context or self.initial_service_selected:
            return

        self.initial_service_selected = True
        self._apply_serving_side(side)
        self._update_initial_service_controls()

        team_name = (
            self.current_context.get("home_team", {}).get("name", "Casa")
            if self.serving_side == "home"
            else self.current_context.get("away_team", {}).get("name", "Ospiti")
        )
        note = f"Battuta iniziale set: {team_name}"
        self.subtitle.setText(note)

        event_id = self._persist_event(
            team_side=self.serving_side,
            skill="S",
            notes=note,
            kind=self.HISTORY_KIND_SYSTEM,
        )
        self._append_history(
            f"{self._format_elapsed()} | {note}",
            event_id=event_id,
            kind=self.HISTORY_KIND_SYSTEM,
        )

        self._refresh_view()

    def _require_initial_service_selected(self) -> bool:
        # Richiede la selezione della battuta iniziale
        if self.initial_service_selected:
            return True

        QMessageBox.information(
            self,
            "Battuta iniziale non impostata",
            "Seleziona prima la squadra al servizio a inizio set.",
        )
        return False

    def _cell_to_overlay(self, court, pos_code):
        """Converte il centro di una cella in coordinate dell'overlay."""
        center = court.get_cell_center(pos_code)
        if center is None:
            return None
        return QPointF(
            float(court.x() + center.x()),
            float(court.y() + center.y()),
        )

    def _click_in_cell(self, side: str, pos_code: str, click_x: float, click_y: float) -> bool:
        """True se il click cade entro il pallino della cella (niente snap)."""
        court = self.home_court if side == "home" else self.away_court
        center = court.get_cell_center(pos_code)
        if center is None:
            return False
        r = getattr(court, "HIT_RADIUS", 22.0)
        return (click_x - center.x()) ** 2 + (click_y - center.y()) ** 2 <= r * r

    def _get_start_overlay_pos(self):
        """Coordinate del punto di partenza (posizione click sul badge) nell'overlay."""
        if self._serve_start_overlay_pos is not None:
            return QPointF(self._serve_start_overlay_pos)
        # Fallback: centro del badge
        side = self._serve_zone_start_side
        badge = self.home_battuta_btn if side == "home" else self.away_battuta_btn
        center = badge.mapTo(self.courts_container, badge.rect().center())
        return QPointF(float(center.x()), float(center.y()))

    def _get_end_overlay_pos(self, side: str, pos_code: str):
        """Coordinate del punto di arrivo nell'overlay (centro cella)."""
        court = self.home_court if side == "home" else self.away_court
        return self._cell_to_overlay(court, pos_code)

    def _get_click_overlay_pos(self, side: str, click_x: float, click_y: float):
        """Coordinate del click sul campo nell'overlay."""
        court = self.home_court if side == "home" else self.away_court
        return QPointF(
            float(court.x() + click_x),
            float(court.y() + click_y),
        )

    def _on_battuta_badge_clicked(self, side: str):
        """Cliccando sul badge BATTUTA attiva la modalità battuta."""
        logger.debug("_on_battuta_badge_clicked side=%s serve_mode_active=%s", side, self._serve_mode_active)
        if not self.current_context:
            return

        if side != self.serving_side:
            return

        if not self._require_initial_service_selected():
            return

        if self._serve_zone_start is not None:
            self._exit_serve_mode()
            self._refresh_view()
            return

        self._exit_attack_mode()
        self._reset_click_scout()

        self._serve_mode_active = True
        self._serve_flow_engaged = True
        self._start_serve_clock()
        # Single tap: the start is the P1 server position. The player can
        # still override it via Z1/Z5/Z6 or by clicking his own court.
        self._serve_zone_start = self._nearest_serve_zone("P1")
        self._serve_zone_start_side = side
        self._serve_zone_end = None
        self._serve_zone_end_side = None
        self._serve_start_user_set = False

        serving_court = self.home_court if side == "home" else self.away_court
        self._serve_start_overlay_pos = self._cell_to_overlay(serving_court, "P1")
        self._serve_receiver = None
        self._show_reception_eval_buttons(False)

        self.serve_overlay.clear_trajectory()
        self.serve_overlay.setGeometry(self.courts_container.rect())

        # Campi cliccabili subito: si può scegliere la zona anche cliccando
        # sul proprio campo, oltre che coi pulsanti Z1/Z5/Z6
        self.home_court.setClickable(True)
        self.away_court.setClickable(True)
        # Torna alla vista campo se era attiva la vista formazione
        if hasattr(self, "_court_stack") and self._court_stack.currentIndex() != 0:
            self.btn_toggle_court_view.blockSignals(True)
            self._court_stack.setCurrentIndex(0)
            self.btn_toggle_court_view.setChecked(False)
            self.btn_toggle_court_view.setText("Vista formazione")
            self.btn_toggle_court_view.blockSignals(False)

        serving_team = self.current_context.get(f"{side}_team", {}).get(
            "name", "Casa" if side == "home" else "Ospiti"
        )
        self.subtitle.setText(
            f"Battuta {serving_team}: tocca il campo avversario per il "
            "punto d'arrivo"
        )
        self._clear_player_highlight()
        serving_lineup = self._team_context(side).get("lineup", {})
        server_number = normalize_lineup_number(serving_lineup.get("P1"))
        if server_number is not None:
            self._highlight_player_on_courts(side, str(server_number))
        self._refresh_setter_numbers()

        for btn in self._serve_zone_buttons:
            btn.setVisible(True)
        self._serve_zone_label.setVisible(True)

    def _nearest_serve_zone(self, pos_code: str) -> str:
        """Zona di battuta (1/5/6) più vicina alla posizione cliccata."""
        mapping = {
            "P1": "1", "P2": "1",           # lato destro
            "P3": "6",                      # centro
            "P4": "5", "P5": "5", "P6": "6",  # lato sinistro / fondo
        }
        return mapping.get(str(pos_code), "1")

    def _on_serve_zone_selected(self, zone: str):
        if not self._serve_mode_active:
            return
        side = self._serve_zone_start_side
        self._serve_zone_start = zone
        self._serve_start_user_set = True
        # Keep the trajectory anchor glued to the chosen cell (1->P1, 5->P5,
        # 6->P6) instead of the BATTUTA badge.
        anchor = self._zone_to_overlay(side, zone)
        if anchor is not None:
            self._serve_start_overlay_pos = anchor

        serving_team = self.current_context.get(f"{side}_team", {}).get(
            "name", "Casa" if side == "home" else "Ospiti"
        )
        lineup = self._team_context(side).get("lineup", {})
        server_number = normalize_lineup_number(lineup.get("P1")) or ""
        self.subtitle.setText(
            f"Battuta {serving_team} Z{zone}: clicca sul campo per il punto di arrivo"
        )
        self._highlight_player_on_courts(side, server_number)

        for btn in self._serve_zone_buttons:
            btn.setVisible(False)
        self._serve_zone_label.setVisible(False)

        self.home_court.setClickable(True)
        self.away_court.setClickable(True)
        self._update_reception_formation_display()

    def _clear_trajectory_description(self):
        if hasattr(self, "trajectory_desc_label"):
            self.trajectory_desc_label.clear()
            self.trajectory_desc_label.setVisible(False)

    def _show_trajectory_description(self, text: str):
        if not hasattr(self, "trajectory_desc_label"):
            return
        if text:
            self.trajectory_desc_label.setText(text)
            self.trajectory_desc_label.setVisible(True)
        else:
            self._clear_trajectory_description()

    def _exit_serve_mode(self):
        # Esce dalla modalità battuta
        logger.debug("_exit_serve_mode")
        self._stop_serve_clock()
        self._reset_serve_hint()
        self._serve_mode_active = False
        self._serve_flow_engaged = False
        self._reception_active = False
        self._update_reception_formation_display()
        self._serve_zone_start = None
        self._serve_zone_start_side = None
        self._serve_zone_end = None
        self._serve_zone_end_side = None
        self._serve_start_overlay_pos = None
        self._serve_start_user_set = False
        self._serve_receiver = None
        self._show_reception_eval_buttons(False)
        self._apply_idle_court_clickability()
        self._clear_player_highlight()
        self._clear_trajectory_description()
        self.serve_overlay.clear_trajectory()
        for btn in self._serve_zone_buttons:
            btn.setVisible(False)
        self._serve_zone_label.setVisible(False)
        if self.current_context:
            self.subtitle.setText(
                "Seleziona la battuta iniziale per iniziare lo scouting."
                if not self.initial_service_selected
                else "Pronto per scoutizzare."
            )

    def _toggle_attack_mode(self):
        # Attiva o disattiva la modalità attacco
        if not self.current_context or not self.initial_service_selected:
            return
        self._attack_mode_active = not self._attack_mode_active
        if self._attack_mode_active:
            self._reset_click_scout()
            self._attack_side = None
            self._attack_player = None
            self._attack_start_overlay_pos = None
            self._attack_start_zone = None
            self._attack_end_zone = None
            self._attack_end_side = None
            self.serve_overlay.clear_trajectory()
            self.serve_overlay.setGeometry(self.courts_container.rect())
            # Torna alla vista campo se era attiva la vista formazione
            self._force_court_view()
            self.subtitle.setText("Clicca sul giocatore che attacca")
            self.home_court.setClickable(True)
            self.away_court.setClickable(True)
            self._show_attack_formation()
        else:
            self._exit_attack_mode()

    def _force_court_view(self):
        """Garantisce la vista campo (serve/attacco richiedono click sui campi)."""
        if not hasattr(self, "_court_stack"):
            return
        if self._court_stack.currentIndex() != 0:
            self.btn_toggle_court_view.blockSignals(True)
            self._court_stack.setCurrentIndex(0)
            self.btn_toggle_court_view.setChecked(False)
            self.btn_toggle_court_view.setText("Vista formazione")
            self.btn_toggle_court_view.blockSignals(False)

    def _auto_enter_attack_after_reception(self):
        """Dopo una ricezione, entra automaticamente in modalità attacco."""
        if not self.current_context or not self.initial_service_selected:
            return
        self._attack_mode_active = True
        self._attack_side = None
        self._attack_player = None
        self._attack_start_overlay_pos = None
        self._attack_start_zone = None
        self._attack_end_zone = None
        self._attack_end_side = None
        self.serve_overlay.clear_trajectory()
        self.serve_overlay.setGeometry(self.courts_container.rect())
        # Torna alla vista campo se era attiva la vista formazione
        self._force_court_view()
        self.subtitle.setText("Clicca sul giocatore che attacca")
        self.home_court.setClickable(True)
        self.away_court.setClickable(True)
        receiving_side = "away" if self.serving_side == "home" else "home"
        court = self.home_court if receiving_side == "home" else self.away_court
        court.set_reception_positions(None)
        other = self.away_court if receiving_side == "home" else self.home_court
        other.set_reception_positions(None)
        self._show_attack_formation()

    def _exit_attack_mode(self):
        # Esce dalla modalità attacco
        self._clear_attack_formation()
        self._attack_mode_active = False
        self._attack_side = None
        self._attack_player = None
        self._attack_start_overlay_pos = None
        self._attack_start_zone = None
        self._attack_end_zone = None
        self._attack_end_side = None
        self._apply_idle_court_clickability()
        self.serve_overlay.clear_trajectory()
        self._show_attack_eval_buttons(False)
        self._clear_trajectory_description()

    def _reset_attack_state(self):
        """Resetta lo stato attacco ma resta in modalità attacco."""
        self._attack_side = None
        self._attack_player = None
        self._attack_start_overlay_pos = None
        self._attack_start_zone = None
        self._attack_end_zone = None
        self._attack_end_side = None
        self._show_attack_eval_buttons(False)
        self.serve_overlay.clear_trajectory()
        self._clear_player_highlight()
        self._clear_trajectory_description()
        self.subtitle.setText("Clicca sul giocatore che attacca")
        self._show_attack_formation()

    def _on_attack_cell_clicked(self, side: str, pos_code: str, zone: str, click_x: float = 0, click_y: float = 0):
        # Gestisce il click su una cella in modalità attacco

        # Fase 4: tutte le fasi complete → auto-submit con eval predefinito e riparti
        if self._attack_player is not None and self._attack_start_zone is not None and self._attack_end_zone is not None:
            if self._attack_end_side != self._attack_side:
                self._submit_attack_code(self.default_attack_eval)
                self._reset_attack_state()
            else:
                self._show_attack_eval_buttons(True)
                self.subtitle.setText("Scegli la valutazione dell'attacco")
                return

        if self._attack_player is None:
            # Fase 1: seleziona attaccante — serve un giocatore nella cella cliccata
            lineup = self._team_context(side).get("lineup", {})
            player = normalize_lineup_number(lineup.get(pos_code))
            if player is None:
                QMessageBox.warning(
                    self, "Nessun giocatore",
                    "Nessun giocatore in questa posizione.",
                )
                return
            self._attack_side = side
            self._attack_player = player
            self._clear_player_highlight()
            self._highlight_player_on_courts(side, player)
            team_name = self.current_context.get(
                f"{side}_team", {}
            ).get("name", "Casa" if side == "home" else "Ospiti")
            self.subtitle.setText(
                f"Attacco {team_name} #{player}: clicca sul punto di partenza"
            )
        elif self._attack_start_zone is None:
            # Fase 2: zona di partenza — deve essere nel campo dell'attaccante
            if side != self._attack_side:
                QMessageBox.warning(
                    self, "Punto di partenza",
                    "Il punto di partenza deve essere nel campo del giocatore selezionato.",
                )
                return
            self._attack_start_zone = zone
            team_name = self.current_context.get(
                f"{self._attack_side}_team", {}
            ).get("name", "Casa" if self._attack_side == "home" else "Ospiti")
            self.subtitle.setText(
                f"Attacco {team_name} #{self._attack_player}: clicca sul punto di arrivo"
            )
        else:
            # Fase 3: punto di arrivo (posizione click sul campo)
            self._attack_end_zone = zone
            self._attack_end_side = side

            if side == self._attack_side:
                QMessageBox.warning(
                    self, "Traiettoria attacco",
                    "Il punto di arrivo è nel campo dell'attaccante.\n"
                    "Le traiettorie di attacco dovrebbero terminare nel campo avversario,\n"
                    "a meno che non sia un errore (valutazione '=' o '/')."
                )

            start_ov = self._zone_to_overlay(self._attack_side, self._attack_start_zone)
            end_ov = self._zone_to_overlay(side, zone)
            if start_ov is not None and end_ov is not None:
                self.serve_overlay.setGeometry(self.courts_container.rect())
                self.serve_overlay.set_trajectory(start_ov, end_ov)

            end_on_opponent = self._attack_end_side != self._attack_side
            traj_desc = describe_trajectory(self._attack_start_zone, self._attack_end_zone, "A", end_on_opponent_court=end_on_opponent)
            self._show_trajectory_description(f"Attacco: {traj_desc}" if traj_desc else "")

            self.subtitle.setText("Scegli la valutazione dell'attacco")
            self._show_attack_eval_buttons(True)

    def _show_attack_eval_buttons(self, visible: bool):
        # Mostra o nasconde i pulsanti valutazione attacco
        for btn in self._attack_eval_buttons:
            btn.setVisible(visible)
        self._attack_eval_label.setVisible(visible)
        if not visible:
            self._attack_eval_label.setText("  Attacco:")

    def _on_attack_eval_clicked(self, eval_code: str):
        # Gestisce il click su un pulsante valutazione attacco
        if not self._attack_mode_active or self._attack_player is None:
            return
        self._submit_attack_code(eval_code)
        self._reset_attack_state()

    def _submit_attack_code(self, evaluation: str):
        # Invia il codice DataVolley per l'attacco
        if self._attack_end_side == self._attack_side and evaluation not in ("=", "/"):
            QMessageBox.warning(
                self, "Traiettoria non valida",
                "L'attacco termina nel campo dell'attaccante ma la valutazione "
                f"'{evaluation}' non indica un errore.\n"
                "Seleziona '=' (Errore) o '/' (Murato)."
            )
            return
        lineup = self._team_context(self._attack_side).get("lineup", {})
        attacker = normalize_lineup_number(lineup.get(
            find_player_position_in_lineup(lineup, self._attack_player)
        )) or self._attack_player

        code = f"{attacker}A{evaluation}{self._attack_start_zone}{self._attack_end_zone}"
        self._set_code_team_side(self._attack_side)
        self.code_input.setText(code)
        self._register_datavolley_code()

    def _start_click_scout(self, side: str, pos_code: str):
        """Click & Scout: click su un giocatore a riposo -> menu fondamentali."""
        if not self.current_context:
            return
        if self._is_match_readonly():
            self.subtitle.setText(
                "Partita terminata: usa il pulsante 'Modifica' per modificare."
            )
            return
        if not self.initial_service_selected:
            self.subtitle.setText(
                "In attesa del servizio — seleziona prima la squadra "
                "al servizio a inizio set."
            )
            return
        lineup = self._team_context(side).get("lineup", {})
        player = normalize_lineup_number(lineup.get(pos_code))
        if player is None:
            QMessageBox.warning(
                self,
                "Nessun giocatore",
                "Nessun giocatore in questa posizione.",
            )
            return
        self._click_scout = {
            "side": side,
            "player": str(player),
            "skill": None,
            "phase": None,
            "zone_start": pos_code.replace("P", ""),
            "zone_end": None,
            "zone_end_side": None,
            "trajectory": False,
        }
        self._clear_player_highlight()
        self._highlight_player_on_courts(side, str(player))
        self._open_skill_menu(str(player))

    def _open_skill_menu(self, player_number: str):
        """Click & Scout: menu scelta fondamentale al cursore."""
        menu = QMenu(self)
        chosen: list[str] = []
        for label, letter in self.SKILL_CODES.items():
            action = menu.addAction(f"{label} — #{player_number}")
            action.triggered.connect(
                lambda _checked=False, sk=letter: chosen.append(sk)
            )
        menu.exec(QCursor.pos())
        if not chosen:
            self._reset_click_scout()
            return
        self._on_click_scout_skill_selected(chosen[0])

    def _on_click_scout_skill_selected(self, skill_letter: str):
        """Click & Scout: fondamentale scelto (richiamabile senza menu)."""
        cs = self._click_scout
        if cs is None:
            return
        side, player = cs["side"], cs["player"]
        team_name = self.current_context.get(
            f"{side}_team", {}
        ).get("name", "Casa" if side == "home" else "Ospiti")

        if skill_letter == "S":
            if side == self.serving_side:
                self._reset_click_scout()
                self._on_battuta_badge_clicked(side)
            else:
                QMessageBox.information(
                    self, "Battuta",
                    "La battuta spetta all'altra squadra.",
                )
                self._reset_click_scout()
            return

        if skill_letter == "A":
            # Riusa il flusso attacco esistente (start -> end -> eval): la
            # partenza e' la cella del giocatore scelto, resta il solo arrivo.
            self._attack_mode_active = True
            self._attack_side = side
            self._attack_player = player
            attack_start_zone = cs.get("zone_start") or None
            self._attack_start_zone = attack_start_zone
            attack_court = self.home_court if side == "home" else self.away_court
            self._attack_start_overlay_pos = (
                self._cell_to_overlay(attack_court, f"P{attack_start_zone}")
                if attack_start_zone
                else None
            )
            self._attack_end_zone = None
            self._attack_end_side = None
            self._click_scout = None
            self._show_click_scout_eval_bar(False)
            self._highlight_player_on_courts(side, player)
            self.subtitle.setText(
                f"Attacco {team_name} #{player}: tocca il campo per il "
                "punto d'arrivo"
            )
            return

        cs["skill"] = skill_letter
        if skill_letter in ("R", "D"):
            skill_name = "Ricezione" if skill_letter == "R" else "Difesa"
            cs["phase"] = "eval"
            self._click_scout_eval_label.setText(
                f"{skill_name} #{player} (Z{cs['zone_start']}): scegli la valutazione"
            )
            self._show_click_scout_eval_bar(True)
            self.subtitle.setText(
                f"{skill_name} {team_name} #{player}: scegli la valutazione"
            )
        else:
            skill_name = "Alzata" if skill_letter == "E" else "Muro"
            prompt = (
                "clicca la zona di destinazione"
                if skill_letter == "E"
                else "clicca dove va la palla"
            )
            cs["phase"] = "zones"
            self.subtitle.setText(
                f"{skill_name} {team_name} #{player}: {prompt}"
            )

    def _on_click_scout_cell(self, side: str, pos_code: str, zone: str):
        """Click & Scout: fase zone (Alzata/Muro) -> zona di destinazione."""
        cs = self._click_scout
        if cs is None or cs.get("phase") != "zones":
            return
        cs["zone_end"] = zone
        cs["zone_end_side"] = side
        cs["phase"] = "eval"
        skill_name = "Alzata" if cs["skill"] == "E" else "Muro"
        start_ov = self._zone_to_overlay(cs["side"], cs["zone_start"])
        end_ov = self._zone_to_overlay(side, zone)
        if start_ov is not None and end_ov is not None:
            self.serve_overlay.set_trajectory(
                start_ov, end_ov, theme.TRAJECTORY_ACTIVE
            )
            cs["trajectory"] = True
        self._click_scout_eval_label.setText(
            f"{skill_name} #{cs['player']} "
            f"(Z{cs['zone_start']}→Z{zone}): scegli la valutazione"
        )
        self._show_click_scout_eval_bar(True)
        self.subtitle.setText(
            f"{skill_name} #{cs['player']}: scegli la valutazione"
        )

    def _on_click_scout_eval_selected(self, eval_code: str):
        """Click & Scout: pulsante valutazione premuto."""
        self._commit_click_scout(eval_code)

    def _commit_click_scout(self, eval_code: str):
        """Click & Scout: costruisce il codice DataVolley e lo registra."""
        cs = self._click_scout
        if cs is None or cs.get("skill") is None:
            return
        player = cs["player"]
        skill = cs["skill"]
        zone_start = cs.get("zone_start") or ""
        zone_end = cs.get("zone_end") or ""
        if skill in ("E", "B"):
            code = f"{player}{skill}{eval_code}{zone_start}{zone_end}"
        else:
            code = f"{player}{skill}{eval_code}{zone_start}"
        self._set_code_team_side(cs["side"])
        self.code_input.setText(code)
        self._register_datavolley_code()
        self._reset_click_scout()

    def _show_click_scout_eval_bar(self, visible: bool):
        """Click & Scout: mostra/nasconde la barra valutazione."""
        if hasattr(self, "_click_scout_eval_bar"):
            self._click_scout_eval_bar.setVisible(visible)

    def _reset_click_scout(self):
        """Click & Scout: azzera lo stato del flusso guidato."""
        had_trajectory = bool(
            self._click_scout and self._click_scout.get("trajectory")
        )
        self._click_scout = None
        self._show_click_scout_eval_bar(False)
        if had_trajectory and hasattr(self, "serve_overlay"):
            self.serve_overlay.clear_trajectory()
        self._clear_player_highlight()

    def _apply_idle_court_clickability(self):
        """Click & Scout: campi cliccabili a riposo (contesto attivo, no readonly)."""
        if not hasattr(self, "home_court") or not hasattr(self, "away_court"):
            return
        active = bool(self.current_context) and not self._is_match_readonly()
        self.home_court.setClickable(active)
        self.away_court.setClickable(active)

    def _on_court_cell_clicked(self, side: str, pos_code: str, zone: str, click_x: float = 0, click_y: float = 0):
        # Gestisce il click su una cella del campo
        if self._attack_mode_active:
            self._on_attack_cell_clicked(side, pos_code, zone, click_x, click_y)
            return
        # Click & Scout: flusso guidato attivo (fase zone Alzata/Muro)
        if self._click_scout is not None:
            if self._click_scout.get("phase") == "zones":
                self._on_click_scout_cell(side, pos_code, zone)
            else:
                self.subtitle.setText("Seleziona l'esito dalla barra di valutazione")
            return
        """Fase 1: zona d'arrivo. Fase 2: selezione ricevitore."""
        if not self._serve_flow_engaged:
            # Idle: Click & Scout — menu fondamentali sul giocatore cliccato
            self._start_click_scout(side, pos_code)
            return

        # Zona di partenza non ancora scelta: accetta anche il click sul campo
        # invece di obbligare i pulsanti Z1/Z5/Z6. Il click deve pero' cadere
        # dentro una zona: niente snap alla cella piu' vicina.
        if self._serve_zone_start is None:
            if not self._click_in_cell(side, pos_code, click_x, click_y):
                self.subtitle.setText("Clicca all'interno di una zona")
                return
            if side == self._serve_zone_start_side:
                # Click sul proprio campo: usa la zona battuta della cella
                zone_start = self._nearest_serve_zone(pos_code)
                self._on_serve_zone_selected(zone_start)
                self.subtitle.setText(
                    f"Zona {zone_start} registrata — clicca sul campo "
                    "per il punto di arrivo"
                )
                return
            # Click diretto sul campo avversario: zona di partenza default (1)
            self._on_serve_zone_selected("1")
            self.subtitle.setText(
                "Zona 1 registrata — clicca sul campo per il punto di arrivo"
            )
            # e prosegui subito con il punto d'arrivo di questo click

        # BATTUTA single tap pre-set: finche' il giocatore non ha scelto una
        # partenza esplicita, un click sul campo di chi batte reimposta la
        # zona (non conta MAI come punto d'arrivo).
        if (
            self._serve_zone_end is None
            and side == self._serve_zone_start_side
            and not self._serve_start_user_set
        ):
            if not self._click_in_cell(side, pos_code, click_x, click_y):
                self.subtitle.setText("Clicca all'interno di una zona")
                return
            zone_start = self._nearest_serve_zone(pos_code)
            self._on_serve_zone_selected(zone_start)
            self.subtitle.setText(
                f"Zona {zone_start} registrata — clicca sul campo "
                "per il punto di arrivo"
            )
            return

        if self._serve_zone_end is None:
            logger.debug("Phase 1: serve arrival zone pos_code=%s zone=%s side=%s", pos_code, zone, side)
            self._serve_zone_end = zone
            self._serve_zone_end_side = side

            self._reset_serve_hint()

            # Recompute start fresh: stored overlay pos can go stale after relayout.
            start_ov = self._zone_to_overlay(
                self._serve_zone_start_side, self._serve_zone_start
            )
            if start_ov is None and self._serve_start_overlay_pos is not None:
                start_ov = QPointF(self._serve_start_overlay_pos)
            end_ov = self._zone_to_overlay(side, zone)
            if start_ov is not None and end_ov is not None:
                self.serve_overlay.set_trajectory(start_ov, end_ov, theme.TRAJECTORY_ACTIVE)

            # Mostra descrizione traiettoria
            end_on_opponent = side != self.serving_side
            traj_desc = describe_trajectory(self._serve_zone_start, self._serve_zone_end, "S", end_on_opponent_court=end_on_opponent)
            self._show_trajectory_description(f"Battuta: {traj_desc}" if traj_desc else "")

            # Se la battuta cade nel campo del battitore → errore battuta, punto agli avversari
            if side == self.serving_side:
                self.serve_overlay.set_trajectory_color("#EF4444")
                self._submit_serve_error()
                self._exit_serve_mode()
                return

            receiving_side = "away" if self.serving_side == "home" else "home"
            team_name = self.current_context.get(
                f"{receiving_side}_team", {}
            ).get("name", "Ospiti" if receiving_side == "away" else "Casa")
            self.subtitle.setText(
                f"Seleziona il ricevitore cliccando sul campo di {team_name}"
            )
            return

        # --- Fase 2: selezione ricevitore (solo sul campo della squadra in ricezione) ---
        receiving_side = "away" if self.serving_side == "home" else "home"
        if side != receiving_side:
            receiving_name = self.current_context.get(
                f"{receiving_side}_team", {}
            ).get("name", "Ospiti" if receiving_side == "away" else "Casa")
            self.subtitle.setText(
                f"In attesa del servizio — seleziona il ricevitore "
                f"cliccando sul campo di {receiving_name}"
            )
            return

        lineup = self._team_context(side).get("lineup", {})
        receiver_number = normalize_lineup_number(lineup.get(pos_code))
        logger.debug("Phase 2: receiver selection pos_code=%s zone=%s receiver=%s", pos_code, zone, receiver_number)
        if receiver_number is None:
            QMessageBox.warning(
                self, "Nessun giocatore",
                "Nessun giocatore in questa posizione. Seleziona una cella con un giocatore.",
            )
            return

        self._serve_receiver = receiver_number
        self.subtitle.setText(
            f"Ricevitore #{receiver_number} in zona {zone}: scegli la valutazione"
        )
        self._show_reception_eval_buttons(True)

    def _show_reception_eval_buttons(self, visible: bool):
        # Mostra o nasconde i pulsanti valutazione ricezione
        self._eval_label.setVisible(visible)
        for btn in self._reception_eval_buttons:
            btn.setVisible(visible)

    def _on_reception_eval_clicked(self, eval_code: str):
        # Gestisce il click su un pulsante valutazione ricezione
        logger.debug("_on_reception_eval_clicked code=%s receiver=%s", eval_code, self._serve_receiver)
        if not self._serve_mode_active or self._serve_receiver is None:
            return

        if eval_code == "=":
            serve_eval = "#"
            self.serve_overlay.set_trajectory_color(theme.eval_line_color(serve_eval))
            self._submit_serve_and_reception(
                self._serve_receiver, "=", serve_eval
            )
            self._exit_serve_mode()
            self._refresh_view()
        else:
            serve_eval = {"#": "-", "-": "+", "+": "-"}.get(eval_code, "-")
            self.serve_overlay.set_trajectory_color(theme.eval_line_color(serve_eval))
            self._submit_serve_and_reception(
                self._serve_receiver, eval_code, serve_eval
            )
            self._exit_serve_mode()
            self._auto_enter_attack_after_reception()

    def _submit_ace_serve(self):
        """Battuta ace: invia solo S#, niente codice ricezione separato."""
        serving_lineup = self._team_context(self.serving_side).get("lineup", {})
        server_number = normalize_lineup_number(serving_lineup.get("P1")) or ""
        code = f"{server_number}S#{self._serve_zone_start}{self._serve_zone_end}"
        self._set_code_team_side(self.serving_side)
        self.code_input.setText(code)
        self._register_datavolley_code()

    def _submit_serve_error(self):
        """Battuta in rete o fuori: invia S=, punto agli avversari."""
        serving_lineup = self._team_context(self.serving_side).get("lineup", {})
        server_number = normalize_lineup_number(serving_lineup.get("P1")) or ""
        code = f"{server_number}S={self._serve_zone_start}{self._serve_zone_end}"
        self._set_code_team_side(self.serving_side)
        self.code_input.setText(code)
        self._register_datavolley_code()

    def _submit_serve_and_reception(self, receiver_number: str, reception_eval: str, serve_eval: str):
        """Registra sia la battuta (S) che la ricezione (R) con la valutazione data.

        Per R# (ricezione perfetta), assegna il punto alla squadra ricevente tramite
        resolve_point_team_from_evaluation.
        """
        serving_lineup = self._team_context(self.serving_side).get("lineup", {})
        server_number = normalize_lineup_number(serving_lineup.get("P1")) or ""

        serving_side = self.serving_side
        receiving_side = "away" if serving_side == "home" else "home"

        serve_code = f"{server_number}S{serve_eval}{self._serve_zone_start}{self._serve_zone_end}"
        reception_code = f"{receiver_number}R{reception_eval}{self._serve_zone_end}{self._serve_zone_end}"

        # Snapshot BEFORE any changes
        snapshot = self._snapshot_state()

        # 1) Register serve event (no point for S-)
        self._set_code_team_side(serving_side)
        parsed_serve = parse_datavolley_code(
            serve_code, self.DATA_VOLLEY_SKILL_ALIASES, self.DATA_VOLLEY_EVALUATIONS
        )
        if parsed_serve.get("team_side") is None:
            parsed_serve["team_side"] = serving_side

        serve_event_id = self._persist_event(
            team_side=serving_side,
            player_id=self._resolve_player_id(serving_side, parsed_serve.get("player_number")),
            skill=parsed_serve.get("skill"),
            evaluation=parsed_serve.get("evaluation"),
            notes=f"Battuta: {serve_code}",
            kind=self.HISTORY_KIND_SKILL,
            zone_start=parsed_serve.get("zone_start"),
            zone_end=parsed_serve.get("zone_end"),
        )
        self.rally_history.append({"snapshot": deepcopy(snapshot), "event_id": serve_event_id})
        self._append_history(
            f"{self._format_elapsed()} | {self._team_name(serving_side)} | {serve_code}",
            event_id=serve_event_id,
            kind=self.HISTORY_KIND_SKILL,
        )

        # 2) Register reception event
        self._set_code_team_side(receiving_side)
        parsed_recv = parse_datavolley_code(
            reception_code, self.DATA_VOLLEY_SKILL_ALIASES, self.DATA_VOLLEY_EVALUATIONS
        )
        if parsed_recv.get("team_side") is None:
            parsed_recv["team_side"] = receiving_side

        point_side: str | None = resolve_point_team_from_evaluation(
            receiving_side,
            parsed_recv.get("skill"),
            parsed_recv.get("evaluation"),
            self.point_outcome_map,
            self.DATA_VOLLEY_SKILL_ALIASES,
        )

        # Snapshot BEFORE point logic (for undo)
        pre_point_snapshot = self._snapshot_state()

        point_result = None
        if point_side is not None:
            point_result = self._apply_point_logic(point_side)

        recv_event_id = self._persist_event(
            team_side=receiving_side,
            player_id=self._resolve_player_id(receiving_side, parsed_recv.get("player_number")),
            skill=parsed_recv.get("skill"),
            evaluation=parsed_recv.get("evaluation"),
            notes=f"Ricezione: {reception_code}"
            + (f" | Punto {point_result['team_name']}" if point_result else ""),
            kind=self.HISTORY_KIND_POINT if point_result else self.HISTORY_KIND_SKILL,
            zone_start=parsed_recv.get("zone_start"),
            zone_end=parsed_recv.get("zone_end"),
        )

        self.rally_history.append({"snapshot": pre_point_snapshot, "event_id": recv_event_id})

        score_text = (
            f" -> {point_result['score_home']}-{point_result['score_away']}"
            if point_result
            else ""
        )
        self._append_history(
            f"{self._format_elapsed()} | {self._team_name(receiving_side)} | {reception_code}{score_text}",
            event_id=recv_event_id,
            kind=self.HISTORY_KIND_POINT if point_result else self.HISTORY_KIND_SKILL,
        )

        self.subtitle.setText(
            f"Battuta {serve_code} | Ricezione {reception_code}"
            + (f" | Punto {point_result['team_name']}" if point_result else "")
        )
        if point_result is None and serve_event_id is not None:
            # Click&Scout serve flow: rally live, show tactical positions
            self._tactical_view_active = True
        self._refresh_view()
        self.code_input.clear()
        self.code_input.setFocus()

    def _team_name(self, side: str) -> str:
        # Restituisce il nome della squadra per il lato
        if not self.current_context:
            return "Casa" if side == "home" else "Ospiti"
        return self.current_context.get(
            f"{side}_team", {}
        ).get("name", "Casa" if side == "home" else "Ospiti")

    def _open_formation_editor(self):
        # Apre l'editor formazioni ricezione
        from volleyball_scout.ui.formation_editor import FormationEditorDialog

        if not self.current_context:
            return

        # Solo la squadra in ricezione (quella che NON batte)
        side = "away" if self.serving_side == "home" else "home"
        logger.debug("_open_formation_editor side=%s serving_side=%s", side, self.serving_side)
        team_name = self.current_context.get(f"{side}_team", {}).get(
            "name", "Ospiti" if side == "away" else "Casa"
        )
        line_numbers = lineup_numbers_for_side(self._team_context(side).get("lineup", {}))
        if not line_numbers:
            return

        formations = self._formations_by_rotation.get(side, {})
        logger.debug("existing formations for %s: %s", side, sorted(formations.keys()) if formations else "{}")
        dialog = FormationEditorDialog(
            team_name=team_name,
            team_side=side,
            players=line_numbers,
            formations=formations,
            parent=self,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._formations_by_rotation[side] = dialog.get_formations()
            logger.debug("formations saved for %s: rotations=%s",
                          side, sorted(self._formations_by_rotation[side].keys()))
            if self.current_context.get("match_id") and self.current_context.get("set_number"):
                self.formation_manager.save_formations(
                    side,
                    self.current_context.get("match_id"),
                    self.current_context.get("set_number"),
                    self._formations_by_rotation.get(side, {}),
                )

        self._update_outer_service_hints()
        self._update_reception_formation_display()

    def _get_current_rotation(self, side: str) -> int | None:
        """Restituisce la rotazione corrente (1-6) per la squadra indicata."""
        lineup = self._team_context(side).get("lineup", {})
        setter = self.setter_number_by_side.get(side)
        if setter is None:
            return None
        from volleyball_scout.core.rotation import get_current_rotation
        return get_current_rotation(lineup, setter)

    def _prompt_for_setter(self, side: str) -> str | None:
        """Chiede all'utente chi è il palleggiatore se non è già registrato."""
        team_name = (
            self.current_context.get(f"{side}_team", {}).get("name", "Casa" if side == "home" else "Ospiti")
            if self.current_context
            else ("Casa" if side == "home" else "Ospiti")
        )
        lineup = self._team_context(side).get("lineup", {})
        player_numbers = sorted(
            set(
                normalize_lineup_number(v)
                for v in lineup.values()
                if normalize_lineup_number(v) is not None
            )
        )
        if not player_numbers:
            return None

        number, ok = QInputDialog.getItem(
            self, f"Palleggiatore {team_name}",
            f"Chi è il palleggiatore di {team_name}?",
            [f"#{n}" for n in player_numbers],
            editable=False,
        )
        if ok and number:
            number = number.lstrip("#")
            self.setter_number_by_side[side] = number
            team_id = self._team_context(side).get("id")
            if team_id:
                settings = self._shortcuts_settings()
                settings.setValue(f"setter_memory_{team_id}", number)
            return number
        return None

    def _show_attack_formation(self):
        # Mostra la formazione di attacco sul campo
        if not self.current_context or not self._attack_mode_active:
            return
        attacking_side = "away" if self.serving_side == "home" else "home"
        self._apply_scheme_formation(attacking_side)

    def _apply_scheme_formation(self, side: str):
        # Applica la formazione schema per la rotazione
        court = self.home_court if side == "home" else self.away_court
        rotation = self._get_current_rotation(side)
        if rotation is None:
            court.set_reception_positions(None)
            return
        team_id = self._team_context(side).get("id")
        method_by_team = self.current_context.get("game_method_by_team", {})
        scheme = method_by_team.get(str(team_id), "P-S-C")
        formation = self.formation_manager.generate_formation_from_scheme(scheme, rotation)
        lineup_raw = self._team_context(side).get("lineup", {})
        lineup = {
            pos: normalize_lineup_number(num)
            for pos, num in lineup_raw.items()
            if normalize_lineup_number(num) is not None
        }
        libero_num = normalize_lineup_number(self._team_context(side).get("libero"))
        roles = self.formation_manager.get_player_roles(
            self.current_context.get("match_id"), team_id
        )
        setter_num = self.setter_number_by_side.get(side)
        player_role_map = self.formation_manager._map_players_to_role_codes(
            lineup, roles, libero_num, known_setter=setter_num
        )
        role_to_player = {v: k for k, v in player_role_map.items()}
        positions = {}
        for role_code, xy in formation.items():
            player_num = role_to_player.get(role_code)
            if player_num:
                positions[player_num] = xy
        if len(positions) < 5:
            court.set_reception_positions(None)
            return
        if side == "away":
            positions = {k: (1.0 - v[0], 1.0 - v[1]) for k, v in positions.items()}
        court.set_reception_positions(positions)

    def _clear_attack_formation(self):
        # Pulisce le formazioni di attacco dai campi
        self.home_court.set_reception_positions(None)
        self.away_court.set_reception_positions(None)

    def _update_reception_formation_display(self):
        """Disegna le formazioni di ricezione sui campi.

        La squadra in ricezione mostra sempre la propria formazione di ricezione
        (sia durante la modalità battuta sia tra un rally e l'altro).
        In modalità attacco i campi mostrano invece la formazione d'attacco.
        """
        if not self.current_context:
            logger.debug("update_reception_formation_display: no context")
            return

        logger.debug("update_reception_formation_display serve_mode=%s reception_active=%s serving=%s",
                      self._serve_mode_active, self._reception_active, self.serving_side)

        # In modalità attacco la formazione d'attacco ha la precedenza
        if self._attack_mode_active:
            # update_lineup() clears cached reception positions: re-apply the
            # attack scheme formation so it survives a court refresh.
            self._show_attack_formation()
            return

        self._clear_attack_formation()

        for side in ("home", "away"):
            court = self.home_court if side == "home" else self.away_court
            if side == self.serving_side:
                court.set_reception_positions(None)
                continue
            rotation = self._get_current_rotation(side)
            if rotation is None:
                # Palleggiatore non impostato: mostra comunque una formazione
                # plausibile con la rotazione di default invece della griglia
                self.reception_rotation_hint[side] = "-"
                rotation = 1
            else:
                self.reception_rotation_hint[side] = str(rotation)
            logger.debug("%s rotation=%s", side, rotation)

            formations = self._formations_by_rotation.get(side, {})
            logger.debug("%s saved formations keys=%s", side, sorted(formations.keys()) if formations else "{}")
            positions = formations.get(rotation)
            if positions:
                logger.debug("%s using saved formation for rot %s: %s", side, rotation, positions)
                first_key = next(iter(positions), None)
                if first_key is not None and not first_key.lstrip("-").isdigit():
                    lineup_raw = self._team_context(side).get("lineup", {})
                    lineup = {
                        pos: normalize_lineup_number(num)
                        for pos, num in lineup_raw.items()
                        if normalize_lineup_number(num) is not None
                    }
                    libero_num = normalize_lineup_number(self._team_context(side).get("libero"))
                    setter_num = self.setter_number_by_side.get(side)
                    team_id = self._team_context(side).get("id")
                    roles = self.formation_manager.get_player_roles(
                        self.current_context.get("match_id"), team_id
                    )
                    player_role_map = self.formation_manager._map_players_to_role_codes(
                        lineup, roles, libero_num, known_setter=setter_num
                    )
                    role_to_player = {v: k for k, v in player_role_map.items()}
                    converted = {}
                    for key, xy in positions.items():
                        player_num = role_to_player.get(key, key)
                        converted[player_num] = xy
                    if len(converted) >= 5:
                        court.set_reception_positions(converted)
                        continue
                else:
                    court.set_reception_positions(positions)
                    continue

            lineup_raw = self._team_context(side).get("lineup", {})
            lineup = {
                pos: normalize_lineup_number(num)
                for pos, num in lineup_raw.items()
                if normalize_lineup_number(num) is not None
            }
            logger.debug("%s lineup=%s", side, lineup)
            setter_number = self.setter_number_by_side.get(side)
            team_id = self._team_context(side).get("id")
            roles = self.formation_manager.get_player_roles(
                self.current_context.get("match_id"), team_id
            )
            logger.debug("%s setter=%s roles=%s", side, setter_number, roles)
            libero_number = normalize_lineup_number(
                self._team_context(side).get("libero")
            )
            rx_config = self._rx_formation_for_side(side)
            if not rx_config:
                default_scheme = "P-S-C"
                team_id = self._team_context(side).get("id")
                if team_id:
                    method_by_team = self.current_context.get("game_method_by_team", {})
                    default_scheme = method_by_team.get(str(team_id), "P-S-C")
                rx_config = self.formation_manager.generate_all_rotations(default_scheme)
            if rx_config:
                config_positions = self.formation_manager.resolve_formation_player_assignments(
                    lineup, roles, rx_config, rotation, libero_number,
                    known_setter=setter_number,
                )
                if config_positions:
                    pos = config_positions
                    if side == "away":
                        pos = {k: (1.0 - v[0], 1.0 - v[1]) for k, v in pos.items()}
                    logger.debug("%s using rx_config positions rot=%s: %s", side, rotation, pos)
                    court.set_reception_positions(pos)
                    continue
                logger.debug("%s rx_config resolve returned None for rot=%s", side, rotation)

            # Fallback: position by lineup order with setter at zone 2
            lineup_positions = {}
            positions_order = ["P1", "P2", "P3", "P4", "P5", "P6"]
            # zone indices in ZONE_POSITIONS: 0=P1, 1=P2, 2=P3, 3=P4, 4=P5, 5=P6
            # assign setter to zone 2 (index 1), remaining players fill rest in order
            setter_found = False
            player_list = []
            for pc in positions_order:
                pn = lineup.get(pc)
                if pn:
                    if setter_number and pn == setter_number:
                        lineup_positions[pn] = self.formation_manager.ZONE_POSITIONS[1]
                        setter_found = True
                    else:
                        player_list.append(pn)
            if len(player_list) + (1 if setter_found else 0) >= 5:
                remaining_indices = [i for i in range(6) if i != 1]
                for i, pn in enumerate(player_list):
                    if i < len(remaining_indices):
                        lineup_positions[pn] = self.formation_manager.ZONE_POSITIONS[remaining_indices[i]]
                pos = lineup_positions
                if side == "away":
                    pos = {k: (1.0 - v[0], 1.0 - v[1]) for k, v in pos.items()}
                logger.debug("%s using lineup-order fallback: %s", side, pos)
                court.set_reception_positions(pos)
                continue

            game_method_by_team = self.current_context.get("game_method_by_team", {})
            auto_positions = self.formation_manager.auto_generate_reception_positions(
                lineup, setter_number, roles, team_id, game_method_by_team, libero_number
            )
            if auto_positions:
                pos = auto_positions
                if side == "away":
                    pos = {k: (1.0 - v[0], 1.0 - v[1]) for k, v in pos.items()}
                logger.debug("%s using auto-generation: %s", side, pos)
                court.set_reception_positions(pos)
            elif self.reception_manual_positions.get(side):
                logger.debug("%s using manual positions: %s", side, self.reception_manual_positions[side])
                court.set_reception_positions(self.reception_manual_positions[side])
            else:
                logger.debug("%s no positions available, clearing", side)
                court.set_reception_positions(None)

    def _position_reception_with_prompt(self):
        # Posiziona la ricezione con dialogo di scelta
        if not self.current_context:
            return

        options = ["Auto (squadra in ricezione)", "Casa", "Ospiti"]
        selected, ok = QInputDialog.getItem(
            self,
            "Posizionamento ricezione",
            "Seleziona la squadra da posizionare in ricezione:",
            options,
            0,
            False,
        )
        if not ok:
            return

        if selected == "Casa":
            side = "home"
        elif selected == "Ospiti":
            side = "away"
        else:
            if not self._require_initial_service_selected():
                return
            side = "away" if self.serving_side == "home" else "home"

        side = "away" if side == "away" else "home"
        players = lineup_numbers_for_side(self._team_context(side).get("lineup", {}))
        if not players:
            QMessageBox.warning(
                self,
                "Formazione non disponibile",
                "Non ci sono giocatori in campo da posizionare.",
            )
            return

        team_name = (
            self.current_context.get("home_team", {}).get("name", "Casa")
            if side == "home"
            else self.current_context.get("away_team", {}).get("name", "Ospiti")
        )
        existing_positions = self.reception_manual_positions.get(side, {})
        lineup_positions = self._team_context(side).get("lineup", {})

        dialog = ReceptionPositionDialog(
            team_name=team_name,
            team_side=side,
            players=players,
            initial_positions=existing_positions,
            lineup_positions=lineup_positions,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        placed_positions = dialog.positions()
        self.reception_manual_positions[side] = dict(placed_positions)
        if self.current_context is not None:
            self.formation_manager.save_reception_positions(
                side,
                self.current_context.get("match_id"),
                self.current_context.get("set_number"),
                self.reception_manual_positions[side],
                self._shortcuts_settings(),
                self.RECEPTION_MEMORY_SETTINGS_PREFIX,
            )
            self.current_context["reception_manual_positions"] = {
                "home": dict(self.reception_manual_positions.get("home", {})),
                "away": dict(self.reception_manual_positions.get("away", {})),
            }

        placed_count = len(placed_positions)
        self.reception_rotation_hint[side] = f"Rx manuale ({placed_count})"

        note = f"Posizionata ricezione {team_name}: {placed_count} giocatori posizionati manualmente"
        self.subtitle.setText(note)

        event_id = self._persist_event(
            team_side=side,
            skill="R",
            notes=note,
            kind=self.HISTORY_KIND_SYSTEM,
        )
        self._append_history(
            f"{self._format_elapsed()} | {note}",
            event_id=event_id,
            kind=self.HISTORY_KIND_SYSTEM,
        )

        self._update_outer_service_hints()

    def _resolve_serving_side(self, context: dict) -> str:
        # Determina il lato al servizio dal contesto
        away_id = context.get("away_team", {}).get("id")
        serving_team_id = context.get("serving_team_id")

        if serving_team_id is not None and serving_team_id == away_id:
            return "away"
        return "home"

    def _apply_serving_side(self, side: str):
        # Applica il lato al servizio
        self.serving_side = "away" if side == "away" else "home"

        if self.current_context:
            if self.serving_side == "away":
                self.current_context["serving_team_id"] = self.current_context.get(
                    "away_team", {}
                ).get("id")
            else:
                self.current_context["serving_team_id"] = self.current_context.get(
                    "home_team", {}
                ).get("id")

        self._set_code_team_side(self.serving_side)
        self._update_outer_service_hints()

    def _rotate_team_lineup(self, side: str):
        """Ruota la lineup usando la utility condivisa core."""
        if not self.current_context:
            return

        team_key = "home_team" if side == "home" else "away_team"
        team_data = self.current_context.get(team_key, {})
        lineup = dict(team_data.get("lineup", {}))

        # Auto-revert libero se la rotazione lo porterebbe in prima linea
        reverted = self._auto_revert_libero_if_needed(side, lineup)

        rotated = rotate_lineup_clockwise(lineup)
        team_data["lineup"] = rotated

        # The replaced player's original slot moves with the rotation
        record = self._libero_active_player.get(side)
        if record:
            new_pos = ROTATION_POSITION_MAP.get(record.get("pos"))
            if new_pos:
                record["pos"] = new_pos
        self._save_lineups_to_db()

    def _auto_revert_libero_if_needed(self, side: str, lineup: dict) -> bool:
        """Reverta il libero se dopo la rotazione finirebbe in prima linea. Restituisce True se ha revertato."""
        record = self._libero_active_player.get(side)
        if record is None:
            return False

        libero_num = normalize_lineup_number(
            self.current_context.get(f"{side}_team", {}).get("libero")
        )
        if libero_num is None:
            return False

        current_pos = None
        for pos_code, num in lineup.items():
            if normalize_lineup_number(num) == libero_num:
                current_pos = pos_code
                break
        if current_pos is None:
            return False

        rotation_map = ROTATION_POSITION_MAP
        new_pos = rotation_map.get(current_pos)
        if new_pos is None:
            return False

        front_row = ("P2", "P3", "P4")
        if new_pos not in front_row:
            return False

        replaced_player = record.get("player")
        if not replaced_player:
            self._libero_active_player[side] = None
            return False

        # The replaced player returns to his original (memorized) slot
        slot = self._libero_revert_slot(side, lineup, record) or current_pos
        lineup[slot] = replaced_player
        self._libero_active_player[side] = None

        team_name = self.current_context.get(f"{side}_team", {}).get("name", "")
        note = f"Libero {team_name}: rientro automatico #{replaced_player} (rotazione)"
        event_id = self._persist_event(
            team_side=side,
            notes=note,
            kind=self.HISTORY_KIND_SYSTEM,
        )
        self.subtitle.setText(note)
        self._append_history(
            f"{self._format_elapsed()} | {note}",
            event_id=event_id,
            kind=self.HISTORY_KIND_SYSTEM,
        )
        self._flash_cell(side, slot)
        return True

    def _flash_cell(self, side: str, pos_code: str):
        """Lampeggia una cella per 1 secondo."""
        court = self.home_court if side == "home" else self.away_court
        if hasattr(court, "flash_position"):
            court.flash_position(pos_code)

    def _align_lineup_to_server(self, side: str, player_number: str):
        """Ruota la lineup del battitore finché non è in P1; allinea anche la ricevente
        in base al suo ultimo servizio."""
        from volleyball_scout.core.rotation import rotate_lineup_clockwise

        # --- Allinea squadra al servizio (battitore in P1) ---
        team_key = "home_team" if side == "home" else "away_team"
        team_data = self.current_context.get(team_key, {})
        lineup = dict(team_data.get("lineup", {}))
        if lineup:
            pn = str(player_number).strip()
            current_pos = None
            for pos_code, num in lineup.items():
                if str(num).strip() == pn:
                    current_pos = pos_code
                    break
            if current_pos is not None and current_pos != "P1":
                pos_number = int(current_pos[1])
                rotations = (pos_number - 1) % 6
                for _ in range(rotations):
                    lineup = rotate_lineup_clockwise(lineup)
                team_data["lineup"] = lineup

        # --- Allinea squadra che riceve (ultimo battitore in P6) ---
        receiving_side = "away" if side == "home" else "home"
        self._align_receiving_team(receiving_side)

        self._save_lineups_to_db()
        self._refresh_view()

    def _align_receiving_team(self, side: str):
        """Allinea la squadra che riceve: l'ultimo battitore deve stare in P6."""
        try:
            if not self.db or not self.current_context:
                return
            match_id = self.current_context.get("match_id")
            set_number = int(self.current_context.get("set_number", 1))
            if not match_id:
                return
            team_code = "a" if side == "home" else "b"
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import ScoutEvent, Player
                last_serve = (
                    session.query(ScoutEvent)
                    .join(Player, ScoutEvent.player_id == Player.id)
                    .filter(
                        ScoutEvent.match_id == match_id,
                        ScoutEvent.team_side == team_code,
                        ScoutEvent.skill == "S",
                        ScoutEvent.player_id.isnot(None),
                    )
                    .order_by(ScoutEvent.id.desc())
                    .first()
                )
                if not last_serve or not last_serve.player:
                    return
                last_server_num = str(last_serve.player.number).strip()
            team_key = "home_team" if side == "home" else "away_team"
            team_data = self.current_context.get(team_key, {})
            lineup = dict(team_data.get("lineup", {}))
            if not lineup:
                return
            current_pos = None
            for pos_code, num in lineup.items():
                if str(num).strip() == last_server_num:
                    current_pos = pos_code
                    break
            if current_pos is None or current_pos == "P6":
                return
            from volleyball_scout.core.rotation import rotate_lineup_clockwise
            pos_number = int(current_pos[1])
            rotations = pos_number % 6
            for _ in range(rotations):
                lineup = rotate_lineup_clockwise(lineup)
            team_data["lineup"] = lineup
        except Exception as e:
            logger.exception("Errore _align_receiving_team")

    def _snapshot_state(self) -> dict:
        # Cattura lo stato corrente per undo
        return {
            "score_home": self.current_context.get("score_home", 0),
            "score_away": self.current_context.get("score_away", 0),
            "serving_side": self.serving_side,
            "tactical_view": bool(getattr(self, "_tactical_view_active", False)),
            "home_lineup": deepcopy(
                self.current_context.get("home_team", {}).get("lineup", {})
            ),
            "away_lineup": deepcopy(
                self.current_context.get("away_team", {}).get("lineup", {})
            ),
            "subtitle": self.subtitle.text(),
            "timeout_home": self.timeouts_used.get("home", 0),
            "timeout_away": self.timeouts_used.get("away", 0),
            "subs_home": self.subs_used.get("home", 0),
            "subs_away": self.subs_used.get("away", 0),
            "challenges_home": self.challenges_used.get("home", 0),
            "challenges_away": self.challenges_used.get("away", 0),
        }

    def _restore_state(self, snapshot: dict):
        # Ripristina uno stato precedente
        self.current_context["score_home"] = snapshot.get("score_home", 0)
        self.current_context["score_away"] = snapshot.get("score_away", 0)

        self.current_context.setdefault("home_team", {})["lineup"] = snapshot.get(
            "home_lineup", {}
        )
        self.current_context.setdefault("away_team", {})["lineup"] = snapshot.get(
            "away_lineup", {}
        )

        self.timeouts_used["home"] = int(snapshot.get("timeout_home", 0))
        self.timeouts_used["away"] = int(snapshot.get("timeout_away", 0))
        self.subs_used["home"] = int(snapshot.get("subs_home", 0))
        self.subs_used["away"] = int(snapshot.get("subs_away", 0))
        self.challenges_used["home"] = int(snapshot.get("challenges_home", 0))
        self.challenges_used["away"] = int(snapshot.get("challenges_away", 0))

        self._tactical_view_active = bool(snapshot.get("tactical_view", False))
        self._apply_serving_side(snapshot.get("serving_side", "home"))
        self.subtitle.setText(snapshot.get("subtitle", self.subtitle.text()))
        self._persist_timeout_counts()
        self._save_lineups_to_db()
        self._update_subs_labels()
        self._update_challenges_labels()
        self._refresh_view()

    def _save_lineups_to_db(self):
        if self.db is None or not self.current_context:
            return
        import json
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import MatchSet
                match_id = self.current_context.get("match_id")
                set_number = int(self.current_context.get("set_number", 1))
                set_record = (
                    session.query(MatchSet)
                    .filter_by(match_id=match_id, set_number=set_number)
                    .first()
                )
                if set_record is not None:
                    home_lu = self.current_context.get("home_team", {}).get("lineup", {})
                    away_lu = self.current_context.get("away_team", {}).get("lineup", {})
                    set_record.home_lineup = json.dumps(home_lu) if home_lu else None
                    set_record.away_lineup = json.dumps(away_lu) if away_lu else None
        except Exception as e:
            print(f"⚠️ Errore salvataggio lineups: {e}")

    def _save_set_scores(self):
        if self.db is None or not self.current_context:
            return
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import MatchSet
                match_id = self.current_context.get("match_id")
                set_number = int(self.current_context.get("set_number", 1))
                set_record = (
                    session.query(MatchSet)
                    .filter_by(match_id=match_id, set_number=set_number)
                    .first()
                )
                if set_record is not None:
                    set_record.score_home = int(self.current_context.get("score_home", 0))
                    set_record.score_away = int(self.current_context.get("score_away", 0))
                    set_record.timeout_home = int(self.timeouts_used.get("home", 0))
                    set_record.timeout_away = int(self.timeouts_used.get("away", 0))
        except Exception as e:
            print(f"⚠️ Errore salvataggio punteggio set: {e}")

    def _current_video_position_seconds(self) -> float | None:
        """Posizione video corrente in secondi (None se video assente/ignota)."""
        if not self.video_source_info:
            return None
        for value in (self.video_timestamp_seconds, self._resume_video_seconds):
            try:
                if value is not None:
                    return max(0.0, float(value))
            except (TypeError, ValueError):
                continue
        return None

    def _autosave_live_state(self):
        """Scrive un'istantanea dello stato live sul MatchSet corrente.

        L'autosave non deve mai poter interrompere lo scouting: errori
        silenziosi con un solo logger.warning."""
        if self.db is None or not self.current_context:
            return
        if self._is_match_readonly():
            return
        try:
            snapshot = {
                "elapsed_seconds_exact": float(self.elapsed_seconds_exact),
                "elapsed_seconds": int(self.elapsed_seconds),
                "score_home": int(self.current_context.get("score_home", 0) or 0),
                "score_away": int(self.current_context.get("score_away", 0) or 0),
                "set_number": int(self.current_context.get("set_number", 1) or 1),
                "serving_side": self.serving_side,
                "timeouts": {
                    "home": int(self.timeouts_used.get("home", 0) or 0),
                    "away": int(self.timeouts_used.get("away", 0) or 0),
                },
                "libero_active": {
                    side: (
                        dict(self._libero_active_player[side])
                        if self._libero_active_player.get(side)
                        else None
                    )
                    for side in ("home", "away")
                },
                "video_position": self._current_video_position_seconds(),
            }
            match_id = self.current_context.get("match_id")
            set_number = int(self.current_context.get("set_number", 1) or 1)
            if match_id is None:
                return
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import MatchSet

                set_record = (
                    session.query(MatchSet)
                    .filter_by(match_id=match_id, set_number=set_number)
                    .first()
                )
                if set_record is None:
                    return
                set_record.live_state = json.dumps(snapshot)
        except Exception as e:
            logger.warning("Autosave stato live non riuscito: %s", e)

    def _apply_live_state_resume(self, state: dict) -> None:
        """Ripristina l'istantanea live salvata dall'autosave.

        Chiamato da load_match_context solo quando il payload trasporta un
        live_state valido, prima del _refresh_view finale: i campi devono
        già vedere il libero dentro quando vengono ridipinti."""
        if not self.current_context or not isinstance(state, dict):
            return

        libero = state.get("libero_active")
        if isinstance(libero, dict):
            for side in ("home", "away"):
                record = libero.get(side)
                if isinstance(record, dict) and record.get("player"):
                    self._libero_active_player[side] = {
                        "player": str(record.get("player")),
                        "pos": str(record.get("pos")),
                    }
                else:
                    self._libero_active_player[side] = None

        try:
            self.current_context["score_home"] = int(state.get("score_home", 0) or 0)
            self.current_context["score_away"] = int(state.get("score_away", 0) or 0)
        except (TypeError, ValueError):
            pass
        self.home_score.setText(str(self.current_context.get("score_home", 0)))
        self.away_score.setText(str(self.current_context.get("score_away", 0)))

        try:
            set_number = int(state.get("set_number", 0) or 0)
            if 1 <= set_number <= 5:
                self.current_context["set_number"] = set_number
                self.set_info.setText(f"Set {set_number}")
        except (TypeError, ValueError):
            pass

        timeouts = state.get("timeouts")
        if isinstance(timeouts, dict):
            try:
                self.timeouts_used = {
                    "home": max(0, int(timeouts.get("home", 0) or 0)),
                    "away": max(0, int(timeouts.get("away", 0) or 0)),
                }
            except (TypeError, ValueError):
                pass
        self._update_timeout_labels()

        try:
            elapsed = float(state.get("elapsed_seconds_exact", 0.0) or 0.0)
            self.elapsed_seconds_exact = max(0.0, elapsed)
            self.elapsed_seconds = int(self.elapsed_seconds_exact)
        except (TypeError, ValueError):
            pass
        self._reset_timer_ui()

        side = state.get("serving_side")
        if side in ("home", "away"):
            self._apply_serving_side(side)
            self.initial_service_selected = True
            self._update_initial_service_controls()

        video_position = state.get("video_position")
        if video_position is not None:
            try:
                self._resume_video_seconds = max(0.0, float(video_position))
                self._last_saved_video_second = int(self._resume_video_seconds)
            except (TypeError, ValueError):
                pass
        self.set_video_resume_badge(self._resume_video_seconds)

        if not self.timer_running and not self._is_match_readonly():
            self._toggle_timer()

    def _ensure_set_record(self, session):
        """Garantisce l'esistenza del set corrente nel DB e ritorna il record."""
        if self.db is None or not self.current_context:
            return None

        from volleyball_scout.core.models import MatchSet

        match_id = self.current_context.get("match_id")
        set_number = int(self.current_context.get("set_number", 1) or 1)
        if match_id is None:
            return None

        set_record = (
            session.query(MatchSet)
            .filter_by(match_id=match_id, set_number=set_number)
            .first()
        )
        if set_record is None:
            set_record = MatchSet(
                match_id=match_id,
                set_number=set_number,
                score_home=int(self.current_context.get("score_home", 0) or 0),
                score_away=int(self.current_context.get("score_away", 0) or 0),
            )
            session.add(set_record)
            session.flush()

        self.current_set_id = set_record.id
        return set_record

    def _persist_event(
        self,
        team_side: str | None = None,
        player_id: int | None = None,
        skill: str | None = None,
        evaluation: str | None = None,
        notes: str = "",
        kind: str = "SY",
        zone_start: str | None = None,
        zone_end: str | None = None,
        attack_combo: str | None = None,
        set_code: str | None = None,
        video_timestamp_override: float | None = None,
    ) -> int | None:
        """Salva un evento di scouting nel DB."""
        if self.db is None or not self.current_context:
            return None

        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import ScoutEvent

                set_record = self._ensure_set_record(session)

                next_counter = self.event_counter + 1
                team_code = None
                if team_side == "home":
                    team_code = "a"
                elif team_side == "away":
                    team_code = "b"

                event_timestamp = (
                    self._event_video_timestamp()
                    if video_timestamp_override is None
                    else max(0.0, float(video_timestamp_override))
                )

                rot = self._get_current_rotation(team_side) if team_side else None
                event = ScoutEvent(
                    match_id=self.current_context.get("match_id"),
                    set_id=set_record.id if set_record is not None else None,
                    player_id=player_id,
                    team_side=team_code,
                    skill=skill,
                    evaluation=evaluation,
                    zone_start=zone_start,
                    zone_end=zone_end,
                    attack_combo=attack_combo,
                    set_code=set_code,
                    score_home=int(self.current_context.get("score_home", 0) or 0),
                    score_away=int(self.current_context.get("score_away", 0) or 0),
                    rally_number=next_counter,
                    video_timestamp=event_timestamp,
                    rotation=rot,
                    notes=notes,
                    special_code=self._normalize_history_kind(kind),
                )
                session.add(event)
                session.flush()

                self.event_counter = next_counter
                event_id = int(event.id)

            # Autosave dello stato live dopo l'inserimento riuscito
            self._autosave_live_state()
            return event_id

        except Exception as e:
            print(f"⚠️ Errore salvataggio evento scouting: {e}")
            return None

    def _delete_event(self, event_id: int | None):
        """Elimina un evento dal DB (usato per undo)."""
        if self.db is None or event_id is None:
            return

        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import ScoutEvent

                event = session.query(ScoutEvent).filter_by(id=event_id).first()
                if event is not None:
                    session.delete(event)
        except Exception as e:
            print(f"⚠️ Errore delete evento scouting: {e}")

    def _normalize_history_kind(self, kind: str | None) -> str:
        # Normalizza il tipo di storico evento
        kind_upper = str(kind or self.HISTORY_KIND_SYSTEM).upper()
        if kind_upper in {
            self.HISTORY_KIND_POINT,
            self.HISTORY_KIND_SKILL,
            self.HISTORY_KIND_SYSTEM,
        }:
            return kind_upper
        return self.HISTORY_KIND_SYSTEM

    def _matches_history_filter(self, kind: str) -> bool:
        # Verifica se un evento corrisponde al filtro
        selected = (
            self.history_filter.currentText()
            if hasattr(self, "history_filter")
            else "Tutti"
        )
        if selected == "Punti":
            return kind == self.HISTORY_KIND_POINT
        if selected == "Skill":
            return kind == self.HISTORY_KIND_SKILL
        if selected == "Sistema":
            return kind == self.HISTORY_KIND_SYSTEM
        return True

    def _extract_note_from_history_text(self, text: str) -> str:
        # Estrae la nota dal testo storico
        parts = str(text or "").split("|", 1)
        if len(parts) == 2:
            return parts[1].strip()
        return str(text or "").strip()

    def _timestamp_from_history_text(self, text: str) -> float | None:
        # Estrae il timestamp dal testo storico
        match = re.match(r"^\s*(\d+):([0-5]\d)\s*\|", str(text or ""))
        if not match:
            return None
        try:
            minutes = int(match.group(1))
            seconds = int(match.group(2))
            return float(max(0, minutes * 60 + seconds))
        except Exception:
            return None

    def _compose_history_text(self, note: str, timestamp_seconds: float | None) -> str:
        # Compone il testo storico con timestamp
        if timestamp_seconds is None:
            return str(note or "")
        return (
            f"{self._format_seconds(int(max(0.0, float(timestamp_seconds))))} | "
            f"{str(note or '').strip()}"
        )

    def _history_timestamp_from_record(self, record: dict) -> float | None:
        # Restituisce il timestamp da un record storico
        value = record.get("timestamp_seconds")
        if value is not None:
            try:
                return float(max(0.0, float(value)))
            except Exception:
                pass
        return self._timestamp_from_history_text(record.get("text", ""))

    def _set_record_timestamp(self, record: dict, timestamp_seconds: float):
        # Imposta il timestamp su un record storico
        ts = float(max(0.0, float(timestamp_seconds)))
        note = self._extract_note_from_history_text(record.get("text", ""))
        record["timestamp_seconds"] = ts
        record["text"] = self._compose_history_text(note, ts)

    def _current_reference_seconds(self) -> float:
        # Restituisce i secondi di riferimento correnti
        if self.video_timestamp_seconds is not None:
            try:
                return float(max(0.0, float(self.video_timestamp_seconds)))
            except Exception:
                pass
        return float(max(0.0, float(self.elapsed_seconds_exact)))

    def _event_item_timestamp(self, item: QTableWidgetItem | None) -> float | None:
        if item is None:
            return None

        raw = item.data(self.history_timestamp_role)
        if raw is not None:
            try:
                return float(max(0.0, float(raw)))
            except Exception:
                pass

        return self._timestamp_from_history_text(item.text())

    def _find_history_record_index_by_event_id(self, event_id: int | None) -> int:
        # Trova l'indice del record storico per ID evento
        if event_id is None:
            return -1

        for idx, record in enumerate(self.history_records):
            if record.get("event_id") == event_id:
                return idx
        return -1

    def _highlight_history_by_current_time(self, scroll_to_active: bool = True):
        if not hasattr(self, "events_list"):
            return

        list_count = self.events_list.rowCount()
        if list_count <= 0:
            self.active_history_event_id = None
            return

        reference_seconds = self._current_reference_seconds()
        best_row = -1
        best_ts = -1.0

        for row in range(list_count):
            item = self.events_list.item(row, 0)
            if item is None:
                continue

            ts = self._event_item_timestamp(item)
            if ts is None:
                continue

            item.setData(self.history_timestamp_role, float(ts))
            if ts <= (reference_seconds + 0.35) and ts >= best_ts:
                best_row = row
                best_ts = ts

        if best_row < 0:
            best_row = 0

        previous_event_id = self.active_history_event_id
        active_item = None

        for row in range(list_count):
            for col in range(self.events_list.columnCount()):
                item = self.events_list.item(row, col)
                if item is None:
                    continue
                if row == best_row:
                    active_item = self.events_list.item(row, 0)
                    item.setBackground(QColor(theme.ACCENT_DEEP))
                    item.setForeground(QColor(theme.ACCENT_TEXT))
                    fnt = item.font()
                    fnt.setBold(True)
                    item.setFont(fnt)
                else:
                    item.setBackground(QColor(0, 0, 0, 0))
                    item.setForeground(QColor(theme.TEXT))
                    fnt = item.font()
                    fnt.setBold(False)
                    item.setFont(fnt)

        active_item = self.events_list.item(best_row, 0) if best_row >= 0 else None
        if active_item is None:
            self.active_history_event_id = None
            return

        current_event_id = active_item.data(Qt.ItemDataRole.UserRole)
        self.active_history_event_id = (
            int(current_event_id) if current_event_id is not None else None
        )

        rec_idx = self._find_history_record_index_by_event_id(current_event_id)
        if rec_idx >= 0:
            rec = self.history_records[rec_idx]
            current_set_num = int(self.current_context.get("set_number", 1) or 1)
            if rec.get("set_number") == current_set_num:
                th = rec.get("timeout_home", 0)
                ta = rec.get("timeout_away", 0)
                self._update_court_timeouts(th, ta)
            else:
                self._update_court_timeouts(0, 0)
        else:
            self._update_court_timeouts(0, 0)

        if self.active_history_event_id is not None and self.active_history_event_id != previous_event_id:
            self._render_event_on_courts(self.active_history_event_id)
            if scroll_to_active:
                self.events_list.scrollToItem(
                    active_item,
                    QAbstractItemView.ScrollHint.PositionAtCenter,
                )

    def _seek_video_to_timestamp(self, seconds: float | None):
        # Cerca il video al timestamp specificato
        if seconds is None or self.video_widget is None:
            return

        target = max(0.0, float(seconds))
        try:
            if hasattr(self.video_widget, "seek_to"):
                self.video_widget.seek_to(target)
            elif hasattr(self.video_widget, "set_resume_position"):
                self.video_widget.set_resume_position(target)
        except Exception:
            pass

    def _on_event_cell_double_clicked(self, row: int, col: int):
        item = self.events_list.item(row, 0)
        if item is None:
            return
        event_id = item.data(Qt.ItemDataRole.UserRole)
        ts = self._event_item_timestamp(item)
        self._seek_video_to_timestamp(ts)
        self.events_list.scrollToItem(
            item, QAbstractItemView.ScrollHint.PositionAtCenter
        )
        if event_id is not None:
            self._restore_event_state(event_id)
            self._render_event_on_courts(event_id)
            self._refresh_view()
            rec_idx = self._find_history_record_index_by_event_id(event_id)
            if rec_idx >= 0:
                rec = self.history_records[rec_idx]
                current_set_num = int(self.current_context.get("set_number", 1) or 1)
                if rec.get("set_number") == current_set_num:
                    th = rec.get("timeout_home")
                    ta = rec.get("timeout_away")
                    if th is not None and ta is not None:
                        self._update_court_timeouts(th, ta)

            # Show system event notes as subtitle
            for record in self.history_records:
                if record.get("event_id") == event_id and record.get("kind") == self.HISTORY_KIND_SYSTEM:
                    self.subtitle.setText(record.get("text", ""))
                    break

    def _on_event_selection_changed(self):
        """Mostra la traiettoria dell'evento selezionato sui campi."""
        item = None
        if self.events_list.selectedItems():
            row = self.events_list.currentRow()
            item = self.events_list.item(row, 0) if row >= 0 else None
        event_id = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if event_id is None:
            self.serve_overlay.clear_trajectory()
            self._clear_player_highlight()
            self.home_court.clear_movement()
            self.away_court.clear_movement()
            return
        try:
            self._render_event_on_courts(int(event_id))
        except Exception:
            logger.exception("Errore rendering evento selezionato")

    def _restore_event_state(self, event_id: int):
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import ScoutEvent, MatchSet
                event = session.query(ScoutEvent).filter_by(id=int(event_id)).first()
                if not event:
                    return
                ts = float(max(0.0, float(event.video_timestamp or 0.0)))
                self.elapsed_seconds = int(ts)
                self.elapsed_seconds_exact = ts
                self.timer_label.setText(self._format_elapsed())
                sh = int(event.score_home or 0)
                sa = int(event.score_away or 0)
                self.current_context["score_home"] = sh
                self.current_context["score_away"] = sa
                self.home_score.setText(str(sh))
                self.away_score.setText(str(sa))

                if str(getattr(event, "special_code", "") or "").upper() != self.HISTORY_KIND_SYSTEM or not event.notes:
                    return

                notes = event.notes
                ev_side = "home" if event.team_side == "a" else "away"

                # ---- Reconstruct timeout counts ----
                if notes.startswith("Timeout"):
                    import re
                    m = re.search(r'\((\d+)/(\d+)\)', notes)
                    if m:
                        self.timeouts_used[ev_side] = int(m.group(1))
                        other = "away" if ev_side == "home" else "home"
                        other_count = 0
                        all_sys = (
                            session.query(ScoutEvent)
                            .filter(
                                ScoutEvent.match_id == event.match_id,
                                ScoutEvent.id <= event.id,
                                ScoutEvent.special_code == self.HISTORY_KIND_SYSTEM,
                            )
                            .order_by(ScoutEvent.id.asc())
                            .all()
                        )
                        for ev in all_sys:
                            ev_other_side = "home" if ev.team_side == "a" else "away"
                            if ev.notes and ev.notes.startswith("Timeout") and ev_other_side == other:
                                other_count += 1
                        self.timeouts_used[other] = other_count

                # ---- Reconstruct lineup for substitution events ----
                if "Sostituzione" in notes and "→" in notes:
                    parts = notes.split("→")
                    if len(parts) == 2:
                        out_raw = parts[0].rsplit(":", 1)[-1].strip()
                        inn_raw = parts[1].strip()
                        out_num = normalize_lineup_number(out_raw)
                        inn_num = normalize_lineup_number(inn_raw)
                        if out_num and inn_num:
                            team_key = "home_team" if ev_side == "home" else "away_team"
                            lineup = self.current_context.get(team_key, {}).get("lineup", {})
                            for pc, pn in list(lineup.items()):
                                if normalize_lineup_number(pn) == out_num:
                                    lineup[pc] = inn_num
                                    break

                # ---- New SUB format: "SUB: {out} -> {in} ({team_name})" ----
                sub_match = re.match(r"^SUB:\s*(\S+)\s*->\s*(\S+)", notes)
                if sub_match:
                    out_num = normalize_lineup_number(sub_match.group(1))
                    inn_num = normalize_lineup_number(sub_match.group(2))
                    if out_num and inn_num:
                        team_key = "home_team" if ev_side == "home" else "away_team"
                        lineup = self.current_context.get(team_key, {}).get("lineup", {})
                        for pc, pn in list(lineup.items()):
                            if normalize_lineup_number(pn) == out_num:
                                lineup[pc] = inn_num
                                break
        except Exception as e:
            logger.exception("Errore restore evento")

    def _render_event_on_courts(self, event_id: int):
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import ScoutEvent, Player
                event = session.query(ScoutEvent).filter_by(id=int(event_id)).first()
                if not event:
                    return

                side = "home" if event.team_side == "a" else "away"
                self._clear_player_highlight()
                self.serve_overlay.clear_trajectory()

                player_number = None
                if event.player_id:
                    player = session.query(Player).filter_by(id=event.player_id).first()
                    if player:
                        player_number = str(player.number)
                        self._highlight_player_on_courts(side, player_number)

                traj_color = self._eval_to_color(event.evaluation)
                desc = self._describe_event(event)
                rot = getattr(event, "rotation", None) or ""
                rot_str = f" (Rot. {rot})" if rot else ""
                self.subtitle.setText(
                    f"{desc} | #{player_number or '?'}{rot_str}"
                )

                start_zone = event.zone_start
                end_zone = event.zone_end

                skill_letter = str(event.skill or "") if hasattr(event, "skill") else ""
                # Battuta/attacco/freeball attraversano la rete: la zona di arrivo
                # è nel campo avversario. Alzata, muro e difesa restano nel
                # campo della squadra che esegue l'azione.
                cross_net = skill_letter in ("S", "A", "F")
                end_side = ("away" if side == "home" else "home") if cross_net else side

                traj_text = describe_trajectory(
                    start_zone,
                    end_zone,
                    skill_letter,
                    end_on_opponent_court=True if cross_net else None,
                )
                if skill_letter and traj_text:
                    skill_label = self.SKILL_NAMES.get(skill_letter, "")
                    if skill_label:
                        traj_text = f"{skill_label}: {traj_text}"
                self._show_trajectory_description(traj_text)

                # Receptions render as a point marker at the ball zone (no cross-net trajectory)
                if start_zone and start_zone.isdigit() and end_zone and end_zone.isdigit():
                    self.serve_overlay.setGeometry(self.courts_container.rect())
                    start_pos = self._zone_to_overlay(side, start_zone)
                    end_pos = self._zone_to_overlay(end_side, end_zone)
                    if start_pos and end_pos:
                        self.serve_overlay.set_trajectory(start_pos, end_pos, color=traj_color)
                elif start_zone and start_zone.isdigit():
                    self.serve_overlay.setGeometry(self.courts_container.rect())
                    start_pos = self._zone_to_overlay(side, start_zone)
                    if start_pos:
                        self.serve_overlay.set_trajectory(start_pos, start_pos, color=traj_color)
                elif end_zone and end_zone.isdigit():
                    self.serve_overlay.setGeometry(self.courts_container.rect())
                    end_pos = self._zone_to_overlay(end_side, end_zone)
                    if end_pos:
                        self.serve_overlay.set_trajectory(end_pos, end_pos, color=traj_color)

                # Allinea la lineup al servitore per eventi di battuta
                if event.skill == "S" and player_number:
                    self._align_lineup_to_server(side, player_number)

        except Exception as e:
            logger.exception("Errore rendering evento sul campo")

    ZONE_MAP = {"7": "P4", "8": "P3", "9": "P2"}

    SKILL_NAMES = {"S": "Battuta", "R": "Ricezione", "E": "Alzata", "A": "Attacco", "B": "Muro", "D": "Difesa", "F": "Freeball"}
    EVAL_LABELS = {"#": "perfetto", "+": "buono", "!": "impreciso", "-": "negativo", "=": "errore", "/": "muro"}

    def _zone_to_overlay(self, side: str, zone: str) -> QPointF | None:
        court = self.home_court if side == "home" else self.away_court
        pos = self.ZONE_MAP.get(zone, f"P{zone}")
        return self._cell_to_overlay(court, pos)

    def _eval_to_color(self, evaluation: str | None) -> str:
        return theme.eval_line_color(evaluation)

    def _describe_event(self, event) -> str:
        skill_name = self.SKILL_NAMES.get(event.skill, "Evento")
        eval_label = self.EVAL_LABELS.get(event.evaluation, "")
        parts = [f"{skill_name}"]
        if eval_label:
            parts.append(eval_label)
        return " ".join(parts)

    def _event_timestamp_for_event_id(self, event_id: int | None) -> float | None:
        # Restituisce il timestamp per un ID evento
        if event_id is None:
            return None

        for record in self.history_records:
            if record.get("event_id") == event_id:
                return self._history_timestamp_from_record(record)
        return None

    def _nudge_event_timestamp(self, event_id: int | None, delta_seconds: float):
        # Sposta il timestamp di un evento di delta secondi
        base = self._event_timestamp_for_event_id(event_id)
        if base is None:
            base = self._current_reference_seconds()
        self._update_event_timestamp(
            event_id, max(0.0, float(base) + float(delta_seconds))
        )

    def _update_event_timestamp(self, event_id: int | None, new_seconds: float):
        # Aggiorna il timestamp di un evento
        if event_id is None:
            return

        target = float(max(0.0, float(new_seconds)))

        if self.db is not None:
            try:
                with self.db.session_scope() as session:
                    from volleyball_scout.core.models import ScoutEvent

                    row = session.query(ScoutEvent).filter_by(id=int(event_id)).first()
                    if row is not None:
                        row.video_timestamp = target
            except Exception as e:
                print(f"⚠️ Errore update timestamp evento: {e}")

        for record in self.history_records:
            if record.get("event_id") == event_id:
                self._set_record_timestamp(record, target)
                break

        self._apply_history_filter()
        self._highlight_history_by_current_time(scroll_to_active=False)

    def _insert_code_before_event(self, item: QTableWidgetItem):
        # Inserisce un codice DataVolley prima di un evento
        if not self.current_context:
            return

        before_event_id = item.data(Qt.ItemDataRole.UserRole)
        before_ts = self._event_item_timestamp(item)
        if before_ts is None:
            before_ts = self._current_reference_seconds()

        raw_code, ok = QInputDialog.getText(
            self,
            "Aggiungi codice prima",
            "Codice DataVolley da inserire prima dell'evento selezionato:",
        )
        if not ok:
            return

        raw_code = str(raw_code or "").strip()
        if not raw_code:
            return

        parsed = parse_datavolley_code(raw_code, self.DATA_VOLLEY_SKILL_ALIASES, self.DATA_VOLLEY_EVALUATIONS)
        if parsed.get("team_side") is None:
            parsed["team_side"] = self._selected_code_team_side()
        if not parsed.get("valid"):
            QMessageBox.warning(
                self,
                "Codice DataVolley non valido",
                str(parsed.get("error") or "Formato non riconosciuto"),
            )
            return

        side = parsed.get("team_side", "home")
        team_name = (
            self.current_context.get("home_team", {}).get("name", "Casa")
            if side == "home"
            else self.current_context.get("away_team", {}).get("name", "Ospiti")
        )

        insert_ts = max(0.0, float(before_ts) - 0.05)
        player_id = self._resolve_player_id(side, parsed.get("player_number"))

        note = f"Codice DV (inserito): {raw_code}"
        event_id = self._persist_event(
            team_side=side,
            player_id=player_id,
            skill=parsed.get("skill"),
            evaluation=parsed.get("evaluation"),
            notes=note,
            kind=self.HISTORY_KIND_SKILL,
            zone_start=parsed.get("zone_start"),
            zone_end=parsed.get("zone_end"),
            attack_combo=parsed.get("attack_combo"),
            set_code=parsed.get("set_code"),
            video_timestamp_override=insert_ts,
        )

        history_text = f"{team_name} | {raw_code}"
        self._append_history(
            history_text,
            event_id=event_id,
            kind=self.HISTORY_KIND_SKILL,
            timestamp_seconds=insert_ts,
            insert_before_event_id=before_event_id,
        )

        self.subtitle.setText(f"Inserito codice prima: {raw_code}")

    def _open_events_context_menu(self, pos):
        item = self.events_list.itemAt(pos)
        if item is None:
            return

        row = self.events_list.row(item)
        code_item = self.events_list.item(row, 0)
        if code_item is None:
            return

        menu = QMenu(self)

        ts = self._event_item_timestamp(code_item)
        if ts is not None:
            goto_action = menu.addAction("Vai al tempo evento")
            goto_action.triggered.connect(
                lambda: self._seek_video_to_timestamp(float(ts))
            )

        event_id = code_item.data(Qt.ItemDataRole.UserRole)
        if event_id is not None:
            align_action = menu.addAction("Allinea evento al tempo video corrente")
            align_action.triggered.connect(
                lambda eid=int(event_id): self._update_event_timestamp(
                    eid, self._current_reference_seconds()
                )
            )

            nudge_back_action = menu.addAction("Sposta evento -1s")
            nudge_back_action.triggered.connect(
                lambda eid=int(event_id): self._nudge_event_timestamp(eid, -1.0)
            )

            nudge_forward_action = menu.addAction("Sposta evento +1s")
            nudge_forward_action.triggered.connect(
                lambda eid=int(event_id): self._nudge_event_timestamp(eid, 1.0)
            )

            menu.addSeparator()
            add_before_action = menu.addAction("Aggiungi codice prima")
            add_before_action.triggered.connect(
                lambda: self._insert_code_before_event(code_item)
            )

        menu.exec(self.events_list.viewport().mapToGlobal(pos))

    def _apply_history_filter(self, _value=None, no_scroll=False):
        self.events_list.setRowCount(0)
        self.home_court.clear_movement()
        self.away_court.clear_movement()
        target_row = -1
        visible_rows = []
        for i, record in enumerate(self.history_records):
            kind = self._normalize_history_kind(record.get("kind"))
            rt = record.get("record_type")
            if rt == "group" or rt == "set_marker":
                visible_rows.append(i)
                continue
            if not self._matches_history_filter(kind):
                continue
            visible_rows.append(i)

        self.events_list.setRowCount(len(visible_rows))
        for row_idx, rec_idx in enumerate(visible_rows):
            record = self.history_records[rec_idx]
            text = record.get("text", "")
            event_id = record.get("event_id")
            timestamp = self._history_timestamp_from_record(record)
            is_group = record.get("record_type") == "group"
            is_set_marker = record.get("record_type") == "set_marker"

            if is_group or is_set_marker:
                group_item = QTableWidgetItem(text)
                group_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                fnt = QFont("Monospace", 8, QFont.Weight.Bold)
                fnt.setStyleHint(QFont.StyleHint.Monospace)
                group_item.setFont(fnt)
                if is_set_marker:
                    bg = QColor(theme.ACCENT_DEEP)
                    group_item.setBackground(bg)
                    group_item.setForeground(QColor(theme.ACCENT_TEXT))
                else:
                    bg = QColor("#3B2F63")
                    group_item.setBackground(bg)
                    group_item.setForeground(QColor("#DDD6FE"))
                self.events_list.setSpan(row_idx, 0, 1, 7)
                self.events_list.setItem(row_idx, 0, group_item)
                continue

            parts = self._parse_history_text(text)

            # Prefer structured record fields; fall back to parsed text
            sh = record.get("score_home")
            sa = record.get("score_away")
            if sh is not None and sa is not None:
                score_str = f"{int(sh)}-{int(sa)}"
            else:
                score_str = parts["score"]

            set_str = parts["set_score"]
            sn = record.get("set_number")
            if not set_str and sn is not None:
                set_str = str(sn)

            ts_str = parts["system_time"]
            sdt = record.get("system_dt")
            if not ts_str and sdt:
                ts_str = sdt

            code_item = QTableWidgetItem(parts["code"])
            code_item.setData(Qt.ItemDataRole.UserRole, event_id)
            code_item.setToolTip(text)
            flags_item = QTableWidgetItem(parts["flags"])
            action_item = QTableWidgetItem(parts["action"])
            score_item = QTableWidgetItem(score_str)
            set_item = QTableWidgetItem(set_str)
            time_item = QTableWidgetItem(parts["match_time"])
            ts_item = QTableWidgetItem(ts_str)

            if event_id is not None:
                code_item.setData(Qt.ItemDataRole.UserRole, event_id)
            if timestamp is not None:
                code_item.setData(self.history_timestamp_role, float(timestamp))

            for col, item in enumerate([
                code_item, flags_item, action_item,
                score_item, set_item, time_item, ts_item
            ]):
                fnt = QFont("Monospace", 8)
                fnt.setStyleHint(QFont.StyleHint.Monospace)
                item.setFont(fnt)
                if col in (4, 5, 6):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                else:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                self.events_list.setItem(row_idx, col, item)

            if (
                self._history_target_index is not None
                and rec_idx == self._history_target_index
            ):
                target_row = row_idx

        if not no_scroll:
            self._history_target_row = target_row
            if target_row >= 0:
                self.events_list.scrollToItem(
                    self.events_list.item(target_row, 0),
                    QAbstractItemView.ScrollHint.PositionAtTop,
                )
            else:
                self.events_list.scrollToBottom()
        self._highlight_history_by_current_time(scroll_to_active=False)
        self._on_event_selection_changed()

    def _parse_history_text(self, text: str) -> dict:
        result = {
            "code": text,
            "flags": "",
            "action": "",
            "score": "",
            "set_score": "",
            "match_time": "",
            "system_time": "",
        }
        if not text:
            return result
        try:
            ts_match = __import__("re").match(r"^(\d{2}:\d{2})\s*\|", text)
            if ts_match:
                result["match_time"] = ts_match.group(1)
            parts = text.split(" | ")
            if len(parts) >= 3:
                result["code"] = parts[-1].split(" -> ")[0].strip()
                if " -> " in parts[-1]:
                    score_part = parts[-1].split(" -> ")[1]
                    result["score"] = score_part
            elif len(parts) == 2:
                result["code"] = parts[1]
            elif len(parts) == 1:
                result["code"] = parts[0]
            result["flags"] = ""
            result["action"] = parts[1] if len(parts) >= 2 else ""
        except Exception:
            pass
        return result

    def _append_history(
        self,
        text: str,
        event_id: int | None = None,
        kind: str = "SY",
        timestamp_seconds: float | None = None,
        insert_before_event_id: int | None = None,
        score_home: int | None = None,
        score_away: int | None = None,
        set_number: int | None = None,
        system_dt: str | None = None,
    ):
        normalized_kind = self._normalize_history_kind(kind)
        ts = timestamp_seconds
        if ts is None:
            try:
                ts = self._event_video_timestamp()
            except Exception:
                ts = None

        note = self._extract_note_from_history_text(text)
        final_text = self._compose_history_text(note, ts)

        if set_number is None:
            try:
                set_number = int(self.current_context.get("set_number", 0) or 0)
            except Exception:
                set_number = 0
        if score_home is None:
            try:
                score_home = int(self.current_context.get("score_home", 0) or 0)
            except Exception:
                score_home = None
        if score_away is None:
            try:
                score_away = int(self.current_context.get("score_away", 0) or 0)
            except Exception:
                score_away = None
        if system_dt is None:
            from datetime import datetime
            try:
                system_dt = datetime.now().strftime("%H:%M:%S")
            except Exception:
                system_dt = None

        record = {
            "text": final_text,
            "event_id": event_id,
            "kind": normalized_kind,
            "timestamp_seconds": ts,
            "score_home": score_home,
            "score_away": score_away,
            "set_number": set_number,
            "system_dt": system_dt,
        }

        if insert_before_event_id is None:
            self.history_records.append(record)
        else:
            idx = self._find_history_record_index_by_event_id(insert_before_event_id)
            if idx >= 0:
                self.history_records.insert(idx, record)
            else:
                self.history_records.append(record)

        self._apply_history_filter()

    def _add_group_separator(self, label: str, timestamp_seconds: float | None = None):
        text = f"  {label}"
        ts = timestamp_seconds
        if ts is None:
            try:
                ts = self._event_video_timestamp()
            except Exception:
                ts = None
        if ts is not None:
            try:
                from datetime import datetime
                dt = datetime.fromtimestamp(float(ts))
                text = f"  {label}  —  {dt.strftime('%H:%M:%S')}"
            except Exception:
                pass
        record = {
            "text": text,
            "event_id": None,
            "kind": "GR",
            "timestamp_seconds": ts,
            "record_type": "group",
        }
        self.history_records.append(record)
        self._apply_history_filter()

    def _add_set_marker(self, set_number: int):
        text = f"  ═══ Set {set_number} ═══"
        record = {
            "text": text,
            "event_id": None,
            "kind": "GR",
            "timestamp_seconds": None,
            "record_type": "set_marker",
            "set_number": set_number,
        }
        self.history_records.append(record)
        self._apply_history_filter()

    def _remove_history_item_by_event_id(self, event_id: int | None):
        # Rimuove un item dalla cronologia per ID
        if event_id is None:
            return

        self.history_records = [
            record
            for record in self.history_records
            if record.get("event_id") != event_id
        ]
        self._apply_history_filter()

    def _display_lineup(self, side: str, team_data: dict) -> dict:
        """Lineup shown on court: tactical zones while a rally is live."""
        lineup = (team_data or {}).get("lineup", {}) or {}
        if not getattr(self, "_tactical_view_active", False) or not lineup:
            return lineup
        try:
            match_id = (self.current_context or {}).get("match_id")
            team_id = (team_data or {}).get("id")
            fm = getattr(self, "formation_manager", None)
            if fm is None:
                return lineup
            roles = fm.get_player_roles(match_id, team_id)
            return _build_tactical_lineup(lineup, roles)
        except Exception:
            logger.exception("Errore posizionamento tattico")
            return lineup

    def _refresh_view(self):
        # Aggiorna tutta la vista dello scouting
        logger.debug("_refresh_view serving_side=%s serve_mode=%s reception_active=%s",
                      self.serving_side, self._serve_mode_active, self._reception_active)
        if not self.current_context:
            return

        home = self.current_context.get("home_team", {})
        away = self.current_context.get("away_team", {})

        self.home_score.setText(str(self.current_context.get("score_home", 0)))
        self.away_score.setText(str(self.current_context.get("score_away", 0)))
        self.timer_label.setText(self._format_elapsed())
        self._update_timeout_labels()

        self.home_court.update_lineup(
            home.get("name", "Casa"),
            self._display_lineup("home", home),
            libero=home.get("libero"),
            replaced_player=(self._libero_active_player.get("home") or {}).get("player"),
            serving=self.serving_side == "home",
            setter_number=self.setter_number_by_side.get("home"),
            timeout_used=self.timeouts_used.get("home", 0),
            timeout_limit=self._timeout_limit_per_set(),
        )
        self.away_court.update_lineup(
            away.get("name", "Trasferta"),
            self._display_lineup("away", away),
            libero=away.get("libero"),
            replaced_player=(self._libero_active_player.get("away") or {}).get("player"),
            serving=self.serving_side == "away",
            setter_number=self.setter_number_by_side.get("away"),
            timeout_used=self.timeouts_used.get("away", 0),
            timeout_limit=self._timeout_limit_per_set(),
        )

        self._update_initial_service_controls()
        self._refresh_setter_numbers()
        self._update_outer_service_hints()
        self._update_reception_formation_display()
        self._update_set_scores_display()
        self._update_set_nav_buttons()
        self._sync_formation_view()

    def _update_set_scores_display(self):
        match_id = self.current_context.get("match_id") if self.current_context else None
        if not match_id or not self.db:
            self.set_scores_label.setVisible(False)
            return
        try:
            from volleyball_scout.core.models import MatchSet
            with self.db.session_scope() as session:
                sets = (
                    session.query(MatchSet)
                    .filter(MatchSet.match_id == match_id)
                    .order_by(MatchSet.set_number)
                    .all()
                )
            parts = []
            for s in sets:
                sh = int(s.score_home or 0)
                sa = int(s.score_away or 0)
                if sh > 0 or sa > 0:
                    parts.append(f"S{s.set_number}: {sh}-{sa}")
            if parts:
                self.set_scores_label.setText(" | ".join(parts))
                self.set_scores_label.setVisible(True)
            else:
                self.set_scores_label.setVisible(False)
        except Exception:
            self.set_scores_label.setVisible(False)

    def _update_set_nav_buttons(self):
        current = int(self.current_context.get("set_number", 1))
        max_set = max(getattr(self, "available_set_numbers", [1])) if hasattr(self, "available_set_numbers") else 5
        self.btn_prev_set.setEnabled(current > 1)
        self.btn_next_set.setEnabled(current < max_set)
        self.set_info.setText(f"Set {current}")

    def _populate_set_selector(self):
        """Popola il selettore set con i set esistenti del match."""
        if not hasattr(self, "set_selector"):
            return
        self.set_selector.blockSignals(True)
        self.set_selector.clear()
        set_numbers = []
        match_id = self.current_context.get("match_id") if self.current_context else None
        if match_id is not None and self.db is not None:
            try:
                with self.db.session_scope() as session:
                    from volleyball_scout.core.models import MatchSet
                    rows = (
                        session.query(MatchSet.set_number)
                        .filter(MatchSet.match_id == match_id)
                        .order_by(MatchSet.set_number.asc())
                        .all()
                    )
                    set_numbers = [r[0] for r in rows]
            except Exception:
                pass
        if not set_numbers:
            set_numbers = [1]
        self.available_set_numbers = set_numbers
        for sn in set_numbers:
            self.set_selector.addItem(f"Set {sn}", sn)
        current = int(self.current_context.get("set_number", 1)) if self.current_context else 1
        idx = self.set_selector.findData(current)
        if idx >= 0:
            self.set_selector.setCurrentIndex(idx)
        self.set_selector.blockSignals(False)

    def _on_set_selector_changed(self, index: int):
        if index < 0:
            return
        set_number = self.set_selector.itemData(index)
        if set_number is None:
            return
        current = int(self.current_context.get("set_number", 1))
        if set_number == current:
            return
        self._switch_to_set(set_number)

    def _switch_to_set(self, set_number: int):
        set_number = max(1, min(5, int(set_number)))
        current = int(self.current_context.get("set_number", 1))
        print(f"[DEBUG] _switch_to_set: {current} -> {set_number}")
        if set_number == current:
            return
        self.current_context["set_number"] = set_number
        self.current_set_id = None
        self._load_set_state_from_db(allow_redirect=False, skip_scroll=True)
        self._recount_subs_from_db()
        self._recount_challenges_from_db()
        print(f"[DEBUG] _switch_to_set: dopo load, set_number={self.current_context.get('set_number')}")
        self._populate_set_selector()
        self._populate_court_from_lineup()
        self._refresh_view()
        self._autosave_live_state()
        self._clear_player_highlight()
        self.serve_overlay.clear_trajectory()
        self.subtitle.setText(f"Set {set_number} caricato")
        marker_idx = None
        for i, rec in enumerate(self.history_records):
            if rec.get("record_type") == "set_marker" and rec.get("set_number") == set_number:
                marker_idx = i
                break
        if marker_idx is None:
            self._add_set_marker(set_number)
            marker_idx = len(self.history_records) - 1
        self._history_target_index = marker_idx
        self._apply_history_filter()
        QTimer.singleShot(50, self._do_scroll_to_target)

    def _do_scroll_to_target(self):
        target = getattr(self, "_history_target_row", -1)
        if target >= 0:
            item = self.events_list.item(target, 0)
            if item is not None:
                self.events_list.scrollToItem(
                    item, QAbstractItemView.ScrollHint.PositionAtTop
                )
        else:
            self.events_list.scrollToBottom()

    def _go_to_prev_set(self):
        current = int(self.current_context.get("set_number", 1))
        self._switch_to_set(current - 1)

    def _go_to_next_set(self):
        current = int(self.current_context.get("set_number", 1))
        self._switch_to_set(current + 1)

    def _register_skill_event(self, skill_name: str):
        # Registra un evento skill rapido
        if not self.current_context:
            return

        if self._is_match_readonly():
            return

        side = self.serving_side
        team_name = (
            self.current_context.get("home_team", {}).get("name", "Casa")
            if side == "home"
            else self.current_context.get("away_team", {}).get("name", "Ospiti")
        )

        skill_code = self.SKILL_CODES.get(skill_name)
        note = f"Evento rapido: {skill_name}"
        event_id = self._persist_event(
            team_side=side,
            skill=skill_code,
            notes=note,
            kind=self.HISTORY_KIND_SKILL,
        )

        self._append_history(
            f"{self._format_elapsed()} | {team_name} - {skill_name}",
            event_id=event_id,
            kind=self.HISTORY_KIND_SKILL,
        )

    def _register_timeout(self, side: str):
        # Registra un timeout per la squadra
        if not self.current_context:
            return

        if self._is_match_readonly():
            QMessageBox.information(
                self, "Match terminato",
                "Impossibile registrare un timeout: la partita è terminata.\n"
                "Usa il pulsante 'Modifica' per renderla modificabile."
            )
            return

        limit = self._timeout_limit_per_set()
        used = int(self.timeouts_used.get(side, 0) or 0)
        if used >= limit:
            QMessageBox.warning(
                self,
                "Timeout non disponibile",
                f"La squadra ha già usato tutti i timeout disponibili ({limit}).",
            )
            return

        snapshot = self._snapshot_state()
        self.timeouts_used[side] = used + 1
        self._update_timeout_labels()
        self._persist_timeout_counts()
        self._refresh_view()
        court = self.home_court if side == "home" else self.away_court
        court.flash_timeout()

        team_name = (
            self.current_context.get("home_team", {}).get("name", "Casa")
            if side == "home"
            else self.current_context.get("away_team", {}).get("name", "Ospiti")
        )
        note = f"Timeout {team_name} ({self.timeouts_used[side]}/{limit})"
        event_id = self._persist_event(
            team_side=side,
            notes=note,
            kind=self.HISTORY_KIND_SYSTEM,
        )

        self.rally_history.append({"snapshot": snapshot, "event_id": event_id})
        self.subtitle.setText(note)
        self._append_history(
            f"{self._format_elapsed()} | {note}",
            event_id=event_id,
            kind=self.HISTORY_KIND_SYSTEM,
        )

    def _persist_timeout_counts(self):
        if self.db is None or not self.current_context:
            return
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import MatchSet
                set_record = self._ensure_set_record(session)
                if set_record is not None:
                    set_record.timeout_home = int(self.timeouts_used.get("home", 0))
                    set_record.timeout_away = int(self.timeouts_used.get("away", 0))
        except Exception as e:
            logger.exception("Errore salvataggio timeout")

    def _recount_subs_from_db(self):
        """Ricalcola le sostituzioni del set corrente dagli eventi persistenti."""
        self.subs_used = {"home": 0, "away": 0}
        if self.db is None or not self.current_context:
            return
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import ScoutEvent, MatchSet

                match_id = self.current_context.get("match_id")
                set_number = int(self.current_context.get("set_number", 1) or 1)
                rows = (
                    session.query(ScoutEvent)
                    .join(MatchSet, ScoutEvent.set_id == MatchSet.id)
                    .filter(
                        ScoutEvent.match_id == match_id,
                        MatchSet.set_number == set_number,
                        ScoutEvent.special_code == self.HISTORY_KIND_SYSTEM,
                    )
                    .all()
                )
                for ev in rows:
                    notes = str(getattr(ev, "notes", "") or "")
                    if not notes.startswith("SUB:"):
                        continue
                    side = "home" if ev.team_side == "a" else "away"
                    self.subs_used[side] += 1
        except Exception:
            logger.exception("Errore ricalcolo sostituzioni")
        self._update_subs_labels()

    def _recount_challenges_from_db(self):
        """Ricalcola le challenge del set corrente dagli eventi persistenti."""
        self.challenges_used = {"home": 0, "away": 0}
        if self.db is None or not self.current_context:
            return
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import ScoutEvent, MatchSet

                match_id = self.current_context.get("match_id")
                set_number = int(self.current_context.get("set_number", 1) or 1)
                rows = (
                    session.query(ScoutEvent)
                    .join(MatchSet, ScoutEvent.set_id == MatchSet.id)
                    .filter(
                        ScoutEvent.match_id == match_id,
                        MatchSet.set_number == set_number,
                        ScoutEvent.special_code == self.HISTORY_KIND_SYSTEM,
                    )
                    .all()
                )
                for ev in rows:
                    notes = str(getattr(ev, "notes", "") or "")
                    if not notes.startswith("CHALLENGE:"):
                        continue
                    side = "home" if ev.team_side == "a" else "away"
                    self.challenges_used[side] += 1
        except Exception:
            logger.exception("Errore ricalcolo challenge")
        self._update_challenges_labels()

    def _on_libero_dropped(self, side: str, pos_code: str, player_number: str, libero_number: str):
        """Swap a player with the libero via drag-and-drop."""
        if not self.current_context:
            return
        if self._is_match_readonly():
            self.subtitle.setText(
                "Partita terminata: usa il pulsante 'Modifica' per le formazioni."
            )
            return
        team_key = "home_team" if side == "home" else "away_team"
        team_data = self.current_context.get(team_key, {})
        lineup = team_data.get("lineup", {})
        pos_code = str(pos_code)
        # Tactical view: the dropped cell is a tactical zone; translate it
        # back to the displayed player's canonical rotation slot before
        # mutating the lineup.
        if getattr(self, "_tactical_view_active", False):
            dropped_num = normalize_lineup_number(player_number)
            if dropped_num is not None:
                for canon_pos, num in lineup.items():
                    if normalize_lineup_number(num) == dropped_num:
                        pos_code = str(canon_pos)
                        break
        if pos_code not in lineup:
            return
        old_player = normalize_lineup_number(lineup.get(pos_code))
        if old_player is None:
            return
        old_player_str = str(old_player)
        if old_player_str == libero_number:
            return

        team_name = team_data.get("name", "Casa" if side == "home" else "Ospiti")

        # Drop while the libero is already on court: auto-revert the previous
        # pairing first so the replaced player returns to his ORIGINAL slot
        # and the libero never occupies two positions at once. Libero in/out
        # is not a counted substitution: subs counter untouched.
        previous = self._libero_active_player.get(side)
        returned_player = None
        if previous:
            returned_player = previous.get("player")
            prev_slot = self._libero_revert_slot(side, lineup, previous)
            if prev_slot:
                lineup[prev_slot] = returned_player

        lineup[pos_code] = libero_number
        self._libero_active_player[side] = {"player": old_player_str, "pos": pos_code}

        if returned_player is not None:
            note = (
                f"Libero {team_name} #{libero_number} spostato: "
                f"#{returned_player} rientra, #{old_player_str} esce"
            )
        else:
            note = f"Libero {team_name}: #{old_player_str} ↔ #{libero_number}"
        event_id = self._persist_event(
            team_side=side,
            notes=note,
            kind=self.HISTORY_KIND_SYSTEM,
        )
        self.subtitle.setText(note)
        self._append_history(
            f"{self._format_elapsed()} | {note}",
            event_id=event_id,
            kind=self.HISTORY_KIND_SYSTEM,
        )
        self._save_lineups_to_db()
        self._refresh_view()

    def _libero_revert_slot(self, side: str, lineup: dict, record: dict) -> str | None:
        """Original slot where the replaced player has to return.

        Falls back to the cell the libero actually occupies only if the
        memorized slot is stale (e.g. lineup realigned elsewhere), so the
        libero always leaves the court and no third player is evicted.
        """
        libero_num = normalize_lineup_number(self._team_context(side).get("libero"))
        slot = record.get("pos")
        if slot in lineup and (
            libero_num is None
            or normalize_lineup_number(lineup.get(slot)) == libero_num
        ):
            return slot
        if libero_num is not None:
            for pos_code, num in lineup.items():
                if normalize_lineup_number(num) == libero_num:
                    return pos_code
        return slot if slot in lineup else None

    def _on_libero_revert_requested(self, replaced_player: str):
        """Revert libero substitution: put the replaced player back in."""
        if not self.current_context:
            return
        if self._is_match_readonly():
            self.subtitle.setText(
                "Partita terminata: usa il pulsante 'Modifica' per le formazioni."
            )
            return
        side = self._find_side_for_replaced_player(replaced_player)
        if side is None:
            return
        team_key = "home_team" if side == "home" else "away_team"
        team_data = self.current_context.get(team_key, {})
        lineup = team_data.get("lineup", {})

        libero_num = normalize_lineup_number(team_data.get("libero"))
        if libero_num is None:
            return
        record = self._libero_active_player.get(side)
        if not record:
            return

        # The libero leaves wherever he is; the memorized original player
        # returns to the memorized original position (no "first occupied
        # cell" search).
        original_player = str(record.get("player") or replaced_player)
        slot = self._libero_revert_slot(side, lineup, record)
        if slot is None or slot not in lineup:
            self._libero_active_player[side] = None
            return

        lineup[slot] = original_player
        self._libero_active_player[side] = None

        team_name = team_data.get("name", "Casa" if side == "home" else "Ospiti")
        note = f"Libero {team_name}: rientro #{original_player} in {slot}"
        event_id = self._persist_event(
            team_side=side,
            notes=note,
            kind=self.HISTORY_KIND_SYSTEM,
        )
        self.subtitle.setText(note)
        self._append_history(
            f"{self._format_elapsed()} | {note}",
            event_id=event_id,
            kind=self.HISTORY_KIND_SYSTEM,
        )
        self._save_lineups_to_db()
        self._refresh_view()

    def _find_side_for_replaced_player(self, replaced_player: str) -> str | None:
        # Trova il lato per un giocatore sostituito dal libero
        for side in ("home", "away"):
            record = self._libero_active_player.get(side)
            if record and record.get("player") == replaced_player:
                return side
        return None

    def _load_bench_players(self, side: str, on_court_numbers: set[str]) -> list[tuple[str, str]]:
        """Carica i giocatori in panchina (roster fuori dal lineup, libero escluso)."""
        team_data = self._team_context(side)
        libero_num = normalize_lineup_number(team_data.get("libero"))
        bench: list[tuple[str, str]] = []
        if self.db is None:
            return bench
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import MatchPlayer, Player

                match_id = self.current_context.get("match_id")
                team_id = team_data.get("id")
                if match_id is None or team_id is None:
                    return bench
                rows = (
                    session.query(MatchPlayer, Player.first_name, Player.last_name)
                    .join(Player, MatchPlayer.player_id == Player.id)
                    .filter(
                        MatchPlayer.match_id == match_id,
                        MatchPlayer.team_id == team_id,
                    )
                    .all()
                )
                for mp, first_name, last_name in rows:
                    num = normalize_lineup_number(mp.number)
                    if num is None or num in on_court_numbers or num == libero_num:
                        continue
                    label = f"{last_name or ''} {first_name or ''}".strip()
                    bench.append((num, label))
        except Exception:
            logger.exception("Errore caricamento panchina")
        bench.sort(key=lambda item: int(item[0]) if item[0].isdigit() else 999)
        return bench

    def _register_substitution(self, side: str):
        # Registra una sostituzione
        if not self.current_context:
            return

        if self._is_match_readonly():
            QMessageBox.information(
                self, "Match terminato",
                "Impossibile registrare una sostituzione: la partita è terminata.\n"
                "Usa il pulsante 'Modifica' per renderla modificabile."
            )
            return

        limit = self._subs_limit_per_set()
        used = int(self.subs_used.get(side, 0) or 0)
        if used >= limit:
            QMessageBox.warning(
                self,
                "Sostituzione non disponibile",
                f"La squadra ha già usato tutte le sostituzioni disponibili ({limit}).",
            )
            return

        team_key = "home_team" if side == "home" else "away_team"
        team_data = self.current_context.get(team_key, {})
        team_name = team_data.get("name", "Casa" if side == "home" else "Ospiti")
        lineup = team_data.get("lineup", {})

        # Giocatori in campo (libero escluso dalla scelta uscente)
        libero_num = normalize_lineup_number(team_data.get("libero"))
        on_court: list[tuple[str, str]] = []
        for pos_code in ("P1", "P2", "P3", "P4", "P5", "P6"):
            num = normalize_lineup_number(lineup.get(pos_code))
            if num is None or num == libero_num:
                continue
            on_court.append((num, f"{pos_code}"))
        if not on_court:
            QMessageBox.warning(
                self,
                "Sostituzione",
                "Nessun giocatore selezionabile in campo per la sostituzione.",
            )
            return

        on_court_numbers = {num for num, _ in on_court}
        bench = self._load_bench_players(side, on_court_numbers)

        if not bench:
            # Fallback: niente roster/panchina disponibile, input manuale numeri
            num_out, ok_out = QInputDialog.getText(
                self,
                "Sostituzione",
                f"{team_name}: numero giocatore USCENTE",
            )
            if not ok_out:
                return
            num_out = normalize_lineup_number(num_out.strip())
            num_in, ok_in = QInputDialog.getText(
                self,
                "Sostituzione",
                f"{team_name}: numero giocatore ENTRANTE",
            )
            if not ok_in:
                return
            num_in = normalize_lineup_number(num_in.strip())
        else:
            dialog = SubstitutionDialog(
                team_name=team_name,
                remaining_subs=limit - used,
                on_court=on_court,
                bench=bench,
                parent=self,
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            pair = dialog.result_pair()
            if pair is None:
                return
            num_out, num_in = pair

        pos_code = None
        for pc, pn in lineup.items():
            if normalize_lineup_number(pn) == num_out:
                pos_code = pc
                break

        if pos_code is None:
            QMessageBox.warning(
                self,
                "Sostituzione",
                f"Giocatore #{num_out} non trovato in campo.",
            )
            return

        snapshot = self._snapshot_state()
        lineup[pos_code] = num_in
        self._save_lineups_to_db()

        self.subs_used[side] = used + 1
        self._update_subs_labels()

        note = f"SUB: {num_out} -> {num_in} ({team_name})"
        event_id = self._persist_event(
            team_side=side,
            notes=note,
            kind=self.HISTORY_KIND_SYSTEM,
        )

        self.rally_history.append({"snapshot": snapshot, "event_id": event_id})
        self.subtitle.setText(note)
        self._append_history(
            f"{self._format_elapsed()} | {note}",
            event_id=event_id,
            kind=self.HISTORY_KIND_SYSTEM,
        )

        self._refresh_view()
        court = self.home_court if side == "home" else self.away_court
        if pos_code:
            court.flash_position(pos_code)
        self._autosave_live_state()

    def _register_challenge(self, side: str):
        # Registra un marker di challenge per la squadra (FIVB Rule Tests 2026)
        if not self.current_context:
            return

        if self._is_match_readonly():
            QMessageBox.information(
                self, "Match terminato",
                "Impossibile registrare una challenge: la partita è terminata.\n"
                "Usa il pulsante 'Modifica' per renderla modificabile."
            )
            return

        limit = self._challenges_limit_per_set()
        used = int(self.challenges_used.get(side, 0) or 0)
        if used >= limit:
            team_name = (
                self.current_context.get("home_team", {}).get("name", "Casa")
                if side == "home"
                else self.current_context.get("away_team", {}).get("name", "Ospiti")
            )
            QMessageBox.warning(
                self,
                "Challenge non disponibile",
                f"{team_name} ha già usato tutte le challenge disponibili ({limit}).",
            )
            return

        snapshot = self._snapshot_state()
        self.challenges_used[side] = used + 1
        self._update_challenges_labels()

        team_name = (
            self.current_context.get("home_team", {}).get("name", "Casa")
            if side == "home"
            else self.current_context.get("away_team", {}).get("name", "Ospiti")
        )
        note = f"CHALLENGE: {side} ({team_name})"
        event_id = self._persist_event(
            team_side=side,
            notes=note,
            kind=self.HISTORY_KIND_SYSTEM,
        )

        self.rally_history.append({"snapshot": snapshot, "event_id": event_id})
        self.subtitle.setText(note)
        self._append_history(
            f"{self._format_elapsed()} | {note}",
            event_id=event_id,
            kind=self.HISTORY_KIND_SYSTEM,
        )

    def _register_court_change(self):
        # Registra manualmente il cambio campo nello storico
        if not self.current_context:
            return

        if self._is_match_readonly():
            QMessageBox.information(
                self, "Match terminato",
                "Impossibile registrare il cambio campo: la partita è terminata.\n"
                "Usa il pulsante 'Modifica' per renderla modificabile."
            )
            return

        if not self._require_initial_service_selected():
            return

        snapshot = self._snapshot_state()

        score_h = int(self.current_context.get("score_home", 0))
        score_a = int(self.current_context.get("score_away", 0))
        set_number = int(self.current_context.get("set_number", 1) or 1)
        note = f"Cambio campo ({score_h}-{score_a}, set {set_number})"
        event_id = self._persist_event(
            notes=note,
            kind=self.HISTORY_KIND_SYSTEM,
        )

        self.rally_history.append({"snapshot": snapshot, "event_id": event_id})
        self.subtitle.setText(note)
        self._append_history(
            f"{self._format_elapsed()} | {note}",
            event_id=event_id,
            kind=self.HISTORY_KIND_SYSTEM,
        )

    def _register_point(self, side: str):
        # Registra un punto per la squadra
        if not self.current_context:
            return

        if self._is_match_readonly():
            QMessageBox.information(
                self, "Match terminato",
                "Impossibile aggiungere punti: la partita è terminata.\n"
                "Usa il pulsante 'Modifica' per renderla modificabile."
            )
            return

        if not self._require_initial_service_selected():
            return

        snapshot = self._snapshot_state()
        point_result = self._apply_point_logic(side)

        note = (
            f"Punto {point_result['team_name']} "
            f"({'side-out' if point_result['sideout'] else 'punto diretto'})"
        )
        event_id = self._persist_event(
            team_side=side,
            evaluation="#",
            notes=note,
            kind=self.HISTORY_KIND_POINT,
        )

        self.rally_history.append({"snapshot": snapshot, "event_id": event_id})
        self._save_set_scores()

        self._append_history(
            f"{self._format_elapsed()} | Punto {point_result['team_name']} -> {point_result['score_home']}-{point_result['score_away']}",
            event_id=event_id,
            kind=self.HISTORY_KIND_POINT,
            score_home=point_result["score_home"],
            score_away=point_result["score_away"],
        )

        self._refresh_view()

    def _undo_last_rally(self):
        # Annulla l'ultimo rally
        if not self.rally_history:
            return

        action = self.rally_history.pop()
        self._restore_state(action["snapshot"])

        event_id = action.get("event_id")
        self._delete_event(event_id)
        self._remove_history_item_by_event_id(event_id)

        self.subtitle.setText("Ultimo rally annullato.")

    def _on_serving_selected(self, side: str):
        # Gestisce la selezione della squadra al servizio
        if not self.current_context:
            return

        if self.initial_service_selected:
            QMessageBox.information(
                self,
                "Servizio già impostato",
                "La battuta manuale è disponibile solo a inizio set.",
            )
            return

        self._set_initial_service(side)

    def _compute_sets_won(self, session, match_id: int) -> tuple[int, int]:
        """Conta i set vinti per home/away per il match."""
        from volleyball_scout.core.models import MatchSet

        all_sets = session.query(MatchSet).filter_by(match_id=match_id).all()
        home_sets_won = sum(1 for s in all_sets if s.winner == "home")
        away_sets_won = sum(1 for s in all_sets if s.winner == "away")
        return home_sets_won, away_sets_won

    def _resolve_video_path_for_match(self) -> str | None:
        # Determina il percorso video per il match
        if not self.current_context:
            return None

        current_path = str(self.current_context.get("video_path") or "").strip()
        if current_path:
            return current_path

        source_type = str(self.video_source_info.get("type", "") or "").strip()
        source_value = str(self.video_source_info.get("value", "") or "").strip()
        recorded_path = str(
            self.video_source_info.get("recorded_path", "") or ""
        ).strip()

        if recorded_path:
            return recorded_path
        if source_type == "file" and source_value:
            return source_value
        return None

    def _persist_video_link_on_match_close(self):
        # Salva il link video alla chiusura del match
        video_path = self._resolve_video_path_for_match()
        if not video_path:
            return

        if self.current_context is not None:
            self.current_context["video_path"] = video_path
        self._persist_current_match_video_path(video_path)

    def _finish_set(self):
        """Chiude il set corrente e richiede la formazione del set successivo."""
        if not self.current_context:
            return

        was_running = self.timer_running
        if self.timer_running:
            self._toggle_timer()

        match_id = self.current_context.get("match_id")
        set_number = int(self.current_context.get("set_number", 1) or 1)
        score_home = int(self.current_context.get("score_home", 0) or 0)
        score_away = int(self.current_context.get("score_away", 0) or 0)

        confirm = QMessageBox.question(
            self,
            "Conferma Fine Set",
            f"Confermi la chiusura del set {set_number}?\n\n"
            f"Punteggio: {score_home}-{score_away}\n"
            f"Durata: {self._format_elapsed()}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            if was_running:
                self._toggle_timer()
            return

        winner = None
        if score_home > score_away:
            winner = "home"
        elif score_away > score_home:
            winner = "away"
        else:
            QMessageBox.warning(
                self,
                "Punteggio non valido",
                "Non puoi chiudere un set in parità. Aggiorna il punteggio e riprova.",
            )
            if was_running:
                self._toggle_timer()
            return

        home_sets_won = 0
        away_sets_won = 0
        match_completed = False
        match_winner = None

        if self.db is not None and match_id is not None:
            try:
                with self.db.session_scope() as session:
                    from volleyball_scout.core.models import Match

                    set_record = self._ensure_set_record(session)
                    if set_record is not None:
                        set_record.score_home = score_home
                        set_record.score_away = score_away
                        set_record.duration = int(
                            max(0.0, float(self.elapsed_seconds_exact))
                        )
                        set_record.winner = winner

                    home_sets_won, away_sets_won = self._compute_sets_won(
                        session, match_id
                    )

                    match_completed = home_sets_won >= 3 or away_sets_won >= 3
                    if match_completed:
                        match_winner = (
                            "home" if home_sets_won > away_sets_won else "away"
                        )

                    match_obj = session.query(Match).filter_by(id=match_id).first()
                    if match_obj is not None:
                        match_obj.status = (
                            "completed" if match_completed else "in_progress"
                        )
            except Exception as e:
                print(f"⚠️ Errore chiusura set: {e}")

        end_note = (
            f"Fine set {set_number}: "
            f"{self.current_context.get('home_team', {}).get('name', 'Casa')} {score_home} - "
            f"{self.current_context.get('away_team', {}).get('name', 'Ospiti')} {score_away}"
        )
        end_event_id = self._persist_event(
            notes=end_note,
            kind=self.HISTORY_KIND_SYSTEM,
        )
        self._append_history(
            f"{self._format_elapsed()} | {end_note}",
            event_id=end_event_id,
            kind=self.HISTORY_KIND_SYSTEM,
        )

        if match_completed:
            self._persist_video_link_on_match_close()
            winner_name = (
                self.current_context.get("home_team", {}).get("name", "Casa")
                if match_winner == "home"
                else self.current_context.get("away_team", {}).get("name", "Ospiti")
            )
            final_note = (
                f"Fine incontro: vince {winner_name} "
                f"({home_sets_won}-{away_sets_won} set)"
            )
            final_event_id = self._persist_event(
                notes=final_note,
                kind=self.HISTORY_KIND_SYSTEM,
            )
            self._append_history(
                f"{self._format_elapsed()} | {final_note}",
                event_id=final_event_id,
                kind=self.HISTORY_KIND_SYSTEM,
            )
            self.subtitle.setText(final_note)
            QMessageBox.information(self, "Incontro concluso", final_note)
            next_set_number = None
        else:
            next_set_number = min(set_number + 1, 5)
            self.subtitle.setText(
                f"Set {set_number} chiuso. Torno alla formazione per il set {next_set_number}."
            )

        score_text = f"{score_home}-{score_away}"
        self._add_group_separator(f"Fine Set {set_number}  ({score_text})")

        self.set_finished.emit(
            {
                "match_id": match_id,
                "completed_set_number": set_number,
                "next_set_number": next_set_number,
                "score_home": score_home,
                "score_away": score_away,
                "duration_seconds": int(max(0.0, float(self.elapsed_seconds_exact))),
                "home_sets_won": home_sets_won,
                "away_sets_won": away_sets_won,
                "match_completed": match_completed,
                "match_winner": match_winner,
            }
        )

    def _finish_match(self):
        """Chiude manualmente l'incontro e torna alla lista match."""
        if not self.current_context:
            return

        if self._is_editing_completed_match():
            QMessageBox.information(
                self,
                "Azione bloccata",
                "Fine Incontro è disabilitato in modalità modifica match terminato.",
            )
            return

        was_running = self.timer_running
        if self.timer_running:
            self._toggle_timer()

        match_id = self.current_context.get("match_id")
        set_number = int(self.current_context.get("set_number", 1) or 1)
        score_home = int(self.current_context.get("score_home", 0) or 0)
        score_away = int(self.current_context.get("score_away", 0) or 0)

        confirm = QMessageBox.question(
            self,
            "Conferma Fine Incontro",
            "Confermi la chiusura MANUALE dell'incontro?\n\n"
            f"Set corrente: {set_number}\n"
            f"Punteggio corrente: {score_home}-{score_away}\n"
            f"Durata set corrente: {self._format_elapsed()}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            if was_running:
                self._toggle_timer()
            return

        confirm_final = QMessageBox.question(
            self,
            "Conferma finale",
            "Conferma DEFINITIVA chiusura incontro?\n"
            "Questa azione imposta lo stato partita su terminata.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm_final != QMessageBox.StandardButton.Yes:
            if was_running:
                self._toggle_timer()
            return

        home_sets_won = 0
        away_sets_won = 0
        match_winner = None

        self._persist_video_link_on_match_close()

        if self.db is not None and match_id is not None:
            try:
                with self.db.session_scope() as session:
                    from volleyball_scout.core.models import Match

                    set_record = self._ensure_set_record(session)
                    if set_record is not None:
                        set_record.score_home = score_home
                        set_record.score_away = score_away
                        set_record.duration = int(
                            max(0.0, float(self.elapsed_seconds_exact))
                        )
                        if set_record.winner is None and score_home != score_away:
                            set_record.winner = (
                                "home" if score_home > score_away else "away"
                            )

                    home_sets_won, away_sets_won = self._compute_sets_won(
                        session, match_id
                    )

                    if home_sets_won > away_sets_won:
                        match_winner = "home"
                    elif away_sets_won > home_sets_won:
                        match_winner = "away"
                    elif score_home != score_away:
                        match_winner = "home" if score_home > score_away else "away"

                    match_obj = session.query(Match).filter_by(id=match_id).first()
                    if match_obj is not None:
                        match_obj.status = "completed"
            except Exception as e:
                print(f"⚠️ Errore chiusura manuale incontro: {e}")

        winner_name = "N/D"
        if match_winner == "home":
            winner_name = self.current_context.get("home_team", {}).get("name", "Casa")
        elif match_winner == "away":
            winner_name = self.current_context.get("away_team", {}).get(
                "name", "Ospiti"
            )

        final_note = (
            "Fine incontro (manuale): "
            f"{self.current_context.get('home_team', {}).get('name', 'Casa')} "
            f"{home_sets_won} - {away_sets_won} "
            f"{self.current_context.get('away_team', {}).get('name', 'Ospiti')}"
        )

        final_event_id = self._persist_event(
            notes=final_note,
            kind=self.HISTORY_KIND_SYSTEM,
        )
        self._append_history(
            f"{self._format_elapsed()} | {final_note}",
            event_id=final_event_id,
            kind=self.HISTORY_KIND_SYSTEM,
        )

        self.subtitle.setText(final_note)
        QMessageBox.information(
            self,
            "Incontro concluso",
            f"Chiusura manuale completata.\nVincitore: {winner_name}",
        )

        self.set_finished.emit(
            {
                "match_id": match_id,
                "completed_set_number": set_number,
                "next_set_number": None,
                "score_home": score_home,
                "score_away": score_away,
                "duration_seconds": int(max(0.0, float(self.elapsed_seconds_exact))),
                "home_sets_won": home_sets_won,
                "away_sets_won": away_sets_won,
                "match_completed": True,
                "match_winner": match_winner,
                "manual_match_end": True,
            }
        )

    def _history_kind_from_event(self, event) -> str:
        raw_kind = str(getattr(event, "special_code", "") or "").upper()
        if raw_kind in {
            self.HISTORY_KIND_POINT,
            self.HISTORY_KIND_SKILL,
            self.HISTORY_KIND_SYSTEM,
        }:
            return raw_kind

        skill = getattr(event, "skill", None)
        if skill and str(skill).strip():
            return self.HISTORY_KIND_SKILL

        note = (getattr(event, "notes", "") or "").strip().lower()
        if note.startswith("punto"):
            return self.HISTORY_KIND_POINT
        if note.startswith("evento rapido"):
            return self.HISTORY_KIND_SKILL
        return self.HISTORY_KIND_SYSTEM

    def _load_set_state_from_db(self, allow_redirect=True, skip_scroll=False):
        """Carica punteggio/eventi già salvati del set corrente."""
        self.current_set_id = None
        self.event_counter = 0
        self.history_records = []
        self.active_history_event_id = None
        self.events_list.setRowCount(0)

        if self.db is None or not self.current_context:
            return

        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import MatchSet, ScoutEvent

                set_record = self._ensure_set_record(session)
                if set_record is not None:
                    self.current_context["score_home"] = int(set_record.score_home or 0)
                    self.current_context["score_away"] = int(set_record.score_away or 0)
                    self.timeouts_used = {"home": 0, "away": 0}
                    self.subs_used = {"home": 0, "away": 0}
                    self.challenges_used = {"home": 0, "away": 0}
                    self.elapsed_seconds = int(set_record.duration or 0)
                    self.elapsed_seconds_exact = float(max(0, self.elapsed_seconds))

                    match_id = self.current_context.get("match_id")

                    events = (
                        session.query(ScoutEvent)
                        .filter(ScoutEvent.match_id == match_id)
                        .order_by(ScoutEvent.id.asc())
                        .all()
                    )

                    current_set_num = int(self.current_context.get("set_number", 1) or 1)
                    self._history_target_index = None
                    prev_set_n = None
                    last_set_score: tuple[int, int] | None = None
                    timeout_by_set: dict[int, dict[str, int]] = {}
                    for event in events:
                        set_n = event.match_set.set_number if event.match_set else 1
                        if set_n not in timeout_by_set:
                            timeout_by_set[set_n] = {"home": 0, "away": 0}
                        if prev_set_n is not None and set_n != prev_set_n:
                            self.history_records.append({
                                "text": f"  ═══ Set {set_n} ═══",
                                "event_id": None,
                                "kind": "GR",
                                "timestamp_seconds": None,
                                "record_type": "set_marker",
                                "set_number": set_n,
                                "timeout_home": 0,
                                "timeout_away": 0,
                            })
                        if prev_set_n is None:
                            self.history_records.append({
                                "text": f"  ═══ Set {set_n} ═══",
                                "event_id": None,
                                "kind": "GR",
                                "timestamp_seconds": None,
                                "record_type": "set_marker",
                                "set_number": set_n,
                                "timeout_home": 0,
                                "timeout_away": 0,
                            })
                        prev_set_n = set_n
                        note = event.notes or "Evento scouting"
                        if note.startswith("Timeout"):
                            ev_side = "home" if event.team_side == "a" else "away"
                            if set_n == current_set_num:
                                self.timeouts_used[ev_side] += 1
                            timeout_by_set[set_n][ev_side] += 1
                        elif note.startswith("SUB:"):
                            if set_n == current_set_num:
                                ev_side = "home" if event.team_side == "a" else "away"
                                self.subs_used[ev_side] += 1
                        elif note.startswith("CHALLENGE:"):
                            if set_n == current_set_num:
                                ev_side = "home" if event.team_side == "a" else "away"
                                self.challenges_used[ev_side] += 1
                        rot = getattr(event, "rotation", None)
                        rot_str = f" [R{rot}]" if rot and rot > 0 else ""
                        timestamp_text = self._format_seconds(
                            int(getattr(event, "video_timestamp", 0) or 0)
                        )
                        event_timestamp = float(
                            max(
                                0.0,
                                float(getattr(event, "video_timestamp", 0.0) or 0.0),
                            )
                        )
                        sh = getattr(event, "score_home", None)
                        sa_attr = getattr(event, "score_away", None)
                        if (
                            set_n == current_set_num
                            and sh is not None
                            and sa_attr is not None
                        ):
                            last_set_score = (int(sh), int(sa_attr))
                        created = getattr(event, "created_at", None)
                        system_dt_str = created.strftime("%H:%M:%S") if created else None
                        self.history_records.append(
                            {
                                "text": f"[S{set_n}] {timestamp_text}{rot_str} | {note}",
                                "event_id": event.id,
                                "kind": self._history_kind_from_event(event),
                                "timestamp_seconds": event_timestamp,
                                "score_home": sh,
                                "score_away": sa_attr,
                                "set_number": set_n,
                                "system_dt": system_dt_str,
                                "timeout_home": timeout_by_set[set_n]["home"],
                                "timeout_away": timeout_by_set[set_n]["away"],
                            }
                        )
                        if event.rally_number is not None:
                            self.event_counter = max(
                                self.event_counter, int(event.rally_number)
                            )
                        if set_n == current_set_num and self._history_target_index is None:
                            self._history_target_index = len(self.history_records) - 1

            self._apply_history_filter(no_scroll=skip_scroll)

            if (
                self.current_context.get("score_home") == 0
                and self.current_context.get("score_away") == 0
                and last_set_score is not None
            ):
                self.current_context["score_home"] = last_set_score[0]
                self.current_context["score_away"] = last_set_score[1]

        except Exception as e:
            print(f"⚠️ Errore caricamento stato set: {e}")

    def load_match_context(self, context: dict):
        """Carica match e formazioni nella vista scouting live."""
        self._migrate_schema()
        self._formations_by_rotation = {"home": {}, "away": {}}
        if not context:
            self.point_outcome_map = self._load_point_outcome_map("global")
            self.events_list.setRowCount(0)
            if self.timer_running:
                self._toggle_timer()
            self.elapsed_seconds = 0
            self.elapsed_seconds_exact = 0.0
            self._reset_timer_ui()
            self.subtitle.setText(
                "Conferma una formazione del primo set per iniziare lo scouting"
            )
            self.match_info.setText("Partita: -")
            self.set_info.setText("Set 1")
            self.home_score.setText("0")
            self.away_score.setText("0")
            self.home_court.update_lineup("Casa", {}, libero=None, serving=False)
            self.away_court.update_lineup("Trasferta", {}, libero=None, serving=False)
            self.home_court.clear_movement()
            self.away_court.clear_movement()
            self._formation_view.update_lineups({}, {})
            self._clear_player_highlight()
            if hasattr(self, "code_input"):
                self.code_input.clear()
            self._set_code_team_side("home")
            self.set_video_resume_badge(None)
            self._update_video_pause_controls()
            self._refresh_video_mode_badge()
            self.set_match_mode_badge(editing_completed_match=False, match_status=None)
            self._update_initial_service_controls()
            self._update_outer_service_hints()
            self._set_controls_enabled(False)
            self.setFocus()
            return

        if self._serve_mode_active:
            self._exit_serve_mode()
        if self._attack_mode_active:
            self._exit_attack_mode()
        self.current_context = deepcopy(context)
        self.current_context.setdefault("score_home", 0)
        self.current_context.setdefault("score_away", 0)
        self.current_context.setdefault("set_number", 1)
        print(f"[DEBUG] load_match_context: set_number iniziale = {self.current_context.get('set_number')}")
        print(f"[DEBUG] load_match_context: match_id = {self.current_context.get('match_id')}")
        self.current_context.setdefault("home_team", {})
        self.current_context.setdefault("away_team", {})
        self.current_context["home_team"].setdefault("lineup", {})
        self.current_context["away_team"].setdefault("lineup", {})
        self.current_context["home_team"].setdefault("number_to_player_id", {})
        self.current_context["away_team"].setdefault("number_to_player_id", {})
        self.current_context.setdefault("reception_manual_positions", {})

        self.point_outcome_map = self._load_point_outcome_map()

        editing_completed_match = bool(
            self.current_context.get("editing_completed_match", False)
        )
        match_status = self.current_context.get("match_status")
        self.set_match_mode_badge(
            editing_completed_match=editing_completed_match,
            match_status=match_status,
        )

        self.rally_history.clear()
        self.active_history_event_id = None
        self.timeouts_used = {"home": 0, "away": 0}
        self.video_timestamp_seconds = None
        self.video_paused = False
        self._refresh_video_mode_badge()
        self._resume_video_seconds = self._load_video_resume_seconds(
            self.current_context.get("match_id")
        )
        self._last_saved_video_second = (
            int(self._resume_video_seconds)
            if self._resume_video_seconds is not None
            else None
        )
        self.set_video_resume_badge(self._resume_video_seconds)
        self.reception_rotation_hint = {"home": "-", "away": "-"}
        loaded_manual = self.current_context.get("reception_manual_positions", {})
        home_manual = dict(loaded_manual.get("home", {}))
        away_manual = dict(loaded_manual.get("away", {}))

        if not home_manual:
            settings = self._shortcuts_settings()
            home_manual = self.formation_manager.load_reception_positions(
                "home",
                self.current_context.get("match_id"),
                self.current_context.get("set_number"),
                settings,
                self.RECEPTION_MEMORY_SETTINGS_PREFIX,
            )
        if not away_manual:
            if not home_manual:
                settings = self._shortcuts_settings()
            away_manual = self.formation_manager.load_reception_positions(
                "away",
                self.current_context.get("match_id"),
                self.current_context.get("set_number"),
                settings,
                self.RECEPTION_MEMORY_SETTINGS_PREFIX,
            )

        self.reception_manual_positions = {
            "home": home_manual,
            "away": away_manual,
        }
        self.current_context["reception_manual_positions"] = {
            "home": dict(self.reception_manual_positions.get("home", {})),
            "away": dict(self.reception_manual_positions.get("away", {})),
        }
        self.serving_side = self._resolve_serving_side(self.current_context)
        self._apply_serving_side(self.serving_side)
        if hasattr(self, "code_input"):
            self.code_input.clear()
        self._clear_player_highlight()

        # Se il set corrente non ha eventi, passa al primo set con dati
        self._ensure_set_with_events()

        self._load_set_state_from_db()
        self._recount_subs_from_db()
        self._recount_challenges_from_db()
        self._populate_set_selector()

        self._populate_court_from_lineup()

        n_events = len(self.history_records)
        logger.info("load_match_context: n_eventi caricati=%d", n_events)
        if hasattr(self, "subtitle"):
            if n_events > 0:
                self.subtitle.setText(f"{n_events} eventi caricati dal DB. Pronto.")
            else:
                self.subtitle.setText("Nessun evento trovato. Inizia lo scouting.")

        if self.history_records:
            match_status = self.current_context.get("match_status", "")
            if match_status == "completed":
                ref_ts = next(
                    (r.get("timestamp_seconds") for r in self.history_records if r.get("timestamp_seconds") is not None),
                    None,
                )
            else:
                ref_ts = next(
                    (r.get("timestamp_seconds") for r in reversed(self.history_records) if r.get("timestamp_seconds") is not None),
                    None,
                )
            if ref_ts is not None:
                self.elapsed_seconds = int(ref_ts)
                self.elapsed_seconds_exact = float(ref_ts)
        elif self._resume_video_seconds is not None:
            self.elapsed_seconds_exact = float(max(0.0, self._resume_video_seconds))
            self.elapsed_seconds = int(self.elapsed_seconds_exact)
        else:
            self.elapsed_seconds_exact = float(max(0, int(self.elapsed_seconds or 0)))
        self._refresh_setter_numbers()
        self._formations_by_rotation = {
            "home": self.formation_manager.load_formations(
                "home",
                self.current_context.get("match_id"),
                self.current_context.get("set_number"),
            ),
            "away": self.formation_manager.load_formations(
                "away",
                self.current_context.get("match_id"),
                self.current_context.get("set_number"),
            ),
        }
        logger.debug("formations loaded: home=%s away=%s",
                      sorted(self._formations_by_rotation["home"].keys()) if self._formations_by_rotation["home"] else "{}",
                      sorted(self._formations_by_rotation["away"].keys()) if self._formations_by_rotation["away"] else "{}")

        started_set = bool(self.history_records) or (
            int(self.current_context.get("score_home", 0) or 0)
            + int(self.current_context.get("score_away", 0) or 0)
            > 0
        )
        self.initial_service_selected = started_set

        home = self.current_context.get("home_team", {})
        away = self.current_context.get("away_team", {})
        match_id = self.current_context.get("match_id", "-")

        if self.initial_service_selected:
            msg = "Formazioni set caricate. Pronto per scoutizzare."
            if n_events:
                msg = f"{n_events} eventi caricati. {msg}"
            self.subtitle.setText(msg)
        else:
            self.subtitle.setText(
                "Seleziona la battuta iniziale per iniziare lo scouting."
            )
        self.match_info.setText(
            f"Partita #{match_id}: {home.get('name', 'Casa')} vs {away.get('name', 'Trasferta')}"
        )
        self.set_info.setText(f"Set {self.current_context.get('set_number', 1)}")

        if not self.history_records:
            set_num = self.current_context.get("set_number", 1)
            self._add_set_marker(set_num)

        live_state = self.current_context.get("live_state")
        if isinstance(live_state, dict) and live_state:
            self._apply_live_state_resume(live_state)

        self._refresh_view()

        editing = self._is_editing_completed_match()
        match_status = self.current_context.get("match_status")
        if match_status == "completed" and not editing:
            self._set_controls_enabled(False)
        else:
            self._set_controls_enabled(True)

        self._update_video_pause_controls()

        self._highlight_history_by_current_time(scroll_to_active=False)
        if match_status == "completed":
            self.events_list.scrollToTop()
        else:
            self.events_list.scrollToBottom()
        self.setFocus()

    def start_scout_wizard(self):
        """Wizard guidato: incontro, formazioni, video, rotazione."""
        if self.db is None:
            QMessageBox.information(
                self, "Scouting Live", "Database non disponibile."
            )
            return
        wizard = ScoutWizardDialog(self.db, self)
        if wizard.exec() != QDialog.DialogCode.Accepted:
            return
        self.apply_wizard_result(wizard.build_payload())

    def apply_wizard_result(self, payload: dict):
        """Applica il risultato del wizard: persist + contesto + servizio."""
        if not payload or not payload.get("match_id"):
            return
        self._persist_wizard_setup(payload)
        self.load_match_context(payload)
        side = payload.get("initial_serving_side") or "home"
        self._set_initial_service(side)
        vtype = str(payload.get("video_type") or "none")
        vsource = payload.get("video_source") or ""
        if vtype != "none":
            self.wizard_video_requested.emit(vtype, str(vsource))
        home = payload.get("home_team", {}).get("name", "Casa")
        away = payload.get("away_team", {}).get("name", "Ospiti")
        serving = payload.get("home_team", {}).get("name") if side == "home" else payload.get("away_team", {}).get("name")
        self.subtitle.setText(
            f"Setup completato: {home} vs {away} — "
            f"Rotazione {payload.get('initial_rotation', 1)}, servizio {serving}"
        )

    def _persist_wizard_setup(self, payload: dict):
        """Persiste titolari, libero, lineup ruotate, video e stato match."""
        if self.db is None:
            return
        import json
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import (
                    Match,
                    MatchPlayer,
                    MatchSet,
                )

                match = (
                    session.query(Match)
                    .filter_by(id=int(payload["match_id"]))
                    .first()
                )
                if match is None:
                    return
                match.status = "in_progress"
                if payload.get("video_path"):
                    match.video_path = str(payload["video_path"])

                for side, team_key in (("home", "home_team"), ("away", "away_team")):
                    team_data = payload.get(team_key, {})
                    team_id = team_data.get("id")
                    lineup = team_data.get("lineup", {})
                    libero = team_data.get("libero")
                    rows = (
                        session.query(MatchPlayer)
                        .filter_by(match_id=match.id, team_id=team_id)
                        .all()
                    )
                    on_court = {
                        int(v) for v in lineup.values() if v is not None
                    }
                    if rows:
                        for row in rows:
                            num = int(row.number or 0)
                            row.is_starter = num in on_court
                            row.is_libero = (
                                libero is not None and num == int(libero)
                            )
                    elif team_id is not None:
                        # Nuovo incontro: crea il roster dalla rosa della squadra
                        from volleyball_scout.core.models import Player as PlayerModel

                        squad = (
                            session.query(PlayerModel)
                            .filter_by(team_id=team_id)
                            .order_by(PlayerModel.number.asc())
                            .all()
                        )
                        for p in squad:
                            num = int(p.number or 0)
                            session.add(
                                MatchPlayer(
                                    match_id=match.id,
                                    player_id=int(p.id),
                                    team_id=team_id,
                                    number=p.number,
                                    role=p.role,
                                    is_libero=(
                                        bool(p.is_libero)
                                        or (libero is not None and num == int(libero))
                                    ),
                                    is_starter=num in on_court,
                                )
                            )

                set_record = (
                    session.query(MatchSet)
                    .filter_by(match_id=match.id, set_number=1)
                    .first()
                )
                if set_record is None:
                    set_record = MatchSet(match_id=match.id, set_number=1)
                    session.add(set_record)
                set_record.home_lineup = json.dumps(
                    payload.get("home_team", {}).get("lineup", {})
                )
                set_record.away_lineup = json.dumps(
                    payload.get("away_team", {}).get("lineup", {})
                )
        except Exception:
            logger.exception("Wizard: errore persist setup")

    def _migrate_schema(self):
        try:
            if self.db:
                from sqlalchemy import text as sa_text
                with self.db.session_scope() as session:
                    session.execute(sa_text("ALTER TABLE scout_events ADD COLUMN rotation INTEGER DEFAULT 1"))
        except Exception:
            pass
        try:
            if self.db:
                from sqlalchemy import text as sa_text
                with self.db.session_scope() as session:
                    session.execute(sa_text("ALTER TABLE match_sets ADD COLUMN home_lineup TEXT DEFAULT NULL"))
        except Exception:
            pass
        try:
            if self.db:
                from sqlalchemy import text as sa_text
                with self.db.session_scope() as session:
                    session.execute(sa_text("ALTER TABLE match_sets ADD COLUMN away_lineup TEXT DEFAULT NULL"))
        except Exception:
            pass
        try:
            if self.db:
                from sqlalchemy import text as sa_text
                with self.db.session_scope() as session:
                    session.execute(sa_text("ALTER TABLE match_sets ADD COLUMN timeout_home INTEGER DEFAULT 0"))
        except Exception:
            pass
        try:
            if self.db:
                from sqlalchemy import text as sa_text
                with self.db.session_scope() as session:
                    session.execute(sa_text("ALTER TABLE match_sets ADD COLUMN timeout_away INTEGER DEFAULT 0"))
        except Exception:
            pass

    def closeEvent(self, event):
        """Gestisce la chiusura del pannello di scouting."""
        self._autosave_live_state()
        if self.timer_running:
            self.timer.stop()
            self.timer_running = False

        if self.video_detached_window is not None:
            self._is_docking_video = True
            try:
                self.video_detached_window.hide()
                self.video_detached_window.deleteLater()
            finally:
                self._is_docking_video = False
            self.video_detached_window = None

        super().closeEvent(event)
