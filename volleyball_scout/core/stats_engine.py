"""
Volleyball Scout - Statistics Engine
Calcola statistiche compatibili con DataVolley
"""

from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import func
from sqlalchemy.orm import Session

from .models import Match, Player, ScoutEvent


# ═══════════════════════════════════════════
#  FINE-GRAINED DATACLASSES (new)
# ═══════════════════════════════════════════


@dataclass
class AttackStats:
    total: int = 0
    point: int = 0
    positive: int = 0
    negative: int = 0
    error: int = 0
    blocked: int = 0
    by_zone: dict[str, "AttackStats"] = field(default_factory=dict)

    @property
    def efficiency(self) -> float:
        if self.total == 0:
            return 0.0
        return (self.point - self.error) / self.total

    @property
    def percent(self) -> float:
        if self.total == 0:
            return 0.0
        return self.point / self.total


@dataclass
class ServeStats:
    total: int = 0
    ace: int = 0
    positive: int = 0
    error: int = 0
    by_zone_end: dict[str, int] = field(default_factory=dict)

    @property
    def efficiency(self) -> float:
        if self.total == 0:
            return 0.0
        return (self.ace - self.error) / self.total

    @property
    def ace_percent(self) -> float:
        if self.total == 0:
            return 0.0
        return self.ace / self.total

    def zone_probability(self, zone: str) -> float:
        if self.total == 0:
            return 0.0
        return self.by_zone_end.get(zone, 0) / self.total


@dataclass
class ReceptionStats:
    total: int = 0
    perfect: int = 0
    positive: int = 0
    negative: int = 0
    error: int = 0
    by_zone: dict[str, "ReceptionStats"] = field(default_factory=dict)

    @property
    def efficiency(self) -> float:
        if self.total == 0:
            return 0.0
        return (self.perfect * 3 + self.positive * 2) / (self.total * 3)

    @property
    def positive_percent(self) -> float:
        if self.total == 0:
            return 0.0
        return (self.perfect + self.positive) / self.total


@dataclass
class BlockStats:
    total: int = 0
    point: int = 0
    error: int = 0
    touch: int = 0


@dataclass
class DigStats:
    total: int = 0
    positive: int = 0
    error: int = 0


@dataclass
class SetterStats:
    total: int = 0
    perfect: int = 0
    positive: int = 0
    error: int = 0
    by_zone_end: dict[str, int] = field(default_factory=dict)
    by_player: dict[str, int] = field(default_factory=dict)
    by_combo: dict[str, int] = field(default_factory=dict)
    by_set_code: dict[str, int] = field(default_factory=dict)

    @property
    def efficiency(self) -> float:
        if self.total == 0:
            return 0.0
        return (self.perfect - self.error) / self.total


@dataclass
class PlayerMatchStats:
    player_id: int
    player_name: str
    number: int
    team_side: str
    is_libero: bool = False
    is_captain: bool = False
    attack: AttackStats = field(default_factory=AttackStats)
    serve: ServeStats = field(default_factory=ServeStats)
    reception: ReceptionStats = field(default_factory=ReceptionStats)
    block: BlockStats = field(default_factory=BlockStats)
    dig: DigStats = field(default_factory=DigStats)
    setter: SetterStats = field(default_factory=SetterStats)


