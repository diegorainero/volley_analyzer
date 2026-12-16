"""Team matching helpers.

When importing a DVW match or a .sq team file, link each side to an
existing Team when there is real evidence they are the same team:
exact name -> normalized name -> roster overlap (shirt number + surname).
No match means the caller falls back to its plain creation path.
"""

import logging
import re
import unicodedata
from collections.abc import Sequence

from sqlalchemy.orm import Session

from volleyball_scout.core.models import Player, Team

logger = logging.getLogger(__name__)


def normalize_name(value: str) -> str:
    """Lowercase, strip accents and punctuation, keep only [a-z0-9]."""
    if not value:
        return ""
    text = unicodedata.normalize("NFKD", str(value)).lower()
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]", "", text)


def _names_match(a: str, b: str) -> bool:
    """Normalized equality, or prefix relation when the shorter side has
    at least 4 characters (truncated league names like "Bonett"/"Bonetto";
    3-char abbreviations are considered too ambiguous)."""
    na = normalize_name(a)
    nb = normalize_name(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    shorter = na if len(na) <= len(nb) else nb
    longer = nb if shorter is na else na
    return len(shorter) >= 4 and longer.startswith(shorter)


def roster_similarity(
    roster: list[dict], players: Sequence[Player]
) -> tuple[int, float]:
    """Count roster entries whose shirt number exists in players AND whose
    last name matches that player. Returns (hits, hits / len(roster))."""
    if not roster:
        return 0, 0.0
    by_number = {p.number: p for p in players}
    hits = 0
    for entry in roster:
        player = by_number.get(entry["number"])
        if player is None:
            continue
        if _names_match(entry.get("last_name", "") or "", player.last_name or ""):
            hits += 1
    return hits, hits / len(roster)


def find_matching_team(
    session: Session,
    name: str,
    code: str,
    roster: list[dict],
    min_score: float = 0.4,
    min_hits: int = 3,
) -> Team | None:
    """Return an existing Team matching the given DVW/.sq side, or None.

    Strategies in order:
    a) exact Team.name match;
    b) normalized name equality against Team.name and Team.short_name;
    c) roster overlap: best-scoring team with score >= min_score and
       hits >= min_hits (ties: higher hits, then first found).
    """
    name = (name or "").strip()

    if name:
        exact = session.query(Team).filter(Team.name == name).first()
        if exact is not None:
            logger.info(
                "Team '%s' matched by exact name (team id=%s)", name, exact.id
            )
            return exact

    teams = session.query(Team).all()

    norm = normalize_name(name)
    if norm:
        for team in teams:
            for candidate in (team.name, team.short_name):
                if candidate and normalize_name(candidate) == norm:
                    logger.info(
                        "Team '%s' matched by normalized name to '%s' (team id=%s)",
                        name, candidate, team.id,
                    )
                    return team

    if roster:
        best_team = None
        best_score = 0.0
        best_hits = 0
        for team in teams:
            players = session.query(Player).filter(Player.team_id == team.id).all()
            hits, score = roster_similarity(roster, players)
            if score < min_score or hits < min_hits:
                continue
            if (
                best_team is None
                or score > best_score
                or (score == best_score and hits > best_hits)
            ):
                best_team, best_score, best_hits = team, score, hits
        if best_team is not None:
            logger.info(
                "Team '%s' (code='%s') matched by roster overlap to '%s' "
                "(hits=%d/%d, score=%.2f, team id=%s)",
                name, code, best_team.name, best_hits, len(roster),
                best_score, best_team.id,
            )
            return best_team

    return None
