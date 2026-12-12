"""Find a live game inside the Prime Video app on a Fire TV stick by reading the screen, no link needed.

Prime only takes a deep link to one game (a "gti"), and nobody pastes those. The screen reading itself is shared
by every app now and lives in screen_nav.py; this module keeps Prime's own pieces (its gti) and the names the
rest of Pulse already uses.
"""
from __future__ import annotations

import re

from redzone.tuners import screen_nav
from redzone.tuners.screen_nav import (ALIASES, BACK, BLACKOUT_WORDS, BRANDS, DIRS, LIVE_BUTTONS,  # noqa: F401
                                       NAV_TABS, NEVER, PLAY_BUTTONS, PROFILE_WORDS, SELECT, NavResult, UiNode,
                                       _helpers, can_navigate, find_button, find_game_tile, find_tab, focused,
                                       match_score, open_app, page_is_game, parse_ui, plan_keys, reader_for,
                                       screen_text, step_toward, subtree_text, team_terms, tile_of)


async def find_live(stick, pkg: str, game, **kw) -> NavResult:
    """Open Prime on this stick and start the game's live stream by reading the screen."""
    from redzone.tuners.services import SERVICES
    return await screen_nav.find_live(stick, pkg, game, svc=SERVICES["prime"], **kw)


_GTI = re.compile(r"amzn1\.dv\.gti\.[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


async def playing_gti(stick, pkg: str) -> str | None:
    """Best effort: the gti of what Prime is playing, if the stick lets it show (the player activity's
    intent or the media session's metadata). Unverified on a real stick: None is the expected answer."""
    r = await stick.shell(f"dumpsys activity activities | grep -A40 {pkg} | grep -o -m3 'amzn1.dv.gti.[0-9a-f-]*'; "
                          "dumpsys media_session | grep -o -m3 'amzn1.dv.gti.[0-9a-f-]*'", timeout=8)
    hits = _GTI.findall(getattr(r, "out", "") or "")
    return hits[0] if hits and len(set(hits)) == 1 else None
