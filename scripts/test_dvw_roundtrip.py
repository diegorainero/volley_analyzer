"""Round-trip fidelity test: DVW import -> export -> re-import.

For each real .dvw file in import/, the script:
1. imports the file into a fresh SQLite DB under /tmp/opencode;
2. exports the match back to a .dvw file;
3. re-imports the exported file into a second fresh DB;
4. compares team names, players, set scores, and per-event multisets.

Exit code 0 only if all files pass.
"""

import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from volleyball_scout.core.models import (  # noqa: E402
    Base,
    Match,
    MatchSet,
    Player,
    ScoutEvent,
    Team,
)
from volleyball_scout.exporters.datavolley import DataVolleyExporter  # noqa: E402
from volleyball_scout.importers.datavolley_importer import DataVolleyImporter  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
IMPORT_DIR = REPO / "import"
TMP_DIR = Path("/tmp/opencode/dvw_roundtrip")

SKILL_LABEL = {
    "S": "serve", "R": "reception", "E": "set",
    "A": "attack", "B": "block", "D": "defense", "F": "quick/freeball",
}


def fresh_session(db_path: Path):
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def import_file(session, dvw_path: Path) -> dict:
    result = DataVolleyImporter(session).import_file(dvw_path)
    session.expire_all()
    return result


def load_match(session) -> Match | None:
    return session.query(Match).order_by(Match.id.desc()).first()


def garbage_ratio(text: str) -> float:
    """Ratio of characters that look like mojibake/controls."""
    if not text:
        return 0.0
    bad = sum(1 for c in text if (ord(c) < 32 and c not in "\n\r\t") or 0xfff0 <= ord(c) <= 0xFFFF)
    return bad / len(text)


def event_key(ev: ScoutEvent):
    player_num = ev.player.number if ev.player else None
    return (
        ev.team_side,
        player_num,
        ev.skill,
        ev.evaluation,
        ev.attack_combo,
        ev.zone_start,
        ev.zone_end,
    )


def skill_code_counts(session, match_id: int) -> Counter:
    """Reconstruct the 2-letter DV skill codes imported per match."""
    from volleyball_scout.importers.datavolley_importer import SKILL_MAP

    internal_to_codes = {}
    for code, internal in SKILL_MAP.items():
        internal_to_codes.setdefault(internal, Counter()).update([code])
    counts = Counter()
    for ev in session.query(ScoutEvent).filter(ScoutEvent.match_id == match_id):
        if ev.skill and ev.special_code == "SK":
            counts[ev.skill] += 1
    return counts


def summarize_session(session, label: str) -> dict:
    match = load_match(session)
    assert match is not None, f"{label}: no match imported"
    home = session.get(Team, match.home_team_id)
    away = session.get(Team, match.away_team_id)

    def team_summary(team):
        players = (
            session.query(Player)
            .filter(Player.team_id == team.id)
            .order_by(Player.number)
            .all()
        )
        return {
            "name": team.name,
            "players": [
                (p.number, p.last_name, p.first_name, bool(p.is_libero))
                for p in players
            ],
        }

    sets = (
        session.query(MatchSet)
        .filter(MatchSet.match_id == match.id)
        .order_by(MatchSet.set_number)
        .all()
    )
    events = session.query(ScoutEvent).filter(ScoutEvent.match_id == match.id).all()
    points = [
        (ev.score_home, ev.score_away)
        for ev in events
        if ev.special_code == "PT"
    ]
    rotations = [
        ev.rotation for ev in events if ev.rotation is not None
    ]
    return {
        "match_id": match.id,
        "competition": match.competition or "",
        "home": team_summary(home),
        "away": team_summary(away),
        "sets": [(s.set_number, s.score_home, s.score_away) for s in sets],
        "events": Counter(event_key(ev) for ev in events),
        "event_count": len(events),
        "points": points,
        "rotations": rotations,
        "skill_counts": skill_code_counts(session, match.id),
    }


