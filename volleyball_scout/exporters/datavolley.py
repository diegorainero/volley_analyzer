import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import TextIO

from sqlalchemy.orm import Session

from volleyball_scout.core.models import Match, MatchSet, Player, ScoutEvent, Team
from volleyball_scout.importers.datavolley_importer import DataVolleyImporter

logger = logging.getLogger(__name__)

SKILL_TO_DV = {
    "S": "SQ",
    "R": "RQ",
    "A": "AH",
    "F": "FU",
    "B": "BH",
    "D": "DH",
    "E": "SE",
}


class DataVolleyExporter:
    def __init__(self, session: Session):
        self.session = session

    def export(
        self,
        match_id: int,
        output_path: str | Path,
        skills: list[str] | None = None,
    ) -> Path:
        output_path = Path(output_path)
        match = self.session.get(Match, match_id)
        if not match:
            raise ValueError(f"Match {match_id} non trovato")

        events = (
            self.session.query(ScoutEvent)
            .filter(ScoutEvent.match_id == match_id)
            .order_by(ScoutEvent.id)
        )
        normalized_skills = [s.strip().upper() for s in (skills or []) if s and s.strip()]
        if normalized_skills:
            events = events.filter(ScoutEvent.skill.in_(normalized_skills))
        events = events.all()

        sets = (
            self.session.query(MatchSet)
            .filter(MatchSet.match_id == match_id)
            .order_by(MatchSet.set_number)
            .all()
        )

        with open(output_path, "w", encoding="utf-8", newline="\r\n") as f:
            self._write_dvheader(f, match)
            self._write_match(f, match)
            self._write_teams(f, match)
            self._write_set(f, sets)
            self._write_players(f, match.home_team, "H")
            self._write_players(f, match.away_team, "V")
            self._write_video(f, match)
            self._write_scout(f, events, match)

        logger.info("Export DVW: %s (%d eventi)", output_path, len(events))
        return output_path

    def _write_dvheader(self, f: TextIO, match: Match):
        f.write("[3DATAVOLLEYSCOUT]\n")
        f.write("FILEFORMAT: 2.0\n")
        f.write(f"GENERATOR-DAY: {match.date:%d/%m/%Y %H:%M}\n")
        f.write("GENERATOR-IDP: SCOUT\n")
        f.write("GENERATOR-PRG: Volleyball Scout\n")
        f.write("GENERATOR-REL: 1.0\n")
        f.write("GENERATOR-VER: Professional\n")
        f.write("GENERATOR-NAM: \n")
        f.write("LASTCHANGE-DAY: \n")
        f.write("LASTCHANGE-IDP: DVW\n")
        f.write("LASTCHANGE-PRG: Volleyball Scout\n")
        f.write("LASTCHANGE-REL: 1.0\n")
        f.write("LASTCHANGE-VER: Professional\n")
        f.write("LASTCHANGE-NAM: \n")

    def _write_match(self, f: TextIO, match: Match):
        f.write("[3MATCH]\n")
        # Encode names with the DV4 scheme (0x0f + "2" + cp1252 hex)
        home_name = match.home_team.name if match.home_team else "Casa"
        away_name = match.away_team.name if match.away_team else "Ospiti"
        home_hex = DataVolleyImporter._encode_hex_name(home_name)
        away_hex = DataVolleyImporter._encode_hex_name(away_name)
        # Slot layout observed in DV4 4.03.18 files:
        # 0 date; 1 time; 2 season; 3 competition; 4 phase; 5 venue-side; 6 day-no;
        # 7 match-no; 8 codepage; 9 ?; 10 Z/C; 11 0; 12.. names as hex
        f.write(
            f"{match.date:%d/%m/%Y};{match.date:%H.%M.%S};;{match.competition or ''};;;"
            f"20;16770;1252;1;Z;0;{home_hex};{away_hex};\n"
        )
        f.write(";;46102;;;;L;L;;52515;\n")

    def _write_teams(self, f: TextIO, match: Match):
        f.write("[3TEAMS]\n")
        for team in (match.home_team, match.away_team):
            if not team:
                continue
            code = (team.short_name or team.name[:3].upper()).upper()[:10]
            name = team.name
            hex_name = DataVolleyImporter._encode_hex_name(name)
            # Observed DV4 layout: code;name;0;coach1;coach2;color;hexName;;;...
            # Keep the column count; coaches are not tracked in the DB.
            f.write(f"{code};{name};0;; ;16016139;{hex_name};;;\n")

    def _write_set(self, f: TextIO, sets: list[MatchSet]):
        f.write("[3SET]\n")
        ordered = sorted(sets, key=lambda x: x.set_number)
        for s in ordered[:5]:
            # Final score pair; padded to >=6 columns as the importer's
            # _parse_sets requires len(parts) >= 6 to accept a played set.
            f.write(f"True; {s.score_home} -{s.score_away};;;;;;\n")
        for _ in range(5 - min(len(ordered), 5)):
            # Unplayed sets are written as True with empty scores (DV4 behaviour)
            f.write("True;;;;;;\n")

    def _write_players(self, f: TextIO, team: Team, side: str):
        f.write(f"[3PLAYERS-{side}]\n")
        prefix = "1;" if side == "V" else "0;"
        players = sorted(team.players, key=lambda p: p.number)
        for i, p in enumerate(players, 1):
            code6 = (f"{p.last_name[:3]}{p.first_name[:3]}").upper()
            if len(code6) < 6:
                code6 = (p.last_name[:6] + "X" * (6 - len(code6))).upper()
            marker = "L" if p.is_libero else ("C" if (p.role or "").strip().upper() == "C" or p.captain else "")
            hex_last = DataVolleyImporter._encode_hex_name(p.last_name or "")
            hex_first = DataVolleyImporter._encode_hex_name(p.first_name or "")
            f.write(
                f"{prefix}{p.number};{i};;;;;;{code6};"
                f"{p.last_name or ''};{p.first_name or ''};;{marker};False;;;"
                f"{hex_last};{hex_first};;;\n"
            )

    def _write_video(self, f: TextIO, match: Match):
        f.write("[3VIDEO]\n")
        if match.video_path:
            f.write(f"Camera0={match.video_path}\n")
        f.write("\n")

    def _write_scout(self, f: TextIO, events: list[ScoutEvent], match: Match):
        f.write("[3SCOUT]\n")
        lineups = self._load_lineups(match)
        current_set = 0
        # Last known rotation per team, carried across events and reset per set
        last_rot = {"home": 1, "away": 1}
        for ev in events:
            if ev.set_id:
                ms = self.session.get(MatchSet, ev.set_id)
                set_num = ms.set_number if ms else 1
            else:
                set_num = 1

            if set_num != current_set:
                last_rot = {"home": 1, "away": 1}
                current_set = set_num

            line = self._event_to_line(ev, set_num, lineups, last_rot)
            if line:
                f.write(line + "\n")

    def _load_lineups(self, match: Match) -> dict[int, dict]:
        pos_codes = ["P1", "P2", "P3", "P4", "P5", "P6"]
        default = {"home": {pos: "0" for pos in pos_codes}, "away": {pos: "0" for pos in pos_codes}}
        lineups: dict[int, dict] = {}
        for ms in self.session.query(MatchSet).filter(MatchSet.match_id == match.id):
            entry = {"home": dict(default["home"]), "away": dict(default["away"])}
            for side in ("home", "away"):
                raw = getattr(ms, f"{side}_lineup", None)
                if not raw:
                    continue
                try:
                    data = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                if not isinstance(data, dict):
                    continue
                for pos in pos_codes:
                    val = data.get(pos)
                    if val is not None and str(val).strip():
                        entry[side][pos] = str(val).strip()
            lineups[ms.set_number] = entry
        return lineups

    def _event_to_line(
        self,
        ev: ScoutEvent,
        set_num: int,
        lineups: dict[int, dict],
        last_rot: dict[str, int] | None = None,
    ) -> str | None:
        eval_code = ev.evaluation or ""
        team_prefix = "*" if ev.team_side == "a" else "a"
        score_h = ev.score_home or 0
        score_a = ev.score_away or 0

        special = (ev.special_code or "").strip()
        notes = ev.notes or ""

        # ---- Non-skill events ----
        if special == "PT":
            if score_h is None:
                return None
            number = ev.player.number if ev.player else 0
            return self._assemble_line(
                f"{team_prefix}p{score_h:02d}:{score_a:02d}", ev, set_num, lineups, last_rot
            )
        if special == "SY":
            if notes == "Timeout":
                return self._assemble_line(f"{team_prefix}T", ev, set_num, lineups, last_rot)
            m_sub = re.search(r"Sost\. #(\S+) → #(\S+)", notes)
            if m_sub:
                try:
                    fin, out = int(m_sub.group(1)), int(m_sub.group(2))
                except ValueError:
                    return None
                return self._assemble_line(
                    f"{team_prefix}c{fin:02d}:{out:02d}", ev, set_num, lineups, last_rot
                )
            m_pos = re.search(r"Posizione #(\d+)$", notes)
            if m_pos:
                # Plain DV4 position marker; ">LUp" variants re-import as
                # formation lines (no event), so write the bare form.
                return self._assemble_line(
                    f"{team_prefix}P{int(m_pos.group(1))}", ev, set_num, lineups, last_rot
                )
            return None

        # ---- Skill events ----
        skill = ev.skill or ""
        skill_dv = SKILL_TO_DV.get(skill)
        if not skill_dv:
            return None
        number = f"{ev.player.number:02d}" if ev.player else "00"

        code = f"{team_prefix}{number}{skill_dv}{eval_code}"

        if skill in ("S", "R"):
            # Serve/reception trajectory: ~~~{zs}{ze}; when only zone_end is
            # known write it alone so the importer's single-digit fallback
            # re-assigns it to zone_end (symmetric round-trip).
            if ev.zone_start and ev.zone_end:
                code += f"~~~{ev.zone_start}{ev.zone_end}"
            elif ev.zone_end:
                code += f"~~~{ev.zone_end}"
            else:
                code += "~~~"
        elif skill == "A":
            # ~{combo}~{zs}{ze}~{modifier}; zones attached to the combo
            # segment when present (e.g. -XA~46~P), else to a bare segment.
            zone_pair = ""
            if ev.zone_start and ev.zone_end:
                zone_pair = f"{ev.zone_start}{ev.zone_end}"
            elif ev.zone_end:
                zone_pair = ev.zone_end
            if ev.attack_combo:
                code += f"~{ev.attack_combo}"
                if zone_pair:
                    code += f"~{zone_pair}"
                elif not ev.zone_start:
                    # Single zone_end on a combo attack: the parser assigns
                    # digits inside the combo segment to zone_end only when
                    # no pair exists; keep it in its own segment otherwise.
                    code += f"~{zone_pair}" if zone_pair else f"~{ev.zone_end}"
            else:
                code += f"~{zone_pair}" if zone_pair else "~"
            modifier = self._attack_modifier_from_notes(notes)
            if modifier:
                code += f"~{modifier}"
        elif skill == "E":
            # ~{combo}~{zone_end}~{set_code}; each slot omitted when unknown.
            # The importer derives set_code from the last alpha-only segment
            # and zone_end from digits, so this re-parses symmetrically.
            code += "~"
            if ev.attack_combo:
                code += ev.attack_combo
            if ev.zone_end:
                code += f"~{ev.zone_end}"
            if ev.set_code:
                code += f"~{ev.set_code}"
        elif skill in ("B", "D", "F"):
            # Block/defense/quick: zone segment as observed (~~~~{ze})
            if ev.zone_end:
                code += f"~~~~{ev.zone_end}"
            elif ev.zone_start:
                code += f"~~~~{ev.zone_start}"

        return self._assemble_line(code, ev, set_num, lineups, last_rot)

    @staticmethod
    def _attack_modifier_from_notes(notes: str) -> str | None:
        m = re.search(r"~([A-Z]{1,2})$", notes.strip())
        return m.group(1) if m else None

    def _assemble_line(
        self,
        code: str,
        ev: ScoutEvent,
        set_num: int,
        lineups: dict[int, dict],
        last_rot: dict[str, int] | None = None,
    ) -> str:
        """Build the full scout line in the DV4 column layout:
        code;6 empty;clock HH.MM.SS;set;rotH;rotA;1;seconds;;lineupH(6);lineupA(6);
        rotH/rotA carry the last known rotation of each team; ev.rotation
        is only authoritative for the event's own team."""
        ts = ev.video_timestamp or 0
        clock = f"{int(ts) // 3600:02d}.{(int(ts) % 3600) // 60:02d}.{int(ts) % 60:02d}"
        rot = min(max(ev.rotation or 1, 1), 6)
        own = "home" if ev.team_side == "a" else "away"
        if last_rot is not None:
            last_rot[own] = rot
            rot_h = min(max(last_rot["home"], 1), 6)
            rot_a = min(max(last_rot["away"], 1), 6)
        else:
            rot_h = rot_a = rot
        seconds = int(ts)

        pos_codes = ["P1", "P2", "P3", "P4", "P5", "P6"]
        empty = {pos: "0" for pos in pos_codes}
        lineup = lineups.get(set_num, {"home": empty, "away": empty})
        lineup_cells = (
            [str(lineup["home"].get(pos, "0")) for pos in pos_codes]
            + [str(lineup["away"].get(pos, "0")) for pos in pos_codes]
        )

        return (
            f"{code};;;;;;;{clock};{set_num};{rot_h};{rot_a};1;{seconds};;"
            + ";".join(lineup_cells) + ";"
        )
