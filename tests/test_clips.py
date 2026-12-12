"""Highlight clips from ESPN, the NHL and MLB, matched to the plays they show (redzone/clips.py).

ESPN NHL / NBA / MLB / NFL summaries are real recordings; the MLB content list and the Brightcove answers are
recorded-style samples built from the APIs' known shapes (their _note says so)."""
import asyncio
import copy
import json
from pathlib import Path

from fastapi.testclient import TestClient

from redzone import clips as cl
from redzone.clips import ClipBook, Video, brightcove_video, espn_videos, mlb_videos, pick_rendition
from redzone.config import Config
from redzone.engine import Engine
from redzone.models import League, Phase
from redzone.sources import espn
from redzone.store import Store
from redzone.web.server import build_app

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text())


class Cfg:
    def __init__(self, **over):
        self.over = {f"clips.{k}": v for k, v in over.items()}

    def get(self, key, default=None):
        return self.over.get(key, default)


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeFetcher:
    def __init__(self, answers):
        self.answers = answers      # url substring -> body
        self.calls = []

    async def get_json(self, url, headers=None, min_interval=0.0):
        self.calls.append((url, headers))
        for part, body in self.answers.items():
            if part in url:
                return body
        return None


def game(league, name, live=True):
    d = load(name)
    g = espn.parse_summary(league, d)
    if live:
        g.phase = Phase.LIVE
    return g, d


def feed_live(book, clock, g, d):
    """Replay a summary as it grew: each poll sees only the clips out by then."""
    vids = sorted(d["videos"], key=lambda v: v["originalPublishDate"])
    found = []
    for v in vids:
        clock.t = cl._ts(v["originalPublishDate"]) + 5
        step = dict(d, videos=[x for x in vids if cl._ts(x["originalPublishDate"]) <= clock.t])
        found += book.observe(g, step)
    return found


def espn_video(vid, head, published, mp4="https://espnmedia-cdn.akamaized.net/espn/media/x/{}.mp4", auth=False,
               cov="OnePlay"):
    src = {"href": mp4.format(vid), "HD": {"href": mp4.format(vid)},
           "HLS": {"href": f"https://cmp-espn.media.dssott.com/opp/hls/espn/x/{vid}/playlist.m3u8"}}
    if auth:
        src = {"HLS": {"shield": {"href": f"https://watch.auth.api.espn.com/video/auth/media/{vid}/asset"}}}
    return {"id": vid, "headline": head, "description": head, "originalPublishDate": published, "duration": 30,
            "tracking": {"coverageType": cov}, "links": {"source": src,
                                                         "mobile": {"href": "https://watch.auth.api.espn.com/x"}}}


# --- ESPN: the real NHL game (UTA @ PHI), every goal clip on its goal -----------------------------------

def test_nhl_goal_clips_land_on_their_goals():
    g, d = game(League.NHL, "espn_nhl_summary_401892626.json")
    clock = Clock()
    book = ClipBook(Cfg(max_age_s=10 ** 6), clock=clock)
    found = feed_live(book, clock, g, d)
    assert len(found) == 9
    by_name = {c.sub: c for c in found}
    assert set(by_name) == {"Michkov", "Simashev", "Konecny", "Cates", "Dvorak", "Bonk", "Sergachev", "Cooley",
                            "Knuble"}
    m = by_name["Michkov"]
    assert m.play_key == "401892626000003540" and m.title == "GOAL" and m.grade == "A"
    assert m.team == "PHI" and m.color.startswith("#") and m.players[0] == "Matvei Michkov"
    assert m.url.endswith(".mp4") and "auth" not in m.url and m.dur_s == 45
    assert "lights the lamp" in m.desc                          # the feed's words kept apart from the TV's
    assert by_name["Simashev"].team == "UTA"                     # "Dmitriy" in the clip, "Dmitri" in the play
    assert book.for_play("401892626000003540") is m
    assert book.latest(min_grade="A")[0].found_at >= book.latest(min_grade="A")[-1].found_at


# --- ESPN: the real NBA game: kinds of play keep clips apart ----------------------------------------------

def test_nba_dunk_block_three_and_recap():
    g, d = game(League.NBA, "espn_nba_summary_401909906.json")
    clock = Clock()
    book = ClipBook(Cfg(), clock=clock)
    found = feed_live(book, clock, g, d)
    kess = sorted((c for c in found if c.sub.startswith("Kessler")), key=lambda c: c.t_play)
    assert [c.title for c in kess] == ["DUNK", "BLOCK", "DUNK"]
    assert kess[0].play_key == "40190990672"           # the 2-ft dunk, not the block 3 minutes later
    assert kess[1].play_key == "40190990698"           # "big-time stuff" = Kessler's block
    assert kess[2].play_key == "401909906754"          # the late dunk, not the earlier alley-oop
    assert kess[2].grade == "B"
    three = next(c for c in found if c.sub.startswith("Mamukelashvili"))
    assert three.title == "3PT" and three.sub == "Mamukelashvili 28 ft" and three.grade == "C"
    assert next(c for c in found if c.sub == "Barnes").title == "AND-1"
    # the recap is kept apart, for halftime and the end
    assert [c.desc.split(".")[0] for c in book.recaps(g.game_id)] == ["Luka shines as Lakers down Raptors at home"]
    assert all(c.kind == "play" for c in book.latest(min_grade="C"))
    assert book.latest(min_grade="B") and all(c.grade in "AB" for c in book.latest(min_grade="B"))


