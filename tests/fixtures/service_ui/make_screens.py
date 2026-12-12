"""Writes the SYNTHETIC screens in this folder: `python tests/fixtures/service_ui/make_screens.py`.

These are NOT dumps from the real apps. They're hand-made in the shape `uiautomator dump` produces (the same
node attributes, bounds and focus flags), using the words these apps are known to put on screen: "Who's
watching?", "LIVE" badges, "Watch Live" next to "Watch from Start", a Sports or Live tab. Real layouts differ
and change often; some tiles here carry their title only as content-desc (image-only artwork), which is how
many TV apps label tiles, so both ways are covered. Replace them with real dumps once a stick is at hand
(`adb shell uiautomator dump /sdcard/x.xml; adb pull /sdcard/x.xml`).
"""
from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import quoteattr

HERE = Path(__file__).parent
NOTE = ("SYNTHETIC: hand-made in the shape of uiautomator's dump for Pulse's tests; not captured from the real "
        "app. See make_screens.py.")


def _attrs(pkg, cls, rid="", text="", desc="", bounds=(0, 0, 0, 0), focusable=False, focused=False,
           clickable=False):
    l, t, r, b = bounds
    return (f'index="0" text={quoteattr(text)} resource-id={quoteattr(rid)} class="{cls}" package="{pkg}" '
            f'content-desc={quoteattr(desc)} checkable="false" checked="false" clickable="{str(clickable).lower()}" '
            f'enabled="true" focusable="{str(focusable).lower()}" focused="{str(focused).lower()}" '
            f'scrollable="false" long-clickable="false" password="false" selected="false" '
            f'bounds="[{l},{t}][{r},{b}]"')


class Screen:
    def __init__(self, pkg: str):
        self.pkg = pkg
        self.parts: list[str] = []

    def label(self, text, l, t, r, b):
        self.parts.append(f"<node {_attrs(self.pkg, 'android.widget.TextView', text=text, bounds=(l, t, r, b))} />")
        return self

    def card(self, rid, l, t, r, b, *texts, focused=False):
        """A focusable card with its words on TextViews inside it, stacked from the top."""
        kids = "".join(f"<node {_attrs(self.pkg, 'android.widget.TextView', text=x, bounds=(l + 10, t + 10 + 40 * i, r - 10, t + 45 + 40 * i))} />"
                       for i, x in enumerate(texts))
        self.parts.append(f"<node {_attrs(self.pkg, 'android.widget.FrameLayout', rid=rid, bounds=(l, t, r, b), focusable=True, focused=focused, clickable=True)}>{kids}</node>")
        return self

    def art(self, rid, l, t, r, b, desc, focused=False):
        """An image-only tile: its title is only in content-desc."""
        self.parts.append(f"<node {_attrs(self.pkg, 'android.widget.ImageView', rid=rid, desc=desc, bounds=(l, t, r, b), focusable=True, focused=focused, clickable=True)} />")
        return self

    def button(self, rid, l, t, r, b, text, focused=False):
        """A focusable button with its own text (no child views)."""
        self.parts.append(f"<node {_attrs(self.pkg, 'android.widget.Button', rid=rid, text=text, bounds=(l, t, r, b), focusable=True, focused=focused, clickable=True)} />")
        return self

    def focus(self, rid):
        """Put focus on the view with this resource-id (where the app's focus starts)."""
        for i, part in enumerate(self.parts):
            if part.startswith("<node") and f'resource-id="{rid}"' in part.split(">", 1)[0]:
                self.parts[i] = part.replace('focused="false"', 'focused="true"', 1)
                return self
        raise KeyError(rid)

    def xml(self) -> str:
        root = _attrs(self.pkg, "android.widget.FrameLayout", bounds=(0, 0, 1920, 1080))
        return ("<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
                f"<!-- {NOTE} -->"
                f'<hierarchy rotation="0"><node {root}>{"".join(self.parts)}</node></hierarchy>')


def top_nav(s: Screen, words, y=20, x=200, w=180, prefix="nav"):
    for i, word in enumerate(words):
        s.card(f"{prefix}_{word.lower().replace(' ', '_').replace('+', 'plus')}", x + i * (w + 20), y,
               x + i * (w + 20) + w, y + 60, word)
    return s


def profiles(pkg, title="Who's watching?", names=("Dom", "Kids", "Add Profile")):
    s = Screen(pkg).label(title, 660, 200, 1260, 280)
    for i, n in enumerate(names):
        s.card(f"profile_{i}", 460 + i * 360, 420, 760 + i * 360, 720, n, focused=(i == 0))
    return s


