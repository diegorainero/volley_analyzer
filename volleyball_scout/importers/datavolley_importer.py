import logging
import re
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from volleyball_scout.core.models import Match, MatchSet, Player, ScoutEvent, Team
from volleyball_scout.importers.team_matching import find_matching_team

logger = logging.getLogger(__name__)

SKILL_MAP = {
    "SQ": "S", "SH": "S", "SM": "S", "SF": "S",
    "RQ": "R", "RM": "R", "RH": "R",
    "SE": "E", "EH": "E", "EU": "E", "EQ": "E", "EO": "E", "EM": "E", "EP": "E", "ET": "E",
    "AH": "A", "AU": "A", "AM": "A", "AQ": "A", "AO": "A", "AP": "A", "AT": "A", "TT": "A",
    "FU": "F", "FH": "F", "FQ": "F", "FM": "F",
    "BH": "B", "BM": "B", "BO": "B", "BD": "B", "BQ": "B", "BT": "B", "BP": "B",
    "DH": "D", "BU": "D", "DU": "D", "DP": "D",
}

EVAL_MAP = {"#": "#", "+": "+", "!": "!", "-": "-", "=": "=", "/": "/"}


class DataVolleyImporter:
    def __init__(self, session: Session):
        self.session = session
        self.last_video_ts: float = 0.0
        self.current_set = 0
        self.current_rotation_home = 1
        self.current_rotation_away = 1
        self.ts_reference: float = 0.0
        self.attack_combo_map: dict[str, dict] = {}
        self.linked_teams: list[dict] = []

    def import_file(self, dvw_path: str | Path) -> dict:
        self.linked_teams = []
        self._migrate_schema()
        dvw_path = Path(dvw_path)
        with open(dvw_path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()

        sections = self._split_sections(lines)
        match_data = self._parse_header(sections)
        teams_data = self._parse_teams(sections)
        players_home = self._parse_players(sections, "H")
        players_away = self._parse_players(sections, "V")
        set_scores = self._parse_sets(sections)
        video_path = self._parse_video(sections)
        scout_lines = self._parse_scout_lines(sections)
        self._parse_attack_combos(sections)
        self._compute_ts_reference(scout_lines)

        home_team = self._resolve_team(teams_data["home"], players_home)
        away_team = self._resolve_team(teams_data["away"], players_away)

        match = self._create_match(match_data, home_team, away_team, video_path)
        if match is None:
            self.session.rollback()
            return {
                "duplicate": True,
                "home_team": home_team.name,
                "away_team": away_team.name,
                "linked_teams": list(self.linked_teams),
            }
        self._import_players(players_home, home_team, match)
        self._import_players(players_away, away_team, match)
        self._create_sets(match, set_scores)
        self._import_events(match, home_team, away_team, scout_lines, set_scores)

        self.session.commit()
        return {
            "match_id": match.id,
            "home_team": home_team.name,
            "away_team": away_team.name,
            "linked_teams": list(self.linked_teams),
        }

    def _compute_ts_reference(self, scout_lines: list[str]):
        for line in scout_lines:
            parts = line.split(";")
            if len(parts) > 7:
                ts_str = parts[7].strip()
                if ts_str and ts_str.replace(".", "").isdigit():
                    try:
                        t = datetime.strptime(ts_str, "%H.%M.%S")
                        ref = datetime.strptime("00.00.00", "%H.%M.%S")
                        self.ts_reference = (t - ref).total_seconds()
                    except ValueError:
                        pass
                    return

    def _split_sections(self, lines: list[str]) -> dict[str, list[str]]:
        sections = {}
        current = None
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                name = stripped.strip("[]")
                current = []
                sections[name] = current
            elif current is not None and stripped:
                current.append(stripped)
        return sections

    def _parse_header(self, sections: dict) -> dict:
        result = {
            "date": datetime.now(),
            "competition": "",
            "venue": "",
        }
        match_lines = sections.get("3MATCH", [])
        if match_lines:
            parts = match_lines[0].split(";")
            if len(parts) >= 2:
                try:
                    date_str = parts[0].strip()
                    time_str = parts[1].strip()
                    dt = datetime.strptime(f"{date_str} {time_str}", "%d/%m/%Y %H.%M.%S")
                    result["date"] = dt
                except ValueError:
                    pass
            if len(parts) > 3:
                result["competition"] = parts[3].strip()
        return result

    def _parse_teams(self, sections: dict) -> dict:
        result = {"home": {}, "away": {}}
        teams = sections.get("3TEAMS", [])
        if teams:
            parts = teams[0].split(";")
            if len(parts) >= 2:
                result["home"]["code"] = parts[0].strip()
                result["home"]["name"] = self._decode_hex_name(parts[1].strip())
            if len(parts) >= 3:
                pass
        if len(teams) > 1:
            parts = teams[1].split(";")
            if len(parts) >= 2:
                result["away"]["code"] = parts[0].strip()
                result["away"]["name"] = self._decode_hex_name(parts[1].strip())
        return result

    def _decode_hex_name(self, raw: str) -> str:
        """Decode Data Volley 4 encoded names: 0x0f + '2' + uppercase hex
        of the cp1252 bytes of the plain name. Falls back to legacy '\\x'
        prefixes and passes plain names through unchanged."""
        raw = (raw or "").strip()
        if not raw:
            return raw
        try:
            # DV4: \x0f marker + '2' + hex-encoded cp1252 bytes
            if raw.startswith("\x0f2"):
                hex_part = raw[2:]
                if hex_part and re.fullmatch(r"[0-9A-Fa-f]+", hex_part):
                    return bytes.fromhex(hex_part).decode("cp1252")
            # Backward compat: literal "\x" text prefix
            if raw.startswith("\\x"):
                hex_part = raw[2:]
                if hex_part and re.fullmatch(r"[0-9A-Fa-f]+", hex_part):
                    return bytes.fromhex(hex_part).decode("utf-16-be")
        except (ValueError, UnicodeDecodeError):
            pass
        return raw

    @staticmethod
    def _encode_hex_name(name: str) -> str:
        """Mirror of _decode_hex_name for exporters: 0x0f + '2' + uppercase
        hex of cp1252 bytes. Non-cp1252 characters are replaced."""
        name = name or ""
        encoded = name.encode("cp1252", errors="replace").hex().upper()
        return "\x0f2" + encoded

    def _parse_players(self, sections: dict, side: str) -> list[dict]:
        key = f"3PLAYERS-{side}"
        players = []
        for line in sections.get(key, []):
            parts = line.split(";")
            if len(parts) >= 8:
                try:
                    number = int(parts[1])
                except (ValueError, IndexError):
                    number = 0
                if number == 0:
                    continue
                player = {
                    "number": number,
                    "last_name": self._clean_name(parts[9] if len(parts) > 9 else ""),
                    "first_name": self._clean_name(parts[10] if len(parts) > 10 else ""),
                    "role": "",
                    "is_libero": False,
                    "shirt": int(parts[2]) if len(parts) > 2 and parts[2].lstrip("0").isdigit() else number,
                }
                # parts[12]: "L" libero, "C" captain
                if len(parts) > 12:
                    marker = parts[12].strip().upper()
                    if marker == "L":
                        player["is_libero"] = True
                    elif marker == "C":
                        player["role"] = "C"
                players.append(player)
        return players

    def _clean_name(self, raw: str) -> str:
        raw = self._decode_hex_name((raw or "").strip())
        raw = raw.replace("\\x00", "")
        return raw.strip()

    def _parse_sets(self, sections: dict) -> list[list[int]]:
        sets = []
        for line in sections.get("3SET", []):
            parts = line.split(";")
            if len(parts) >= 6 and parts[0].strip().lower() == "true":
                final_score = None
                for i in range(1, len(parts)):
                    score_part = parts[i].strip()
                    if not score_part or score_part in ("0 -0", "0-0"):
                        continue
                    try:
                        if "-" in score_part:
                            h, a = score_part.split("-", 1)
                            final_score = [int(h.strip()), int(a.strip())]
                    except (ValueError, IndexError):
                        continue
                if final_score:
                    sets.append(final_score)
        return sets

    def _parse_video(self, sections: dict) -> str:
        for line in sections.get("3VIDEO", []):
            if line.startswith("Camera0="):
                return line.split("=", 1)[1].strip()
        return ""

    def _parse_attack_combos(self, sections: dict):
        for line in sections.get("3ATTACKCOMBINATION", []):
            parts = line.split(";")
            if len(parts) >= 3:
                code = parts[0].strip().upper()
                self.attack_combo_map[code] = {
                    "code": code,
                    "category": parts[1].strip(),
                    "side": parts[2].strip(),
                    "type": parts[3].strip() if len(parts) > 3 else "",
                    "description": parts[4].strip() if len(parts) > 4 else "",
                }

    def _migrate_schema(self):
        try:
            self.session.execute("ALTER TABLE scout_events ADD COLUMN rotation INTEGER DEFAULT 1")
        except Exception:
            pass
        try:
            self.session.execute("ALTER TABLE match_sets ADD COLUMN home_lineup TEXT DEFAULT NULL")
        except Exception:
            pass
        try:
            self.session.execute("ALTER TABLE match_sets ADD COLUMN away_lineup TEXT DEFAULT NULL")
        except Exception:
            pass

    def _parse_scout_lines(self, sections: dict) -> list:
        lines = []
        for raw in sections.get("3SCOUT", []):
            if raw.startswith("**") and "set" not in raw:
                continue
            lines.append(raw)
        return lines

    def _resolve_team(self, data: dict, players: list[dict]) -> Team:
        """Link the DVW side to an existing Team when there is real evidence,
        otherwise fall back to the plain get-or-create behavior."""
        team = find_matching_team(
            self.session,
            data.get("name", ""),
            data.get("code", ""),
            players,
        )
        if team is not None:
            dvw_name = (data.get("name") or "").strip()
            if team.name != dvw_name:
                self.linked_teams.append(
                    {"dvw_name": data.get("name"), "team_name": team.name}
                )
            return team
        return self._get_or_create_team(data)

    def _get_or_create_team(self, data: dict) -> Team:
        name = data.get("name", "Sconosciuta")
        team = self.session.query(Team).filter(Team.name == name).first()
        if not team:
            team = Team(
                name=name,
                short_name=data.get("code", name[:3].upper()),
            )
            self.session.add(team)
            self.session.flush()
        return team

    def _create_match(self, header: dict, home: Team, away: Team, video_path: str) -> Match | None:
        from sqlalchemy import func
        match_date = header.get("date", datetime.now())
        date_start = match_date.replace(hour=0, minute=0, second=0, microsecond=0)
        date_end = match_date.replace(hour=23, minute=59, second=59, microsecond=999999)
        existing = (
            self.session.query(Match)
            .filter(
                Match.home_team_id == home.id,
                Match.away_team_id == away.id,
                Match.date >= date_start,
                Match.date <= date_end,
            )
            .first()
        )
        if existing is not None:
            logger.warning("Match duplicato trovato (id=%s), salto importazione", existing.id)
            return None
        match = Match(
            home_team_id=home.id,
            away_team_id=away.id,
            date=match_date,
            competition=header.get("competition", ""),
            venue=header.get("venue", ""),
            video_path=video_path or None,
            status="completed",
        )
        self.session.add(match)
        self.session.flush()
        return match

    def _import_players(self, player_data: list[dict], team: Team, match: Match):
        for pd in player_data:
            if pd["number"] == 0:
                continue
            existing = self.session.query(Player).filter(
                Player.team_id == team.id,
                Player.number == pd["number"],
            ).first()
            if not existing:
                player = Player(
                    team_id=team.id,
                    number=pd["number"],
                    last_name=pd.get("last_name", ""),
                    first_name=pd.get("first_name", ""),
                    role=pd.get("role", ""),
                    is_libero=pd.get("is_libero", False),
                )
                self.session.add(player)
                self.session.flush()

    def _create_sets(self, match: Match, set_scores: list[list[int]]):
        for i, scores in enumerate(set_scores, 1):
            if len(scores) >= 2:
                ms = MatchSet(
                    match_id=match.id,
                    set_number=i,
                    score_home=scores[0],
                    score_away=scores[1],
                )
                self.session.add(ms)
        self.session.flush()

    def _import_events(
        self,
        match: Match,
        home_team: Team,
        away_team: Team,
        scout_lines: list[str],
        set_scores: list[list[int]],
    ):
        current_set = 1
        score_home = 0
        score_away = 0
        rally = 0
        rotation_home = 1
        rotation_away = 1
        lineup_stored = set()  # set_numbers for which lineup was already stored
        setter_home: str | None = None
        setter_away: str | None = None

        for line in scout_lines:
            try:
                # Set number dal campo raw DWV [8] (più affidabile dei marker **Nset)
                parts = line.split(';')
                if len(parts) > 8:
                    raw_set_str = parts[8].strip()
                    if raw_set_str.isdigit():
                        raw_set = int(raw_set_str)
                        if 1 <= raw_set <= len(set_scores) and raw_set != current_set:
                            current_set = raw_set
                            score_home = 0
                            score_away = 0
                            rotation_home = 1
                            rotation_away = 1

                # Rotazioni autorevoli dalle colonne [9] / [10] (1-6)
                if len(parts) > 10:
                    rh = parts[9].strip()
                    ra = parts[10].strip()
                    if rh.isdigit() and 1 <= int(rh) <= 6:
                        rotation_home = int(rh)
                    if ra.isdigit() and 1 <= int(ra) <= 6:
                        rotation_away = int(ra)

                parsed = self._parse_scout_line(line)
                if not parsed or parsed.get("kind") == "set_marker":
                    continue
                kind = parsed["kind"]
                team_side = parsed["team_side"]

                if current_set not in lineup_stored and kind == "action":
                    lineup = self._extract_lineup(line)
                    if lineup:
                        self._store_lineup(match, current_set, lineup)
                        lineup_stored.add(current_set)

                if kind == "rotation":
                    if team_side == "home":
                        rotation_home = parsed["rotation"]
                    else:
                        rotation_away = parsed["rotation"]
                    continue

                if kind == "point":
                    ts = parsed.get("timestamp")
                    if ts is not None:
                        self.last_video_ts = ts
                    if parsed.get("score_home") is not None:
                        score_home = parsed["score_home"]
                        score_away = parsed["score_away"]
                        rot = rotation_home if team_side == "home" else rotation_away
                        event = ScoutEvent(
                            match_id=match.id,
                            set_id=self._set_id(match, current_set),
                            team_side="a" if team_side == "home" else "b",
                            score_home=score_home,
                            score_away=score_away,
                            video_timestamp=ts or (self.last_video_ts if self.last_video_ts > 0 else None),
                            rotation=rot,
                            notes=f"Punto {score_home}-{score_away}",
                            special_code="PT",
                        )
                        self.session.add(event)
                    continue

                if kind == "timeout":
                    ts = self._extract_timestamp(line)
                    rot = rotation_home if team_side == "home" else rotation_away
                    event = ScoutEvent(
                        match_id=match.id,
                        set_id=self._set_id(match, current_set),
                        team_side="a" if team_side == "home" else "b",
                        score_home=score_home,
                        score_away=score_away,
                        video_timestamp=ts or (self.last_video_ts if self.last_video_ts > 0 else None),
                        rotation=rot,
                        notes="Timeout",
                        special_code="SY",
                    )
                    self.session.add(event)
                    continue

                if kind == "substitution":
                    ts = self._extract_timestamp(line)
                    rot = rotation_home if team_side == "home" else rotation_away
                    p_in = parsed.get("player_in", "?")
                    p_out = parsed.get("player_out", "?")
                    event = ScoutEvent(
                        match_id=match.id,
                        set_id=self._set_id(match, current_set),
                        team_side="a" if team_side == "home" else "b",
                        score_home=score_home,
                        score_away=score_away,
                        video_timestamp=ts or (self.last_video_ts if self.last_video_ts > 0 else None),
                        rotation=rot,
                        notes=f"Sost. #{p_out} → #{p_in}",
                        special_code="SY",
                    )
                    self.session.add(event)
                    continue

                if kind == "player_position":
                    ts = self._extract_timestamp(line)
                    p_num = parsed.get("player_number", "?")
                    rot = rotation_home if team_side == "home" else rotation_away
                    event = ScoutEvent(
                        match_id=match.id,
                        set_id=self._set_id(match, current_set),
                        team_side="a" if team_side == "home" else "b",
                        score_home=score_home,
                        score_away=score_away,
                        video_timestamp=ts or (self.last_video_ts if self.last_video_ts > 0 else None),
                        rotation=rot,
                        notes=f"Posizione #{p_num}",
                        special_code="SY",
                    )
                    self.session.add(event)
                    continue

                if kind in ("formation", "formation_zone"):
                    # Linee formazione (P13>LUp, z4>LUp): i dati lineup/giratore
                    # sono già estratti dal loop principale; non generano eventi.
                    if kind == "formation":
                        pn = parsed.get("player_number")
                        if pn is not None:
                            if team_side == "home" and setter_home is None:
                                setter_home = str(pn)
                            elif team_side == "away" and setter_away is None:
                                setter_away = str(pn)
                    if kind == "formation_zone" and parsed.get("zone_number") is not None:
                        zn = parsed["zone_number"]
                        if 1 <= zn <= 6:
                            if team_side == "home":
                                rotation_home = zn
                            else:
                                rotation_away = zn
                    continue

                if kind == "action":
                    rally += 1
                    ts = self._extract_timestamp(line)
                    if ts is None and self.last_video_ts > 0:
                        ts = self.last_video_ts

                    skill_code = parsed.get("skill")
                    if skill_code and skill_code not in SKILL_MAP:
                        continue

                    player_num = parsed.get("player_number")

                    internal_skill = SKILL_MAP.get(skill_code, skill_code)
                    rot = rotation_home if team_side == "home" else rotation_away
                    eval_str = parsed.get("evaluation") or "-"
                    zone_str = ""
                    if parsed.get("zone_start") and parsed.get("zone_end"):
                        zone_str = f" Z{parsed['zone_start']}→{parsed['zone_end']}"
                    elif parsed.get("zone_start"):
                        zone_str = f" Z{parsed['zone_start']}"
                    player_str = f" #{player_num}" if player_num else ""
                    note = f"{skill_code}{eval_str}{zone_str}{player_str}"

                    combo_code = parsed.get("attack_combo")
                    combo_info = self.attack_combo_map.get(combo_code.upper()) if combo_code else None
                    set_code = parsed.get("set_code")
                    note = f"{skill_code}{eval_str}{zone_str}{player_str}"
                    # Attack trailing modifier (e.g. ~H/~P/~T/~S after zones)
                    modifier = parsed.get("attack_modifier")
                    if modifier:
                        note += f" ~{modifier}"
                    event = ScoutEvent(
                        match_id=match.id,
                        set_id=self._set_id(match, current_set),
                        team_side="a" if team_side == "home" else "b",
                        skill=internal_skill,
                        evaluation=parsed.get("evaluation"),
                        zone_start=parsed.get("zone_start"),
                        zone_end=parsed.get("zone_end"),
                        attack_combo=combo_code,
                        combo_type=combo_info["type"] if combo_info else None,
                        set_code=set_code if internal_skill == "E" else None,
                        score_home=score_home,
                        score_away=score_away,
                        video_timestamp=ts,
                        rally_number=rally,
                        rotation=rot,
                        notes=note,
                        special_code="SK",
                    )
                    if player_num:
                        player = self.session.query(Player).filter(
                            Player.team_id == (home_team.id if team_side == "home" else away_team.id),
                            Player.number == player_num,
                        ).first()
                        if player:
                            event.player_id = player.id

                    self.session.add(event)

            except Exception:
                logger.debug("Skipping unparsable line: %s", line[:60])
                continue

        # Imposta palleggiatore rilevato dalle linee P{n}>LUp
        if setter_home:
            self._store_setter_role(match, home_team, setter_home)
        if setter_away:
            self._store_setter_role(match, away_team, setter_away)

    def _store_setter_role(self, match: Match, team: Team, player_number: str):
        from volleyball_scout.core.models import MatchPlayer
        player = (
            self.session.query(Player)
            .filter(Player.team_id == team.id, Player.number == int(player_number))
            .first()
        )
        if player is None:
            return
        existing = (
            self.session.query(MatchPlayer)
            .filter_by(match_id=match.id, player_id=player.id)
            .first()
        )
        if existing is not None:
            if not existing.role:
                existing.role = "palleggiatore"
        else:
            mp = MatchPlayer(
                match_id=match.id,
                team_id=team.id,
                player_id=player.id,
                number=player.number,
                role="palleggiatore",
                is_starter=True,
            )
            self.session.add(mp)

    def _extract_lineup(self, line: str) -> dict | None:
        parts = line.split(";")
        if len(parts) < 26:
            return None
        home = {}
        away = {}
        pos_codes = ["P1", "P2", "P3", "P4", "P5", "P6"]
        home_nums = [p.strip() for p in parts[14:20]]
        away_nums = [p.strip() for p in parts[20:26]]
        if all(n.isdigit() for n in home_nums):
            home = dict(zip(pos_codes, home_nums))
        if all(n.isdigit() for n in away_nums):
            away = dict(zip(pos_codes, away_nums))
        if not home and not away:
            return None
        return {"home": home, "away": away}

    def _store_lineup(self, match: Match, set_number: int, lineup: dict):
        from sqlalchemy import update
        import json
        values = {}
        if lineup.get("home"):
            values["home_lineup"] = json.dumps(lineup["home"])
        if lineup.get("away"):
            values["away_lineup"] = json.dumps(lineup["away"])
        if not values:
            return
        stmt = (
            update(MatchSet)
            .where(
                MatchSet.match_id == match.id,
                MatchSet.set_number == set_number,
            )
            .values(**values)
        )
        self.session.execute(stmt)

    def _parse_scout_line(self, line: str) -> dict | None:
        if not line:
            return None

        team_side = "away" if line.startswith(("a", "A")) else "home"
        result = {"team_side": team_side}

        code_part = line.lstrip("*aAbB")

        if code_part.startswith("**"):
            return None

        if line.startswith("**") and "set" in line:
            m = re.search(r"\*\*(\d)set", line)
            if m:
                return {"kind": "set_marker", "set_number": int(m.group(1)), "team_side": team_side}
            return None

        # Linee di formazione/azioni speciali con ">" (es: P13>LUp, z4>LUp)
        if ">" in code_part:
            left, right = code_part.split(">", 1)
            action_code = right.strip()

            p_m = re.match(r"P(\d+)", left)
            if p_m:
                return {
                    "kind": "formation",
                    "team_side": team_side,
                    "player_number": int(p_m.group(1)),
                    "action_code": action_code,
                }

            z_m = re.match(r"z(\d)", left)
            if z_m:
                return {
                    "kind": "formation_zone",
                    "team_side": team_side,
                    "zone_number": int(z_m.group(1)),
                    "action_code": action_code,
                }

            return {"kind": "formation", "team_side": team_side, "action_code": action_code}

        m_p = re.match(r"P(\d+)", code_part)
        if m_p:
            return {"kind": "player_position", "team_side": team_side, "player_number": int(m_p.group(1))}

        if code_part.startswith("T"):
            return {"kind": "timeout", "team_side": team_side}

        m_sub = re.match(r"c(\d+):(\d+)", code_part)
        if m_sub:
            return {
                "kind": "substitution",
                "team_side": team_side,
                "player_in": int(m_sub.group(1)),
                "player_out": int(m_sub.group(2)),
            }

        m_z = re.match(r"z(\d)", code_part)
        if m_z:
            return {"kind": "rotation", "team_side": team_side, "rotation": int(m_z.group(1))}

        m_point = re.match(r"p(\d+):(\d+)", code_part)
        if m_point:
            score_home = int(m_point.group(1))
            score_away = int(m_point.group(2))
            ts = self._extract_timestamp(line)
            return {
                "kind": "point",
                "team_side": team_side,
                "score_home": score_home,
                "score_away": score_away,
                "timestamp": ts,
            }

        m_action = re.match(
            r"(\d{1,2})([A-Z]{2})([#+!\-=/\*]?)",
            code_part,
        )
        if m_action:
            result["kind"] = "action"
            result["player_number"] = int(m_action.group(1))
            result["skill"] = m_action.group(2)
            result["evaluation"] = m_action.group(3) or None

            self._apply_action_segments(result, code_part[m_action.end():])
            result["line_raw"] = code_part
            return result

        # Azioni anonime senza numero di giocatore (es. battute Click&Scout:
        # *$$SH-~~~~8D). Il $$ plain senza skill resta un marker di punto.
        m_anon = re.match(r"\$\$([A-Z]{2})([#+!\-=/\*]?)(.*)", code_part)
        if m_anon:
            result["kind"] = "action"
            result["player_number"] = None
            result["skill"] = m_anon.group(1)
            result["evaluation"] = m_anon.group(2) or None

            self._apply_action_segments(result, m_anon.group(3))
            result["line_raw"] = code_part
            return result

        if code_part.startswith("$"):
            return {"kind": "point", "team_side": team_side}

        return None

    def _apply_action_segments(self, result: dict, rest: str) -> None:
        tech_part = rest.split(";")[0] if ";" in rest else rest
        segments = [s for s in tech_part.split("~") if s]
        known_combos = {
            "X1", "X2", "XM", "XG", "XC", "XD", "X7", "XS", "XO", "XF",
            "XP", "XB", "XR", "X9", "XT", "X3", "X4", "XQ", "X5", "X0", "X6", "X8", "XA",
            "CD", "CB", "CF", "C5", "C0", "C6", "C8", "C1", "C2", "C7", "CC", "CA",
            "V5", "V0", "V6", "V8", "VB", "VP", "VR", "V3",
            "P2", "PR", "PP", "P3",
            "K1", "K2", "K7", "KC", "KM", "KP", "KE", "KF",
        }
        internal_skill = SKILL_MAP.get(result["skill"], "")
        has_trajectory = internal_skill in ("A", "S")
        for seg in segments:
            potential = seg[:2].upper()
            in_known = potential in known_combos
            in_map = potential in self.attack_combo_map
            if (in_known or in_map) and not result.get("attack_combo"):
                # Attacks only carry a real combo; skip "M3"-style modifiers
                if internal_skill != "A" or in_map or potential in known_combos:
                    result["attack_combo"] = potential
            if has_trajectory:
                zone_m = re.search(r"(\d)(\d)", seg)
                if zone_m:
                    result["zone_start"] = zone_m.group(1)
                    result["zone_end"] = zone_m.group(2)
                elif not result.get("zone_end"):
                    single_z = re.search(r"(\d)", seg)
                    if single_z:
                        result["zone_end"] = single_z.group(1)
            else:
                if not result.get("zone_end"):
                    single_z = re.search(r"(\d)", seg)
                    if single_z:
                        result["zone_end"] = single_z.group(1)

        # Trailing segments: set code for E skill, attack modifier for A skill
        combo_seg = None
        if result.get("attack_combo"):
            for i, seg in enumerate(segments):
                if seg[:2].upper() == result["attack_combo"]:
                    combo_seg = i
                    break
        if internal_skill == "E":
            for seg in reversed(segments):
                if seg and re.fullmatch(r"[A-Z]{1,2}", seg):
                    result["set_code"] = seg
                    break
        elif internal_skill == "A":
            for seg in reversed(segments):
                if not seg:
                    continue
                if combo_seg is not None and seg[:2].upper() == result.get("attack_combo"):
                    continue
                if re.fullmatch(r"[A-Z]{1,2}[0-9]?", seg):
                    result["attack_modifier"] = re.match(r"[A-Z]{1,2}", seg).group(0)
                    break
                break

    def _extract_timestamp(self, line: str) -> float | None:
        parts = line.split(";")
        if len(parts) > 7:
            ts_str = parts[7].strip()
            try:
                t = datetime.strptime(ts_str, "%H.%M.%S")
                abs_seconds = (t - datetime.strptime("00.00.00", "%H.%M.%S")).total_seconds()
                return abs_seconds - self.ts_reference
            except ValueError:
                return None
        return None

    def _set_id(self, match: Match, set_number: int) -> int | None:
        ms = (
            self.session.query(MatchSet)
            .filter(
                MatchSet.match_id == match.id,
                MatchSet.set_number == set_number,
            )
            .first()
        )
        return ms.id if ms else None
