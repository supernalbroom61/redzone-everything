"""What counts as a highlight, sport by sport: the plays a TV production would replay.

Each rule names a kind of play, grades it and says how long its replay should run:

    A  must-see: replay it if you missed it, even mid-game (TDs, turnovers, goals, homers, walk-offs)
    B  worth a replay when there's time (a 4th-down stop, a clutch dunk, a strikeout with runners on late)
    C  nice to have: a long break's reel, the phone's play list; never worth leaving live action for

A grade sets a floor under the play's importance (highlights.grades in the config: A 80, B 60, C 40),
so the importance judge (importance.py) still adds what the win chance and the score say on top.
Rules are checked in order and the first that fits wins, so the specific ones come first (a pick-six
before a touchdown, an empty-net goal before a goal). The reference table is docs/HIGHLIGHTS_AND_MOMENTS.md.

Any rule can be regraded or switched off in the config: highlights.regrade: {fight: "off", dunk: "C"}.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from redzone.models import GameState, League, Play

FOOTBALL = (League.NFL, League.NCAAF)
HOOPS = (League.NBA, League.NCAAM, League.NCAAW)
GRADE_FLOOR = {"A": 80.0, "B": 60.0, "C": 40.0}
GRADE_ORDER = {"A": 3, "B": 2, "C": 1, "": 0}


@dataclass(frozen=True)
class Highlight:
    key: str          # "pick_six"
    grade: str        # "A" | "B" | "C"
    label: str        # "pick-six" (for the phone, the REPLAY bug and the lower third)
    replay_s: float   # how long its replay should run: the play plus a look or two at it


@dataclass
class Ctx:
    """Everything a rule looks at, worked out once per play."""
    g: GameState
    play: Play
    text: str            # the play's text, lowercase
    kind: str
    yards: int
    scored: bool
    diff: int | None     # home minus away after the play
    prev_diff: int | None
    period: int
    clock: float | None  # seconds left in the period at the play
    final: bool          # the last period of regulation, or overtime
    ot: bool

    @property
    def lead_change(self) -> bool:
        d, p = self.diff, self.prev_diff
        return d is not None and p is not None and d != 0 and (p == 0 or (p > 0) != (d > 0)) and d != p

    @property
    def tying(self) -> bool:
        return self.diff == 0 and self.prev_diff not in (None, 0)

    def close(self, n: int) -> bool:
        """Within n either side, before or after the play."""
        vals = [abs(x) for x in (self.diff, self.prev_diff) if x is not None]
        return bool(vals) and min(vals) <= n

    def left(self, s: float) -> bool:
        return self.clock is not None and self.clock <= s


Rule = tuple[str, str, float, "str | Callable[[Ctx], str]", Callable[[Ctx], bool]]


def _has(c: Ctx, *words: str) -> bool:
    return any(w in c.text for w in words)


def _fg_yards(c: Ctx) -> int:
    m = re.search(r"(\d{2})[ -]?(?:yard|yd)s? field goal", c.text)
    return int(m.group(1)) if m else (c.yards if c.kind == "fg" else 0)


def _made(c: Ctx) -> bool:
    return c.scored or " makes " in f" {c.text} "


def _fg_try(c: Ctx) -> bool:
    return c.kind in ("fg", "field_goal_missed", "field_goal_good", "blocked_field_goal") or "field goal" in c.text


def _kick(c: Ctx) -> bool:
    return _fg_try(c) or _has(c, "punts", "kicks", "extra point") or c.kind in ("punt", "kickoff")


def _td(c: Ctx) -> bool:
    return c.kind == "td" or "touchdown" in c.text


# --- football (NFL and college) ---------------------------------------------------------------

FOOTBALL_RULES: list[Rule] = [
    ("pick_six", "A", 30, "pick-six", lambda c: _td(c) and _has(c, "intercept")),
    ("defensive_td", "A", 30, "defensive TD", lambda c: _td(c) and _has(c, "fumble", "recovered by")),
    ("return_td", "A", 30, lambda c: "punt return TD" if "punt" in c.text else "kick return TD",
     lambda c: _td(c) and _has(c, "punts", "kicks", "punt return", "kickoff return")),
    ("blocked_kick", "A", 25, lambda c: "blocked punt" if "punt" in c.text else "blocked kick",
     lambda c: "blocked" in c.text and _kick(c) and not (_td(c) and "extra point" in c.text)),
    ("safety", "A", 25, "safety", lambda c: c.kind == "safety" or "safety" in c.kind or ", safety" in c.text
     or "for a safety" in c.text),
    ("long_td", "A", 30, lambda c: f"{c.yards}-yd TD", lambda c: _td(c) and c.yards >= 40),
    ("touchdown", "A", 25, "touchdown", _td),
    ("interception", "A", 20, "interception", lambda c: _has(c, "intercepted") or "interception" in c.kind),
    ("fumble_lost", "A", 20, "fumble lost", lambda c: c.kind == "turnover" or "fumble_recovery_(opponent)" in c.kind),
    ("fourth_down_sack", "B", 15, "4th-down sack", lambda c: c.play.down == 4 and (c.kind == "sack" or "sacked" in c.text)),
    ("fourth_down_stop", "B", 15, "4th-down stop",
     lambda c: "turnover on downs" in c.text or c.kind == "turnover_on_downs" or (
         c.play.down == 4 and c.play.distance is not None and not _kick(c) and c.yards < c.play.distance
         and c.kind in ("rush", "pass_reception", "pass_incompletion", "pass"))),
    ("fourth_down_conversion", "B", 15, "4th-down conversion",
     lambda c: c.play.down == 4 and c.play.distance is not None and not _kick(c) and c.yards >= c.play.distance
     and c.kind in ("rush", "pass_reception", "pass")),
    ("long_fg", "B", 15, lambda c: f"{_fg_yards(c)}-yd field goal", lambda c: c.kind == "fg" and _fg_yards(c) >= 50),
    ("missed_fg_late", "B", 15, "missed field goal, late",
     lambda c: _fg_try(c) and _has(c, "no good", "is missed", "wide left", "wide right") and c.final
     and c.left(300) and c.close(8)),
    ("third_down_sack", "B", 12, "3rd-down sack", lambda c: c.play.down == 3 and (c.kind == "sack" or "sacked" in c.text)),
    ("big_play_40", "B", 15, lambda c: f"{c.yards}-yd play", lambda c: c.yards >= 40 and not _kick(c)),
    ("big_play_20", "C", 12, lambda c: f"{c.yards}-yd play", lambda c: c.yards >= 20 and not _kick(c)),
    ("sack", "C", 10, "sack", lambda c: c.kind == "sack"),
]


# --- basketball (NBA, men's and women's college) ----------------------------------------------

def _hoops_final(c: Ctx) -> bool:
    return c.final or c.ot


def _clutch(c: Ctx) -> bool:
    """Crunch time: the last 5:00 of the 4th (or the 2nd half) or overtime, within 5."""
    return _hoops_final(c) and c.left(300) and c.close(5)


def _shot(c: Ctx) -> bool:
    return _made(c) and "free throw" not in c.text and "free_throw" not in c.kind


HOOPS_RULES: list[Rule] = [
    ("buzzer_beater", "A", 20, "buzzer-beater",
     lambda c: _shot(c) and c.left(1.0) and _hoops_final(c) and c.close(3)),
    ("end_of_quarter_buzzer", "B", 15, "beat the buzzer", lambda c: _shot(c) and c.left(1.0)),
    ("clutch_go_ahead", "A", 20, lambda c: "tying bucket" if c.tying else "go-ahead bucket",
     lambda c: _made(c) and _hoops_final(c) and c.left(60) and (c.lead_change or c.tying)),
    ("clutch_three", "A", 15, "clutch three", lambda c: _shot(c) and (c.kind == "three" or c.play.score_value == 3
                                                                      or "three point" in c.text) and _clutch(c)),
    ("late_lead_change", "B", 15, "lead change, crunch time",
     lambda c: _made(c) and _hoops_final(c) and c.left(300) and c.lead_change),
    ("and_one", "B", 12, "and-one, crunch time",
     lambda c: "1_of_1" in c.kind and "technical" not in c.kind and _made(c) and _clutch(c)),
    ("alley_oop", "B", 12, "alley-oop", lambda c: _shot(c) and "alley oop" in c.text and c.close(10)),
    ("clutch_dunk", "B", 10, "dunk in a close game",
     lambda c: _shot(c) and "dunk" in c.text and c.close(5) and (c.period >= 3 or _hoops_final(c))),
    ("clutch_block", "B", 10, "big block", lambda c: " blocks " in f" {c.text} " and _clutch(c)),
    ("and_one_early", "C", 10, "and-one", lambda c: "1_of_1" in c.kind and "technical" not in c.kind and _made(c)),
    ("dunk", "C", 10, lambda c: "alley-oop" if "alley oop" in c.text else "dunk", lambda c: _shot(c) and "dunk" in c.text),
    ("block", "C", 8, "block", lambda c: " blocks " in f" {c.text} "),
]


# --- hockey ------------------------------------------------------------------------------------

def _goal(c: Ctx) -> bool:
    return c.kind == "goal" or (c.scored and "goal" in c.text)


HOCKEY_RULES: list[Rule] = [
    ("penalty_shot", "A", 25, lambda c: "penalty-shot goal" if _goal(c) else "penalty shot",
     lambda c: "penalty shot" in c.text or "penalty_shot" in c.kind),
    ("shootout_goal", "A", 15, "shootout goal", lambda c: _goal(c) and (c.g.period_type == "SO" or c.period >= 5)),
    ("ot_winner", "A", 30, "overtime winner", lambda c: _goal(c) and c.ot),
    ("empty_net_goal", "C", 12, "empty-net goal", lambda c: _goal(c) and _has(c, "empty net", "empty-net")),
    ("shorthanded_goal", "A", 25, "shorthanded goal", lambda c: _goal(c) and _has(c, "short handed", "shorthanded",
                                                                                  "short-handed")),
    ("power_play_goal", "A", 20, "power-play goal", lambda c: _goal(c) and _has(c, "power play", "power-play", "ppg")),
    ("goal", "A", 20, "goal", _goal),
    ("breakaway", "B", 12, "breakaway", lambda c: "breakaway" in c.text),
    ("big_save", "C", 10, "big save, one-goal game",
     lambda c: "saved by" in c.text and c.final and c.left(300) and c.close(1)),
    ("fight", "C", 15, "fight", lambda c: c.kind == "fighting" or "fighting" in c.text),
]


# --- baseball ----------------------------------------------------------------------------------

def _hr(c: Ctx) -> bool:
    # ESPN logs a homer twice: the pitch ("Pitch 1 : Ball In Play", kind hr) and the result ("Judge homered
    # to left"). The result names it; grading the pitch too would queue the same homer twice.
    if c.text.startswith("pitch "):
        return False
    return c.kind == "hr" or _has(c, "homered", "home run", "grand slam")


def _risp(c: Ctx) -> bool:
    r = c.g.situation.runners or (False, False, False)
    return bool(r[1] or r[2])


def _late_close(c: Ctx) -> bool:
    return c.period >= 7 and c.close(2)


BASEBALL_RULES: list[Rule] = [
    ("walk_off", "A", 35, lambda c: "walk-off homer" if _hr(c) else "walk-off",
     lambda c: c.scored and c.period >= 9 and (c.g.half or "") == "bottom" and c.diff is not None
     and c.prev_diff is not None and c.diff > 0 >= c.prev_diff),
    ("grand_slam", "A", 30, "grand slam", lambda c: "grand slam" in c.text or (
        _hr(c) and c.diff is not None and c.prev_diff is not None and abs(c.diff - c.prev_diff) == 4)),
    ("go_ahead_hr", "A", 25, "go-ahead homer", lambda c: _hr(c) and c.period >= 7 and (c.lead_change or c.tying)),
    ("home_run", "A", 25, "home run", _hr),
    ("no_hitter_final_out", "A", 30, "no-hitter complete",
     lambda c: bool(c.g.situation.no_hitter_for) and c.period >= 9 and (c.g.situation.outs or 0) >= 3),
    ("go_ahead_hit", "A", 20, lambda c: "tying hit, late" if c.tying else "go-ahead hit, late",
     lambda c: c.scored and c.period >= 7 and (c.lead_change or c.tying)),
    ("bases_loaded_k", "B", 12, "bases-loaded strikeout",
     lambda c: "struck out" in c.text and all(c.g.situation.runners or (False,)) and c.period >= 6 and c.close(3)),
    ("risp_strikeout_late", "B", 12, "strikeout, RISP late",
     lambda c: "struck out" in c.text and _risp(c) and _late_close(c)),
    ("double_play_late", "B", 12, "double play, late",
     lambda c: _has(c, "double play", "grounded into dp") and _late_close(c)),
    ("robbed", "B", 12, "highlight-reel catch", lambda c: _has(c, "robbed", "diving catch", "leaping catch")),
    ("steal_home", "B", 12, "steal of home", lambda c: "stole home" in c.text),
    ("triple", "C", 12, "triple", lambda c: "tripled" in c.text or c.kind == "triple"),
    ("strikeout_late", "C", 8, "big strikeout", lambda c: "struck out" in c.text and _late_close(c)),
]


# --- soccer ------------------------------------------------------------------------------------

def _detail(c: Ctx) -> str:
    return c.play.detail or c.kind


SOCCER_RULES: list[Rule] = [
    ("penalty_saved", "A", 25, lambda c: "penalty saved" if "saved" in c.text else "penalty missed",
     lambda c: _detail(c) == "penalty_missed"),
    ("penalty_goal", "A", 25, "penalty scored", lambda c: _detail(c) == "penalty_goal"),
    ("own_goal", "A", 25, "own goal", lambda c: _detail(c) == "own_goal"),
    ("late_goal", "A", 35, lambda c: "late equaliser" if c.tying else "late winner" if c.lead_change else "late goal",
     lambda c: _goal(c) and (c.g.situation.minute or 0) >= 85 and (c.lead_change or c.tying)),
    ("goal", "A", 30, "goal", _goal),
    ("red_card", "A", 20, lambda c: "second yellow, sent off" if "second yellow" in c.text else "red card",
     lambda c: _detail(c) == "red_card" or "red card" in c.text or "second yellow" in c.text),
    ("var_review", "B", 20, "VAR review", lambda c: c.kind in ("var", "var_review") or re.search(r"\bvar\b", c.text)),
    ("woodwork", "B", 12, "off the woodwork", lambda c: _has(c, "hits the post", "hits the bar", "crossbar",
                                                             "the woodwork", "hit the post", "hit the bar")),
    ("big_chance", "B", 12, "big chance", lambda c: _has(c, "big chance", "close range", "one-on-one", "point-blank")),
]


# --- golf --------------------------------------------------------------------------------------

def _golfer(c: Ctx) -> dict | None:
    pid = c.play.athletes[0] if c.play.athletes else None
    return next((p for p in c.g.leaderboard if pid and p.get("id") == pid), None)


def _back(c: Ctx) -> int | None:
    """Shots behind the leader after the hole (0 = leading or tied)."""
    p = _golfer(c)
    board = [x["to_par"] for x in c.g.leaderboard if x.get("to_par") is not None and not x.get("cut")]
    if not p or p.get("to_par") is None or not board:
        return None
    return p["to_par"] - min(board)


def _sunday_back_nine(c: Ctx) -> bool:
    p = _golfer(c) or {}
    return (c.g.period or 0) >= 4 and (p.get("thru") or 0) >= 10


GOLF_RULES: list[Rule] = [
    ("ace", "A", 20, "hole-in-one", lambda c: c.kind == "ace"),
    ("albatross", "A", 20, "albatross", lambda c: c.kind in ("albatross", "double_eagle")),
    ("eagle", "A", 15, "eagle", lambda c: c.kind == "eagle"),
    ("playoff_birdie", "A", 15, "playoff birdie", lambda c: c.kind == "birdie" and c.g.period_type == "playoff"),
    ("leader_birdie_back_nine", "B", 12, "leader birdies on the back nine",
     lambda c: c.kind == "birdie" and _sunday_back_nine(c) and (_back(c) is not None and _back(c) <= 1)),
    ("leader_bogey_back_nine", "B", 12, "leader drops a shot coming in",
     lambda c: c.kind in ("bogey", "double_bogey", "triple_bogey+") and _sunday_back_nine(c)
     and (_back(c) is not None and _back(c) <= 2)),
    ("contender_birdie", "C", 10, "birdie in contention",
     lambda c: c.kind == "birdie" and (c.g.period or 0) >= 3 and (_back(c) is not None and _back(c) <= 3)),
]


RULES: dict[League, list[Rule]] = {
    League.NFL: FOOTBALL_RULES, League.NCAAF: FOOTBALL_RULES,
    League.NBA: HOOPS_RULES, League.NCAAM: HOOPS_RULES, League.NCAAW: HOOPS_RULES,
    League.NHL: HOCKEY_RULES, League.MLB: BASEBALL_RULES, League.SOCCER: SOCCER_RULES, League.GOLF: GOLF_RULES,
}
FINAL_PERIOD = {League.NFL: 4, League.NCAAF: 4, League.NBA: 4, League.NCAAW: 4, League.NCAAM: 2, League.NHL: 3,
                League.MLB: 9, League.SOCCER: 2, League.GOLF: 4}


def context(g: GameState, play: Play, prev_diff: int | None) -> Ctx:
    period = play.period or g.period or 0
    clock = play.clock_s if play.clock_s is not None else (g.clock_s if play.period in (None, g.period) else None)
    last = FINAL_PERIOD.get(g.league, 99)
    ot = period > last if g.league != League.MLB else period > 9
    if g.league == League.SOCCER:
        ot = period >= 3
    return Ctx(g, play, (play.text or "").lower(), (play.kind or "").lower(), play.yards or 0,
               bool(play.scoring or play.kind in ("td", "goal", "hr", "fg", "safety")),
               g.score_diff, prev_diff, period, clock, period == last, ot)


_CFG = None   # the app's config, set once at start (use_config) so every judge sees highlights.* settings


def use_config(cfg) -> None:
    global _CFG
    _CFG = cfg


def _grade_of(key: str, grade: str, cfg) -> str:
    cfg = cfg if cfg is not None else _CFG
    over = (cfg.get("highlights.regrade") or {}) if cfg is not None else {}
    g = str(over.get(key, grade))
    return "" if g.lower() in ("off", "none", "") else g.upper()


def classify(g: GameState, play: Play, prev_diff: int | None = None, cfg=None) -> Highlight | None:
    """The highlight this play is (the first rule that fits), or None when it isn't one."""
    rules = RULES.get(g.league)
    if not rules:
        return None
    c = context(g, play, prev_diff)
    for key, grade, secs, label, test in rules:
        try:
            hit = bool(test(c))
        except (TypeError, ValueError, IndexError):
            hit = False
        if not hit:
            continue
        grade = _grade_of(key, grade, cfg)
        if not grade:
            return None   # switched off in the config
        text = label(c) if callable(label) else label
        return Highlight(key, grade, text, float(secs))
    return None


