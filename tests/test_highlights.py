"""Highlight clips for TVs that can't rewind: finding the clip, and playing it instead of a rewind."""
import asyncio
import time

from redzone.config import Config
from redzone.decider.decider import Missed
from redzone.engine import Engine
from redzone.highlights import Clip, HighlightFinder, match_score, names_in, parse_rss, parse_search
from redzone.models import GameState, League, Phase, Team
from redzone.store import Store
from tests.test_samsung import FakeSamsung


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


RSS = """<feed><entry><yt:videoId>AbCdEfGhIjK</yt:videoId><title>Jayden Daniels 35-yard TD to Terry McLaurin | Commanders vs. Eagles</title>
<published>2026-12-11T01:02:03+00:00</published></entry>
<entry><yt:videoId>ZyXwVuTsRqP</yt:videoId><title>Top 10 plays of Week 14</title><published>2026-12-10T01:02:03+00:00</published></entry></feed>"""


def test_parse_rss_reads_ids_titles_and_times():
    out = parse_rss(RSS)
    assert [v for v, _, _ in out] == ["AbCdEfGhIjK", "ZyXwVuTsRqP"]
    assert out[0][1].startswith("Jayden Daniels") and out[0][2] == 1796950923.0


def test_parse_search_reads_video_renderers():
    page = ('..."videoRenderer":{"videoId":"AbCdEfGhIjK","thumbnail":{},"title":{"runs":[{"text":"McLaurin TD \\u0026 more"}]}...'
            '"videoRenderer":{"videoId":"ZyXwVuTsRqP","title":{"runs":[{"text":"Other"}]}')
    assert parse_search(page) == [("AbCdEfGhIjK", "McLaurin TD & more"), ("ZyXwVuTsRqP", "Other")]


def test_match_needs_a_player_or_both_teams_and_abbrs_match_whole_words():
    players = names_in("Jayden Daniels pass to Terry McLaurin for 35 Yd TD")
    assert {"daniels", "mclaurin"} <= players
    assert match_score("Jayden Daniels 35-yard TD to Terry McLaurin", ["Commanders", "WSH"], players) >= 4
    assert match_score("Top 10 plays of the week", ["Commanders", "Eagles"], players) == 0
    assert match_score("Commanders vs. Eagles full highlights", ["Commanders", "Eagles"], set()) == 2
    # "NE" mustn't match inside "one" or "never"
    assert match_score("One play you never saw", ["NE", "Patriots"], set()) == 0


class FakeFinder(HighlightFinder):
    def __init__(self, feed):
        super().__init__(None)
        self.feed = feed
        self.calls = 0

    async def _feed(self, cid):
        self.calls += 1
        return self.feed

    async def _get(self, url):
        raise RuntimeError("offline")


def test_finder_picks_the_newer_matching_clip_and_remembers():
    async def go():
        f = FakeFinder(parse_rss(RSS))
        clip = await f.find("p1", "nfl", "Jayden Daniels pass to Terry McLaurin for 35 Yd TD", ["Commanders", "Eagles"],
                            1796950000.0)
        assert clip and clip.video_id == "AbCdEfGhIjK" and clip.target == "youtube:AbCdEfGhIjK"
        n = f.calls
        assert (await f.find("p1", "nfl", "x", [], 0)) is clip and f.calls == n
        # A play newer than every clip finds nothing, and the miss is remembered for a while.
        assert await f.find("p2", "nfl", "Jayden Daniels TD", ["Commanders"], time.time()) is None
        n = f.calls
        assert await f.find("p2", "nfl", "Jayden Daniels TD", ["Commanders"], time.time()) is None and f.calls == n
    run(go())


