"""Following fantasy players across games: Sleeper rosters, play tagging, and the decider seeing those plays."""
import json
from pathlib import Path

from redzone import fantasy
from redzone.decider.screen import Delay, Timeline, catchable
from redzone.fantasy import sleeper
from redzone.models import GameState, League, Phase, Play, Team
from redzone.sources import espn

FIX = Path(__file__).parent / "fixtures"

PLAYERS_RAW = {
    "4035": {"full_name": "Davante Adams", "position": "WR", "team": "LAR", "espn_id": 16800},
    "6794": {"full_name": "Puka Nacua", "position": "WR", "team": "LAR", "espn_id": 4426515},
    "4984": {"full_name": "Terry McLaurin", "position": "WR", "team": "WAS", "espn_id": 3121422},
    "WAS": {"first_name": "Washington", "last_name": "Commanders", "position": "DEF", "team": "WAS"},
    "999": {"full_name": "Some Lineman", "position": "OL", "team": "LAR"},
}
ROSTERS = [{"roster_id": 1, "owner_id": "u1", "starters": ["4035", "4984"]},
           {"roster_id": 2, "owner_id": "u2", "starters": ["6794", "WAS"]}]
USERS = [{"user_id": "u1", "display_name": "me", "metadata": {"team_name": "Sunday Scaries"}},
         {"user_id": "u2", "display_name": "rival"}]
MATCHUPS = [{"roster_id": 1, "matchup_id": 3, "points": 101.26, "starters": ["4035", "4984"]},
            {"roster_id": 2, "matchup_id": 3, "points": 88, "starters": ["6794", "WAS"]}]


def _matchup():
    return sleeper.parse(ROSTERS, USERS, MATCHUPS, "u1", sleeper.trim_players(PLAYERS_RAW))


def _rams_td():
    d = json.loads((FIX / "espn_nfl_summary_401772894.json").read_text())
    plays = espn.flatten_plays(League.NFL, d)
    i = next(i for i, p in enumerate(plays) if "D.Adams" in (p.get("text") or "") and "TOUCHDOWN" in p["text"])
    return espn.parse_summary(League.NFL, d, upto=i)


def test_sleeper_parse_names_teams_and_espn_ids():
    m = _matchup()
    assert m.me == "Sunday Scaries" and m.opponent == "rival"
    assert m.my_points == 101.3 and m.opp_points == 88.0
    by = {s.name: s for s in m.starters}
    assert by["Terry McLaurin"].team == "WSH" and by["Terry McLaurin"].mine   # WAS -> WSH
    assert by["Davante Adams"].espn_id == "16800"
    assert by["Washington Commanders"].pos == "D/ST" and not by["Washington Commanders"].mine
    assert "Some Lineman" not in by


def test_plays_carry_who_made_them_without_tacklers():
    g = _rams_td()
    td = g.recent_plays[-1]
    assert td.kind == "td" and "16800" in td.athletes and "12483" in td.athletes   # Adams, Stafford
    tackled = next(p for p in g.recent_plays if "(T.Wallace)" in p.text)
    assert "4683815" not in tackled.athletes


def test_your_players_td_is_tagged_and_short_catch_is_not():
    g = _rams_td()
    labels = fantasy.tag_plays(_matchup(), g, min_yards=15)
    assert labels == ["your WR Adams: TD"]
    assert g.recent_plays[-1].follow == "your WR Adams: TD"
    assert not any(p.follow for p in g.recent_plays[:-1])   # Nacua's (opponent's) 10- and 7-yard catches
    assert fantasy.tag_plays(_matchup(), g) == []           # idempotent: already tagged


def test_opponent_modes():
    m = _matchup()
    g = GameState(League.NFL, "g", Team("CAR"), Team("LAR"), Phase.LIVE)
    g.recent_plays = [Play("1", "M.Stafford pass deep left to P.Nacua for 41 yards", "pass_reception",
                           athletes=["12483", "4426515"], yards=41)]
    assert fantasy.tag_plays(m, g, opponent_mode="td_only") == []
    assert fantasy.tag_plays(m, g, opponent_mode="all") == ["their WR Nacua: 41-yd catch"]


def test_name_fallback_when_no_ids():
    m = fantasy.Matchup(starters=[fantasy.Starter("Terry McLaurin", "WR", "WSH", True)])
    g = GameState(League.NFL, "g", Team("WSH"), Team("PHI"), Phase.LIVE)
    g.recent_plays = [Play("1", "J.Daniels pass deep right to T.McLaurin for 52 yards (D.Slay).", "pass_reception",
                           yards=52),
                      Play("2", "S.Barkley up the middle for 30 yards (T.McLaurin).", "rush", yards=30)]
    assert fantasy.tag_plays(m, g) == ["your WR McLaurin: 52-yd catch"]


