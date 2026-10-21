"""Regression tests for ScoutPanel score restore and PUNTI column rendering.

Covers:
- ``_load_set_state_from_db`` restoring scores from the MatchSet row
- ``_load_set_state_from_db`` falling back to the last event scores when the
  MatchSet row is 0-0
- ``_apply_history_filter`` preferring structured ``score_home``/``score_away``
  record fields over text parsing for the PUNTI column
- ``_apply_history_filter`` still falling back to parsed text when no
  structured scores are present
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from volleyball_scout.core.database import DatabaseManager
from volleyball_scout.core.models import Match, MatchSet, Player, ScoutEvent, Team
from volleyball_scout.ui.scout_panel import ScoutPanel


@pytest.fixture()
def panel(qtbot):
    p = ScoutPanel(db_manager=None)
    qtbot.addWidget(p)
    return p


def _seed_db(tmp_path, set_score_home, set_score_away, event_scores=None):
    """Create a minimal team/player/match/set fixture and return (db, ids).

    ``event_scores`` is a list of ``(score_home, score_away)`` tuples used to
    insert ScoutEvent rows for the set in order.
    """
    db = DatabaseManager(db_url=f"sqlite:///{tmp_path}/t.db")
    ids = {}
    with db.session_scope() as session:
        team_home = Team(name="Casa Test")
        team_away = Team(name="Trasferta Test")
        session.add_all([team_home, team_away])
        session.flush()

        player = Player(team_id=team_home.id, number=7, last_name="Rossi")
        session.add(player)

        match = Match(home_team_id=team_home.id, away_team_id=team_away.id)
        session.add(match)
        session.flush()

        match_set = MatchSet(
            match_id=match.id,
            set_number=1,
            score_home=set_score_home,
            score_away=set_score_away,
        )
        session.add(match_set)
        session.flush()

        for sh, sa in event_scores or []:
            session.add(
                ScoutEvent(
                    match_id=match.id,
                    set_id=match_set.id,
                    team_side="a",
                    skill=None,
                    score_home=sh,
                    score_away=sa,
                    notes="Punto Casa",
                )
            )

        ids = {"match_id": match.id, "set_id": match_set.id}
    return db, ids


def test_load_set_state_restores_scores_from_match_set(qtbot, tmp_path):
    db, ids = _seed_db(tmp_path, set_score_home=12, set_score_away=9)
    p = ScoutPanel(db_manager=db)
    qtbot.addWidget(p)

    p.current_context = {
        "match_id": ids["match_id"],
        "set_number": 1,
        "home_team": {"name": "Casa Test"},
    }
    p._load_set_state_from_db()

    assert p.current_context["score_home"] == 12
    assert p.current_context["score_away"] == 9


def test_load_set_state_falls_back_to_last_event_scores(qtbot, tmp_path):
    db, ids = _seed_db(
        tmp_path,
        set_score_home=0,
        set_score_away=0,
        event_scores=[(1, 0), (2, 1)],
    )
    p = ScoutPanel(db_manager=db)
    qtbot.addWidget(p)

    p.current_context = {
        "match_id": ids["match_id"],
        "set_number": 1,
        "home_team": {"name": "Casa Test"},
    }
    p._load_set_state_from_db()

    assert p.current_context["score_home"] == 2
    assert p.current_context["score_away"] == 1


def test_apply_history_filter_prefers_structured_scores(panel):
    panel.history_records = [
        {
            "text": "[S1] 00:10 | Punto Casa (side-out)",
            "score_home": 12,
            "score_away": 9,
            "kind": "PO",
            "event_id": None,
            "timestamp_seconds": 10.0,
        }
    ]
    panel._apply_history_filter(no_scroll=True)

    assert panel.events_list.item(0, 3).text() == "12-9"


def test_apply_history_filter_falls_back_to_parsed_text(panel):
    panel.history_records = [
        {
            "text": "00:10 | Casa | AH=* -> 3-1",
            "event_id": None,
            "kind": "PO",
            "timestamp_seconds": 10.0,
        }
    ]
    panel._apply_history_filter(no_scroll=True)

    assert panel.events_list.item(0, 3).text() == "3-1"
