"""
New Match Dialog - Dialog per creare una nuova partita
"""

from datetime import datetime

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QDialogButtonBox,
    QMessageBox,
    QPushButton,
    QStyle,
    QTextEdit,
    QVBoxLayout,
)


class _QuickTeamDialog(QDialog):
    """Creazione rapida squadra: nome + categoria."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Nuova Squadra")
        self.setMinimumWidth(360)
        self.team_data: dict | None = None

        v = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("es. Volley Milano")
        self.category_edit = QLineEdit()
        self.category_edit.setPlaceholderText("es. Serie A3 (opzionale)")
        form.addRow("Nome squadra:", self.name_edit)
        form.addRow("Categoria:", self.category_edit)
        v.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)

    def _on_accept(self):
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Nuova Squadra", "Inserisci il nome della squadra.")
            return
        self.team_data = {
            "name": name,
            "category": self.category_edit.text().strip() or None,
        }
        self.accept()


class NewMatchDialog(QDialog):
    """
    Dialog per creare una nuova partita.

    Emette un signal 'match_created' quando viene creata una partita con successo.
    """

    match_created = pyqtSignal(int)  # Emette l'ID della nuova partita

    def __init__(self, db_manager, parent=None):
        """Inizializza dialog nuova partita."""
        super().__init__(parent)
        self.db = db_manager
        self.teams = []
        self.new_match = None

        self.setWindowTitle("Nuova Partita")
        self.setModal(True)
        self.setMinimumWidth(500)

        self._load_teams()
        self._setup_ui()

    def _load_teams(self):
        """Carica la lista di squadre dal database"""
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import Team

                teams_data = session.query(Team).order_by(Team.name).all()
                self.teams = [{"id": t.id, "name": t.name} for t in teams_data]
        except Exception as e:
            print(f"⚠️ Error loading teams: {e}")
            self.teams = []

    def _on_quick_new_team(self):
        """Crea una squadra al volo e ricarica le combo mantenendo le selezioni."""
        dialog = _QuickTeamDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.team_data:
            return
        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import Team

                team = Team(
                    name=dialog.team_data["name"],
                    category=dialog.team_data["category"],
                )
                session.add(team)
                session.flush()
                new_team_id = int(team.id)

            # Ricarica squadre e ripopola le combo preservando la selezione
            self._load_teams()
            for combo in (self.combo_home, self.combo_away):
                current = combo.currentData()
                self._repopulate_combo(combo)
                idx = combo.findData(current)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
            # Se la combo era sul placeholder, seleziona la nuova squadra
            for combo in (self.combo_home, self.combo_away):
                if combo.currentData() == -1 or combo.currentData() is None:
                    idx = combo.findData(new_team_id)
                    if idx >= 0:
                        combo.setCurrentIndex(idx)
        except Exception as e:
            QMessageBox.critical(
                self, "Errore", f"Impossibile creare la squadra: {e}"
            )

    def _repopulate_combo(self, combo: QComboBox):
        """Ripopola una combo squadre con l'elenco aggiornato."""
        current = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("-- Seleziona squadra --", -1)
        for team in self.teams:
            combo.addItem(team["name"], team["id"])
        combo.blockSignals(False)
        idx = combo.findData(current)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _setup_ui(self):
        """Costruisce l'interfaccia del dialog"""
        layout = QVBoxLayout(self)
        layout.setSpacing(20)
        layout.setContentsMargins(20, 20, 20, 20)

        # Titolo
        title = QLabel("Crea una Nuova Partita")
        font = QFont()
        font.setPointSize(14)
        font.setBold(True)
        title.setFont(font)
        layout.addWidget(title)

        # Form layout
        form_layout = QFormLayout()
        form_layout.setSpacing(15)

        # Team A (Home)
        label_home = QLabel("Squadra A (Home):")
        self.combo_home = QComboBox()
        self.combo_home.addItem("-- Seleziona squadra --", -1)
        for team in self.teams:
            self.combo_home.addItem(team["name"], team["id"])
        home_row = QHBoxLayout()
        home_row.addWidget(self.combo_home, 1)
        btn_new_home = QPushButton("Nuova…")
        btn_new_home.setToolTip("Crea una nuova squadra")
        btn_new_home.clicked.connect(self._on_quick_new_team)
        home_row.addWidget(btn_new_home)
        form_layout.addRow(label_home, home_row)

        # Team B (Away)
        label_away = QLabel("Squadra B (Away):")
        self.combo_away = QComboBox()
        self.combo_away.addItem("-- Seleziona squadra --", -1)
        for team in self.teams:
            self.combo_away.addItem(team["name"], team["id"])
        away_row = QHBoxLayout()
        away_row.addWidget(self.combo_away, 1)
        btn_new_away = QPushButton("Nuova…")
        btn_new_away.setToolTip("Crea una nuova squadra")
        btn_new_away.clicked.connect(self._on_quick_new_team)
        away_row.addWidget(btn_new_away)
        form_layout.addRow(label_away, away_row)

        # Data/Ora
        label_date = QLabel("Data e Ora:")
        self.date_time_edit = QDateTimeEdit()
        self.date_time_edit.setDateTime(datetime.now())
        self.date_time_edit.setDisplayFormat("dd/MM/yyyy HH:mm")
        form_layout.addRow(label_date, self.date_time_edit)

        # Luogo
        label_venue = QLabel("Luogo:")
        self.line_venue = QLineEdit()
        self.line_venue.setPlaceholderText("es. Palasport di Milano")
        form_layout.addRow(label_venue, self.line_venue)

        layout.addLayout(form_layout)

        # Note (QTextEdit a parte)
        label_notes = QLabel("Note:")
        layout.addWidget(label_notes)
        self.text_notes = QTextEdit()
        self.text_notes.setPlaceholderText("Aggiungi note opzionali sulla partita...")
        self.text_notes.setMaximumHeight(100)
        layout.addWidget(self.text_notes)

        # Bottoni Salva/Annulla
        layout.addSpacing(10)
        buttons_layout = QHBoxLayout()
        buttons_layout.addStretch()

        btn_save = QPushButton("Salva")
        btn_save.setMinimumWidth(120)
        btn_save.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogSaveButton)
        )
        btn_save.clicked.connect(self._on_save)
        buttons_layout.addWidget(btn_save)

        btn_cancel = QPushButton("Annulla")
        btn_cancel.setMinimumWidth(120)
        btn_cancel.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogCancelButton)
        )
        btn_cancel.clicked.connect(self.reject)
        buttons_layout.addWidget(btn_cancel)

        layout.addLayout(buttons_layout)
        layout.addStretch()

        self.setLayout(layout)

    def _validate_input(self) -> tuple[bool, str]:
        """
        Valida i dati inseriti.

        Returns:
            (is_valid, error_message)
        """
        home_team_id = self.combo_home.currentData()
        away_team_id = self.combo_away.currentData()

        # Verifica che le squadre siano selezionate
        if home_team_id == -1:
            return False, "Selezionare la Squadra A (Home)"
        if away_team_id == -1:
            return False, "Selezionare la Squadra B (Away)"

        # Verifica che siano squadre diverse
        if home_team_id == away_team_id:
            return False, "La Squadra A e la Squadra B devono essere diverse"

        # Verifica la data/ora
        try:
            match_datetime = self.date_time_edit.dateTime().toPyDateTime()
        except AttributeError:
            # PyQt5 compatibility fallback
            match_datetime = self.date_time_edit.dateTime().toPython()

        if match_datetime is None:
            return False, "Data/ora non valida"

        return True, ""

    def _on_save(self):
        """Salva la nuova partita nel database"""
        # Validazione
        is_valid, error_msg = self._validate_input()
        if not is_valid:
            QMessageBox.warning(self, "Errore di validazione", error_msg)
            return

        try:
            with self.db.session_scope() as session:
                from volleyball_scout.core.models import Match

                home_team_id = self.combo_home.currentData()
                away_team_id = self.combo_away.currentData()
                try:
                    match_datetime = self.date_time_edit.dateTime().toPyDateTime()
                except AttributeError:
                    # PyQt5 compatibility fallback
                    match_datetime = self.date_time_edit.dateTime().toPython()
                venue = self.line_venue.text().strip()
                notes = self.text_notes.toPlainText().strip()

                # Crea il nuovo Match con status='draft'
                new_match = Match(
                    home_team_id=home_team_id,
                    away_team_id=away_team_id,
                    date=match_datetime,
                    venue=venue if venue else None,
                    notes=notes if notes else None,
                    status="draft",
                )

                session.add(new_match)
                session.flush()  # Flush per ottenere l'ID generato

                self.new_match = {
                    "id": new_match.id,
                    "home_team_id": new_match.home_team_id,
                    "away_team_id": new_match.away_team_id,
                    "date": new_match.date,
                    "venue": new_match.venue,
                    "notes": new_match.notes,
                    "status": new_match.status,
                }

                # Emetti il signal con l'ID della nuova partita
                self.match_created.emit(new_match.id)

                QMessageBox.information(
                    self, "Successo", "Partita creata con successo! ✅"
                )

                self.accept()

        except Exception as e:
            print(f"⚠️ Error creating match: {e}")
            import traceback

            traceback.print_exc()
            QMessageBox.critical(
                self, "Errore", f"Errore durante la creazione della partita: {e}"
            )