@dataclass
class TeamStats:
    team_name: str
    side: str
    players: dict[int, PlayerMatchStats] = field(default_factory=dict)
    attack: AttackStats = field(default_factory=AttackStats)
    serve: ServeStats = field(default_factory=ServeStats)
    reception: ReceptionStats = field(default_factory=ReceptionStats)
    block: BlockStats = field(default_factory=BlockStats)
    dig: DigStats = field(default_factory=DigStats)
    setter: SetterStats = field(default_factory=SetterStats)

    def total_stats(self) -> dict:
        for ps in self.players.values():
            a = ps.attack
            self.attack.total += a.total
            self.attack.point += a.point
            self.attack.positive += a.positive
            self.attack.negative += a.negative
            self.attack.error += a.error
            self.attack.blocked += a.blocked

            s = ps.serve
            self.serve.total += s.total
            self.serve.ace += s.ace
            self.serve.positive += s.positive
            self.serve.error += s.error
            for z, c in s.by_zone_end.items():
                self.serve.by_zone_end[z] = self.serve.by_zone_end.get(z, 0) + c

            r = ps.reception
            self.reception.total += r.total
            self.reception.perfect += r.perfect
            self.reception.positive += r.positive
            self.reception.negative += r.negative
            self.reception.error += r.error

            b = ps.block
            self.block.total += b.total
            self.block.point += b.point
            self.block.error += b.error
            self.block.touch += b.touch

            d = ps.dig
            self.dig.total += d.total
            self.dig.positive += d.positive
            self.dig.error += d.error

            st = ps.setter
            self.setter.total += st.total
            self.setter.perfect += st.perfect
            self.setter.positive += st.positive
            self.setter.error += st.error
            for z, c in st.by_zone_end.items():
                self.setter.by_zone_end[z] = self.setter.by_zone_end.get(z, 0) + c
            for pn, c in st.by_player.items():
                self.setter.by_player[pn] = self.setter.by_player.get(pn, 0) + c
            for ct, c in st.by_combo.items():
                self.setter.by_combo[ct] = self.setter.by_combo.get(ct, 0) + c
            for sc, c in st.by_set_code.items():
                self.setter.by_set_code[sc] = self.setter.by_set_code.get(sc, 0) + c

        return {
            "attack": {
                "total": self.attack.total,
                "point": self.attack.point,
                "error": self.attack.error,
                "efficiency": self.attack.efficiency,
            },
            "serve": {
                "total": self.serve.total,
                "ace": self.serve.ace,
                "error": self.serve.error,
                "efficiency": self.serve.efficiency,
            },
            "reception": {
                "total": self.reception.total,
                "perfect": self.reception.perfect,
                "positive": self.reception.positive,
                "error": self.reception.error,
                "efficiency": self.reception.efficiency,
            },
            "block": {
                "total": self.block.total,
                "point": self.block.point,
                "error": self.block.error,
            },
            "dig": {
                "total": self.dig.total,
                "positive": self.dig.positive,
                "error": self.dig.error,
            },
            "setter": {
                "total": self.setter.total,
                "perfect": self.setter.perfect,
                "error": self.setter.error,
                "efficiency": self.setter.efficiency,
            },
        }


@dataclass
class SetDetail:
    set_number: int
    duration: int
    score_home: int
    score_away: int
    partials: list[str] = field(default_factory=list)
    # Home team breakdown
    home_attack: int = 0
    home_block: int = 0
    home_serve: int = 0
    home_opp_error: int = 0
    # Away team breakdown
    away_attack: int = 0
    away_block: int = 0
    away_serve: int = 0
    away_opp_error: int = 0


@dataclass
class MatchReport:
    match_id: int
    home_team: str
    away_team: str
    status: str
    set_scores: list[tuple[int, int]]
    home: TeamStats
    away: TeamStats
    competition: str = ""
    match_date: str = ""
    match_time: str = ""
    venue: str = ""
    referee: str = ""
    coach_home: str = ""
    coach_away: str = ""
    assistant_home: str = ""
    assistant_away: str = ""
    set_details: list[SetDetail] = field(default_factory=list)
    total_points_home: int = 0
    total_points_away: int = 0
    set_player_info: dict[str, dict[int, dict[int, str]]] = field(default_factory=dict)
    # {team_side: {set_number: {player_id: "rot"|"S"|""}}}
    # "rot" = rotation position 1-6, "S" = sub entered, "" = unused