def test_youtube_dial_tries_origins_and_remembers_the_one_that_works():
    async def go():
        tv = FakeSamsung()
        tv.installed.add("111299001912")
        await tv.connect()
        await tv.identify()
        tried = []

        async def dial(name, body="", origin=None):
            tried.append((name, body, origin))
            return 201 if origin == "" else 403
        tv.dial = dial
        r = await tv.view("https://www.youtube.com/watch?v=AbCdEfGhIjK", "111299001912")
        assert r.ok and tried[-1] == ("YouTube", "v=AbCdEfGhIjK", "")
        assert tried[0][2] == "https://www.youtube.com"
        tried.clear()
        await tv.view("https://www.youtube.com/watch?v=ZyXwVuTsRqP", "111299001912")
        assert [o for _, _, o in tried] == [""]
    run(go())


def _engine(tmp_path, clip, youtube_app=True):
    cfg = Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")
    cfg.data["highlights"]["youtube_app"] = youtube_app
    e = Engine(cfg, Store(tmp_path / "rz.db"))
    g = GameState(league=League.NFL, game_id="g1", home=Team("PHI", "Philadelphia Eagles"),
                  away=Team("WSH", "Washington Commanders"), phase=Phase.LIVE)
    e.merger.games["g1"] = g
    seen = {}

    async def find(pid, league, label, teams, ts):
        seen.update(pid=pid, league=league, teams=teams)
        return clip
    e.highlights.find = find
    e.control.sticks = [FakeSamsung()]
    return e, seen


def test_a_samsung_plays_the_highlight_instead_of_rewinding(tmp_path):
    async def go():
        e, seen = _engine(tmp_path, Clip("AbCdEfGhIjK", "Daniels TD to McLaurin", time.time(), "rss"))
        sent = []
        e.control.submit = lambda target, back=None, done=None, **kw: sent.append((target, back))
        m = Missed("g1", "p1", "Jayden Daniels pass to Terry McLaurin", "td", time.time() - 60, 90)
        e.decider.replaying = m
        e._act_manual("g1", replay=m)
        await asyncio.sleep(0.01)
        assert sent == [("youtube:AbCdEfGhIjK", None)]
        assert seen["league"] == "nfl" and "Commanders" in seen["teams"] and "WSH" in seen["teams"]
        assert e.decider.replay_until > time.time() + 30
        e.snapshot()     # still builds with a clip on
    run(go())


def test_no_clip_means_no_switch_and_the_replay_is_dropped(tmp_path):
    async def go():
        e, _ = _engine(tmp_path, None)
        sent = []
        e.control.submit = lambda *a, **kw: sent.append(a)
        m = Missed("g1", "p1", "Jayden Daniels TD", "td", time.time() - 60, 90)
        e.decider.replaying = m
        e._act_manual("g1", replay=m)
        await asyncio.sleep(0.01)
        assert sent == [] and e.decider.replaying is None and m.replayed
    run(go())


def test_clip_found_ahead_of_the_break(tmp_path):
    """On a TV that can't rewind, a queued play's clip is looked up right away, so a break only
    ever plays clips that are ready, and plays them without a second lookup."""
    async def go():
        e, seen = _engine(tmp_path, Clip("AbCdEfGhIjK", "Daniels TD to McLaurin", time.time(), "rss"))
        m = Missed("g1", "p1", "Jayden Daniels pass to Terry McLaurin", "td", time.time() - 60, 90,
                   why="go-ahead TD, 0:40 left")
        e.decider.queue = [m]
        e._prefetch_clips()
        await asyncio.sleep(0.01)
        assert e.decider.clip_mode and "p1" in e.decider.clips_ready and seen["pid"] == "p1"
        seen.clear()
        sent = []
        e.control.submit = lambda target, back=None, done=None, **kw: sent.append(target)
        e.decider.queue.remove(m)      # the decider takes it off the queue as the replay starts
        e.decider.replaying = m
        e._prefetch_clips()            # ...and the engine's next pass must not forget its clip
        e._act_manual("g1", replay=m)
        await asyncio.sleep(0.01)
        assert sent == ["youtube:AbCdEfGhIjK"] and seen == {}       # used the clip it already found
        assert e.highlight_now["reason"] == "go-ahead TD, 0:40 left"
    run(go())


