"""When to be on a game live, sport by sport (scoring/moments.py), and the "why we're here" line."""
from conftest import nfl

from redzone.models import GameState, League, Phase, Play, Situation, Stoppage, Team
from redzone.scoring import moments
from redzone.scoring.engine import Personal, Scorer


def keys(g, c=None):
    return [m.key for m in moments.moments(g, c)]


def game(league, period, clock, home, away, **kw):
    sit = kw.pop("sit", None) or Situation()
    return GameState(league, kw.pop("gid", "g1"), Team(kw.pop("h", "HOM"), score=home), Team(kw.pop("a", "AWY"), score=away),
                     phase=Phase.LIVE, period=period, clock_s=clock, situation=sit, stoppage=kw.pop("stoppage", Stoppage.NONE),
                     **kw)


# ---------- football ----------

def test_football_moments():
    g = nfl("1", "KC", "BUF", 20, 24, q=4, clock=95, pos="KC", down=1, dist=4, ytg=4, gtg=True, wp=0.45)
    ks = keys(g)
    assert ks[0] == "goal_to_go" and {"two_minute_drill", "one_score_late", "coin_flip"} <= set(ks)
    assert moments.top(g).label == "goal-to-go"
    fourth = nfl("2", "KC", "BUF", 10, 10, q=3, clock=400, pos="KC", down=4, dist=1, ytg=38)
    assert keys(fourth) == ["fourth_down"] and moments.top(fourth).label == "4th & 1"
    rz = nfl("3", "KC", "BUF", 0, 0, q=1, clock=800, pos="KC", down=2, dist=7, ytg=15)
    assert keys(rz) == ["red_zone"]
    half = nfl("4", "KC", "BUF", 7, 3, q=2, clock=80, pos="BUF", down=1, dist=10, ytg=70)
    assert moments.top(half).label == "two-minute drill before the half"
    ot = nfl("5", "KC", "BUF", 27, 27, q=5, clock=500, pos="KC", down=1, dist=10, ytg=75)
    assert keys(ot)[0] == "overtime"
    dull = nfl("6", "KC", "BUF", 3, 0, q=1, clock=700, pos="KC", down=1, dist=10, ytg=70)
    assert keys(dull) == []
    final = nfl("7", "KC", "BUF", 20, 24, q=4, clock=0, pos="KC", down=1, dist=4, ytg=4, gtg=True)
    final.phase = Phase.POST
    assert keys(final) == []


# ---------- basketball ----------

def test_hoops_crunch_and_end_of_quarter():
    g = game(League.NBA, 4, 18, 101, 100)
    assert keys(g)[:2] == ["last_shot", "crunch_time"]
    g = game(League.NBA, 4, 200, 98, 94)
    assert keys(g) == ["crunch_time"]
    q1 = game(League.NBA, 1, 15, 30, 22)
    ms = moments.moments(q1)
    assert [m.key for m in ms] == ["end_of_quarter"] and ms[0].points == 6 and ms[0].label == "end of the quarter"
    assert moments.top(game(League.NBA, 2, 10, 50, 50)).label == "end of the half"
    # not during a timeout: nothing's about to happen
    assert keys(game(League.NBA, 1, 15, 30, 22, stoppage=Stoppage.TIMEOUT)) == []


def test_march_madness_final_minutes_and_upsets():
    g = game(League.NCAAM, 2, 50, 60, 58, h="DUKE", a="VER")
    g.tournament = True
    g.home.seed, g.away.seed = 2, 15
    ks = keys(g)
    assert "one_possession" in ks and "crunch_time" in ks
    dog = game(League.NCAAM, 2, 400, 55, 60, h="DUKE", a="VER")
    dog.home.seed, dog.away.seed = 2, 15
    assert "upset_watch" in keys(dog)
    assert moments.top(game(League.NCAAM, 1, 12, 30, 30)).label == "end of the half"


# ---------- hockey ----------