# ═══════════════════════════════════════════
#  OLD DATACLASSES (kept for compatibility)
# ═══════════════════════════════════════════


@dataclass
class PlayerStats:
    player_id: int
    player_name: str
    number: int

    # Attacco
    attack_total: int = 0
    attack_perfect: int = 0  # punto diretto (#)
    attack_positive: int = 0  # +
    attack_negative: int = 0  # -
    attack_error: int = 0  # =

    # Battuta
    serve_total: int = 0
    serve_ace: int = 0  # #
    serve_positive: int = 0
    serve_error: int = 0

    # Ricezione
    reception_total: int = 0
    reception_perfect: int = 0
    reception_positive: int = 0
    reception_negative: int = 0
    reception_error: int = 0

    # Difesa
    dig_total: int = 0
    dig_positive: int = 0
    dig_error: int = 0

    # Muro
    block_total: int = 0
    block_point: int = 0
    block_error: int = 0

    @property
    def attack_efficiency(self) -> float:
        """Efficienza in attacco (punti - errori) / totale."""
        if self.attack_total == 0:
            return 0.0
        return (self.attack_perfect - self.attack_error) / self.attack_total

    @property
    def reception_efficiency(self) -> float:
        """Efficienza in ricezione su scala 0-1."""
        if self.reception_total == 0:
            return 0.0
        return (self.reception_perfect * 3 + self.reception_positive * 2) / (
            self.reception_total * 3
        )

    @property
    def serve_efficiency(self) -> float:
        """Efficienza in battuta (ace - errori) / totale."""
        if self.serve_total == 0:
            return 0.0
        return (self.serve_ace - self.serve_error) / self.serve_total

    def to_dict(self) -> dict:
        """Converte le statistiche in un dizionario."""
        return {
            "name": self.player_name,
            "number": self.number,
            "attack": {
                "total": self.attack_total,
                "point": self.attack_perfect,
                "error": self.attack_error,
                "efficiency": round(self.attack_efficiency, 3),
            },
            "serve": {
                "total": self.serve_total,
                "ace": self.serve_ace,
                "error": self.serve_error,
                "efficiency": round(self.serve_efficiency, 3),
            },
            "reception": {
                "total": self.reception_total,
                "perfect": self.reception_perfect,
                "positive": self.reception_positive,
                "error": self.reception_error,
                "efficiency": round(self.reception_efficiency, 3),
            },
            "dig": {
                "total": self.dig_total,
                "positive": self.dig_positive,
                "error": self.dig_error,
            },
            "block": {
                "total": self.block_total,
                "point": self.block_point,
                "error": self.block_error,
            },
        }


@dataclass
class MatchStats:
    match_id: int
    home_team_name: str
    away_team_name: str
    players: dict[int, PlayerStats] = field(default_factory=dict)
    set_scores: list[tuple[int, int]] = field(default_factory=list)

    def get_team_stats(self, side: str) -> dict:
        """side = 'a' (home) o 'b' (away)"""
        team_players = [p for p in self.players.values()]
        # Filtra per side tramite gli eventi (semplificato: raggruppa per team)
        return {p.player_name: p.to_dict() for p in team_players}


# ═══════════════════════════════════════════
#  STATS ENGINE
# ═══════════════════════════════════════════


