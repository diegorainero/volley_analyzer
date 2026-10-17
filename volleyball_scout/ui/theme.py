"""Palette colori centralizzata — tema blu sportivo moderno.

Tutte le viste UI fanno riferimento a questi costanti per mantenere
coerenza cromatica. Tono dominante: slate/sky (blu notturno) con accenti
ciano, verde per le valutazioni positive, rosso per gli errori.
"""

from __future__ import annotations

# ---- Superfici (dark) ----
BG_WINDOW = "#0F172A"      # sfondo finestre principali (slate-900)
BG_DARK = "#0B1120"         # sfondo profondo (tabelle, aree scure)
BG_PANEL = "#1E293B"        # pannelli e card (slate-800)
BG_ALT = "#172136"          # righe alternate / superfici secondarie
BG_CARD = "#24334D"         # card evidenziate
BG_DISABLED = "#1B2433"     # controlli disabilitati

# ---- Bordi ----
BORDER = "#334155"          # bordo standard (slate-700)
BORDER_SOFT = "#243244"     # bordo tenue
BORDER_STRONG = "#475569"   # bordo marcato (slate-600)

# ---- Testo ----
TEXT = "#F1F5F9"            # testo principale (slate-100)
TEXT_SOFT = "#CBD5E1"       # testo secondario (slate-300)
TEXT_MUTED = "#94A3B8"      # testo attenuato (slate-400)
TEXT_DISABLED = "#64748B"   # testo disabilitato (slate-500)

# ---- Accenti ----
ACCENT = "#38BDF8"          # accento principale (sky-400)
ACCENT_STRONG = "#0EA5E9"   # accento marcato (sky-500)
ACCENT_DEEP = "#0C4A6E"     # accento profondo per sfondi (sky-900)
ACCENT_BG = "#12283E"       # sfondo badge accentato
ACCENT_TEXT = "#E0F2FE"     # testo su accento (sky-100)

# ---- Identità squadre ----
HOME_BG = "#1E3A8A"         # Casa (blue-900)
HOME_BORDER = "#3B82F6"     # bordo Casa (blue-500)
AWAY_BG = "#4C1D95"         # Ospiti (violet-900)
AWAY_BORDER = "#8B5CF6"     # bordo Ospiti (violet-500)

# ---- Campo ----
COURT_SURFACE = "#1D4ED8"   # superficie di gioco (blue-700)
COURT_SURFACE_DARK = "#1E3A8A"
COURT_LINE = "#F8FAFC"      # linee campo
COURT_ZONE_LABEL = "#93C5FD"
NET_COLOR = "#E2E8F0"

# ---- Ruoli giocatori ----
PLAYER_BG = "#0F2542"
PLAYER_BORDER = "#3E5F8A"
PLAYER_HOVER_BG = "#1C3557"
LIBERO_BG = "#F59E0B"       # libero: ambra (tradizione)
LIBERO_BORDER = "#D97706"
SETTER_BORDER = "#38BDF8"   # palleggiatore: ciano
HIGHLIGHT_BG = "#DC2626"    # giocatore evidenziato: rosso
HIGHLIGHT_BORDER = "#7F1D1D"
FLASH_RING = "#22C55E"      # anello flash azione: verde

# ---- Valutazioni (palette semantica) ----
EVAL_COLORS = {
    "#": {"bg": "#15803D", "border": "#22C55E", "text": "#FFFFFF", "line": "#22C55E"},   # perfetto
    "+": {"bg": "#047857", "border": "#10B981", "text": "#FFFFFF", "line": "#4ADE80"},   # buono
    "!": {"bg": "#B45309", "border": "#F59E0B", "text": "#FFFFFF", "line": "#FACC15"},   # discreto
    "-": {"bg": "#C2410C", "border": "#F97316", "text": "#FFFFFF", "line": "#F97316"},   # negativo
    "=": {"bg": "#B91C1C", "border": "#EF4444", "text": "#FFFFFF", "line": "#EF4444"},   # errore
    "/": {"bg": "#6D28D9", "border": "#8B5CF6", "text": "#FFFFFF", "line": "#A78BFA"},   # murato
}
EVAL_DEFAULT_LINE = "#38BDF8"

# Colore della traiettoria ATTIVA (battuta/attacco in corso): oro ad alto contrasto
TRAJECTORY_ACTIVE = "#FDE047"
TRAJECTORY_HALO = "#0B1120"


def eval_line_color(evaluation: str | None) -> str:
    """Colore linea traiettoria per una valutazione DataVolley."""
    entry = EVAL_COLORS.get(str(evaluation or "").strip())
    if entry:
        return entry["line"]
    return EVAL_DEFAULT_LINE


def eval_button_qss(eval_code: str) -> str:
    """Foglio di stile per un pulsante valutazione (bg semantico, senza bordo)."""
    entry = EVAL_COLORS.get(eval_code, {
        "bg": "#25466B", "border": ACCENT, "text": "#FFFFFF",
    })
    return (
        f"font-weight: bold; font-size: 14px; background-color: {entry['bg']};"
        f"color: {entry['text']}; border: none; border-radius: 17px;"
    )


# ---- Tema chiaro (per stylesheet light) ----
LIGHT = {
    "bg": "#F8FAFC",
    "panel": "#F1F5F9",
    "card": "#FFFFFF",
    "alt": "#E2E8F0",
    "border": "#CBD5E1",
    "border_soft": "#E2E8F0",
    "text": "#0F172A",
    "text_muted": "#64748B",
    "accent": "#0284C7",
    "accent_strong": "#0369A1",
    "accent_text": "#FFFFFF",
}
