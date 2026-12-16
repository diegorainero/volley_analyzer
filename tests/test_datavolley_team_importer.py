from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from volleyball_scout.core.models import Base, Player, Team
from volleyball_scout.importers.datavolley_team_importer import (
    DataVolleyTeamImporter,
    parse_team_file,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
REAL_SQ = REPO_ROOT / "import" / "gva14_11-25-2026T13-10-49.sq"


def _player_line(number, code, surname, date3, first, role, special="", date13="36892.0", height=""):
    return (
        f"{number}\t{code}\t{surname}\t{date3}\t{height}\t\t{special}\t{code}"
        f"\t{first}\t{role}\t\t\t\t{date13}\t"
    )


def _write_sq(path, team_code="tst01", team_name="Test Team", player_lines=()):
    lines = ["DV-Team-2", f"{team_code}\t{team_name}\tCoach Prova\tAssistant"]
    lines.extend(player_lines)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _make_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_parse_and_import_synthetic_sq(tmp_path):
    path = _write_sq(tmp_path / "team.sq", player_lines=[
        _player_line(1, "Set-Tem", "Palleggi", "04/11/2002", "Tempo", 5),
        _player_line(2, "Opp-Tem", "Opposto", "04/11/2002", "Opposto", 3),
        _player_line(3, "Sca-Tem", "Schiaccia", "04/11/2002", "Schiaccia", 2),
        _player_line(4, "Cen-Tem", "Centrale", "04/11/2002", "Centrale", 4),
        _player_line(5, "Lib-Tem", "Libero", "04/11/2002", "Libero", 1),
        _player_line(6, "Lfl-Tem", "Libroflag", "11/25/2026", "Flaglib", 3, special="L"),
        _player_line(7, "Cap-Tem", "Capitano", "11/25/2026", "Capitan", 2, special="C"),
        _player_line(8, "Rec-Tem", "Recente", "11/25/2026", "Recente", 2),
        _player_line(9, "Phd-Tem", "Placeholder", "11/25/2026", "Placehold", 2),
        _player_line(10, "Nam-Tem", "Senzanome", "11/25/2026", "", 2),
        "not-a-number\tBad-Bad\tSbagliato\t11/25/2026\t\t\t\t\tBad\t2\t\t\t\t36892.0\t",
    ])

    data = parse_team_file(path)
    assert data["header"]["team_code"] == "tst01"
    assert data["header"]["team_name"] == "Test Team"
    numbers = [p["number"] for p in data["players"]]
    assert numbers == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]

    roles = {p["number"]: p["role"] for p in data["players"]}
    assert roles[1] == "Palleggiatore"
    assert roles[2] == "Opposto"
    assert roles[3] == "Schiacciatore"
    assert roles[4] == "Centrale"
    assert roles[5] == "Libero"

    by_number = {p["number"]: p for p in data["players"]}
    assert by_number[6]["is_libero"] is True
    assert by_number[6]["role"] == "Opposto"
    assert by_number[7]["captain"] is True
    assert by_number[1]["captain"] is False
    assert by_number[1]["birth_date"] == date(2002, 11, 4)
    assert by_number[8]["birth_date"] is None
    assert by_number[9]["birth_date"] is None

    session = _make_session()
    result = DataVolleyTeamImporter(session).import_file(path)
    assert result["created"] is True
    assert result["players_created"] == 10
    assert result["players_skipped"] == 0
    assert result["team_name"] == "Test Team"
    assert result["team_code"] == "tst01"

    team = session.query(Team).one()
    assert team.name == "Test Team"
    assert team.short_name == "tst01"

    libero = session.query(Player).filter(Player.number == 6).one()
    assert libero.is_libero is True
    assert libero.role == "Opposto"
    born = session.query(Player).filter(Player.number == 1).one()
    assert born.birth_date == datetime(2002, 11, 4)
    recent = session.query(Player).filter(Player.number == 8).one()
    assert recent.birth_date is None
    nofirst = session.query(Player).filter(Player.number == 10).one()
    assert nofirst.first_name == ""
    assert nofirst.last_name == "Senzanome"


@pytest.mark.skipif(not REAL_SQ.exists(), reason="real .sq sample not available")
def test_import_real_sq_file():
    session = _make_session()
    importer = DataVolleyTeamImporter(session)

    result = importer.import_file(REAL_SQ)
    assert result["team_name"] == "under14"
    assert result["team_code"] == "gva14"
    assert result["created"] is True
    assert result["players_created"] == 13
    assert result["players_skipped"] == 0

    players = session.query(Player).all()
    assert len(players) == 13
    assert all(p.birth_date is None for p in players)

    by_number = {p.number: p for p in players}
    assert by_number[92].role == "Libero"
    assert by_number[92].is_libero is True
    assert by_number[12].role == "Palleggiatore"
    assert by_number[58].role == "Opposto"
    assert by_number[23].role == ""
    assert by_number[23].last_name == "Zaira"

    result2 = importer.import_file(REAL_SQ)
    assert result2["created"] is False
    assert result2["players_created"] == 0
    assert result2["players_skipped"] == 13
    assert session.query(Team).filter(Team.name == "under14").count() == 1
    assert session.query(Player).count() == 13
