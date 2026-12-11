from redzone.models import GameState, League, Team
from redzone.sources import leagues


def _game():
    return GameState(game_id="g1", league=League.NHL, home=Team("BOS", "Bruins"), away=Team("NYR", "Rangers"))


def test_enrich_nhl_takes_a_bare_list_of_plays():
    sc = {"gameState": "LIVE", "homeTeam": {"score": 1}, "awayTeam": {"score": 0}, "clock": {"running": True}}
    out = leagues.enrich_nhl(_game(), sc, [{"typeDescKey": "goal", "situationCode": "1551"}])
    assert out.home.score == 1
    out = leagues.enrich_nhl(_game(), sc, {"plays": [{"typeDescKey": "faceoff"}]})
    assert out.home.score == 1