class StatsEngine:
    def __init__(self, session: Session):
        self.session = session

    # ──────────────────────────────────────
    #  OLD METHODS (kept for compatibility)
    # ──────────────────────────────────────

    def compute_match_stats(self, match_id: int) -> MatchStats:
        """Calcola le statistiche complete per una partita."""
        match = self.session.get(Match, match_id)
        if not match:
            raise ValueError(f"Match {match_id} non trovato")

        events = (
            self.session.query(ScoutEvent).filter(ScoutEvent.match_id == match_id).all()
        )

        stats = MatchStats(
            match_id=match_id,
            home_team_name=match.home_team.name,
            away_team_name=match.away_team.name,
        )

        for ev in events:
            if not ev.player_id:
                continue
            if ev.player_id not in stats.players:
                p = ev.player
                stats.players[ev.player_id] = PlayerStats(
                    player_id=p.id, player_name=p.full_name, number=p.number
                )
            ps = stats.players[ev.player_id]
            self._apply_event(ps, ev)

        return stats

    def _apply_event(self, ps: PlayerStats, ev: ScoutEvent):
        # Applica un evento scout alle statistiche del giocatore.
        skill = ev.skill or ""
        evcode = ev.evaluation or ""

        if skill == "A":  # Attacco
            ps.attack_total += 1
            if evcode == "#":
                ps.attack_perfect += 1
            elif evcode == "+":
                ps.attack_positive += 1
            elif evcode == "-":
                ps.attack_negative += 1
            elif evcode == "=":
                ps.attack_error += 1

        elif skill == "S":  # Battuta
            ps.serve_total += 1
            if evcode == "#":
                ps.serve_ace += 1
            elif evcode == "+":
                ps.serve_positive += 1
            elif evcode == "=":
                ps.serve_error += 1

        elif skill == "R":  # Ricezione
            ps.reception_total += 1
            if evcode == "#":
                ps.reception_perfect += 1
            elif evcode == "+":
                ps.reception_positive += 1
            elif evcode == "-":
                ps.reception_negative += 1
            elif evcode == "=":
                ps.reception_error += 1

        elif skill == "D":  # Difesa / Dig
            ps.dig_total += 1
            if evcode in ("+", "#"):
                ps.dig_positive += 1
            elif evcode == "=":
                ps.dig_error += 1

        elif skill == "B":  # Muro
            ps.block_total += 1
            if evcode == "#":
                ps.block_point += 1
            elif evcode == "=":
                ps.block_error += 1

    def top_attackers(self, match_id: int, top_n: int = 5) -> list[PlayerStats]:
        """Restituisce i migliori attaccanti della partita."""
        ms = self.compute_match_stats(match_id)
        ranked = sorted(
            ms.players.values(), key=lambda p: (-p.attack_perfect, -p.attack_efficiency)
        )
        return ranked[:top_n]

    def top_servers(self, match_id: int, top_n: int = 5) -> list[PlayerStats]:
        """Restituisce i migliori battitori della partita."""
        ms = self.compute_match_stats(match_id)
        ranked = sorted(
            ms.players.values(), key=lambda p: (-p.serve_ace, -p.serve_efficiency)
        )
        return ranked[:top_n]

    def quick_report(self, match_id: int) -> str:
        """Genera un report testuale delle statistiche."""
        ms = self.compute_match_stats(match_id)
        lines = [f"=== STATISTICHE: {ms.home_team_name} vs {ms.away_team_name} ===", ""]
        for pid, ps in sorted(ms.players.items(), key=lambda x: x[1].number):
            lines.append(f"#{ps.number} {ps.player_name}")
            lines.append(
                f"  Att: {ps.attack_total} tot | {ps.attack_perfect} pt | {ps.attack_error} err | eff {ps.attack_efficiency:.1%}"
            )
            lines.append(
                f"  Bat: {ps.serve_total} tot | {ps.serve_ace} ace | {ps.serve_error} err"
            )
            lines.append(
                f"  Ric: {ps.reception_total} tot | {ps.reception_perfect} perf | eff {ps.reception_efficiency:.1%}"
            )
            lines.append("")
        return "\n".join(lines)

    # ──────────────────────────────────────
    #  NEW METHODS (v2 API)
    # ──────────────────────────────────────

    def compute_match_report(self, match_id: int) -> MatchReport:
        match = self.session.get(Match, match_id)
        if not match:
            raise ValueError(f"Match {match_id} non trovato")

        events = (
            self.session.query(ScoutEvent)
            .filter(ScoutEvent.match_id == match_id)
            .order_by(ScoutEvent.id)
            .all()
        )

        home_team_name = match.home_team.name if match.home_team else "Home"
        away_team_name = match.away_team.name if match.away_team else "Away"

        home = TeamStats(team_name=home_team_name, side="a")
        away = TeamStats(team_name=away_team_name, side="b")

        for ev in events:
            if not ev.player_id:
                continue
            team = home if ev.team_side == "a" else away
            if ev.player_id not in team.players:
                p = ev.player
                team.players[ev.player_id] = PlayerMatchStats(
                    player_id=p.id,
                    player_name=p.full_name,
                    number=p.number,
                    team_side=ev.team_side,
                    is_libero=p.is_libero if p else False,
                    is_captain=p.captain if p else False,
                )
            ps = team.players[ev.player_id]
            self._apply_event_v2(ps, ev)

        set_scores: list[tuple[int, int]] = []
        set_details: list[SetDetail] = []
        total_home_pts = 0
        total_away_pts = 0

        for s in match.sets:
            set_scores.append((s.score_home, s.score_away))
            total_home_pts += s.score_home
            total_away_pts += s.score_away

            # Compute per-set point breakdowns
            set_events = [e for e in events if e.set_id == s.id]
            sd = SetDetail(
                set_number=s.set_number,
                duration=s.duration or 0,
                score_home=s.score_home,
                score_away=s.score_away,
            )
            for side_key in ("a", "b"):
                pts_att = 0
                pts_blk = 0
                pts_srv = 0
                for e in set_events:
                    if e.team_side != side_key:
                        continue
                    if e.evaluation == "#":
                        if e.skill == "A":
                            pts_att += 1
                        elif e.skill == "B":
                            pts_blk += 1
                        elif e.skill == "S":
                            pts_srv += 1
                if side_key == "a":
                    sd.home_attack = pts_att
                    sd.home_block = pts_blk
                    sd.home_serve = pts_srv
                    sd.home_opp_error = s.score_home - pts_att - pts_blk - pts_srv
                else:
                    sd.away_attack = pts_att
                    sd.away_block = pts_blk
                    sd.away_serve = pts_srv
                    sd.away_opp_error = s.score_away - pts_att - pts_blk - pts_srv
            set_details.append(sd)

        # ── Build per-set player rotation info ──────────
        import json
        set_player_info: dict[str, dict[int, dict[int, str]]] = {"home": {}, "away": {}}
        for s in match.sets:
            for side_key, side_label in (("a", "home"), ("b", "away")):
                lineup_json = s.home_lineup if side_key == "a" else s.away_lineup
                lineup: dict[int, int] = {}  # player_number -> rotation
                if lineup_json:
                    try:
                        raw = json.loads(lineup_json)
                        for k, v in raw.items():
                            pos = k.replace("P", "")
                            try:
                                lineup[int(v)] = int(pos)
                            except (ValueError, TypeError):
                                pass
                    except (json.JSONDecodeError, TypeError):
                        pass

                # Players with events in this set
                players_in_set: set[int] = set()
                first_rotation: dict[int, int] = {}
                for e in events:
                    if e.set_id == s.id and e.team_side == side_key and e.player_id:
                        players_in_set.add(e.player_id)
                        if e.player_id not in first_rotation and e.rotation:
                            first_rotation[e.player_id] = e.rotation

                info: dict[int, str] = {}
                team = home if side_key == "a" else away
                for pid, ps in team.players.items():
                    pnum = ps.number
                    if pnum in lineup:
                        info[pid] = str(lineup[pnum])
                    elif pid in players_in_set and pid in first_rotation:
                        info[pid] = str(first_rotation[pid])
                    elif pid in players_in_set:
                        info[pid] = "S"
                    # else: empty string (unused)
                set_player_info[side_label][s.set_number] = info

        match_date = match.date.strftime("%d/%m/%Y") if match.date else ""
        match_time = match.date.strftime("%H:%M") if match.date else ""

        # Coach names from match.roster / MatchPlayer
        coach_h = ""
        coach_a = ""
        asst_h = ""
        asst_a = ""
        if hasattr(match, "notes") and match.notes:
            # Try to extract coach info from notes (fallback: empty)
            pass

        return MatchReport(
            match_id=match_id,
            home_team=home_team_name,
            away_team=away_team_name,
            status=match.status or "draft",
            set_scores=set_scores,
            home=home,
            away=away,
            competition=match.competition or "",
            match_date=match_date,
            match_time=match_time,
            venue=match.venue or "",
            set_details=set_details,
            total_points_home=total_home_pts,
            total_points_away=total_away_pts,
            set_player_info=set_player_info,
        )

    def _apply_event_v2(self, ps: PlayerMatchStats, ev: ScoutEvent):
        skill = ev.skill or ""
        evcode = ev.evaluation or ""

        if skill == "A":  # Attacco
            ps.attack.total += 1
            if evcode == "#":
                ps.attack.point += 1
            elif evcode == "+":
                ps.attack.positive += 1
            elif evcode == "-":
                ps.attack.negative += 1
            elif evcode == "=":
                ps.attack.error += 1

            zone = ev.zone_start or "0"
            if zone not in ps.attack.by_zone:
                ps.attack.by_zone[zone] = AttackStats()
            za = ps.attack.by_zone[zone]
            za.total += 1
            if evcode == "#":
                za.point += 1
            elif evcode == "+":
                za.positive += 1
            elif evcode == "-":
                za.negative += 1
            elif evcode == "=":
                za.error += 1

        elif skill == "S":  # Battuta
            ps.serve.total += 1
            if evcode == "#":
                ps.serve.ace += 1
            elif evcode == "+":
                ps.serve.positive += 1
            elif evcode == "=":
                ps.serve.error += 1

            zone_end = ev.zone_end or "0"
            ps.serve.by_zone_end[zone_end] = ps.serve.by_zone_end.get(zone_end, 0) + 1

        elif skill == "R":  # Ricezione
            ps.reception.total += 1
            if evcode == "#":
                ps.reception.perfect += 1
            elif evcode == "+":
                ps.reception.positive += 1
            elif evcode == "-":
                ps.reception.negative += 1
            elif evcode == "=":
                ps.reception.error += 1

            zone = ev.zone_start or "0"
            if zone not in ps.reception.by_zone:
                ps.reception.by_zone[zone] = ReceptionStats()
            rz = ps.reception.by_zone[zone]
            rz.total += 1
            if evcode == "#":
                rz.perfect += 1
            elif evcode == "+":
                rz.positive += 1
            elif evcode == "-":
                rz.negative += 1
            elif evcode == "=":
                rz.error += 1

        elif skill == "E":  # Alzata
            ps.setter.total += 1
            if evcode == "#":
                ps.setter.perfect += 1
            elif evcode == "+":
                ps.setter.positive += 1
            elif evcode == "=":
                ps.setter.error += 1

            zone_end = ev.zone_end or "0"
            ps.setter.by_zone_end[zone_end] = ps.setter.by_zone_end.get(zone_end, 0) + 1

            player_name = ev.player.full_name if ev.player else ps.player_name
            ps.setter.by_player[player_name] = ps.setter.by_player.get(player_name, 0) + 1

            if ev.combo_type:
                ps.setter.by_combo[ev.combo_type] = ps.setter.by_combo.get(ev.combo_type, 0) + 1

            if ev.set_code:
                ps.setter.by_set_code[ev.set_code] = ps.setter.by_set_code.get(ev.set_code, 0) + 1

        elif skill == "B":  # Muro
            ps.block.total += 1
            if evcode == "#":
                ps.block.point += 1
            elif evcode == "=":
                ps.block.error += 1
            if evcode in ("+", "#"):
                ps.block.touch += 1

        elif skill == "D":  # Difesa / Dig
            ps.dig.total += 1
            if evcode in ("+", "#"):
                ps.dig.positive += 1
            elif evcode == "=":
                ps.dig.error += 1

    def match_tabellino(self, match_id: int) -> list[dict]:
        report = self.compute_match_report(match_id)
        rows: list[dict] = []

        for team_stats in (report.home, report.away):
            for pid in sorted(team_stats.players.keys()):
                ps = team_stats.players[pid]
                attack_eff = ps.attack.efficiency
                serve_eff = ps.serve.efficiency
                rec_eff = ps.reception.efficiency

                rows.append(
                    {
                        "number": ps.number,
                        "name": ps.player_name,
                        "team": team_stats.team_name,
                        "attack": {
                            "total": ps.attack.total,
                            "point": ps.attack.point,
                            "error": ps.attack.error,
                            "efficiency": f"{attack_eff:.1%}",
                        },
                        "serve": {
                            "total": ps.serve.total,
                            "ace": ps.serve.ace,
                            "error": ps.serve.error,
                            "efficiency": f"{serve_eff:.1%}",
                        },
                        "reception": {
                            "total": ps.reception.total,
                            "perfect": ps.reception.perfect,
                            "error": ps.reception.error,
                            "efficiency": f"{rec_eff:.1%}",
                        },
                        "block": {
                            "total": ps.block.total,
                            "point": ps.block.point,
                        },
                        "dig": {
                            "total": ps.dig.total,
                            "positive": ps.dig.positive,
                            "error": ps.dig.error,
                        },
                    }
                )

        return rows

    def serve_zone_probabilities(self, match_id: int, team_side: str) -> dict[str, dict]:
        report = self.compute_match_report(match_id)
        team = report.home if team_side == "a" else report.away

        zone_counts: dict[str, int] = {}
        total_serves = 0
        for ps in team.players.values():
            for zone, count in ps.serve.by_zone_end.items():
                zone_counts[zone] = zone_counts.get(zone, 0) + count
                total_serves += count

        result: dict[str, dict] = {}
        for zone, count in sorted(zone_counts.items()):
            result[zone] = {
                "count": count,
                "probability": count / total_serves if total_serves > 0 else 0.0,
            }
        return result

    def setter_distribution(self, match_id: int, setter_id: int) -> dict:
        report = self.compute_match_report(match_id)
        for team in (report.home, report.away):
            if setter_id in team.players:
                st = team.players[setter_id].setter
                return {
                    "total": st.total,
                    "perfect": st.perfect,
                    "positive": st.positive,
                    "error": st.error,
                    "efficiency": st.efficiency,
                    "by_zone_end": dict(st.by_zone_end),
                    "by_player": dict(st.by_player),
                    "by_combo": dict(st.by_combo),
                    "by_set_code": dict(st.by_set_code),
                }
        return {}

    def reception_by_zone(self, match_id: int, team_side: str) -> dict[str, dict]:
        report = self.compute_match_report(match_id)
        team = report.home if team_side == "a" else report.away

        merged: dict[str, ReceptionStats] = {}
        for ps in team.players.values():
            for zone, rz in ps.reception.by_zone.items():
                if zone not in merged:
                    merged[zone] = ReceptionStats()
                mz = merged[zone]
                mz.total += rz.total
                mz.perfect += rz.perfect
                mz.positive += rz.positive
                mz.negative += rz.negative
                mz.error += rz.error

        result: dict[str, dict] = {}
        for zone in sorted(merged.keys(), key=lambda z: int(z) if z.isdigit() else 0):
            rz = merged[zone]
            result[zone] = {
                "total": rz.total,
                "perfect": rz.perfect,
                "positive": rz.positive,
                "error": rz.error,
                "efficiency": rz.efficiency,
            }
        return result