def compare(first: dict, second: dict, file_name: str) -> list[str]:
    problems = []

    for side in ("home", "away"):
        n1, n2 = first[side]["name"], second[side]["name"]
        if n1 != n2:
            problems.append(f"{side} team name changed: {n1!r} -> {n2!r}")
        if garbage_ratio(n1) > 0.3:
            problems.append(f"{side} team name looks like garbage: {n1!r}")

    # Competition must survive the round trip when present on first import
    if first["competition"] and first["competition"] != second["competition"]:
        problems.append(
            f"competition changed: {first['competition']!r} -> {second['competition']!r}"
        )

        p1, p2 = first[side]["players"], second[side]["players"]
        if len(p1) != len(p2):
            problems.append(
                f"{side} player count changed: {len(p1)} -> {len(p2)}"
            )
        else:
            for a, b in zip(p1, p2):
                if a[0] != b[0]:
                    problems.append(f"{side} player number mismatch {a} vs {b}")
                if a[1] != b[1]:
                    problems.append(
                        f"{side} #{a[0]} last name changed: {a[1]!r} -> {b[1]!r}"
                    )
                if a[3] != b[3]:
                    problems.append(
                        f"{side} #{a[0]} libero flag changed: {a[3]} -> {b[3]}"
                    )

    if first["sets"] != second["sets"]:
        problems.append(f"sets changed: {first['sets']} -> {second['sets']}")

    if first["events"] != second["events"]:
        only1 = first["events"] - second["events"]
        only2 = second["events"] - first["events"]
        problems.append(
            f"event multiset mismatch: {first['event_count']} -> "
            f"{second['event_count']}; lost={dict(list(only1.items())[:5])} "
            f"gained={dict(list(only2.items())[:5])}"
        )

    if first["points"] != second["points"]:
        problems.append(
            f"point sequence changed: {len(first['points'])} -> {len(second['points'])} events"
        )

    if not second["rotations"]:
        problems.append("no rotation values on re-import")

    return problems


def main() -> int:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    dvw_files = sorted(IMPORT_DIR.glob("*.dvw"))
    if not dvw_files:
        print("No .dvw files found in import/")
        return 1

    all_ok = True
    for dvw in dvw_files:
        name = dvw.name
        print(f"\n=== {name}")

        db1 = TMP_DIR / "db_first.sqlite3"
        db2 = TMP_DIR / "db_second.sqlite3"
        for p in (db1, db2):
            p.unlink(missing_ok=True)

        s1 = fresh_session(db1)
        res1 = import_file(s1, dvw)
        if res1.get("duplicate"):
            print(f"  SKIP: duplicate import reported for {name}")
            continue
        first = summarize_session(s1, "first")

        out_path = TMP_DIR / ("export_" + name)
        DataVolleyExporter(s1).export(first["match_id"], out_path)

        s2 = fresh_session(db2)
        res2 = import_file(s2, out_path)
        if res2.get("duplicate"):
            print("  FAIL: re-import flagged as duplicate (fresh DB)")
            all_ok = False
            continue
        second = summarize_session(s2, "second")

        problems = compare(first, second, name)

        print(
            f"  teams: {first['home']['name']!r} vs {first['away']['name']!r}"
        )
        print(f"  competition: {first['competition']!r} -> {second['competition']!r}")
        print(
            f"  players: {len(first['home']['players'])}H / "
            f"{len(first['away']['players'])}V; liberos H="
            f"{sum(1 for p in first['home']['players'] if p[3])} "
            f"V={sum(1 for p in first['away']['players'] if p[3])}"
        )
        print(f"  sets: {first['sets']}")
        print(
            f"  events: {first['event_count']} imported -> "
            f"{second['event_count']} re-imported"
        )
        codes = ", ".join(
            f"{SKILL_LABEL.get(k, k)}={v}" for k, v in sorted(first["skill_counts"].items())
        )
        print(f"  skills imported: {codes}")

        if problems:
            all_ok = False
            print("  FAIL:")
            for p in problems:
                print(f"    - {p}")
        else:
            print("  PASS")

    print("\n" + ("ALL PASS" if all_ok else "SOME FILES FAILED"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