def row(s: Screen, title, y, tiles, prefix):
    """A titled row of 440x250 tiles; each tile is a tuple of words (a card) or a str (content-desc art)."""
    s.label(title, 60, y, 700, y + 40)
    for i, t in enumerate(tiles):
        l = 60 + i * 460
        if isinstance(t, str):
            s.art(f"{prefix}_{i}", l, y + 50, l + 440, y + 300, t)
        else:
            s.card(f"{prefix}_{i}", l, y + 50, l + 440, y + 300, *t)
    return s


def event_page(pkg, title, buttons, focus=0, extra=()):
    s = Screen(pkg).label(title, 120, 160, 1500, 220)
    for i, x in enumerate(extra):
        s.label(x, 120, 230 + 40 * i, 1500, 265 + 40 * i)
    for i, b in enumerate(buttons):
        s.button(f"btn_{i}", 120 + i * 480, 600, 560 + i * 480, 680, b, focused=(i == focus))
    return s


PEACOCK, PARAMOUNT, ESPN = "com.peacock.peacockfiretv", "com.cbs.ott", "com.espn.gtv"
NETFLIX, MAX, NFL, APPLE = "com.netflix.ninja", "com.wbd.stream", "com.gotv.nflgamecenter.us.lite", \
    "com.apple.atve.amazon.appletv"
FOXONE = "com.example.foxone"   # made up: Fox One's real package name isn't known (Pulse finds it by "foxone")


