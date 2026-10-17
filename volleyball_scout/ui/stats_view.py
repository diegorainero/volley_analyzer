"""
Volleyball Scout - Statistics View
DataVolley-style statistics dashboard.
"""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from volleyball_scout.core.stats_engine import (
    PlayerMatchStats,
    TeamStats,
)

from volleyball_scout.core.models import Match
from volleyball_scout.core.stats_engine import StatsEngine


try:
    from volleyball_scout.ui import theme
except ImportError:
    from . import theme

_DARK = theme.BG_DARK
_CARD = theme.BG_PANEL
_ALT = theme.BG_WINDOW
_TEXT = theme.TEXT
_ACCENT = theme.ACCENT
_FONT = "monospace"
_SZ = 9

# White theme for tabellino
_W_BG = "#FFFFFF"
_W_CARD = "#F5F5F5"
_W_ALT = "#F0F0F0"
_W_TEXT = "#000000"
_W_BORDER = "#999999"
_W_GRAY = "#888888"


def _pct(v):
    if v is None:
        return "0.0%"
    return f"{v * 100:.1f}%"


_TAB_STYLE = f"""
    QTabWidget::pane {{
        background-color: {_DARK};
        border: 1px solid {_CARD};
        border-radius: 4px;
    }}
    QTabBar::tab {{
        background-color: {_CARD};
        color: {_TEXT};
        padding: 8px 16px;
        font-family: {_FONT};
        font-size: {_SZ}pt;
        border: 1px solid {_CARD};
        border-bottom: none;
        border-top-left-radius: 4px;
        border-top-right-radius: 4px;
        margin-right: 2px;
    }}
    QTabBar::tab:selected {{
        background-color: {_ALT};
        border-bottom: 2px solid {_ACCENT};
    }}
    QTabBar::tab:hover {{
        background-color: {_ALT};
    }}
"""

_COMBO_STYLE = f"""
    QComboBox {{
        background-color: {_CARD};
        color: {_TEXT};
        border: 1px solid {_CARD};
        border-radius: 4px;
        padding: 4px 8px;
        font-family: {_FONT};
        font-size: {_SZ + 1}pt;
        min-width: 140px;
    }}
    QComboBox:hover {{ border: 1px solid {_ACCENT}; }}
    QComboBox::drop-down {{ border: none; }}
    QComboBox QAbstractItemView {{
        background-color: {_CARD};
        color: {_TEXT};
        selection-background-color: {_ACCENT};
        outline: none;
    }}
"""

_GROUP_STYLE = f"""
    QGroupBox {{
        background-color: {_CARD};
        border: 1px solid {_CARD};
        border-radius: 6px;
        margin-top: 14px;
        padding: 14px 8px 8px 8px;
        font-weight: bold;
        color: {_TEXT};
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        subcontrol-position: top left;
        padding: 2px 8px;
        color: {_ACCENT};
    }}
"""

_TABLE_STYLE = f"""
    QTableWidget {{
        background-color: {_DARK};
        color: {_TEXT};
        font-family: {_FONT};
        font-size: {_SZ}pt;
        border: 1px solid {_CARD};
        gridline-color: {_CARD};
        alternate-background-color: {_ALT};
    }}
    QTableWidget::item {{
        padding: 3px 6px;
    }}
    QTableWidget::item:selected {{
        background-color: {_ACCENT};
        color: {_TEXT};
    }}
    QHeaderView::section {{
        background-color: {_DARK};
        color: {_TEXT};
        font-weight: bold;
        font-size: {_SZ + 1}pt;
        padding: 5px 6px;
        border: 1px solid {_CARD};
    }}
"""

_MSG_STYLE = f"color: {_ACCENT}; font-size: 11pt; padding: 12px;"
_LBL_STYLE = f"color: {_TEXT}; font-weight: bold; font-size: 10pt;"


def _make_table(headers):
    t = QTableWidget()
    t.setColumnCount(len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setAlternatingRowColors(True)
    t.setStyleSheet(_TABLE_STYLE)
    t.horizontalHeader().setStretchLastSection(True)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    t.verticalHeader().hide()
    t.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    return t


def _set_row(table, row, values, bold=False, align_right=None):
    table.setRowCount(max(table.rowCount(), row + 1))
    font = None
    if bold:
        font = table.font()
        font.setBold(True)
    for col, v in enumerate(values):
        item = QTableWidgetItem(str(v))
        if font:
            item.setFont(font)
        if align_right and col in align_right:
            item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        table.setItem(row, col, item)


def _combo(db_manager):
    c = QComboBox()
    c.setStyleSheet(_COMBO_STYLE)
    return c


def _group(title):
    g = QGroupBox(title)
    g.setStyleSheet(_GROUP_STYLE)
    return g


def _scroll(widget):
    s = QScrollArea()
    s.setWidgetResizable(True)
    s.setWidget(widget)
    s.setStyleSheet(f"background-color: {_DARK}; border: none;")
    return s


def _style_tabellino_table(tbl):
    tbl.setAlternatingRowColors(False)
    tbl.setStyleSheet(f"""
        QTableWidget {{
            background-color: {_CARD};
            color: {_TEXT};
            font-family: Arial, Helvetica, sans-serif;
            font-size: 7pt;
            border: 1px solid #555;
            gridline-color: #555;
        }}
        QTableWidget::item {{
            padding: 1px 3px;
        }}
        QHeaderView::section {{
            background-color: {_CARD};
            color: {_TEXT};
            font-weight: bold;
            font-size: 7pt;
            padding: 2px 4px;
            border: 1px solid #555;
        }}
    """)
    tbl.verticalHeader().hide()
    tbl.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
    tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)


def _style_tabellino_table_white(tbl):
    tbl.setAlternatingRowColors(False)
    tbl.setStyleSheet(f"""
        QTableWidget {{
            background-color: {_W_BG};
            color: {_W_TEXT};
            font-family: Arial, Helvetica, sans-serif;
            font-size: 7pt;
            border: 1px solid {_W_BORDER};
            gridline-color: #CCCCCC;
        }}
        QTableWidget::item {{
            padding: 0px 1px;
        }}
        QHeaderView::section {{
            background-color: #D0D0D0;
            color: {_W_TEXT};
            font-weight: bold;
            font-size: 7pt;
            padding: 1px 2px;
            border: 1px solid {_W_BORDER};
        }}
    """)
    tbl.verticalHeader().hide()
    tbl.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
    tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    tbl.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    tbl.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)


