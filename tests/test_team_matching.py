from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from volleyball_scout.core.models import Base, Match, Player, Team
from volleyball_scout.importers.datavolley_importer import DataVolleyImporter
from volleyball_scout.importers.datavolley_team_importer import (
    DataVolleyTeamImporter,
)
from volleyball_scout.importers.team_matching import (
    _names_match,
    find_matching_team,
    normalize_name,
    roster_similarity,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
REAL_SQ = REPO_ROOT / "import" / "gva14_11-25-2026T13-10-49.sq"
REAL_DVW = REPO_ROOT / "import" / "&xxx centallo-under14.dvw"


def _make_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _add_team(session, name, short_name, players=()):
    team = Team(name=name, short_name=short_name)
    session.add(team)
    session.flush()
    for number, last_name in players:
        session.add(Player(
            team_id=team.id,
            number=number,
            last_name=last_name,
            first_name="",
        ))
    session.flush()
    return team


# ─────────────────────────────────────────
#  Unit: normalize_name / _names_match
# ─────────────────────────────────────────


def test_normalize_name_ignores_case_spaces_and_apostrophes():
    assert normalize_name("D'Orsi Cecilia") == normalize_name("d'orsi  cecilia")
    assert normalize_name("Centallo") == "centallo"


def test_normalize_name_strips_accents_and_punctuation():
    assert normalize_name("Nikòl Perić") == "nikolperic"
    assert normalize_name("O'Hara-Bell, Lucia") == "oharabelllucia"
    assert normalize_name("") == ""


def test_names_match_exact_and_trailing_space():
    assert _names_match("Bonetto", "Bonetto ") is True
    assert _names_match("Bonetto", "BONETTO") is True


def test_names_match_prefix_requires_min_length():
    assert _names_match("Bonett", "Bonetto") is True
    assert _names_match("Bon", "Bonetto") is False


def test_names_match_negative():
    assert _names_match("Rossi", "Bianchi") is False
    assert _names_match("", "Bonetto") is False


# ─────────────────────────────────────────
#  Unit: roster_similarity
# ─────────────────────────────────────────


def test_roster_similarity_empty_roster():
    assert roster_similarity([], []) == (0, 0.0)


def test_roster_similarity_counts_number_and_surname():
    session = _make_session()
    team = _add_team(session, "Squadra", "SQU", [
        (6, "Bonetto"),
        (12, "Giraudo"),
        (14, "Chiamba"),
    ])
    players = session.query(Player).filter(Player.team_id == team.id).all()
    roster = [
        {"number": 6, "last_name": "Bonetto"},
        {"number": 12, "last_name": "Giraudo "},
        {"number": 14, "last_name": "Diverso"},
        {"number": 99, "last_name": "Bonetto"},
    ]
    assert roster_similarity(roster, players) == (2, 0.5)


# ─────────────────────────────────────────
#  Unit: find_matching_team
# ─────────────────────────────────────────


def test_find_matching_team_exact_name():
    session = _make_session()
    team = _add_team(session, "Centallo", "CEN")
    assert find_matching_team(session, "Centallo", "cen", []) is team


def test_find_matching_team_normalized_name():
    session = _make_session()
    team = _add_team(session, "Centallo", "CEN")
    assert find_matching_team(session, "CENTALLO", "cen", []) is team


def test_find_matching_team_normalized_short_name():
    session = _make_session()
    team = _add_team(session, "under14", "gva14")
    assert find_matching_team(session, "GVA 14", "gva14", []) is team


def test_find_matching_team_no_match_creates_nothing():
    session = _make_session()
    _add_team(session, "Centallo", "CEN")
    before = session.query(Team).count()
    assert find_matching_team(session, "Vilpiano", "vil", []) is None
    assert session.query(Team).count() == before


@pytest.mark.skipif(not REAL_SQ.exists(), reason="real .sq sample not available")
def test_find_matching_team_by_roster_overlap():
    session = _make_session()
    result = DataVolleyTeamImporter(session).import_file(REAL_SQ)
    under14 = session.query(Team).filter(Team.id == result["team_id"]).one()
    _add_team(session, "Altra Squadra", "ALT", [(1, "Rossi"), (2, "Bianchi")])

    roster = [
        {"number": 6, "last_name": "Bonetto"},
        {"number": 12, "last_name": "Giraudo"},
        {"number": 14, "last_name": "Chiamba"},
        {"number": 22, "last_name": "Shehu"},
    ]
    assert find_matching_team(session, "Centallo", "Cent", roster) is under14


@pytest.mark.skipif(not REAL_SQ.exists(), reason="real .sq sample not available")
def test_find_matching_team_roster_negative():
    session = _make_session()
    DataVolleyTeamImporter(session).import_file(REAL_SQ)

    different = [
        {"number": 6, "last_name": "Rossi"},
        {"number": 12, "last_name": "Bianchi"},
    ]
    assert find_matching_team(session, "Centallo", "Cent", different) is None

    only_two_hits = [
        {"number": 6, "last_name": "Bonetto"},
        {"number": 12, "last_name": "Giraudo"},
    ]
    assert find_matching_team(session, "Centallo", "Cent", only_two_hits) is None


# ─────────────────────────────────────────
#  Integration with real files
# ─────────────────────────────────────────


@pytest.mark.skipif(
    not (REAL_SQ.exists() and REAL_DVW.exists()),
    reason="real sample files not available",
)
def test_dvw_import_links_existing_sq_team():
    session = _make_session()

    team_result = DataVolleyTeamImporter(session).import_file(REAL_SQ)
    sq_team_id = team_result["team_id"]
    assert team_result["team_name"] == "under14"

    result = DataVolleyImporter(session).import_file(REAL_DVW)
    assert not result.get("duplicate")
    # DVW away name ("under14") equals the .sq team name: exact-name link,
    # so no linkage entry is recorded (only different names are listed).
    assert result["linked_teams"] == []

    match = session.query(Match).filter(Match.id == result["match_id"]).one()
    assert match.away_team_id == sq_team_id
    assert match.home_team_id != sq_team_id

    home_team = session.query(Team).filter(Team.id == match.home_team_id).one()
    assert home_team.name == "Centallo"
    away_team = session.query(Team).filter(Team.id == match.away_team_id).one()
    assert away_team.name == "under14"
    assert session.query(Player).filter(Player.team_id == sq_team_id).count() == 13


@pytest.mark.skipif(
    not (REAL_SQ.exists() and REAL_DVW.exists()),
    reason="real sample files not available",
)
def test_dvw_reimport_duplicate_detection_with_linked_teams():
    session = _make_session()

    DataVolleyTeamImporter(session).import_file(REAL_SQ)
    result = DataVolleyImporter(session).import_file(REAL_DVW)
    assert not result.get("duplicate")

    result2 = DataVolleyImporter(session).import_file(REAL_DVW)
    assert result2.get("duplicate") is True
    assert result2["home_team"] == "Centallo"
    assert result2["away_team"] == "under14"

    assert session.query(Team).filter(Team.name == "under14").count() == 1
    assert session.query(Team).filter(Team.name == "Centallo").count() == 1
    assert session.query(Match).count() == 1