def test_clip_length_comes_from_search_or_the_watch_page():
    from redzone.highlights import parse_length_seconds, parse_lengths
    page = ('"videoRenderer":{"videoId":"AbCdEfGhIjK","title":{"runs":[{"text":"A"}]},'
            '"lengthText":{"accessibility":{},"simpleText":"1:02"}}'
            '"videoRenderer":{"videoId":"ZyXwVuTsRqP","title":{"runs":[{"text":"B"}]}}')
    assert parse_lengths(page) == {"AbCdEfGhIjK": 62.0}
    assert parse_length_seconds('..."lengthSeconds":"42",...') == 42.0 and parse_length_seconds("") == 0.0

    async def go():
        f = HighlightFinder()

        async def get(url):
            if "feeds" in url:
                return RSS
            assert "watch?v=AbCdEfGhIjK" in url
            return '{"videoDetails":{"videoId":"AbCdEfGhIjK","lengthSeconds":"28"}}'
        f._get = get
        clip = await f.find("p1", "nfl", "Jayden Daniels pass to Terry McLaurin", ["Commanders", "Eagles"],
                            1796950923.0 - 60)
        assert clip.video_id == "AbCdEfGhIjK" and clip.seconds == 28.0
    run(go())


def test_the_tv_leaves_a_short_clip_when_it_ends(tmp_path):
    """A 20-second clip shouldn't leave YouTube's end screen up for the rest of a fixed 35 s,
    and the decider budgets a break with each clip's real length."""
    async def go():
        clip = Clip("AbCdEfGhIjK", "Daniels TD to McLaurin", time.time(), "rss", seconds=20)
        e, _ = _engine(tmp_path, clip)
        e.control.submit = lambda *a, **kw: None
        m = Missed("g1", "p1", "Jayden Daniels pass to Terry McLaurin", "td", time.time() - 60, 90)
        e.decider.queue = [m]
        e._prefetch_clips()
        await asyncio.sleep(0.01)
        assert e.decider.clip_len["p1"] == 21.5      # the clip and a beat
        e.decider.queue.remove(m)
        e.decider.replaying = m
        e.decider.replay_until = time.time() + 60
        e._act_manual("g1", replay=m)
        await asyncio.sleep(0.01)
        tune = e.control.tune_cost("youtube") or 12.0
        assert e.decider.replay_until < time.time() + tune + 25
    run(go())


def test_by_default_the_samsung_never_opens_the_youtube_app(tmp_path):
    """YouTube's clips come late and the YouTube app over YouTube TV starts the Samsung's split screen."""
    async def go():
        e, seen = _engine(tmp_path, Clip("AbCdEfGhIjK", "Daniels TD", time.time(), "rss"), youtube_app=False)
        sent = []
        e.control.submit = lambda *a, **kw: sent.append(a)
        m = Missed("g1", "p1", "Jayden Daniels TD", "td", time.time() - 60, 90)
        e.decider.queue = [m]
        e._prefetch_clips()
        await asyncio.sleep(0.01)
        assert seen == {} and not e.decider.clips_ready          # no clip hunting at all
        e.decider.replaying = m
        e._act_manual("g1", replay=m)
        await asyncio.sleep(0.01)
        assert sent == [] and e.decider.replaying is None and m.replayed
    run(go())


def test_a_samsung_that_can_rewind_replays_on_the_games_own_stream(tmp_path):
    async def go():
        e, seen = _engine(tmp_path, None, youtube_app=False)
        tv = FakeSamsung(can_rewind=True, rewind_key="KEY_LEFT", rewind_step_s=10)
        e.control.sticks = [tv]
        assert e._rewinds()
        e._prefetch_clips()
        assert not e.decider.clip_mode
        await tv.seek_back(25, "KEYCODE_MEDIA_REWIND", 10)
        assert tv.sent == [("key", "KEY_LEFT")] * 3 + [("key", "KEY_PLAY")]   # rounded up, then Play (no pause)
    run(go())