def test_wrong_plays_are_rejected():
    g, d = game(League.NBA, "espn_nba_summary_401909906.json")
    book = ClipBook(Cfg(max_age_s=10 ** 9), clock=Clock(2e9))
    book.observe(g, dict(d, videos=[]))
    t_dunk = cl._ts("2026-11-02T02:22:31Z")
    url = "https://x.example/{}.mp4"
    # a three clip never lands on a dunk
    assert book.match(g, Video("a", "espn", url.format("a"), 10, "Walker Kessler drains the 3-pointer", t_dunk + 300,
                               kinds={"three"}))[0] is None
    # out before the play: some other play
    r, _ = book.match(g, Video("b", "espn", url.format("b"), 10, "Walker Kessler slams it home",
                               cl._ts("2026-11-02T02:20:00Z"), kinds={"dunk"}))
    assert r is None
    # a player not in this game
    assert book.match(g, Video("c", "espn", url.format("c"), 10, "Nikola Jokic throws it down", t_dunk + 300,
                               kinds={"dunk"}))[0] is None
    # far too late (past clips.max_lag_s) for the first dunk; nearest dunk that fits wins instead
    r, _ = book.match(g, Video("d", "espn", url.format("d"), 10, "Walker Kessler dunks", t_dunk + 300,
                               kinds={"dunk"}))
    assert r.key == "40190990672"


def test_nfl_td_clip_short_text():
    g, d = game(League.NFL, "espn_nfl_summary_401772894.json")
    clock = Clock(cl._ts("2025-11-30T20:27:30Z"))
    book = ClipBook(Cfg(), clock=clock)
    d = dict(d, videos=[
        espn_video(1, "Bryce Young finds Tetairoa McMillan for 43-yard TD", "2025-11-30T20:27:10Z"),
        espn_video(2, "Bryce Young finds Tetairoa McMillan for 43-yard TD", "2025-11-30T20:27:10Z",
                   mp4="https://espnmedia-cdn.akamaized.net/espn/media/y/{}.mp4"),          # a second copy
        espn_video(3, "Puka Nacua 60-yard touchdown", "2025-11-30T20:26:00Z"),             # no such play
        espn_video(4, "Matthew Stafford: we have to be better", "2025-11-30T20:27:00Z", cov="Interview"),
        espn_video(5, "Bryce Young TD pass (auth only)", "2025-11-30T20:27:12Z", auth=True),
    ])
    found = book.observe(g, d)
    assert len(found) == 1
    c = found[0]
    assert (c.title, c.sub, c.grade, c.team) == ("TD", "Young 43 yd", "A", "CAR")
    assert c.play_key == "4017728943113" and c.color == "#0085ca"
    assert c.players[:2] == ["Bryce Young", "Tetairoa McMillan"]


# --- renditions: never DRM, never above 1080p ----------------------------------------------------------------

def test_pick_rendition_skips_drm_and_4k():
    assert pick_rendition([{"url": "https://a/x_3840x2160_59_32000K.mp4"}, {"url": "https://a/x_1920x1080_59_16000K.mp4"},
                           {"url": "https://a/x_1280x720_59_4000K.mp4"}]) == "https://a/x_1920x1080_59_16000K.mp4"
    assert pick_rendition([{"url": "https://a/m.mpd"}, {"url": "https://a/p.m3u8", "drm": True}]) == ""
    assert pick_rendition([{"url": "https://watch.auth.api.espn.com/video/auth/x.mp4"},
                           {"url": "https://a/master.m3u8"}]) == "https://a/master.m3u8"
    assert pick_rendition([{"url": "http://a/x.mp4"}]) == ""               # https only
    url, dur, _ = brightcove_video(load("brightcove_playback_nhl_6407759344112_sample.json"))
    assert url.endswith("/1080.mp4") and round(dur, 1) == 44.5
    vids = espn_videos({"videos": [espn_video(9, "auth only", "2026-01-01T00:00:00Z", auth=True)]}, League.NBA, 0)
    assert vids == []


# --- MLB: content list, polled only while live and only for games you care about ---------------------------

def mlb_setup(**cfg):
    g, d = game(League.MLB, "espn_mlb_summary_401809303.json")
    sched = load("mlb_api_schedule_2025-11-01_broadcasts.json")
    content = load("mlb_api_game_content_813024_sample.json")
    f = FakeFetcher({"/schedule": sched, "/content": content})
    clock = Clock(cl._ts("2025-11-02T04:45:00Z"))
    book = ClipBook(Cfg(max_age_s=10 ** 6, **cfg), f, clock)
    return g, d, f, clock, book


