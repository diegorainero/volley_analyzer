import json
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from volleyball_scout.core.models import (
    Base,
    Match,
    MatchSet,
    Player,
    ScoutEvent,
    Team,
)
from volleyball_scout.exporters.datavolley import DataVolleyExporter
from volleyball_scout.importers.datavolley_importer import DataVolleyImporter


def _build_match(session):
    home = Team(name="Home Team", short_name="HOM")
    away = Team(name="Away Team", short_name="AWA")
    session.add_all([home, away])
    session.flush()

    home_serve = Player(team_id=home.id, number=1, last_name="Rossi", first_name="Mario")
    away_attacker = Player(team_id=away.id, number=7, last_name="Bianchi", first_name="Luca")
    session.add_all([home_serve, away_attacker])
    session.flush()

    match = Match(
        home_team_id=home.id,
        away_team_id=away.id,
        date=datetime(2026, 10, 20, 18, 0, 0),
        competition="Test League",
        status="completed",
    )
    session.add(match)
    session.flush()

    match_set = MatchSet(
        match_id=match.id,
        set_number=1,
        score_home=25,
        score_away=22,
        home_lineup=json.dumps(
            {"P1": "1", "P2": "2", "P3": "3", "P4": "4", "P5": "5", "P6": "6"}
        ),
        away_lineup=json.dumps(
            {"P1": "7", "P2": "8", "P3": "9", "P4": "10", "P5": "11", "P6": "12"}
        ),
    )
    session.add(match_set)
    session.flush()

    serve = ScoutEvent(
        match_id=match.id,
        set_id=match_set.id,
        player_id=home_serve.id,
        team_side="a",
        skill="S",
        evaluation="*",
        zone_start="1",
        zone_end="6",
        score_home=1,
        score_away=0,
        video_timestamp=12.0,
        rally_number=1,
        rotation=1,
    )
    serve2 = ScoutEvent(
        match_id=match.id,
        set_id=match_set.id,
        player_id=home_serve.id,
        team_side="a",
        skill="S",
        evaluation="+",
        zone_start="1",
        zone_end="6",
        score_home=2,
        score_away=0,
        video_timestamp=45.0,
        rally_number=3,
        rotation=1,
    )
    attack = ScoutEvent(
        match_id=match.id,
        set_id=match_set.id,
        player_id=away_attacker.id,
        team_side="b",
        skill="A",
        evaluation="=",
        zone_start="4",
        zone_end="5",
        attack_combo="XX",
        score_home=1,
        score_away=0,
        video_timestamp=30.0,
        rally_number=2,
        rotation=4,
    )
    session.add_all([serve, serve2, attack])
    session.commit()
    return match


@pytest.fixture()
def export_file(tmp_path):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    match = _build_match(session)
    path = DataVolleyExporter(session).export(match.id, tmp_path / "roundtrip.dvw")
    session.close()
    return path


def test_datavolley_roundtrip(export_file, capsys):
    assert export_file.exists()
    dvw_text = export_file.read_text(encoding="utf-8")
    print("=== Exported DVW ===")
    print(dvw_text)

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    fresh = sessionmaker(bind=engine)()
    result = DataVolleyImporter(fresh).import_file(export_file)
    assert "match_id" in result
    assert result["home_team"] == "Home Team"
    assert result["away_team"] == "Away Team"

    match_id = result["match_id"]
    match = fresh.get(Match, match_id)
    assert match is not None

    assert match.competition == "Test League"

    match_set = (
        fresh.query(MatchSet)
        .filter(MatchSet.match_id == match_id, MatchSet.set_number == 1)
        .one()
    )
    home_lineup = json.loads(match_set.home_lineup)
    away_lineup = json.loads(match_set.away_lineup)
    pos_codes = [f"P{i}" for i in range(1, 7)]
    assert [home_lineup[pos] for pos in pos_codes] == ["1", "2", "3", "4", "5", "6"]
    assert [away_lineup[pos] for pos in pos_codes] == ["7", "8", "9", "10", "11", "12"]

    events = fresh.query(ScoutEvent).filter(ScoutEvent.match_id == match_id).all()
    serve = next(
        ev for ev in events if ev.skill == "S" and ev.team_side == "a"
    )
    attack = next(
        ev for ev in events if ev.skill == "A" and ev.team_side == "b"
    )

    assert serve.evaluation == "*"
    assert serve.zone_start == "1"
    assert serve.zone_end == "6"
    assert serve.player is not None
    assert serve.player.team_id == match.home_team_id
    assert serve.player.number == 1

    assert attack.evaluation == "="
    assert attack.player is not None
    assert attack.player.team_id == match.away_team_id
    assert attack.player.number == 7

    print("=== Reimported values ===")
    print(f"competition: {match.competition!r}")
    print(f"home_lineup: {home_lineup}")
    print(f"away_lineup: {away_lineup}")
    print(f"serve: skill={serve.skill} eval={serve.evaluation!r} "
          f"player=#{serve.player.number} (home)")
    print(f"attack: skill={attack.skill} eval={attack.evaluation!r} "
          f"player=#{attack.player.number} (away)")
    capsys.readouterr()


def test_datavolley_export_skill_filter(tmp_path):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    match = _build_match(session)

    serve_count = (
        session.query(ScoutEvent)
        .filter(ScoutEvent.match_id == match.id, ScoutEvent.skill == "S")
        .count()
    )
    assert serve_count >= 1

    path = DataVolleyExporter(session).export(
        match.id, tmp_path / "serves_only.dvw", skills=["S"]
    )
    session.close()

    assert path.exists()
    dvw_text = path.read_text(encoding="utf-8")
    assert "AH" not in dvw_text.split("[3SCOUT]")[1]

    engine2 = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine2)
    fresh = sessionmaker(bind=engine2)()
    result = DataVolleyImporter(fresh).import_file(path)
    match_id = result["match_id"]

    events = fresh.query(ScoutEvent).filter(ScoutEvent.match_id == match_id).all()
    assert len(events) == serve_count
    assert all(ev.skill == "S" for ev in events)