def test_merge_combines_leagues():
    a, b = _matchup(), _matchup()
    b.starters.append(fantasy.Starter("Bo Nix", "QB", "DEN", True, "4426338"))
    m = fantasy.merge([fantasy.Matchup(error="Sleeper: boom"), a, b])
    assert not m.error and m.me == "Sunday Scaries"
    assert len(m.starters) == len(a.starters) + 1


def test_followed_play_is_catchable_like_a_big_play():
    """A followed 20-yard catch isn't a league 'big' play, but the decider can still chase it live."""
    now = [1000.0]
    tl = Timeline(League.NFL, clock=lambda: now[0])
    g = GameState(League.NFL, "g", Team("WSH"), Team("PHI"), Phase.LIVE, updated_at=990)
    g.recent_plays = [Play("0", "kickoff", "kickoff", wallclock=900)]
    tl.observe(g)
    now[0] = 1003.0
    p = Play("1", "J.Daniels pass to T.McLaurin for 22 yards", "pass_reception", wallclock=1000, yards=22,
             follow="your WR McLaurin: 22-yd catch")
    g.recent_plays = [p]
    g.updated_at = 1003
    tl.observe(g)
    e = tl.events[-1]
    assert not e.big and e.wanted and e.label.startswith("your WR McLaurin")
    assert catchable(tl, Delay(45.0, 5.0), 1004.0, tune_s=6) is e


# --- choosing who to follow -----------------------------------------------------------

def _two_leagues():
    a = _matchup()
    a.key, a.league = "sleeper:1", "Work league"
    b = fantasy.Matchup(me="Dynasty", starters=[fantasy.Starter("Bo Nix", "QB", "DEN", True, "4426338"),
                                                fantasy.Starter("Davante Adams", "WR", "LAR", True, "16800")],
                        key="espn:9", league="Dynasty")
    return [a, b]


def test_select_all_by_default():
    m = fantasy.select(_two_leagues())
    mine = {s.name for s in m.starters if s.mine}
    assert mine == {"Davante Adams", "Terry McLaurin", "Bo Nix"}
    assert not any(s.picked for s in m.starters)


def test_select_one_team():
    m = fantasy.select(_two_leagues(), teams=["espn:9"])
    assert m.me == "Dynasty" and {s.name for s in m.starters} == {"Bo Nix", "Davante Adams"}


def test_select_only_some_starters_keeps_opponents():
    m = fantasy.select(_two_leagues(), teams=["sleeper:1"], only=["16800"])
    assert [(s.name, s.picked) for s in m.starters if s.mine] == [("Davante Adams", True)]
    assert {s.name for s in m.starters if not s.mine} == {"Puka Nacua", "Washington Commanders"}


def test_picks_add_any_player_and_mark_existing():
    pmap = sleeper.trim_players({**PLAYERS_RAW,
                                 "7564": {"full_name": "Ja'Marr Chase", "position": "WR", "team": "CIN",
                                          "espn_id": 4362628}})
    picks = sleeper.resolve(pmap, ["7564", "4035", "nobody"])
    m = fantasy.select(_two_leagues(), teams=["sleeper:1"], picks=picks)
    by = {s.name: s for s in m.starters if s.mine}
    assert by["Ja'Marr Chase"].picked and by["Ja'Marr Chase"].team == "CIN"
    assert by["Davante Adams"].picked and not by["Terry McLaurin"].picked
    assert len([s for s in m.starters if s.name == "Davante Adams"]) == 1


def test_picks_without_any_league():
    pmap = sleeper.trim_players(PLAYERS_RAW)
    m = fantasy.select([], picks=sleeper.resolve(pmap, ["4984"]))
    assert [s.name for s in m.starters] == ["Terry McLaurin"] and not m.error
    assert fantasy.select([]) is None


def test_picked_player_on_field_boost():
    m = fantasy.select(_two_leagues(), only=["4426338"])   # just Bo Nix
    g = GameState(League.NFL, "g", Team("DEN"), Team("KC"), Phase.LIVE)
    g.situation.possession = "DEN"
    assert fantasy.picked_boost(m, g, 6) == (6, "Nix on the field")
    g.situation.possession = "KC"
    assert fantasy.picked_boost(m, g, 6) is None
    assert fantasy.picked_boost(fantasy.select(_two_leagues()), g, 6) is None   # nobody picked


def test_player_search():
    pmap = sleeper.trim_players({**PLAYERS_RAW,
                                 "1": {"full_name": "Chase Brown", "position": "RB", "team": "CIN"},
                                 "2": {"full_name": "Ja'Marr Chase", "position": "WR", "team": "CIN"},
                                 "3": {"full_name": "Free Agent Chase", "position": "WR", "team": None}})
    names = [p["name"] for p in sleeper.search(pmap, "chase")]
    assert names[:2] == ["Chase Brown", "Ja'Marr Chase"] and "Free Agent Chase" not in names
    assert sleeper.search(pmap, "c") == []
    assert sleeper.search(pmap, "  DAVANTE ")[0]["id"] == "4035"
