"""What counts as a highlight, sport by sport (scoring/plays.py), and what the judge does with the grade."""
import json
from pathlib import Path

from redzone.models import GameState, League, Phase, Play, Team
from redzone.scoring import plays
from redzone.scoring.importance import assess, judge
from redzone.sources import espn

FIX = Path(__file__).parent / "fixtures"


class Cfg:
    def __init__(self, d):
        self.d = d

    def get(self, key, default=None):
        node = self.d
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


def game(league, period, clock, home, away, minute=None, half=None, runners=None, outs=None, ptype=None, wp=None):
    g = GameState(league, "g1", Team("HOM", score=home), Team("AWY", score=away), phase=Phase.LIVE,
                  period=period, clock_s=clock, half=half, period_type=ptype, home_win_prob=wp)
    g.situation.minute = minute
    g.situation.runners = runners
    g.situation.outs = outs
    return g


def hl(g, play, prev_diff=None):
    h = plays.classify(g, play, prev_diff)
    return (h.key, h.grade) if h else None


# ---------- football ----------

def test_football_scores_and_takeaways_are_grade_a():
    g = game(League.NFL, 2, 400, 14, 7)
    assert hl(g, Play("1", "(Shotgun) J.Allen pass short left intended for S.Diggs INTERCEPTED by "
                           "S.Gardner at NYJ 30. S.Gardner for 70 yards, TOUCHDOWN.", "td", True, yards=70), 7) \
        == ("pick_six", "A")
    assert hl(g, Play("2", "B.Powell punts 44 yards to BUF 10. K.Coleman for 90 yards, TOUCHDOWN.", "td", True), 7) \
        == ("return_td", "A")
    assert hl(g, Play("3", "J.Hurts pass deep right to A.Brown for 48 yards, TOUCHDOWN. J.Elliott extra point is GOOD.",
                      "td", True, yards=48), 0) == ("long_td", "A")
    assert hl(g, Play("4", "S.Barkley up the middle for 2 yards, TOUCHDOWN.", "td", True, yards=2), 0) == ("touchdown", "A")
    assert hl(g, Play("5", "P.Mahomes pass short right intended for T.Kelce INTERCEPTED by K.Hamilton at BAL 20.",
                      "turnover", yards=0)) == ("interception", "A")
    assert hl(g, Play("6", "(Shotgun) M.Stafford sacked at CAR 31 for -9 yards (D.Brown). FUMBLES (D.Brown), "
                           "RECOVERED by CAR-D.Wonnum at CAR 30.", "turnover", yards=-9, down=3)) == ("fumble_lost", "A")
    assert hl(g, Play("7", "J.Bates 46 yard field goal is BLOCKED (M.Hyde), Center-Z.Triner.", "blocked_field_goal")) \
        == ("blocked_kick", "A")
    assert hl(g, Play("8", "J.Goff sacked in end zone for -8 yards, SAFETY (M.Garrett).", "safety", True)) == ("safety", "A")


def test_football_downs_sacks_and_long_plays():
    g = game(League.NFL, 3, 500, 17, 14)
    # 4th & 2: a 3-yard run converts, a 1-yard run is a stop
    assert hl(g, Play("1", "J.Hurts up the middle to DAL 33 for 3 yards.", "rush", yards=3, down=4, distance=2)) \
        == ("fourth_down_conversion", "B")
    assert hl(g, Play("2", "J.Hurts up the middle to DAL 34 for 1 yard.", "rush", yards=1, down=4, distance=2)) \
        == ("fourth_down_stop", "B")
    assert hl(g, Play("3", "B.Purdy pass incomplete short left to G.Kittle.", "pass_incompletion", yards=0, down=4,
                      distance=5)) == ("fourth_down_stop", "B")
    # a punt on 4th down is nothing
    assert hl(g, Play("4", "B.Mann punts 45 yards to NE 20, fair catch.", "punt", yards=0, down=4, distance=8)) is None
    assert hl(g, Play("5", "(Shotgun) J.Burrow sacked at CIN 30 for -7 yards (T.Watt).", "sack", yards=-7, down=3,
                      distance=6)) == ("third_down_sack", "B")
    assert hl(g, Play("6", "J.Burrow sacked at CIN 30 for -7 yards (T.Watt).", "sack", yards=-7, down=1)) == ("sack", "C")
    assert hl(g, Play("7", "L.Jackson pass deep left to Z.Flowers to PIT 20 for 45 yards.", "pass_reception",
                      yards=45, down=2)) == ("big_play_40", "B")
    assert hl(g, Play("8", "D.Henry right end to PIT 40 for 24 yards.", "rush", yards=24, down=1)) == ("big_play_20", "C")
    assert hl(g, Play("9", "J.Tucker 56 yard field goal is GOOD, Center-N.Moore.", "fg", True, yards=56)) == ("long_fg", "B")
    assert hl(g, Play("10", "D.Henry left guard for 4 yards.", "rush", yards=4, down=1)) is None