def test_mlb_clips_and_duplicates():
    g, d, f, clock, book = mlb_setup()
    n = asyncio.run(book.refresh([g], {g.game_id: d}, {g.game_id}))
    assert n == 3                                         # Muncy, Smith, the recap
    muncy = book.for_play("4018093031402990057")
    assert muncy.title == "HR" and muncy.sub == "Muncy 373 ft" and muncy.team == "LAD"
    assert muncy.url.endswith("_1920x1080_59_16000K.mp4")  # the best at or below 1080p, not the 4K one
    assert muncy.id == "mlb-a1b2c3d4-muncy"                # the Statcast copy of the same homer is dropped
    assert book.for_play("4018093031602990057") is None   # Rojas: only DRM / 4K renditions
    smith = book.for_play("4018093032003990057")
    assert smith.sub == "Smith 366 ft" and smith.grade == "A"
    assert [r.kind for r in book.recaps()] == ["recap"]
    assert any("/schedule" in u for u, _ in f.calls) and any("/game/813024/content" in u for u, _ in f.calls)
    # the same list again: nothing new, nothing doubled
    assert asyncio.run(book.refresh([g], {g.game_id: d}, {g.game_id})) == 0
    assert len(book.latest(min_grade="C")) == 2


def test_mlb_not_polled_unless_live_and_cared_about():
    g, d, f, clock, book = mlb_setup()
    asyncio.run(book.refresh([g], {g.game_id: d}, set()))      # live, but not a game you care about
    assert f.calls == []
    g.phase = Phase.POST
    asyncio.run(book.refresh([g], {g.game_id: d}, {g.game_id}))
    assert f.calls == []
    g.phase = Phase.LIVE
    asyncio.run(book.refresh([g], {g.game_id: d}, {g.game_id}))
    assert f.calls
    off = mlb_setup(mlb=False)
    asyncio.run(off[4].refresh([off[0]], {off[0].game_id: off[1]}, {off[0].game_id}))
    assert off[2].calls == []


# --- NHL: Brightcove goal clips when ESPN has none yet ---------------------------------------------------------

def test_nhl_brightcove_after_wait():
    g, d = game(League.NHL, "espn_nhl_summary_401892626.json")
    d = dict(d, videos=[])
    f = FakeFetcher({"/v1/score/": load("nhl_api_score_2026-11-01.json"),
                     "config.json": load("brightcove_player_config_sample.json"),
                     "/videos/": load("brightcove_playback_nhl_6407759344112_sample.json")})
    clock = Clock(cl._ts("2026-11-01T21:36:00Z"))
    book = ClipBook(Cfg(max_age_s=10 ** 6), f, clock)
    asyncio.run(book.refresh([g], {g.game_id: d}, {g.game_id}))
    assert not any("brightcove" in u for u, _ in f.calls)       # ESPN gets a minute and a half first
    clock.t += 120
    asyncio.run(book.refresh([g], {g.game_id: dict(d)}, {g.game_id}))
    c = book.for_play("401892626000003540")                      # Michkov, by period 1 and 12:49
    assert c and c.source == "nhl" and c.url.endswith("/1080.mp4") and c.title == "GOAL" and c.sub == "Michkov"
    videos = [h for u, h in f.calls if "/videos/" in u]
    assert len(videos) <= 2 and videos[0] == {"Accept": "application/json;pk=BCpkSAMPLEpolicyKeyForTests"}


# --- the window, the engine and the phone ------------------------------------------------------------------------

def test_old_clips_drop_out():
    g, d = game(League.NHL, "espn_nhl_summary_401892626.json")
    clock = Clock()
    book = ClipBook(Cfg(), clock=clock)
    feed_live(book, clock, g, d)
    assert book.latest(min_grade="A")
    clock.t += 3 * 3600
    book.prune()
    assert book.latest(min_grade="A") == [] and book.for_play("401892626000003540") is None


def test_engine_shares_one_book_and_api_lists_clips(tmp_path):
    feed = Engine(Config(user_path=tmp_path / "f.yaml", history_dir=tmp_path / "fh"), Store(tmp_path / "f.db"),
                  mac=False)
    home = tmp_path / "v"
    home.mkdir()
    viewer = Engine(Config(user_path=home / "c.yaml", history_dir=home / "h"), Store(home / "rz.db"), feed=feed,
                    home=home, mac=False)
    assert viewer.clips is feed.clips
    g, d = game(League.NHL, "espn_nhl_summary_401892626.json")
    feed.clips._clock = Clock()
    feed_live(feed.clips, feed.clips._clock, g, copy.deepcopy(d))
    client = TestClient(build_app(feed))
    out = client.get("/api/clips", params={"min_grade": "A", "limit": 3}).json()
    assert len(out["clips"]) == 3 and out["clips"][0]["title"] == "GOAL"
    assert {"url", "sub", "players", "grade", "play_key"} <= set(out["clips"][0])
    assert client.get("/api/clips", params={"game_id": "nope"}).json() == {"clips": [], "recaps": []}
