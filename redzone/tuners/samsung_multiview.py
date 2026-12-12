"""The Samsung TV's own Multi View as a second route: two pictures side by side, blind.

What the S90C can do: Multi View puts two sources side by side (for example the Fire TV stick on one HDMI and a
second stick, or the TV's own YouTube TV app, on the other). It's opened from the TV's own menus or the remote,
and it picks which side you hear in its own on-screen menu.

What Pulse can do from the network, honestly:
  * press remote keys over the TV's local remote (the same connection Pulse already uses to switch apps).
    Samsung documents no key or app for Multi View. Older remotes had KEY_PIP_ONOFF for picture-in-picture;
    some key lists name KEY_MULTI_VIEW. Whether the S90C answers either is unknown. So nothing is pressed
    until you test it (`scripts/multiview_test.py --samsung`) and save the keys that worked in
    `multiview.samsung_keys`.
  * NOT read the screen: Pulse can't see whether Multi View opened, which side is which, or where focus is.
  * NOT pick the side you hear: that's in Multi View's own menu, with no key or API Pulse knows of.
  * tune each side: with two sticks set up (two_stick in devices.json), each stick plays its own game the normal
    way, and the Pulse app on each stick can label its own picture.

So this route opens and closes Multi View (with the keys you saved), tunes the second stick to the second
game, and leaves the audio to you. YouTube TV's own Multiview on the stick (yttv_multiview.py) is better in
every way that matters, and is the default.
"""
from __future__ import annotations

import asyncio
import logging

log = logging.getLogger(__name__)

TRY_KEYS = ("KEY_MULTI_VIEW", "KEY_PIP_ONOFF")   # what the field test tries, one at a time


def samsung_ready(cfg) -> bool:
    return bool(cfg.get("multiview.samsung_keys", []) if cfg is not None else False)


def _remote(ctl):
    """Whatever sends the TV's keys: the Samsung TV itself when Pulse drives it as the TV, else the TV
    remote the two-stick mode uses to flip inputs."""
    st = ctl.main
    if getattr(st, "kind", "") == "samsung":
        return st.key
    tv = getattr(ctl, "tv", None)
    if tv is not None and hasattr(tv, "key"):
        async def press(*keys):
            for k in keys:
                await tv.key(k)
        return press
    return None


async def run(ctl, cfg, act, targets, games):
    """One Multiview step on the Samsung. Only open/rebuild/exit mean anything here; audio and full screen
    can't be done blind, so they're reported as not done (and the director carries on)."""
    keys = list(cfg.get("multiview.samsung_keys", []) or [])
    press = _remote(ctl)
    if press is None or not keys:
        return False, "the Samsung's Multi View keys aren't set up (run scripts/multiview_test.py --samsung)"
    if act.kind not in ("open", "rebuild"):
        return False, "the Samsung can't do that in Multi View from the network"
    hid = getattr(ctl, "hidden", None)
    if hid is not None and len(targets) >= 2 and targets[1]:
        res = await ctl._tune(hid, targets[1], None, games[1])
        if not res.ok:
            return False, f"the second stick couldn't tune {getattr(games[1], 'matchup', '')}: {res.error}"
    await press(*keys)
    await asyncio.sleep(1.0)
    ctl.on_target = ctl.on_game = None
    return True, "pressed Multi View (blind: Pulse can't see whether it opened)"


async def close(ctl, cfg):
    keys = list(cfg.get("multiview.samsung_close_keys", []) or cfg.get("multiview.samsung_keys", []) or [])
    press = _remote(ctl)
    if press is None or not keys:
        return False, "no Multi View keys"
    await press(*keys)
    return True, ""
