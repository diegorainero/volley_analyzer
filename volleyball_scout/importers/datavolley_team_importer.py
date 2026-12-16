import logging
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from volleyball_scout.core.models import Player, Team
from volleyball_scout.importers.team_matching import find_matching_team

logger = logging.getLogger(__name__)

ROLE_MAP = {
    1: "Libero",
    2: "Schiacciatore",
    3: "Opposto",
    4: "Centrale",
    5: "Palleggiatore",
}

DATE_FORMATS = ["%d/%m/%Y", "%m/%d/%Y", "%Y-%m-%d", "%d.%m.%Y"]

MIN_AGE_YEARS = 10
TEN_YEARS_DAYS = 3653


def parse_team_file(sq_path: str | Path) -> dict:
    """Parse a DV-Team-2 .sq file into pure data (no DB access)."""
    sq_path = Path(sq_path)
    raw = sq_path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")

    lines = [line.rstrip("\r\n") for line in text.splitlines()]
    lines = [line for line in lines if line.strip()]

    if not lines:
        raise ValueError(f"File vuoto: {sq_path}")

    header_line = lines[0].lstrip("\ufeff").strip()
    if not header_line.startswith("DV-Team-2"):
        raise ValueError(f"Formato non riconosciuto (atteso 'DV-Team-2'): {sq_path}")

    header_cols = lines[1].split("\t") if len(lines) > 1 else []
    header = {
        "team_code": header_cols[0].strip() if len(header_cols) > 0 else "",
        "team_name": header_cols[1].strip() if len(header_cols) > 1 else "",
        "coach": header_cols[2].strip() if len(header_cols) > 2 else "",
        "assistant": header_cols[3].strip() if len(header_cols) > 3 else "",
    }

    players = []
    for line in lines[2:]:
        cols = line.split("\t")
        try:
            number = int(cols[0].strip())
        except (ValueError, IndexError):
            logger.debug("Skipping non-numeric player line: %s", line[:60])
            continue
        players.append(_parse_player_line(cols, number))

    return {"header": header, "players": players}


def _parse_player_line(cols: list[str], number: int) -> dict:
    def col(i: int) -> str:
        return cols[i].strip() if len(cols) > i else ""

    first_name = col(8)
    last_name = col(2)
    role_num = int(col(9)) if col(9).isdigit() else 0
    role = ROLE_MAP.get(role_num, "")
    special = col(6).upper()
    is_libero = special == "L" or role_num == 1
    captain = special in ("C", "CAPTAIN")

    height_cm = None
    height_raw = col(4)
    if height_raw.isdigit() and 100 <= int(height_raw) <= 250:
        height_cm = int(height_raw)

    birth_date = _parse_birth_date(col(3)) or _parse_birth_date(col(13))

    return {
        "number": number,
        "player_code": col(1),
        "first_name": first_name,
        "last_name": last_name,
        "role": role,
        "is_libero": is_libero,
        "captain": captain,
        "height_cm": height_cm,
        "birth_date": birth_date,
    }


def _parse_birth_date(raw: str) -> date | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    parsed = None
    for fmt in DATE_FORMATS:
        try:
            parsed = datetime.strptime(raw, fmt).date()
            break
        except ValueError:
            continue
    if parsed is None:
        return None
    cutoff = date.today() - timedelta(days=TEN_YEARS_DAYS)
    return parsed if parsed <= cutoff else None


class DataVolleyTeamImporter:
    def __init__(self, session: Session):
        self.session = session

    def import_file(self, sq_path: str | Path) -> dict:
        data = parse_team_file(sq_path)
        header = data["header"]

        team_name = header["team_name"] or header["team_code"] or "Sconosciuta"
        team = find_matching_team(self.session, team_name, header["team_code"], data["players"])
        created = False
        if team is None:
            team, created = self._get_or_create_team(team_name, header["team_code"])

        players_created = 0
        players_skipped = 0
        for pd in data["players"]:
            existing = self.session.query(Player).filter(
                Player.team_id == team.id,
                Player.number == pd["number"],
            ).first()
            if existing:
                players_skipped += 1
                continue
            self.session.add(Player(
                team_id=team.id,
                number=pd["number"],
                first_name=pd["first_name"],
                last_name=pd["last_name"],
                role=pd["role"],
                is_libero=pd["is_libero"],
                captain=pd["captain"],
                birth_date=pd["birth_date"],
            ))
            players_created += 1
        self.session.flush()

        self.session.commit()
        return {
            "team_id": team.id,
            "team_name": team.name,
            "team_code": header["team_code"],
            "created": created,
            "players_created": players_created,
            "players_skipped": players_skipped,
        }

    def _get_or_create_team(self, name: str, code: str) -> tuple[Team, bool]:
        team = self.session.query(Team).filter(Team.name == name).first()
        if team:
            return team, False
        team = Team(
            name=name,
            short_name=code or name[:3].upper(),
        )
        self.session.add(team)
        self.session.flush()
        return team, True
