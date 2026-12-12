"""Source-agnostic game model. Every data source normalizes into these.

Every field is optional except the identity fields, because the feeds are
undocumented and any field can disappear mid-season. Code that reads a
GameState must treat None as "unknown", never as zero.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class League(str, Enum):
    NFL = "nfl"
    NBA = "nba"
    NHL = "nhl"
    MLB = "mlb"
    NCAAM = "ncaam"   # men's college basketball: March Madness
    NCAAW = "ncaaw"   # women's college basketball: the NCAA tournament only (four 10-minute quarters)
    NCAAF = "ncaaf"    # college football (Division I: FBS and FCS): teams and players you pick, not fantasy
    SOCCER = "soccer"  # Premier League, Champions League, MLS... (ESPN competition slug in GameState.competition)
    GOLF = "golf"     # PGA Tour: a tournament is one "game"; see sources/golf.py


HOOPS = {League.NBA, League.NCAAM, League.NCAAW}
COLLEGE = {League.NCAAM, League.NCAAW, League.NCAAF}
GRIDIRON = {League.NFL, League.NCAAF}   # downs, red zone, drives: one football model
# Periods in regulation (college basketball plays two 20-minute halves).
REGULATION = {League.NFL: 4, League.NCAAF: 4, League.NBA: 4, League.NHL: 3, League.MLB: 9, League.NCAAM: 2, League.NCAAW: 4,
              League.SOCCER: 2, League.GOLF: 4}


class Phase(str, Enum):
    PRE = "pre"
    LIVE = "live"
    POST = "post"
    UNKNOWN = "unknown"


class Stoppage(str, Enum):
    """Why play is stopped. NONE means the ball/puck is live or about to be."""
    NONE = "none"
    TIMEOUT = "timeout"            # team or TV timeout
    TWO_MINUTE_WARNING = "two_minute_warning"
    END_PERIOD = "end_period"      # end of quarter / period / half-inning
    HALFTIME = "halftime"
    INTERMISSION = "intermission"  # NHL break after the 1st/2nd period (~18 min)
    REVIEW = "review"
    INJURY = "injury"
    PITCHING_CHANGE = "pitching_change"
    SCORE_BREAK = "score_break"    # after a TD/goal: XP, kickoff, celebration, ads
    WHISTLE = "whistle"            # brief dead ball (foul, icing, offside): safe to cut, too short to visit
    UNKNOWN = "unknown"


# Stoppages long enough to go watch something else during.
REAL_BREAKS = {Stoppage.TIMEOUT, Stoppage.TWO_MINUTE_WARNING, Stoppage.END_PERIOD, Stoppage.HALFTIME,
               Stoppage.INTERMISSION,
               Stoppage.REVIEW, Stoppage.INJURY, Stoppage.PITCHING_CHANGE, Stoppage.SCORE_BREAK}


@dataclass
class Team:
    abbr: str
    name: str = ""
    score: int | None = None
    id: str = ""
    logo: str = ""
    color: str = ""
    logo_dark: str = ""
    alt_color: str = ""
    wins: int | None = None
    losses: int | None = None
    ties: int | None = None        # NFL ties / NHL OT losses
    seed: int | None = None        # NCAA tournament seed (1-16)
    rank: int | None = None        # AP poll rank (college)

    @property
    def win_pct(self) -> float | None:
        if self.wins is None or self.losses is None:
            return None
        games = self.wins + self.losses + (self.ties or 0)
        if games == 0:
            return None
        return (self.wins + 0.5 * (self.ties or 0)) / games


@dataclass
class Play:
    """One event from play-by-play. `seen_at` is when WE first saw it (epoch s)."""
    id: str
    text: str = ""
    kind: str = ""                 # normalized: "td", "fg", "turnover", "goal", "hr", ...
    scoring: bool = False
    wallclock: float | None = None # when it happened, per the feed (epoch s)
    seen_at: float | None = None
    source: str = ""
    athletes: list[str] = field(default_factory=list)  # ESPN athlete ids named in the play (who did it first)
    yards: int | None = None       # NFL: yards gained on the play
    follow: str = ""               # set by fantasy: "your WR Chase: 34-yd catch" when a followed player made it
    names: list[str] = field(default_factory=list)   # soccer: names of `athletes` (FPL matches by name)
    detail: str = ""               # soccer: goal | penalty_goal | own_goal | red_card | yellow_card | penalty_missed
    team: str = ""                 # soccer: abbr of the team the event belongs to
    wp: float | None = None        # home team's win chance (0-1) right after this play, when the feed has it
    # Where the play happened, when the feed says (scoring/plays.py grades highlights with these):
    period: int | None = None      # quarter / period / inning of the play
    clock_s: float | None = None   # seconds left in the period at the play (a buzzer-beater has ~0)
    down: int | None = None        # football: the down before the snap (a 4th-down try, a 3rd-down sack)
    distance: int | None = None    # football: yards to go for a first down before the snap
    score_value: int | None = None # basketball: points the shot was worth (3 = a three)


@dataclass
class Situation:
    """League-specific live state. Unused fields stay None."""
    # NFL
    possession: str | None = None  # team abbr
    down: int | None = None
    distance: int | None = None
    yards_to_goal: int | None = None
    goal_to_go: bool | None = None
    # NHL
    power_play: str | None = None  # abbr of team on the PP
    strength: str | None = None    # skaters, e.g. "5v4", "5v3", "6v5"
    empty_net: str | None = None   # abbr of team with goalie pulled
    # MLB
    outs: int | None = None
    runners: tuple[bool, bool, bool] | None = None  # 1st, 2nd, 3rd
    leverage_index: float | None = None
    no_hitter_for: str | None = None  # abbr of team throwing it
    # soccer
    minute: int | None = None      # match minute (83 for 83')
    added: int | None = None       # stoppage-time minutes (+3)
    men_down: str | None = None    # abbr of the team with fewer players (red cards)
    penalty_for: str | None = None # a penalty awarded and not yet taken
    var_check: str | None = None   # a VAR check under way: what it's about ("goal", "penalty", "red card", "")
    # shared
    timeouts_home: int | None = None
    timeouts_away: int | None = None


@dataclass
class GameState:
    league: League
    game_id: str                   # canonical id (ESPN event id)
    home: Team
    away: Team
    phase: Phase = Phase.UNKNOWN
    period: int | None = None      # quarter / period / inning
    half: str | None = None        # MLB "top" / "bottom"
    period_type: str | None = None # "REG", "OT", "SO"
    clock_s: float | None = None   # seconds left in period (None for MLB)
    stoppage: Stoppage = Stoppage.UNKNOWN
    situation: Situation = field(default_factory=Situation)
    home_win_prob: float | None = None  # 0..1
    spread: float | None = None    # home spread (negative = home favored)
    national_tv: bool = False
    broadcasts: list[str] = field(default_factory=list)
    player_flags: list[str] = field(default_factory=list)  # e.g. "Jokic 38 pts"
    venue: str = ""
    start_time: float | None = None  # scheduled start (epoch s)
    status_text: str = ""           # "Q4 1:12", "Halftime", "Final/OT"
    odds_text: str = ""             # "SEA -3 · O/U 46.5"
    leaders: list[dict] = field(default_factory=list)   # top performers: label, name, short, headshot, stat, team
    spotlight: dict | None = None   # player in the latest big play: name, short, headshot, team, text
    venue_info: dict = field(default_factory=dict)      # id, name, city, image, indoor
    round_name: str = ""            # "South Region · 1st Round", "ACC Tournament · Final", "Premier League"
    competition: str = ""           # soccer: ESPN competition slug (eng.1, uefa.champions, usa.1)
    tournament: bool = False        # an NCAA tournament game: win or go home
    event_name: str = ""            # golf: "THE PLAYERS Championship"
    leaderboard: list[dict] = field(default_factory=list)  # golf: id, name, short, pos, to_par, thru, today, headshot
    last_play: Play | None = None
    recent_plays: list[Play] = field(default_factory=list)
    updated_at: float = 0.0        # when we last got fresh data (epoch s)
    sources: dict[str, float] = field(default_factory=dict)  # source -> last fresh time

    @property
    def score_diff(self) -> int | None:
        if self.home.score is None or self.away.score is None:
            return None
        return self.home.score - self.away.score

    def involves(self, abbrs: set[str]) -> bool:
        return self.home.abbr in abbrs or self.away.abbr in abbrs

    @property
    def matchup(self) -> str:
        if self.league == League.GOLF:
            return self.event_name or self.home.name
        return f"{self.away.abbr} @ {self.home.abbr}"
