"""Smart highlights: each play's win chance, its importance, and what Pulse does with it."""
import json
from pathlib import Path

from redzone.models import League
from redzone.sources import espn

FIX = Path(__file__).parent / "fixtures"


def test_espn_sets_win_chance_per_play():
    d = json.loads((FIX / "espn_nfl_summary_401772894.json").read_text())
    plays = espn.flatten_plays(League.NFL, d)
    i = 40
    ids = [str(p.get("id")) for p in plays[i - 1:i + 1]]
    d["winprobability"] = [{"playId": ids[0], "homeWinPercentage": 0.40}, {"playId": ids[1], "homeWinPercentage": 0.71}]
    g = espn.parse_summary(League.NFL, d, upto=i)
    assert [p.wp for p in g.recent_plays[-2:]] == [0.40, 0.71]
    assert g.last_play.wp == 0.71