def test_football_grades_set_a_floor_and_a_reason():
    early = game(League.NFL, 1, 700, 0, 0, wp=0.5)
    v = assess(early, Play("1", "J.Hurts up the middle for 3 yards.", "rush", yards=3, down=4, distance=2), 0, 0.5)
    assert v.grade == "B" and v.importance >= 60 and v.why == "4th-down conversion" and v.replay_s == 15
    plain = assess(early, Play("2", "J.Hurts up the middle for 3 yards.", "rush", yards=3, down=1, distance=10), 0, 0.5)
    assert plain.grade == "" and plain.importance < 50
    long_fg = assess(early, Play("3", "J.Tucker 58 yard field goal is GOOD.", "fg", True, yards=58), 0, None)
    assert long_fg.importance >= 60 and "58-yd" in long_fg.why       # a 58-yarder isn't a routine early FG
    short_fg = assess(early, Play("4", "J.Tucker 28 yard field goal is GOOD.", "fg", True, yards=28), 0, None)
    assert short_fg.importance <= 30


def test_espn_touchdown_text_naming_the_extra_point_is_still_a_touchdown():
    """ESPN's TD text ends with the extra point ("...TOUCHDOWN. H.Mevis extra point is GOOD"): it was judged 15."""
    d = json.loads((FIX / "espn_nfl_summary_401772894.json").read_text())
    ps = espn.flatten_plays(League.NFL, d)
    seen = {}
    for i, p in enumerate(ps):
        if p.get("scoringPlay") and "TOUCHDOWN" in (p.get("text") or ""):
            g = espn.parse_summary(League.NFL, d, upto=i)
            assert g.last_play.down is not None and g.last_play.period == g.period
            v = assess(g, g.last_play, None, None)
            seen[g.last_play.text[:40]] = (v.importance, v.why, v.grade)
    assert seen and all(imp >= 50 and grade == "A" for imp, _, grade in seen.values())
    assert any(why == "pick-six" for _, why, _ in seen.values())
    pat = game(League.NFL, 2, 300, 7, 0)
    assert judge(pat, Play("x", "H.Mevis extra point is GOOD.", "extra_point_good", True), 6, None)[0] < 50


def test_garbage_time_gets_no_grade_floor():
    blowout = game(League.NFL, 4, 300, 41, 10)
    v = assess(blowout, Play("1", "C.Rush pass short middle to J.Ferguson for 3 yards.", "rush", yards=3, down=4,
                             distance=2), 31, None)
    assert v.grade == "B" and v.importance < 50       # still named, never chased


# ---------- basketball ----------

def test_hoops_clutch_plays():
    crunch = game(League.NBA, 4, 95, 104, 102)
    three = Play("1", "Stephen Curry makes 28-foot three point jumper (Draymond Green assists)", "three", True,
                 clock_s=95, period=4, score_value=3)
    assert hl(crunch, three, -1) == ("clutch_three", "A")
    lead = Play("2", "Jayson Tatum makes 12-foot pullup jump shot", "pullup_jump_shot", True, clock_s=40, period=4)
    assert hl(game(League.NBA, 4, 40, 100, 99), lead, -1) == ("clutch_go_ahead", "A")
    assert hl(game(League.NBA, 4, 200, 90, 89), Play("3", "Jalen Brunson makes driving layup", "driving_layup_shot",
                                                      True, clock_s=200, period=4), -1) == ("late_lead_change", "B")
    andone = Play("4", "Giannis Antetokounmpo makes free throw 1 of 1", "free_throw_-_1_of_1", True, clock_s=150, period=4)
    assert hl(game(League.NBA, 4, 150, 98, 96), andone, 1) == ("and_one", "B")
    block = Play("5", "Victor Wembanyama blocks Anthony Edwards 's 3-foot driving layup", "driving_layup_shot",
                 clock_s=100, period=4)
    assert hl(game(League.NBA, 4, 100, 98, 96), block, 2) == ("clutch_block", "B")