def floor(h: Highlight | None, cfg=None) -> float:
    """The least importance a play of this grade has (0 for no highlight)."""
    if h is None:
        return 0.0
    cfg = cfg if cfg is not None else _CFG
    conf = (cfg.get("highlights.grades") or {}) if cfg is not None else {}
    return float((conf.get(h.grade) or {}).get("floor", GRADE_FLOOR.get(h.grade, 0.0)))


def replay_s(h: Highlight | None, cfg=None) -> float:
    """How long the replay should run (config can stretch or shrink every grade: highlights.grades.A.replay_scale)."""
    if h is None:
        return 0.0
    cfg = cfg if cfg is not None else _CFG
    conf = (cfg.get("highlights.grades") or {}) if cfg is not None else {}
    return round(h.replay_s * float((conf.get(h.grade) or {}).get("replay_scale", 1.0)), 1)


def catalog() -> dict[str, list[dict]]:
    """Every rule, sport by sport (for the docs and the phone)."""
    out: dict[str, list[dict]] = {}
    seen = set()
    for lg, rules in RULES.items():
        if id(rules) in seen:
            continue
        seen.add(id(rules))
        out[lg.value] = [{"key": k, "grade": gr, "replay_s": s, "label": lab if isinstance(lab, str) else k.replace("_", " ")}
                         for k, gr, s, lab, _ in rules]
    return out

