import pytest

from redzone.config import Config
from redzone.models import GameState, League, Phase, Situation, Stoppage, Team
from tests.netguard import NETWORK_ATTEMPTS, _current_test, _install_network_guard, _no_links

_SESSION_MP = pytest.MonkeyPatch()


def pytest_configure(config):
    _install_network_guard(_SESSION_MP)
    from redzone.engine import Engine
    _SESSION_MP.setattr(Engine, "_links_loop", _no_links)


def pytest_unconfigure(config):
    _SESSION_MP.undo()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    _current_test[0] = item.nodeid
    yield
    _current_test[0] = f"(after {item.nodeid})"


def pytest_sessionfinish(session, exitstatus):
    if NETWORK_ATTEMPTS:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if NETWORK_ATTEMPTS:
        terminalreporter.section("tests tried to use the network", red=True)
        for where, host, test in NETWORK_ATTEMPTS[:50]:
            terminalreporter.line(f"{where:7} {host}  during {test}")
        terminalreporter.line(f"{len(NETWORK_ATTEMPTS)} attempt(s) in all: the run counts as failed")


@pytest.fixture
def no_network():
    """Kept for tests that ask for it by name: the guard is on for the whole run anyway."""
    return NETWORK_ATTEMPTS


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