def test_hoops_buzzer_dunks_and_ordinary_baskets():
    end_q1 = Play("1", "Luka Doncic makes 40-foot three point jumper", "three", True, clock_s=0.0, period=1, score_value=3)
    assert hl(game(League.NBA, 1, 0, 30, 25), end_q1, 2) == ("end_of_quarter_buzzer", "B")
    winner = Play("2", "Damian Lillard makes 37-foot three point jumper", "three", True, clock_s=0.4, period=4, score_value=3)
    assert hl(game(League.NBA, 4, 0, 120, 118), winner, -1) == ("buzzer_beater", "A")
    oop = Play("3", "Trayce Jackson-Davis makes 1-foot alley oop dunk (Ja'Kobe Walter assists)", "alley_oop_dunk_shot",
               True, clock_s=400, period=2)
    assert hl(game(League.NBA, 2, 400, 50, 46), oop, 2) == ("alley_oop", "B")
    dunk_close = Play("4", "Anthony Edwards makes 2-foot dunk", "dunk_shot", True, clock_s=500, period=3)
    assert hl(game(League.NBA, 3, 500, 70, 68), dunk_close, 0) == ("clutch_dunk", "B")
    dunk_blowout = Play("5", "Anthony Edwards makes 2-foot dunk", "dunk_shot", True, clock_s=500, period=3)
    assert hl(game(League.NBA, 3, 500, 90, 60), dunk_blowout, 28) == ("dunk", "C")
    layup = Play("6", "Jalen Brunson makes driving layup", "driving_layup_shot", True, clock_s=500, period=2)
    assert hl(game(League.NBA, 2, 500, 50, 40), layup, 8) is None
    # a C play is named but never big enough to chase
    v = assess(game(League.NBA, 3, 500, 90, 60), dunk_blowout, 28, None)
    assert v.grade == "C" and v.importance < 50


def test_college_hoops_uses_halves():
    # men's college: the 2nd half (period 2) is the final period
    g = game(League.NCAAM, 2, 70, 66, 64)
    g.tournament = True
    three = Play("1", "Caitlin Clark makes 30-foot three point jumper", "three", True, clock_s=70, period=2, score_value=3)
    assert hl(g, three, -1) == ("clutch_three", "A")
    first_half = Play("2", "makes 30-foot three point jumper", "three", True, clock_s=0.5, period=1, score_value=3)
    assert hl(game(League.NCAAM, 1, 0, 33, 30), first_half, 0) == ("end_of_quarter_buzzer", "B")


# ---------- hockey ----------

def test_hockey_goals_and_saves():
    p2 = game(League.NHL, 2, 600, 2, 1)
    assert hl(p2, Play("1", "Matvei Michkov Goal (10) Snap Shot, assists: Noah Cates (3)", "goal", True), 0) == ("goal", "A")
    assert hl(p2, Play("2", "Brayden Point Goal (12) Wrist Shot Short Handed", "goal", True), 0) == ("shorthanded_goal", "A")
    assert hl(p2, Play("3", "Auston Matthews Goal (20) Power Play, assists: Mitch Marner", "goal", True), 0) \
        == ("power_play_goal", "A")
    en = game(League.NHL, 3, 40, 4, 2)
    assert hl(en, Play("4", "Nikita Kucherov Goal (30) Wrist Shot Empty Net", "goal", True), 1) == ("empty_net_goal", "C")
    ot = game(League.NHL, 4, 120, 3, 2, ptype="OT")
    v = assess(ot, Play("5", "Connor McDavid Goal (40) Wrist Shot", "goal", True), 0, None)
    assert v.grade == "A" and v.importance >= 90 and v.replay_s == 30
    ps = game(League.NHL, 2, 300, 1, 1)
    assert hl(ps, Play("6", "Jack Hughes Penalty Shot saved by Igor Shesterkin", "shot"), 0) == ("penalty_shot", "A")
    late = game(League.NHL, 3, 90, 2, 1)
    assert hl(late, Play("7", "David Pastrnak Wrist Shot saved by Andrei Vasilevskiy", "shot"), 1) == ("big_save", "C")
    assert hl(p2, Play("8", "Lawson Crouse Fighting against Simon Benoit", "fighting"), 1) == ("fight", "C")