def _auto_resize_table(table, header_h=18):
    """Set fixed height to show all rows without internal scroll."""
    total = (table.horizontalHeader().height() or header_h) + table.frameWidth() * 2
    for r in range(table.rowCount()):
        total += table.rowHeight(r) if table.rowHeight(r) > 0 else 14
    table.setFixedHeight(total + 4)


def _header_item(text, span_cols=1, bold=True):
    item = QTableWidgetItem(text)
    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
    item.setBackground(QColor("#D0D0D0"))
    if bold:
        f = item.font()
        f.setBold(True)
        item.setFont(f)
    return item


class StatsView(QWidget):
    def __init__(self, db_manager=None, parent=None):
        super().__init__(parent)
        self.db = db_manager
        self._report = None
        self._match_id = None

        self.setStyleSheet(f"background-color: {_DARK}; color: {_TEXT};")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        sel_lbl = QLabel("Seleziona partita:")
        sel_lbl.setStyleSheet(_LBL_STYLE)

        self.match_combo = QComboBox()
        self.match_combo.setMinimumWidth(350)
        self.match_combo.setStyleSheet(_COMBO_STYLE)
        self.match_combo.currentIndexChanged.connect(self._on_match_changed)

        top_row = QHBoxLayout()
        top_row.addWidget(sel_lbl)
        top_row.addWidget(self.match_combo)
        top_row.addStretch()
        layout.addLayout(top_row)

        self.msg = QLabel()
        self.msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.msg.setStyleSheet(_MSG_STYLE)
        self.msg.hide()
        layout.addWidget(self.msg)

        self.tabs = QTabWidget()
        self.tabs.setStyleSheet(_TAB_STYLE)

        self._build_tabs()
        layout.addWidget(self.tabs)

        self._load_matches()

    # ── Tab builders ──────────────────────────────────────────

    def _build_tabs(self):
        self._build_match_report_tab()
        self._build_attack_tab()
        self._build_serve_tab()
        self._build_distribution_tab()
        self._build_reception_tab()

    # ── TAB 1: Tabellino Gara ────────────────────────────────

    def _build_match_report_tab(self):
        w = QWidget()
        w.setStyleSheet(f"background-color: {_W_BG};")
        lo = QVBoxLayout(w)
        lo.setContentsMargins(8, 8, 8, 8)
        lo.setSpacing(6)

        # ── Header: competition title + team score ──────────
        header_w = QWidget()
        header_w.setStyleSheet("background-color: transparent;")
        header_lo = QHBoxLayout(header_w)
        header_lo.setContentsMargins(0, 0, 0, 0)

        title_col = QVBoxLayout()
        self.tab_competition = QLabel()
        self.tab_competition.setStyleSheet(
            f"font-size: 22px; font-weight: bold; color: {_W_TEXT};"
        )
        self.tab_title = QLabel("Tabellino")
        self.tab_title.setStyleSheet(
            f"font-size: 30px; font-weight: bold; color: {_W_TEXT};"
        )
        title_col.addWidget(self.tab_competition)
        title_col.addWidget(self.tab_title)
        header_lo.addLayout(title_col)
        header_lo.addStretch()

        # Score box
        self.score_box = QWidget()
        self.score_box.setStyleSheet(
            f"background-color: {_W_CARD}; border: 1px solid {_W_BORDER}; border-radius: 2px; padding: 4px 8px;"
        )
        sb_lo = QVBoxLayout(self.score_box)
        sb_lo.setSpacing(0)
        self.score_home_lbl = QLabel()
        self.score_home_lbl.setStyleSheet(
            f"font-size: 14px; font-weight: bold; color: {_W_TEXT};"
        )
        self.score_away_lbl = QLabel()
        self.score_away_lbl.setStyleSheet(
            f"font-size: 14px; font-weight: bold; color: {_W_TEXT};"
        )
        sb_lo.addWidget(self.score_home_lbl)
        sb_lo.addWidget(self.score_away_lbl)
        header_lo.addWidget(self.score_box)

        lo.addWidget(header_w)

        # ── Info row: info box + parziali box side by side ──
        info_row = QHBoxLayout()
        info_row.setSpacing(10)

        # Info box (left)
        self.info_box = QWidget()
        self.info_box.setStyleSheet(
            f"background-color: transparent; padding: 2px 4px;"
        )
        info_lo = QHBoxLayout(self.info_box)
        info_lo.setSpacing(20)
        left_info = QVBoxLayout()
        left_info.setSpacing(2)
        right_info = QVBoxLayout()
        right_info.setSpacing(2)
        self.info_incontro = QLabel("Incontro")
        self.info_data = QLabel("Data")
        self.info_ora = QLabel("Ora")
        self.info_citta = QLabel("Città")
        for lbl in (self.info_incontro, self.info_data, self.info_ora, self.info_citta):
            lbl.setStyleSheet(f"color: {_W_TEXT}; font-size: 10px; font-weight: bold;")
            left_info.addWidget(lbl)
        self.info_spettatori = QLabel("Spettatori")
        self.info_impianto = QLabel("Impianto")
        for lbl in (self.info_spettatori, self.info_impianto):
            lbl.setStyleSheet(f"color: {_W_TEXT}; font-size: 10px; font-weight: bold;")
            right_info.addWidget(lbl)
        info_lo.addLayout(left_info)
        info_lo.addLayout(right_info)
        info_row.addWidget(self.info_box, stretch=1)

        # Parziali box (right)
        self.parziali_box = QWidget()
        self.parziali_box.setStyleSheet(
            f"background-color: transparent; padding: 2px 4px;"
        )
        pz_lo = QVBoxLayout(self.parziali_box)
        pz_lo.setSpacing(0)
        self.parziali_table = QTableWidget()
        self.parziali_table.setColumnCount(6)
        self.parziali_table.setHorizontalHeaderLabels(
            ["Set", "Durata", "", "", "", "Finali"]
        )
        self.parziali_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        _style_tabellino_table_white(self.parziali_table)
        self.parziali_table.horizontalHeader().setVisible(True)
        self.parziali_table.horizontalHeader().setStyleSheet(
            f"QHeaderView::section {{ border: none; background-color: {_W_BG}; font-weight: bold; font-size: 8px; padding: 1px 2px; }}"
        )
        pz_lo.addWidget(self.parziali_table)
        info_row.addWidget(self.parziali_box, stretch=1)
        lo.addLayout(info_row)

        # ── Referee line ────────────────────────────────────
        self.referee_label = QLabel()
        self.referee_label.setStyleSheet(
            f"color: {_W_TEXT}; font-size: 9px; font-weight: bold; padding: 2px 0; "
            f"border-top: 1px solid {_W_BORDER}; border-bottom: 1px solid {_W_BORDER};"
        )
        lo.addWidget(self.referee_label)

        # ── Team blocks side by side ──────────────────────
        teams_row = QHBoxLayout()
        teams_row.setSpacing(8)
        teams_row.addLayout(self._build_team_block(is_home=True))
        teams_row.addLayout(self._build_team_block(is_home=False))
        lo.addLayout(teams_row)

        # ── Footer legend ───────────────────────────────────
        self.legend_label = QLabel()
        self.legend_label.setWordWrap(True)
        self.legend_label.setStyleSheet(
            f"color: {_W_TEXT}; font-size: 8px; padding: 4px 8px; "
            f"border: 1px solid {_W_BORDER}; border-radius: 2px;"
        )
        self.legend_label.setText(
            "BP Break Points  Pt Punti  Err Errore  Mur Murato  "
            "Pos% Positiva  Prf Perfetto  V-P Vinti-Persi  "
            "[n] Palleggio Iniziale  [n] Formazione Iniziale  "
            "— Entrato  ○ Prima Battuta"
        )
        lo.addWidget(self.legend_label)

        self.version_label = QLabel("Click&Scout Versione 1.0.49")
        self.version_label.setStyleSheet(
            f"color: {_W_GRAY}; font-size: 8px; padding: 2px 0;"
        )
        lo.addWidget(self.version_label)

        self.tabs.addTab(_scroll(w), "Tabellino Gara")

    def _build_team_block(self, is_home: bool) -> QVBoxLayout:
        """Build a team block layout with name, player table, and bottom section."""
        prefix = "home" if is_home else "away"
        block = QVBoxLayout()
        block.setSpacing(2)

        # Team name
        name_lbl = QLabel()
        name_lbl.setObjectName(f"tab_team_name_{prefix}")
        name_lbl.setStyleSheet(
            f"font-size: 13px; font-weight: bold; color: {_W_TEXT};"
        )
        block.addWidget(name_lbl)
        setattr(self, f"tab_team_name_{prefix}", name_lbl)

        # Player table
        ptable = QTableWidget()
        ptable.setObjectName(f"tab_team_table_{prefix}")
        ptable.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        _style_tabellino_table_white(ptable)
        block.addWidget(ptable)
        setattr(self, f"tab_team_table_{prefix}", ptable)

        # Bottom section: coach (left) + PV table (right)
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(8)

        coach_box = QWidget()
        coach_box.setStyleSheet(f"background-color: transparent;")
        coach_lo = QVBoxLayout(coach_box)
        coach_lo.setContentsMargins(0, 0, 0, 0)
        coach_lo.setSpacing(1)
        coach_allen = QLabel()
        coach_allen.setObjectName(f"tab_coach_allen_{prefix}")
        coach_allen.setStyleSheet(f"color: {_W_TEXT}; font-size: 9px; font-weight: bold;")
        coach_assist = QLabel()
        coach_assist.setObjectName(f"tab_coach_assist_{prefix}")
        coach_assist.setStyleSheet(f"color: {_W_TEXT}; font-size: 9px;")
        coach_lo.addWidget(coach_allen)
        coach_lo.addWidget(coach_assist)
        bottom_row.addWidget(coach_box, stretch=1)
        setattr(self, f"tab_coach_allen_{prefix}", coach_allen)
        setattr(self, f"tab_coach_assist_{prefix}", coach_assist)

        # PV table
        pv_tbl = QTableWidget()
        pv_tbl.setObjectName(f"tab_pv_table_{prefix}")
        pv_tbl.setColumnCount(6)
        pv_tbl.setHorizontalHeaderLabels(
            ["", "Punti Vinti", "Batt", "Att", "Mur", "Er.Av."]
        )
        pv_tbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        _style_tabellino_table_white(pv_tbl)
        bottom_row.addWidget(pv_tbl, stretch=2)
        setattr(self, f"tab_pv_table_{prefix}", pv_tbl)

        block.addLayout(bottom_row)
        return block

    # ── TAB 2: Attacco ───────────────────────────────────────

    def _build_attack_tab(self):
        w = QWidget()
        w.setStyleSheet(f"background-color: {_DARK};")
        lo = QVBoxLayout(w)
        lo.setContentsMargins(8, 8, 8, 8)
        lo.setSpacing(8)

        team_lo = QHBoxLayout()
        team_lbl = QLabel("Squadra:")
        team_lbl.setStyleSheet(f"color: {_TEXT}; font-weight: bold; font-size: 10pt;")
        team_lo.addWidget(team_lbl)
        self.attack_team = _combo(self.db)
        self.attack_team.addItem("Casa", "home")
        self.attack_team.addItem("Ospite", "away")
        self.attack_team.currentIndexChanged.connect(self._render_attack)
        team_lo.addWidget(self.attack_team)
        team_lo.addStretch()
        lo.addLayout(team_lo)

        self.attack_table = _make_table(
            ["#", "Nome", "Totale", "Punto", "Positivo",
             "Negativo", "Errore", "Murato", "Efficienza%", "%"]
        )
        self.attack_table.cellClicked.connect(self._on_attack_clicked)
        lo.addWidget(self.attack_table, stretch=3)

        self.attack_zone_box = _group("Per zona")
        zone_lo = QVBoxLayout(self.attack_zone_box)
        self.attack_zone_label = QLabel("Clicca un giocatore per vedere i dettagli per zona")
        self.attack_zone_label.setStyleSheet(f"color: {_TEXT}; font-style: italic; padding: 4px;")
        zone_lo.addWidget(self.attack_zone_label)
        self.attack_zone_table = _make_table(
            ["Zona", "Totale", "Punto", "Pos", "Neg", "Err", "Eff%"]
        )
        zone_lo.addWidget(self.attack_zone_table)
        lo.addWidget(self.attack_zone_box, stretch=2)

        self.tabs.addTab(_scroll(w), "Attacco")

    # ── TAB 3: Battuta ───────────────────────────────────────

    def _build_serve_tab(self):
        w = QWidget()
        w.setStyleSheet(f"background-color: {_DARK};")
        lo = QVBoxLayout(w)
        lo.setContentsMargins(8, 8, 8, 8)
        lo.setSpacing(8)

        team_lo = QHBoxLayout()
        team_lbl = QLabel("Squadra:")
        team_lbl.setStyleSheet(f"color: {_TEXT}; font-weight: bold; font-size: 10pt;")
        team_lo.addWidget(team_lbl)
        self.serve_team = _combo(self.db)
        self.serve_team.addItem("Casa", "home")
        self.serve_team.addItem("Ospite", "away")
        self.serve_team.currentIndexChanged.connect(self._render_serve)
        team_lo.addWidget(self.serve_team)
        team_lo.addStretch()
        lo.addLayout(team_lo)

        self.serve_table = _make_table(
            ["#", "Nome", "Totale", "Ace", "Positivo",
             "Errore", "Efficienza%", "Ace%"]
        )
        self.serve_table.cellClicked.connect(self._on_serve_clicked)
        lo.addWidget(self.serve_table, stretch=3)

        self.serve_zone_box = _group("Probabilità zona arrivo")
        zone_lo = QVBoxLayout(self.serve_zone_box)
        self.serve_zone_label = QLabel("Clicca un giocatore per vedere le probabilità per zona")
        self.serve_zone_label.setStyleSheet(f"color: {_TEXT}; font-style: italic; padding: 4px;")
        zone_lo.addWidget(self.serve_zone_label)
        self.serve_zone_table = _make_table(["Zona", "Count", "%", "Bar"])
        zone_lo.addWidget(self.serve_zone_table)
        lo.addWidget(self.serve_zone_box, stretch=2)

        self.tabs.addTab(_scroll(w), "Battuta")

    # ── TAB 4: Distribuzione ─────────────────────────────────

    def _build_distribution_tab(self):
        w = QWidget()
        w.setStyleSheet(f"background-color: {_DARK};")
        lo = QVBoxLayout(w)
        lo.setContentsMargins(8, 8, 8, 8)
        lo.setSpacing(8)

        team_lo = QHBoxLayout()
        team_lbl = QLabel("Squadra:")
        team_lbl.setStyleSheet(f"color: {_TEXT}; font-weight: bold; font-size: 10pt;")
        team_lo.addWidget(team_lbl)
        self.dist_team = _combo(self.db)
        self.dist_team.addItem("Casa", "home")
        self.dist_team.addItem("Ospite", "away")
        self.dist_team.currentIndexChanged.connect(self._on_dist_team_changed)
        team_lo.addWidget(self.dist_team)

        team_lo.addWidget(QLabel("Palleggiatore:"))
        self.dist_setter = _combo(self.db)
        self.dist_setter.currentIndexChanged.connect(self._render_distribution)
        team_lo.addWidget(self.dist_setter)
        team_lo.addStretch()
        lo.addLayout(team_lo)

        grid = QHBoxLayout()

        left = QVBoxLayout()
        self.dist_zone_box = _group("Per zona alzata")
        zlo = QVBoxLayout(self.dist_zone_box)
        self.dist_zone_table = _make_table(["Zona", "Count", "%"])
        zlo.addWidget(self.dist_zone_table)
        left.addWidget(self.dist_zone_box)

        self.dist_player_box = _group("Per giocatore")
        plo = QVBoxLayout(self.dist_player_box)
        self.dist_player_table = _make_table(["Giocatore", "Count", "%"])
        plo.addWidget(self.dist_player_table)
        left.addWidget(self.dist_player_box)

        right = QVBoxLayout()
        self.dist_combo_box = _group("Per combinazione")
        clo = QVBoxLayout(self.dist_combo_box)
        self.dist_combo_table = _make_table(["Combinazione", "Count", "%"])
        clo.addWidget(self.dist_combo_table)
        right.addWidget(self.dist_combo_box)

        self.dist_code_box = _group("Per codice alzata")
        klo = QVBoxLayout(self.dist_code_box)
        self.dist_code_table = _make_table(["Codice", "Count", "%"])
        klo.addWidget(self.dist_code_table)
        right.addWidget(self.dist_code_box)

        grid.addLayout(left)
        grid.addLayout(right)
        lo.addLayout(grid)

        self.tabs.addTab(_scroll(w), "Distribuzione")

    # ── TAB 5: Ricezione ─────────────────────────────────────

    def _build_reception_tab(self):
        w = QWidget()
        w.setStyleSheet(f"background-color: {_DARK};")
        lo = QVBoxLayout(w)
        lo.setContentsMargins(8, 8, 8, 8)
        lo.setSpacing(8)

        team_lo = QHBoxLayout()
        team_lbl = QLabel("Squadra:")
        team_lbl.setStyleSheet(f"color: {_TEXT}; font-weight: bold; font-size: 10pt;")
        team_lo.addWidget(team_lbl)
        self.rec_team = _combo(self.db)
        self.rec_team.addItem("Casa", "home")
        self.rec_team.addItem("Ospite", "away")
        self.rec_team.currentIndexChanged.connect(self._render_reception)
        team_lo.addWidget(self.rec_team)
        team_lo.addStretch()
        lo.addLayout(team_lo)

        self.rec_table = _make_table(
            ["#", "Nome", "Totale", "Perfetta", "Positiva",
             "Negativa", "Errore", "Eff%", "Pos%"]
        )
        self.rec_table.cellClicked.connect(self._on_rec_clicked)
        lo.addWidget(self.rec_table, stretch=3)

        self.rec_zone_box = _group("Per zona ricezione")
        zlo = QVBoxLayout(self.rec_zone_box)
        self.rec_zone_label = QLabel("Clicca un giocatore per vedere i dettagli per zona")
        self.rec_zone_label.setStyleSheet(f"color: {_TEXT}; font-style: italic; padding: 4px;")
        zlo.addWidget(self.rec_zone_label)
        self.rec_zone_table = _make_table(
            ["Zona", "Totale", "Perf", "Pos", "Neg", "Err", "Eff%"]
        )
        zlo.addWidget(self.rec_zone_table)
        lo.addWidget(self.rec_zone_box, stretch=2)

        self.tabs.addTab(_scroll(w), "Ricezione")

    # ── Data loading ─────────────────────────────────────────

    def _load_matches(self):
        if not self.db:
            self.msg.setText("Database non configurato")
            self.msg.show()
            return
        try:
            with self.db.session_scope() as session:
                matches = session.query(Match).order_by(Match.date.desc()).all()
                self.match_combo.blockSignals(True)
                self.match_combo.clear()
                self.match_combo.addItem("-- Nessuna partita selezionata --", None)
                for m in matches:
                    label = (
                        f"{m.home_team.name} vs {m.away_team.name}"
                        f" - {m.date.strftime('%Y-%m-%d')}"
                    )
                    self.match_combo.addItem(label, m.id)
                self.match_combo.blockSignals(False)
                if matches:
                    self.match_combo.setCurrentIndex(1)
        except Exception as e:
            self.msg.setText(f"Errore caricamento partite: {e}")
            self.msg.show()

    def _on_match_changed(self, idx):
        match_id = self.match_combo.currentData()
        if not match_id:
            self._clear_all()
            return
        self._match_id = match_id
        self._load_report(match_id)

    def _load_report(self, match_id):
        if not self.db:
            return
        try:
            with self.db.session_scope() as session:
                engine = StatsEngine(session)
                self._report = engine.compute_match_report(match_id)
            self.msg.hide()
            self._render_report()
        except Exception as e:
            self.msg.setText(f"Errore calcolo statistiche: {e}")
            self.msg.show()
            self._report = None
            self._clear_all()

    def _clear_all(self):
        for tbl in [self.parziali_table, self.tab_team_table_home,
                    self.tab_team_table_away, self.tab_pv_table_home,
                    self.tab_pv_table_away]:
            tbl.setRowCount(0)
        for table in [self.attack_table, self.serve_table,
                      self.rec_table, self.dist_zone_table,
                      self.dist_player_table, self.dist_combo_table,
                      self.dist_code_table, self.attack_zone_table,
                      self.serve_zone_table, self.rec_zone_table]:
            table.setRowCount(0)
        self.score_home_lbl.setText("")
        self.score_away_lbl.setText("")

    # ── Tabellino render helpers ─────────────────────────

    def _team_player_rows(self, ts: TeamStats, side_label: str,
                          player_set_info: dict[int, dict[int, str]] | None = None):
        """Build list of row-data dicts for a team; last is total."""
        rows: list[dict] = []
        players = sorted(ts.players.values(), key=lambda p: (p.number or 9999))
        totals = [0] * 16
        for p in players:
            set_info = player_set_info.get(p.player_id, {}) if player_set_info else {}
            row = self._player_tabellino_row(p, set_info)
            rows.append(row)
            for i in range(16):
                totals[i] += row["vals"][i]
        total_row = {
            "number": "",
            "role": "",
            "name": "Totali Squadra",
            "set_cells": [""] * 5,
            "vals": totals,
        }
        rows.append(total_row)
        return rows

    def _player_tabellino_row(self, p: PlayerMatchStats,
                               set_info: dict[int, str] | None = None) -> dict:
        a = p.attack
        s = p.serve
        r = p.reception
        b = p.block

        punti_tot = a.point + b.point + s.ace
        bp = a.point + b.point
        vp = punti_tot - a.error - s.error

        role = ""
        if p.is_libero:
            role = "L"
        if p.is_captain:
            role += "C"

        att_pt_pct = a.percent if a.total > 0 else 0.0
        pos_pct = r.positive_percent if r.total > 0 else 0.0
        prf_pct = r.perfect / r.total if r.total > 0 else 0.0

        vals = [
            punti_tot,              # 0: Punti Tot
            max(bp, 0),             # 1: BP
            vp,                     # 2: V-P
            s.total,                # 3: Battuta Tot
            s.error,                # 4: Battuta Err
            s.ace,                  # 5: Battuta Pt
            r.total,                # 6: Ricezione Tot
            r.error,                # 7: Ricezione Err
            pos_pct,                # 8: Ricezione Pos%
            prf_pct,                # 9: Ricezione Prf%
            a.total,                # 10: Attacco Tot
            a.error,                # 11: Attacco Err
            a.blocked,              # 12: Attacco Mur
            a.point,                # 13: Attacco Pt
            att_pt_pct,             # 14: Attacco Pt%
            b.point,                # 15: Mu Pt
        ]
        set_cells = [""] * 5
        if set_info:
            for sn in range(1, 6):
                val = set_info.get(sn)
                if val and val != "":
                    set_cells[sn - 1] = val  # rotation number or "S"
                else:
                    set_cells[sn - 1] = ""
        return {
            "number": p.number,
            "role": role,
            "name": p.player_name,
            "set_cells": set_cells,
            "vals": vals,
        }

    def _format_vp(self, v):
        if v > 0:
            return f"+{v}"
        return str(v)

    def _fmt_pct(self, v):
        return f"{v * 100:.1f}%" if v >= 0 else ".0%"

    def _build_tabellino_table(self, table, rows):
        """Populate the 24-column player stats table matching HTML layout."""
        table.setRowCount(0)
        if not rows:
            return

        COL_NUM = 24
        table.setColumnCount(COL_NUM)
        table.horizontalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)

        total_rows = len(rows) + 2
        table.setRowCount(total_rows)

        # ── Row 0: group header row ─────────────────────────
        n_item = _header_item("#")
        table.setItem(0, 0, n_item)
        table.setSpan(0, 0, 2, 1)

        nome_item = _header_item("Nome")
        table.setItem(0, 1, nome_item)
        table.setSpan(0, 1, 2, 2)

        for col, text, span in [
            (3, "Set", 5), (8, "Punti", 3), (11, "Battuta", 3),
            (14, "Ricezione", 4), (18, "Attacco", 5),
        ]:
            item = _header_item(text)
            table.setItem(0, col, item)
            if span > 1:
                table.setSpan(0, col, 1, span)

        mu_item = _header_item("Mu Pt")
        table.setItem(0, 23, mu_item)
        table.setSpan(0, 23, 2, 1)

        # ── Row 1: sub-headers ──────────────────────────────
        for col, txt in enumerate([
            None, None, None,
            "1", "2", "3", "4", "5",
            "Tot", "BP", "V-P",
            "Tot", "Err", "Pt",
            "Tot", "Err", "Pos%", "Prf%",
            "Tot", "Err", "Mur", "Pt", "Pt%",
            None,
        ]):
            if txt is None:
                continue
            table.setItem(1, col, _header_item(txt))

        # ── Data rows (row 2+) ──────────────────────────────
        gray = QColor(_W_GRAY)
        for i, rd in enumerate(rows):
            row_idx = i + 2
            is_total = (rd["name"] == "Totali Squadra")
            if is_total:
                bg_color = QColor("#E0E0E0")
            elif i % 2 == 0:
                bg_color = QColor("#FFFFFF")
            else:
                bg_color = QColor("#EAEAEA")

            self._set_tab_item(table, row_idx, 0, str(rd["number"] or ""),
                               bg_color, is_total, center=True)
            self._set_tab_item(table, row_idx, 1, rd["role"],
                               bg_color, is_total, center=True)
            self._set_tab_item(table, row_idx, 2, rd["name"],
                               bg_color, is_total, align_left=True)

            for si, spos in enumerate(rd.get("set_cells", [""] * 5)):
                txt = spos if spos else ""
                self._set_tab_item(table, row_idx, 3 + si, txt,
                                   bg_color, is_total, center=True)
                item = table.item(row_idx, 3 + si)
                if item and item.text() == "S":
                    item.setText("▪")

            for vi, v in enumerate(rd["vals"]):
                col = 8 + vi
                if vi in (8, 9, 14):
                    txt = self._fmt_pct(v) if v >= 0 else "."
                elif vi == 2:
                    txt = self._format_vp(v)
                else:
                    txt = self._dot_val(v)
                self._set_tab_item(table, row_idx, col, txt, bg_color, is_total)
                item = table.item(row_idx, col)
                if item and item.text() == ".":
                    item.setForeground(gray)

        # Row heights
        vhdr = table.verticalHeader()
        vhdr.setMinimumSectionSize(12)
        vhdr.setDefaultSectionSize(14)
        for r in range(table.rowCount()):
            table.setRowHeight(r, 14 if r >= 2 else 16)

        # Column widths — set AFTER spans so they aren't overridden
        hdr = table.horizontalHeader()
        hdr.setMinimumSectionSize(8)
        hdr.setDefaultSectionSize(16)
        table.setColumnWidth(0, 22)   # #
        table.setColumnWidth(1, 10)   # Ruolo
        table.setColumnWidth(2, 100)  # Nome
        for c in range(3, 8):
            table.setColumnWidth(c, 12)  # Set 1-5
        for c in range(8, 11):
            table.setColumnWidth(c, 42)  # Punti
        for c in range(11, 14):
            table.setColumnWidth(c, 40)  # Battuta
        for c in range(14, 18):
            table.setColumnWidth(c, 42)  # Ricezione
        for c in range(18, 23):
            table.setColumnWidth(c, 40)  # Attacco
        table.setColumnWidth(23, 36)  # Mu Pt

        # Stretch columns to fill available width
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hdr.setStretchLastSection(True)

    def _dot_val(self, v):
        """Return '.' for 0, otherwise str(v)."""
        if v == 0:
            return "."
        return str(v)

    def _set_tab_item(self, table, row, col, text, bg_color, bold,
                       center=False, align_left=False):
        item = QTableWidgetItem(text)
        item.setBackground(bg_color)
        if bold:
            f = item.font()
            f.setBold(True)
            item.setFont(f)
        if center:
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
        elif align_left:
            item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        else:
            item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        table.setItem(row, col, item)

    # ── Render tabellino data ─────────────────────────────

    def _render_report(self):
        if not self._report:
            return
        r = self._report

        # ── Header ──────────────────────────────────────────
        self.tab_competition.setText(r.competition or "")
        self.tab_title.setText("Tabellino")

        home_sets_won = sum(1 for h, a in r.set_scores if h > a and (h + a) > 0)
        away_sets_won = sum(1 for h, a in r.set_scores if a > h and (h + a) > 0)
        self.score_home_lbl.setText(
            f"{r.home_team}    {home_sets_won}"
        )
        self.score_away_lbl.setText(
            f"{r.away_team}    {away_sets_won}"
        )

        # ── Match info ──────────────────────────────────────
        self.info_incontro.setText(f"Incontro  {r.home_team} - {r.away_team}")
        self.info_data.setText(f"Data  {r.match_date}")
        self.info_ora.setText(f"Ora  {r.match_time}")
        self.info_citta.setText("Città  —")
        self.info_spettatori.setText("Spettatori  —")
        self.info_impianto.setText(f"Impianto  {r.venue}" if r.venue else "Impianto  —")

        # ── Parziali (set scores) ───────────────────────────
        tbl = self.parziali_table
        tbl.setRowCount(0)
        sd_list = r.set_details if r.set_details else []
        # Build header manually: row 0 = empty, row 1 = sub-headers
        # But we keep the default horizontal header for simplicity
        tbl.setHorizontalHeaderLabels(
            ["Set", "Durata", "", "", "", "Finali"]
        )
        # Set first col width
        total_duration = 0
        for i, sd in enumerate(sd_list):
            row_idx = tbl.rowCount()
            tbl.insertRow(row_idx)
            mins = sd.duration / 60 if sd.duration else 0
            dur_str = f"{mins:.2f}" if sd.duration else "—"
            total_duration += sd.duration
            final_str = f"{sd.score_home}-{sd.score_away}"
            tbl.setItem(row_idx, 0, _header_item(str(sd.set_number)))
            tbl.setItem(row_idx, 1, _header_item(dur_str))
            tbl.setItem(row_idx, 2, _header_item(""))
            tbl.setItem(row_idx, 3, _header_item(""))
            tbl.setItem(row_idx, 4, _header_item(""))
            tbl.setItem(row_idx, 5, _header_item(final_str))
            final_item = tbl.item(row_idx, 5)
            if final_item:
                final_item.setBackground(QColor(_W_ALT))
        if sd_list:
            total_mins = total_duration / 60 if total_duration else 0
            total_home = sum(sd.score_home for sd in sd_list)
            total_away = sum(sd.score_away for sd in sd_list)
            row_idx = tbl.rowCount()
            tbl.insertRow(row_idx)
            tbl.setItem(row_idx, 0, _header_item(""))
            tbl.setItem(row_idx, 1, _header_item(f"{total_mins:.2f}" if total_duration else "—"))
            tbl.setItem(row_idx, 2, _header_item(""))
            tbl.setItem(row_idx, 3, _header_item(""))
            tbl.setItem(row_idx, 4, _header_item(""))
            tbl.setItem(row_idx, 5, _header_item(f"{total_home}-{total_away}"))
        _auto_resize_table(tbl)

        # ── Referee ─────────────────────────────────────────
        self.referee_label.setText(f"Arbitri  {r.referee}" if r.referee else "Arbitri  —")

        # ── Team blocks ─────────────────────────────────────
        sp_info = r.set_player_info

        def render_team_block(prefix, ts, team_name, sd_list, get_pts, get_att, get_blk, get_srv, get_err):
            name_lbl = getattr(self, f"tab_team_name_{prefix}")
            ptable = getattr(self, f"tab_team_table_{prefix}")
            coach_allen = getattr(self, f"tab_coach_allen_{prefix}")
            coach_assist = getattr(self, f"tab_coach_assist_{prefix}")
            pv_tbl = getattr(self, f"tab_pv_table_{prefix}")

            name_lbl.setText(team_name)
            raw_sp = sp_info.get(prefix, {})
            # Transpose: {set_num: {player_id: str}} -> {player_id: {set_num: str}}
            team_sp_info: dict[int, dict[int, str]] = {}
            for sn, pid_map in raw_sp.items():
                for pid, rot in pid_map.items():
                    team_sp_info.setdefault(pid, {})[sn] = rot
            rows = self._team_player_rows(ts, team_name, team_sp_info)
            self._build_tabellino_table(ptable, rows)
            _auto_resize_table(ptable)

            coach_allen.setText(f"allenatore  {r.coach_home if prefix == 'home' else r.coach_away or '—'}")
            coach_assist.setText(f"assistente  {r.assistant_home if prefix == 'home' else r.assistant_away or '—'}")

            pv_tbl.setRowCount(0)
            for sd in sd_list:
                ri = pv_tbl.rowCount()
                pv_tbl.insertRow(ri)
                pv_tbl.setItem(ri, 0, _header_item(f"Set {sd.set_number}"))
                pv_tbl.setItem(ri, 1, _header_item(str(get_pts(sd))))
                pv_tbl.setItem(ri, 2, _header_item(str(get_srv(sd))))
                pv_tbl.setItem(ri, 3, _header_item(str(get_att(sd))))
                pv_tbl.setItem(ri, 4, _header_item(str(get_blk(sd))))
                pv_tbl.setItem(ri, 5, _header_item(str(get_err(sd))))
            _auto_resize_table(pv_tbl)

        render_team_block(
            "home", r.home, r.home_team, sd_list,
            lambda sd: sd.score_home,
            lambda sd: sd.home_attack,
            lambda sd: sd.home_block,
            lambda sd: sd.home_serve,
            lambda sd: sd.home_opp_error,
        )
        render_team_block(
            "away", r.away, r.away_team, sd_list,
            lambda sd: sd.score_away,
            lambda sd: sd.away_attack,
            lambda sd: sd.away_block,
            lambda sd: sd.away_serve,
            lambda sd: sd.away_opp_error,
        )

        # ── Render other tabs ───────────────────────────────
        self._render_attack()
        self._render_serve()
        self._render_reception()
        self._on_dist_team_changed()

    # ── Attack ───────────────────────────────────────────────

    def _get_team_stats(self, side):
        if not self._report:
            return None
        if side == "home":
            return self._report.home
        return self._report.away

    def _render_attack(self):
        side = self.attack_team.currentData()
        ts = self._get_team_stats(side)
        self.attack_table.setRowCount(0)
        if not ts:
            return
        players = list(ts.players.values())
        players.sort(key=lambda p: (p.number or 9999))
        right = {2, 3, 4, 5, 6, 7, 8, 9}
        for i, p in enumerate(players):
            a = p.attack
            row = [
                str(p.number or ""), p.player_name,
                str(a.total), str(a.point), str(a.positive),
                str(a.negative), str(a.error), str(a.blocked),
                _pct(a.efficiency), _pct(a.percent),
            ]
            _set_row(self.attack_table, i, row, align_right=right)
        self.attack_zone_table.setRowCount(0)
        self.attack_zone_label.setText("Clicca un giocatore per vedere i dettagli per zona")

    def _on_attack_clicked(self, row, col):
        side = self.attack_team.currentData()
        ts = self._get_team_stats(side)
        if not ts:
            return
        players = list(ts.players.values())
        players.sort(key=lambda p: (p.number or 9999))
        if row < 0 or row >= len(players):
            return
        p = players[row]
        self._show_attack_zones(p)

    def _show_attack_zones(self, p):
        table = self.attack_zone_table
        table.setRowCount(0)
        self.attack_zone_label.setText(
            f"Dettaglio per zona — {p.player_name} (#{p.number})"
        )
        zones = getattr(p.attack, "by_zone", None)
        if not zones:
            table.setRowCount(1)
            table.setItem(0, 0, QTableWidgetItem("Nessun dato per zona"))
            return
        right = {1, 2, 3, 4, 5, 6}
        sorted_zones = sorted(zones.items(), key=lambda x: int(x[0]) if x[0].isdigit() else 99)
        for i, (zone, zs) in enumerate(sorted_zones):
            row = [
                f"Zona {zone}", str(zs.total), str(zs.point),
                str(zs.positive), str(zs.negative), str(zs.error),
                _pct(zs.efficiency),
            ]
            _set_row(table, i, row, align_right=right)

    # ── Serve ────────────────────────────────────────────────

    def _render_serve(self):
        side = self.serve_team.currentData()
        ts = self._get_team_stats(side)
        self.serve_table.setRowCount(0)
        if not ts:
            return
        players = list(ts.players.values())
        players.sort(key=lambda p: (p.number or 9999))
        right = {2, 3, 4, 5, 6, 7}
        for i, p in enumerate(players):
            s = p.serve
            row = [
                str(p.number or ""), p.player_name,
                str(s.total), str(s.ace), str(s.positive),
                str(s.error), _pct(s.efficiency), _pct(s.ace_percent),
            ]
            _set_row(self.serve_table, i, row, align_right=right)
        self.serve_zone_table.setRowCount(0)
        self.serve_zone_label.setText(
            "Clicca un giocatore per vedere le probabilità per zona"
        )

    def _on_serve_clicked(self, row, col):
        side = self.serve_team.currentData()
        ts = self._get_team_stats(side)
        if not ts:
            return
        players = list(ts.players.values())
        players.sort(key=lambda p: (p.number or 9999))
        if row < 0 or row >= len(players):
            return
        p = players[row]
        self._show_serve_zones(p)

    def _show_serve_zones(self, p):
        table = self.serve_zone_table
        table.setRowCount(0)
        self.serve_zone_label.setText(
            f"Probabilità zona arrivo — {p.player_name} (#{p.number})"
        )
        zone_data = getattr(p.serve, "by_zone_end", None)
        if not zone_data:
            table.setRowCount(1)
            table.setItem(0, 0, QTableWidgetItem("Nessun dato"))
            return
        total = sum(zone_data.values())
        if total == 0:
            table.setRowCount(1)
            table.setItem(0, 0, QTableWidgetItem("Nessuna battuta registrata"))
            return
        prob_fn = getattr(p.serve, "zone_probability", None)
        sorted_zones = sorted(zone_data.items(), key=lambda x: int(x[0]) if x[0].isdigit() else 99)
        for i, (zone, count) in enumerate(sorted_zones):
            pct = prob_fn(zone) if prob_fn else (count / total)
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(int(pct * 100))
            bar.setTextVisible(False)
            bar.setStyleSheet(f"""
                QProgressBar {{
                    background-color: {_ALT};
                    border: none;
                    border-radius: 3px;
                    height: 16px;
                }}
                QProgressBar::chunk {{
                    background-color: {_ACCENT};
                    border-radius: 3px;
                }}
            """)
            _set_row(table, i, [
                f"Zona {zone}", str(count), _pct(pct), ""
            ], align_right={1, 2})
            table.setCellWidget(i, 3, bar)

    # ── Distribution ─────────────────────────────────────────

    def _on_dist_team_changed(self):
        self.dist_setter.blockSignals(True)
        self.dist_setter.clear()
        side = self.dist_team.currentData()
        ts = self._get_team_stats(side)
        if ts:
            setters_items = []
            for pid, p in ts.players.items():
                st = getattr(p, "setter", None)
                if st and st.total > 0:
                    setters_items.append((pid, p.player_name, p.number))
            setters_items.sort(key=lambda x: x[2] or 9999)
            for pid, name, num in setters_items:
                label = f"#{num} {name}" if num else name
                self.dist_setter.addItem(label, pid)
        self.dist_setter.blockSignals(False)
        self._render_distribution()

    def _render_distribution(self):
        for tbl in [self.dist_zone_table, self.dist_player_table,
                    self.dist_combo_table, self.dist_code_table]:
            tbl.setRowCount(0)
        side = self.dist_team.currentData()
        ts = self._get_team_stats(side)
        if not ts:
            return
        pid = self.dist_setter.currentData()
        if pid is None:
            return
        p = ts.players.get(pid)
        if not p:
            return
        st = getattr(p, "setter", None)
        if not st:
            return
        right = {1, 2}
        self._populate_dist_table(self.dist_zone_table, st.by_zone_end, "Zona {0}", right)
        self._populate_dist_table(self.dist_player_table, st.by_player, "{0}", right)
        self._populate_dist_table(self.dist_combo_table, st.by_combo, "{0}", right)
        self._populate_dist_table(self.dist_code_table, st.by_set_code, "{0}", right)

    def _populate_dist_table(self, table, data, label_fmt, align_right):
        table.setRowCount(0)
        if not data:
            table.setRowCount(1)
            table.setItem(0, 0, QTableWidgetItem("Nessun dato"))
            return
        total = sum(data.values())
        if total == 0:
            table.setRowCount(1)
            table.setItem(0, 0, QTableWidgetItem("Nessun dato"))
            return
        sorted_items = sorted(data.items(), key=lambda x: -x[1])
        for i, (key, count) in enumerate(sorted_items):
            label = label_fmt.format(key) if "{" in label_fmt else label_fmt
            _set_row(table, i, [
                label.format(key) if "{" in label_fmt else key,
                str(count), _pct(count / total),
            ], align_right=align_right)

    # ── Reception ────────────────────────────────────────────

    def _render_reception(self):
        side = self.rec_team.currentData()
        ts = self._get_team_stats(side)
        self.rec_table.setRowCount(0)
        if not ts:
            return
        players = list(ts.players.values())
        players.sort(key=lambda p: (p.number or 9999))
        right = {2, 3, 4, 5, 6, 7, 8}
        for i, p in enumerate(players):
            r = p.reception
            row = [
                str(p.number or ""), p.player_name,
                str(r.total), str(r.perfect), str(r.positive),
                str(r.negative), str(r.error),
                _pct(r.efficiency), _pct(r.positive_percent),
            ]
            _set_row(self.rec_table, i, row, align_right=right)
        self.rec_zone_table.setRowCount(0)
        self.rec_zone_label.setText(
            "Clicca un giocatore per vedere i dettagli per zona"
        )

    def _on_rec_clicked(self, row, col):
        side = self.rec_team.currentData()
        ts = self._get_team_stats(side)
        if not ts:
            return
        players = list(ts.players.values())
        players.sort(key=lambda p: (p.number or 9999))
        if row < 0 or row >= len(players):
            return
        p = players[row]
        self._show_rec_zones(p)

    def _show_rec_zones(self, p):
        table = self.rec_zone_table
        table.setRowCount(0)
        self.rec_zone_label.setText(
            f"Dettaglio per zona — {p.player_name} (#{p.number})"
        )
        zones = getattr(p.reception, "by_zone", None)
        if not zones:
            table.setRowCount(1)
            table.setItem(0, 0, QTableWidgetItem("Nessun dato per zona"))
            return
        right = {1, 2, 3, 4, 5, 6}
        sorted_zones = sorted(zones.items(), key=lambda x: int(x[0]) if x[0].isdigit() else 99)
        for i, (zone, zs) in enumerate(sorted_zones):
            row = [
                f"Zona {zone}", str(zs.total), str(zs.perfect),
                str(zs.positive), str(zs.negative), str(zs.error),
                _pct(zs.efficiency),
            ]
            _set_row(table, i, row, align_right=right)