def test_hockey_moments(cfg):
    pulled = game(League.NHL, 3, 80, 2, 3, sit=Situation(empty_net="HOM", strength="6v5"))
    assert keys(pulled)[:2] == ["empty_net", "one_goal_late"]
    assert moments.top(pulled).label == "6-on-5, HOM goalie pulled"
    pp = game(League.NHL, 3, 500, 1, 1, sit=Situation(power_play="AWY", strength="4v5"))
    assert moments.top(pp).label == "AWY power play, one-goal game"
    five3 = game(League.NHL, 1, 500, 0, 0, sit=Situation(power_play="AWY", strength="3v5"))
    assert keys(five3) == ["five_on_three"]
    ot = game(League.NHL, 4, 200, 2, 2, period_type="OT")
    assert keys(ot)[0] == "overtime"
    so = game(League.NHL, 5, 0, 2, 2, period_type="SO")
    assert keys(so)[0] == "shootout"
    shot = game(League.NHL, 2, 300, 1, 1)
    shot.last_play = Play("p", "Penalty Shot awarded to Jack Hughes", "penalty")
    ms = moments.moments(shot, cfg)
    assert ms[0].key == "penalty_shot" and ms[0].points == 40 and ms[0].lock


def test_penalty_shot_locks_and_lifts_the_score(cfg, clock):
    quiet = game(League.NHL, 2, 300, 1, 1, gid="a")
    shot = game(League.NHL, 2, 300, 1, 1, gid="b")
    shot.last_play = Play("p", "Penalty Shot awarded to Jack Hughes", "penalty")
    sq, ss = Scorer(cfg, clock).score(quiet), Scorer(cfg, clock).score(shot)
    assert ss.moment >= sq.moment + 35 and ss.lock == "penalty shot" and ss.key_moment == "penalty shot"
    assert "penalty shot" in ss.reason


# ---------- baseball ----------

def test_baseball_moments(cfg):
    risp = game(League.MLB, 8, None, 3, 2, half="top", sit=Situation(outs=2, runners=(False, True, False)))
    ks = keys(risp, cfg)
    assert "risp_two_outs" in ks and "tying_run" in ks      # visitors down 1, runner on 2nd: tying run on base
    save = game(League.MLB, 9, None, 4, 2, half="top", sit=Situation(outs=0, runners=(False, False, False)))
    ks = keys(save, cfg)
    assert "save_situation" in ks
    assert moments.top(save).key != "walk_off_spot"
    walk = game(League.MLB, 9, None, 3, 4, half="bottom", sit=Situation(outs=1, runners=(True, False, False)))
    assert keys(walk)[0] == "walk_off_spot"
    loaded = game(League.MLB, 7, None, 2, 2, half="top", sit=Situation(outs=1, runners=(True, True, True)))
    assert "bases_loaded" in keys(loaded)
    over = game(League.MLB, 8, None, 3, 2, half="top", sit=Situation(outs=3, runners=(False, True, False)))
    assert keys(over) == []          # the half-inning is over
    blowout = game(League.MLB, 8, None, 9, 1, half="top", sit=Situation(outs=2, runners=(False, True, False)))
    assert "risp_two_outs" not in keys(blowout)


def test_baseball_moments_add_points(cfg, clock):
    base = game(League.MLB, 8, None, 3, 2, half="top", gid="a", sit=Situation(outs=1, runners=(False, False, False)))
    risp = game(League.MLB, 8, None, 3, 2, half="top", gid="b", sit=Situation(outs=2, runners=(False, True, False)))
    s0, s1 = Scorer(cfg, clock).score(base), Scorer(cfg, clock).score(risp)
    assert s1.moment > s0.moment and "RISP, 2 outs" in s1.reason


# ---------- soccer ----------

def test_soccer_moments(cfg, clock):
    var = game(League.SOCCER, 2, 900, 1, 1, stoppage=Stoppage.REVIEW, sit=Situation(minute=75))
    ms = moments.moments(var, cfg)
    assert ms[0].key == "var_review" and ms[0].points == 15
    late = game(League.SOCCER, 2, 0, 2, 1, sit=Situation(minute=92, added=5))
    assert keys(late)[:2] == ["stoppage_time", "one_goal_late"]
    pen = game(League.SOCCER, 2, 1200, 0, 0, sit=Situation(minute=70, penalty_for="AWY"))
    assert keys(pen)[0] == "penalty"
    shoot = game(League.SOCCER, 5, 0, 1, 1, period_type="SO", sit=Situation(minute=120))
    assert keys(shoot)[0] == "shootout"
    calm = game(League.SOCCER, 1, 1500, 0, 0, gid="calm", sit=Situation(minute=20))
    check = game(League.SOCCER, 1, 1500, 0, 0, gid="var", stoppage=Stoppage.NONE, sit=Situation(minute=20))
    check.last_play = Play("v", "VAR check: possible penalty", "var")
    assert Scorer(cfg, clock).score(check).moment >= Scorer(cfg, clock).score(calm).moment + 14