def test_rules_can_be_regraded_or_switched_off():
    p2 = game(League.NHL, 2, 600, 2, 1)
    fight = Play("1", "Lawson Crouse Fighting against Simon Benoit", "fighting")
    assert plays.classify(p2, fight, 1, Cfg({"highlights": {"regrade": {"fight": "off"}}})) is None
    h = plays.classify(p2, fight, 1, Cfg({"highlights": {"regrade": {"fight": "B"}}}))
    assert h.grade == "B"
    cfg = Cfg({"highlights": {"grades": {"A": {"floor": 85, "replay_scale": 1.2}}}})
    goal = plays.classify(p2, Play("2", "Goal (1) Wrist Shot", "goal", True), 0, cfg)
    assert plays.floor(goal, cfg) == 85 and plays.replay_s(goal, cfg) == 24


# ---------- baseball ----------

def test_baseball_homers_and_walk_offs():
    g = game(League.MLB, 3, None, 2, 0, half="top")
    assert hl(g, Play("1", "Judge homered to left (412 feet).", "play_result", True), 0) == ("home_run", "A")
    slam = game(League.MLB, 5, None, 1, 6, half="top")
    assert hl(slam, Play("2", "Ohtani homered to right (430 feet), Betts, Freeman and Smith scored.", "play_result",
                         True), -1) == ("grand_slam", "A")
    walk = game(League.MLB, 9, None, 5, 4, half="bottom")
    v = assess(walk, Play("3", "Soto singled to right, Lindor scored, Alonso scored.", "play_result", True), -1, None)
    assert v.key == "walk_off" and v.grade == "A" and v.importance >= 90 and v.replay_s == 35
    ahead = game(League.MLB, 8, None, 3, 4, half="top")
    assert hl(ahead, Play("4", "Seager homered to center (401 feet).", "play_result", True), 0) == ("go_ahead_hr", "A")


def test_baseball_pitching_highlights_need_runners_late():
    risp = game(League.MLB, 8, None, 3, 2, half="top", runners=(False, True, False), outs=2)
    k = Play("1", "Raleigh struck out swinging.", "play_result")
    assert hl(risp, k, 1) == ("risp_strikeout_late", "B")
    loaded = game(League.MLB, 7, None, 3, 2, half="top", runners=(True, True, True), outs=2)
    assert hl(loaded, k, 1) == ("bases_loaded_k", "B")
    empty = game(League.MLB, 8, None, 3, 2, half="top", runners=(False, False, False), outs=1)
    assert hl(empty, k, 1) == ("strikeout_late", "C")
    early = game(League.MLB, 2, None, 3, 2, half="top", runners=(False, True, False), outs=2)
    assert hl(early, k, 1) is None
    dp = game(League.MLB, 9, None, 3, 2, half="top", runners=(False, False, False), outs=3)
    assert hl(dp, Play("2", "Bichette grounded into double play, shortstop to second to first.", "play_result"), 1) \
        == ("double_play_late", "B")


# ---------- soccer ----------

def test_soccer_goals_cards_and_var():
    g = game(League.SOCCER, 1, None, 1, 0, minute=23)
    goal = Play("1", "23' Bukayo Saka goal (assist Martin Odegaard) — ARS", "goal", True, detail="goal", team="ARS")
    assert hl(g, goal, 0) == ("goal", "A")
    pen = Play("2", "51' Mohamed Salah penalty goal — LIV", "goal", True, detail="penalty_goal")
    assert hl(game(League.SOCCER, 2, None, 1, 1, minute=51), pen, 1) == ("penalty_goal", "A")
    saved = Play("3", "60' Cole Palmer penalty missed — CHE", "penalty_missed", detail="penalty_missed")
    assert hl(game(League.SOCCER, 2, None, 0, 0, minute=60), saved, 0) == ("penalty_saved", "A")
    red = Play("4", "70' Casemiro red card — MUN", "red_card", detail="red_card")
    assert hl(game(League.SOCCER, 2, None, 0, 0, minute=70), red, 0) == ("red_card", "A")
    var = Play("5", "VAR Decision: Goal disallowed — offside", "var")
    assert hl(game(League.SOCCER, 2, None, 0, 0, minute=75), var, 0) == ("var_review", "B")
    yellow = Play("6", "30' Rodri yellow card — MCI", "yellow_card", detail="yellow_card")
    assert hl(g, yellow, 0) is None
    late = game(League.SOCCER, 2, None, 2, 1, minute=89)
    v = assess(late, Play("7", "89' Erling Haaland goal — MCI", "goal", True, detail="goal", team="HOM"), 0, None)
    assert v.key == "late_goal" and v.why.startswith("go-ahead") and v.importance >= 90


