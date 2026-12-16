import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from volleyball_scout.core.models import Base, Match, MatchSet, ScoutEvent
from volleyball_scout.importers.datavolley_importer import DataVolleyImporter


def _parser() -> DataVolleyImporter:
    return DataVolleyImporter(None)


def test_parse_scout_line_anonymous_serve():
    line = "*$$SH-~~~~8D;;;;-1-1;-1-1;7350;20.09.44;1;6;1;;;;;;;;;;12;22;6;58;53;51;"
    parsed = _parser()._parse_scout_line(line)

    assert parsed is not None
    assert parsed["kind"] == "action"
    assert parsed["team_side"] == "home"
    assert parsed["player_number"] is None
    assert parsed["skill"] == "SH"
    assert parsed["evaluation"] == "-"
    assert parsed.get("zone_start") is None
    assert parsed["zone_end"] == "8"
    assert parsed["line_raw"].startswith("$$SH-~~~~8D;")


def test_parse_scout_line_score_marker_stays_point():
    parsed_home = _parser()._parse_scout_line("*$$")
    assert parsed_home == {"kind": "point", "team_side": "home"}

    parsed_away = _parser()._parse_scout_line("a$$")
    assert parsed_away == {"kind": "point", "team_side": "away"}


def _dvw_scout_row(code, ts, set_no, home_block="", away_block=""):
    parts = [""] * 26
    parts[0] = code
    parts[7] = ts
    parts[8] = str(set_no)
    parts[9] = "0"
    parts[10] = "1"
    if home_block:
        parts[14:20] = home_block.split(",")
    if away_block:
        parts[20:26] = away_block.split(",")
    return ";".join(parts) + ";"


def _write_dvw(path, scout_rows, set_scores=("25-20", "22-25")):
    lines = [
        "[3DATAVOLLEYSCOUT]",
        "FILEFORMAT: 2.0",
        "[3MATCH]",
        "24/11/2026;20.04.48;;Campionato;;;;;1;1;Z;0;",
        "[3TEAMS]",
        "Home;Home Team;1; ; ;;",
        "Away;Away Team;2; ; ;;",
        "[3PLAYERS-V]",
        "1;53;1;5;2;2;2;;Gio-aur;Giordanengo;Aurora;;C;2;false;;;",
        "1;12;2;1;1;;1;;Gir-Cat;Giraudo;Caterina;;;5;false;;;",
        "[3SET]",
    ]
    lines += [f"True;{score};;;;;" for score in set_scores]
    lines += ["False;;;;;;", "[3SCOUT]"] + scout_rows
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _import_dvw(scout_rows, set_scores=("25-20", "22-25")):
    import tempfile

    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "partial.dvw"
        _write_dvw(path, scout_rows, set_scores)
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        result = DataVolleyImporter(session).import_file(path)
        match_id = result["match_id"]
        sets = (
            session.query(MatchSet)
            .filter(MatchSet.match_id == match_id)
            .order_by(MatchSet.set_number)
            .all()
        )
        event_count = (
            session.query(ScoutEvent)
            .filter(ScoutEvent.match_id == match_id)
            .count()
        )
        session.close()
    return sets, event_count


def test_import_partial_lineup_from_first_action_row():
    # LUp rows carry a bogus block (99..94) and empty home columns; the real
    # rotation must come from the first ACTION row of each set.
    rows = [
        _dvw_scout_row("*P  >LUp", "20.07.49", 1, away_block="99,98,97,96,95,94"),
        _dvw_scout_row("az1>LUp", "20.07.49", 1, away_block="99,98,97,96,95,94"),
        _dvw_scout_row("a53SQ#~~~16D", "20.08.30", 1, away_block="53,12,22,6,58,51"),
        _dvw_scout_row("ap00:01", "20.08.31", 1, away_block="53,12,22,6,58,51"),
        _dvw_scout_row("**1set", "20.27.29", 2, away_block="99,98,97,96,95,94"),
        _dvw_scout_row("*P  >LUp", "20.30.49", 2, away_block="99,98,97,96,95,94"),
        _dvw_scout_row("*$$SH-~~~~7A", "20.30.59", 2, away_block="12,53,22,6,58,51"),
        _dvw_scout_row("ap00:01", "20.30.60", 2, away_block="12,53,22,6,58,51"),
    ]
    sets, event_count = _import_dvw(rows)

    assert len(sets) == 2
    assert event_count > 0

    first = json.loads(sets[0].away_lineup)
    assert first == {"P1": "53", "P2": "12", "P3": "22", "P4": "6", "P5": "58", "P6": "51"}
    assert all(isinstance(v, str) for v in first.values())
    assert sets[0].home_lineup is None

    second = json.loads(sets[1].away_lineup)
    assert second == {"P1": "12", "P2": "53", "P3": "22", "P4": "6", "P5": "58", "P6": "51"}
    assert sets[1].home_lineup is None


def test_import_without_rotation_blocks_keeps_lineups_null():
    rows = [
        _dvw_scout_row("*P  >LUp", "20.07.49", 1),
        _dvw_scout_row("a53SQ#~~~16D", "20.08.30", 1),
        _dvw_scout_row("ap00:01", "20.08.31", 1),
    ]
    sets, event_count = _import_dvw(rows, set_scores=("25-20",))

    assert len(sets) == 1
    assert event_count > 0
    assert sets[0].home_lineup is None
    assert sets[0].away_lineup is None


def test_extract_lineup_partial_sides():
    line_full = _dvw_scout_row("a53SQ#", "20.08.30", 1,
                               home_block="1,2,3,4,5,6",
                               away_block="53,12,22,6,58,51")
    lineup = _parser()._extract_lineup(line_full)
    assert lineup["home"] == {"P1": "1", "P2": "2", "P3": "3", "P4": "4", "P5": "5", "P6": "6"}
    assert lineup["away"] == {"P1": "53", "P2": "12", "P3": "22", "P4": "6", "P5": "58", "P6": "51"}

    line_partial = _dvw_scout_row("a53SQ#", "20.08.30", 1, away_block="53,12,22,6,58,51")
    lineup = _parser()._extract_lineup(line_partial)
    assert lineup == {"home": {}, "away": {"P1": "53", "P2": "12", "P3": "22",
                                           "P4": "6", "P5": "58", "P6": "51"}}

    line_empty = _dvw_scout_row("a53SQ#", "20.08.30", 1)
    assert _parser()._extract_lineup(line_empty) is None
