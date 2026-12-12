import httpx
import pytest

from redzone.config import Config
from redzone.models import GameState, League, Phase, Situation, Stoppage, Team


LOCAL = {"127.0.0.1", "localhost", "::1", "testserver"}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Tests never reach the internet or the home network: a real request to anywhere but this computer fails
    the way an unreachable host does (an engine's background loops look up Prime / ESPN+ event links, the
    cloud tests start whole engines). Tests that talk to a pretend stick or app use httpx.MockTransport."""
    real_async, real_sync = httpx.AsyncHTTPTransport.handle_async_request, httpx.HTTPTransport.handle_request

    async def handle_async(self, req):
        if req.url.host not in LOCAL:
            raise httpx.ConnectError(f"tests don't use the network ({req.url.host})", request=req)
        return await real_async(self, req)

    def handle(self, req):
        if req.url.host not in LOCAL:
            raise httpx.ConnectError(f"tests don't use the network ({req.url.host})", request=req)
        return real_sync(self, req)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)


@pytest.fixture
def cfg(tmp_path):
    return Config(user_path=tmp_path / "config.yaml", history_dir=tmp_path / "hist")


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return FakeClock()


def nfl(gid="1", home="WSH", away="DAL", hs=0, as_=0, q=1, clock=900.0, pos=None, down=None,
        dist=None, ytg=None, gtg=False, wp=None, stoppage=Stoppage.NONE, **kw):
    return GameState(
        league=League.NFL, game_id=gid, home=Team(home, score=hs), away=Team(away, score=as_),
        phase=Phase.LIVE, period=q, clock_s=clock, stoppage=stoppage, home_win_prob=wp,
        situation=Situation(possession=pos, down=down, distance=dist, yards_to_goal=ytg, goal_to_go=gtg),
        **kw,
    )