# ---------- golf ----------

def _golf(board, rnd=4, ptype=None):
    g = GameState(League.GOLF, "pga", Team("PGA"), Team(""), phase=Phase.LIVE, period=rnd, period_type=ptype)
    g.leaderboard = board
    return g


def test_golf_eagles_and_sunday_back_nine():
    board = [{"id": "1", "short": "S. Scheffler", "to_par": -15, "thru": 13, "pos": "1"},
             {"id": "2", "short": "R. McIlroy", "to_par": -14, "thru": 12, "pos": "2"},
             {"id": "3", "short": "X. Schauffele", "to_par": -9, "thru": 14, "pos": "T3"}]
    g = _golf(board)
    assert hl(g, Play("a", "S. Scheffler birdie on 13 → -15, 1", "birdie", True, athletes=["1"])) \
        == ("leader_birdie_back_nine", "B")
    assert hl(g, Play("b", "R. McIlroy bogey on 12 → -14, 2", "bogey", athletes=["2"])) == ("leader_bogey_back_nine", "B")
    assert hl(g, Play("c", "X. Schauffele eagle on 14 → -9", "eagle", True, athletes=["3"])) == ("eagle", "A")
    assert hl(g, Play("d", "X. Schauffele ace on 16", "ace", True, athletes=["3"])) == ("ace", "A")
    assert hl(g, Play("e", "X. Schauffele birdie on 14 → -9", "birdie", True, athletes=["3"])) is None
    po = _golf(board, ptype="playoff")
    assert hl(po, Play("f", "R. McIlroy birdie on 18", "birdie", True, athletes=["2"])) == ("playoff_birdie", "A")
    # golf plays are graded for the banner, never chased (they reach the feed after they've aired)
    assert assess(g, Play("g", "eagle", "eagle", True, athletes=["3"]), None, None).importance < 50


def test_catalog_lists_every_sport():
    cat = plays.catalog()
    assert {"nfl", "nba", "nhl", "mlb", "soccer", "golf"} <= set(cat)
    assert all(r["grade"] in "ABC" and r["replay_s"] > 0 for rules in cat.values() for r in rules)


def test_espn_logs_a_homer_twice_and_only_the_result_is_graded():
    g = game(League.MLB, 3, None, 2, 0, half="top")
    assert hl(g, Play("pitch", "Pitch 1 : Ball In Play", "hr", False), 0) is None
    assert hl(g, Play("result", "Judge homered to left (412 feet).", "play_result", True), 0) == ("home_run", "A")


def test_timeline_events_carry_the_grade_and_replay_length():
    from redzone.decider.screen import Timeline
    from redzone.models import Stoppage
    tl = Timeline(League.NFL, clock=lambda: 1000.0)
    g = game(League.NFL, 3, 500, 17, 14)
    g.stoppage = Stoppage.NONE
    g.recent_plays = [Play("a", "J.Hurts up the middle for 1 yard.", "rush", wallclock=900.0, yards=1, down=1, distance=10)]
    tl.observe(g)
    g.recent_plays = g.recent_plays + [Play("b", "J.Hurts up the middle to DAL 33 for 3 yards.", "rush",
                                            wallclock=995.0, yards=3, down=4, distance=2)]
    tl.observe(g)
    ev = [e for e in tl.events if e.pid == "b"][0]
    assert ev.big and ev.grade == "B" and ev.replay_s == 15 and ev.why == "4th-down conversion"