# ---------- golf ----------

def test_golf_sunday_back_nine():
    g = GameState(League.GOLF, "pga", Team("PGA"), Team(""), phase=Phase.LIVE, period=4)
    g.leaderboard = [{"id": "1", "short": "S. Scheffler", "to_par": -15, "thru": 16},
                     {"id": "2", "short": "R. McIlroy", "to_par": -14, "thru": 15}]
    assert keys(g) == ["closing_holes"]
    g.leaderboard[0]["thru"] = g.leaderboard[1]["thru"] = 11
    assert keys(g) == ["back_nine"]
    g.period_type = "playoff"
    assert keys(g) == ["playoff"]


# ---------- why we're here ----------

def test_why_here_puts_your_stake_first():
    assert moments.why_here("goal-to-go", star="Your Kelce TD leg · goal-to-go") == "Your Kelce TD leg · goal-to-go"
    assert moments.why_here("two-minute drill", bet="your bet: KC -3.5 · needs 2") == \
        "Your bet KC -3.5 · needs 2 · two-minute drill"
    assert moments.why_here("red zone", fantasy="your RB Chase in the red zone") == "Your RB Chase in the red zone"
    assert moments.why_here("crunch time", team="WSH") == "WSH · crunch time"
    assert moments.why_here("crunch time", reason="LAL up 2 (101-99) · 1:30 left in Q4") == "Crunch time · LAL up 2 (101-99)"
    assert moments.why_here("", reason="timeout — tied 7-7 · 5:00 left in Q2") == "Tied 7-7"
    assert len(moments.why_here("x" * 90)) <= 60


def test_scored_carries_key_moment_and_why(cfg, clock):
    g = nfl("1", "KC", "BUF", 20, 24, q=4, clock=95, pos="KC", down=1, dist=4, ytg=4, gtg=True, wp=0.45)
    s = Scorer(cfg, clock).score(g, Personal())
    assert s.key_moment == "goal-to-go" and s.why.startswith("Goal-to-go")
    me = Personal(stars={"1": (18.0, "Your Kelce TD leg · goal-to-go")})
    s2 = Scorer(cfg, clock).score(g, me)
    assert s2.why == "Your Kelce TD leg · goal-to-go"
    assert s2.personal >= 18 and s2.tags[0] == "Your Kelce TD leg · goal-to-go"
    mine = Scorer(cfg, clock).score(g, Personal(my_teams={League.NFL: {"KC"}}))
    assert mine.why == "KC · goal-to-go"


def test_soccer_commentary_spots_a_var_check(cfg):
    from redzone.sources import soccer
    g = game(League.SOCCER, 2, 1000, 1, 1, sit=Situation(minute=78))
    talk = [{"sequence": 1, "time": {"value": 4600}, "text": "Goal! Arsenal 1, Chelsea 1. Saka (Arsenal)."},
            {"sequence": 2, "time": {"value": 4660}, "text": "VAR Check: the referee is reviewing a possible penalty."}]
    assert soccer.var_check(g, talk) == "penalty"
    g.situation.var_check = "penalty"
    ms = moments.moments(g, cfg)
    assert ms[0].key == "var_review" and ms[0].label == "VAR check: penalty" and ms[0].lock
    done = talk + [{"sequence": 3, "time": {"value": 4700}, "text": "VAR Decision: No Penalty - Arsenal."}]
    assert soccer.var_check(g, done) is None
    stale = [{"sequence": 1, "time": {"value": 3000}, "text": "VAR check for offside."}]
    assert soccer.var_check(g, stale) is None