def screens() -> dict[str, Screen]:
    out: dict[str, Screen] = {}
    # Peacock: curly apostrophe on the picker; SNF tile is image-only; Premier League tile has words.
    out["peacock_profiles"] = profiles(PEACOCK, "Who’s Watching?")
    s = top_nav(Screen(PEACOCK), ["Home", "Sports", "Channels", "Movies", "TV Shows"])
    s.card("hero", 60, 110, 1860, 520, "The Office", "Stream now", focused=True)
    row(s, "Live Now", 540, ["LIVE, Sunday Night Football, Bills at Chiefs, NBC",
                             ("LIVE", "Premier League", "Arsenal v Chelsea"),
                             ("Tomorrow 3:00 PM", "Liverpool v Everton")], "tile")
    row(s, "Trending", 860, [("Movie 1",), ("Movie 2",), ("Movie 3",)], "movie")
    out["peacock_home"] = s
    out["peacock_event"] = event_page(PEACOCK, "Sunday Night Football: Bills at Chiefs",
                                      ["Watch from Start", "Watch Live", "Add to My Stuff"],
                                      extra=("LIVE", "NBC · NFL"))

    # Paramount+: Live Sports row; picking a live game asks "Watch Live" or "from Beginning".
    out["paramount_profiles"] = profiles(PARAMOUNT)
    s = top_nav(Screen(PARAMOUNT), ["Home", "Live TV", "Shows", "Movies", "Sports"])
    s.card("hero", 60, 110, 1860, 520, "Tulsa King", "New episode", focused=True)
    row(s, "Live Sports", 540, [("LIVE", "UEFA Champions League", "Real Madrid vs. Liverpool"),
                                ("LIVE", "NFL on CBS", "Bills @ Dolphins"),
                                ("8:15 PM", "NFL on CBS", "Jets @ Patriots")], "tile")
    out["paramount_home"] = s
    out["paramount_choice"] = event_page(PARAMOUNT, "Bills @ Dolphins",
                                         ["Watch from Beginning", "Watch Live"], extra=("This game is live",))
    s = top_nav(Screen(PARAMOUNT), ["Home", "Live TV", "Shows", "Movies", "Sports"])
    s.card("ch_0", 60, 140, 600, 300, "CBS Sports HQ", "LIVE", focused=True)
    s.card("ch_1", 60, 320, 600, 480, "CBS News 24/7", "LIVE")
    s.card("ch_2", 60, 500, 600, 660, "CBS", "LIVE", "The NFL Today")
    out["paramount_livetv"] = s

    # ESPN: a long Live row (focus walks right several tiles); the NHL tile names teams by abbreviation.
    s = top_nav(Screen(ESPN), ["Home", "Live", "Sports", "ESPN+", "Search"])
    row(s, "Live & Upcoming", 120, [("LIVE • ESPN", "College Basketball", "Duke vs. Kansas"),
                                    ("LIVE • ESPN2", "NBA", "Celtics vs. Knicks"),
                                    ("LIVE • ESPN+", "La Liga", "Barcelona vs. Sevilla"),
                                    ("LIVE • ESPN+", "NHL", "NYI @ NYR")], "tile")
    s.focus("tile_0")
    out["espn_home"] = s
    out["espn_choice"] = event_page(ESPN, "NYI @ NYR", ["Start from Beginning", "Watch Live"],
                                    extra=("ESPN+ · MSG feed",))

    # Netflix: profile picker, then a live event's page (Netflix's title for the game, teams after a colon).
    out["netflix_profiles"] = profiles(NETFLIX, "Who's watching?", ("Dom", "Guest", "Kids"))
    s = Screen(NETFLIX)
    for i, w in enumerate(("Search", "Home", "Shows", "Movies", "My Netflix")):
        s.art(f"rail_{i}", 0, 200 + i * 90, 90, 280 + i * 90, w)
    s.card("hero", 120, 60, 1860, 520, "NFL Christmas Gameday: Chiefs vs. Steelers", "LIVE", focused=True)
    row(s, "Live on Netflix", 560, [("LIVE", "NFL Christmas Gameday", "Chiefs vs. Steelers")], "tile")
    out["netflix_home"] = s
    out["netflix_event"] = event_page(NETFLIX, "NFL Christmas Gameday: Chiefs vs. Steelers",
                                      ["Watch Live", "Watch from the Beginning", "My List"], extra=("LIVE NOW",))

    # HBO Max: nothing live on Home; the Sports tab has it.
    out["max_profiles"] = profiles(MAX, "Who’s Watching?")
    s = top_nav(Screen(MAX), ["Home", "Series", "Movies", "Sports", "Kids"])
    s.card("hero", 60, 110, 1860, 520, "The Last of Us", "Watch Now", focused=True)
    row(s, "Continue Watching", 540, [("Episode 3",), ("Episode 4",)], "tile")
    out["max_home"] = s
    s = top_nav(Screen(MAX), ["Home", "Series", "Movies", "Sports", "Kids"])
    row(s, "Live Now", 120, [("LIVE", "NHL on TNT", "Rangers at Bruins"), ("Upcoming", "MLB on TBS")], "sp")
    s.focus("sp_1")
    out["max_sports"] = s
    out["max_event"] = event_page(MAX, "NHL on TNT: Rangers at Bruins", ["Watch from Start", "Watch Live"])

    # Fox One: logo-only art; the one LIVE "NFL on FOX" tile is the game (brand fallback).
    s = top_nav(Screen(FOXONE), ["Home", "Live", "Sports", "Shows"])
    s.card("hero", 60, 110, 1860, 520, "Fox One", "Live news, sports, entertainment", focused=True)
    row(s, "Live Now", 540, ["FOX, LIVE, NFL on FOX", "FOX NEWS CHANNEL, LIVE", "FS1, Big Noon Kickoff, Saturday"],
        "tile")
    out["foxone_home"] = s
    out["foxone_choice"] = event_page(FOXONE, "NFL on FOX", ["Start Over", "Watch Live"], extra=("LIVE",))

    # NFL+: live channels, not games (live games are phone-only on NFL+).
    s = top_nav(Screen(NFL), ["Home", "Live", "Shows", "Scores"])
    row(s, "Live", 120, [("NFL Network", "LIVE", "Good Morning Football"), ("NFL RedZone", "LIVE"),
                         ("NFL Films Presents",)], "ch")
    s.focus("ch_0")
    out["nflplus_live"] = s

    # Apple TV: the MLS tab lists the live match; its page says "Play Live" (and "Play from Beginning").
    s = top_nav(Screen(APPLE), ["Home", "Apple TV+", "MLS", "Store", "Search"])
    s.card("hero", 60, 110, 1860, 520, "Severance", "Watch Now", focused=True)
    out["appletv_home"] = s
    s = top_nav(Screen(APPLE), ["Home", "Apple TV+", "MLS", "Store", "Search"])
    row(s, "Live Now", 120, [("LIVE", "Inter Miami CF vs. LA Galaxy", "MLS"), ("7:30 PM", "Austin FC vs. St. Louis CITY SC")],
        "mls")
    s.focus("nav_mls")
    out["appletv_mls"] = s
    out["appletv_event"] = event_page(APPLE, "Inter Miami CF vs. LA Galaxy", ["Play from Beginning", "Play Live"])

    # Shared prompts
    out["still_watching"] = event_page(PEACOCK, "Are you still watching?", ["Continue Watching", "Exit"])
    return out


if __name__ == "__main__":
    for name, s in screens().items():
        (HERE / f"{name}.xml").write_text(s.xml())
    print(f"wrote {len(screens())} screens to {HERE}")
