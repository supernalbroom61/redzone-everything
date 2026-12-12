# Stick production: TV graphics over YouTube TV

On a Fire TV or Google TV stick running the Pulse app (`android/`, version 0.3 or later; the cover and score chips need 0.5), Pulse puts
broadcast-style graphics over the game, so switching games feels like a RedZone show rather than a remote
being pressed. Replays come from **the game's own live YouTube TV stream, rewound**. Pulse never opens the
YouTube app for a clip, so the TV never goes into split screen (Multi View).

A Samsung TV gets none of this, because Tizen won't let another device draw over the video. Samsung behaves
as it did before.

## What the viewer sees

| Moment | On screen | Where |
|---|---|---|
| Auto is about to switch (heads-up, `remote.heads_up_s`) | **UP NEXT** card: `WSH @ PHI`, "Press BACK to stay", and a red box counting down 5…4…3 | bottom right |
| The switch starts | **Cover + bumper**, up *before* the channel changes (the stick answers the brain only once the cover is opaque, about 250 ms). A solid Pulse-black cover hides the picture, so there's no black screen, loading spinner or "Who's watching". On it sits a full-width lower third: a red tag (`RED ZONE`, `CRUNCH TIME`, `BACK TO THE GAME`, `LIVE LOOK`, `REPLAY`…), the situation in big white type (`WSH 1st & Goal at PHI 4`), the clock in gold, and **score chips** in team colors (`WSH• 24 │ PHI 27`, a gold dot for who has the ball). The card slides in (300 ms) and the red tag wipes in just after it. The score strip steps aside while the cover is up | full screen + lower third |
| The new game plays | Pulse waits until the stick shows the *new* stream playing (not YouTube TV still playing the old channel: see below). Then the cover **wipes** off sideways with a red edge (320 ms). The card stays as the "next game" lower third for 3 s (`agent.bumper_s`), then slides out (250 ms) | |
| A replay (a play you missed) | The bumper reads `REPLAY · Daniels 35-yd TD to McLaurin · WSH @ PHI` while Pulse tunes the game and rewinds it. Once it's rewound, the bumper goes and a **● REPLAY** bug stays in the corner with the play and why it matters | top left |
| Back to live | The next cut's bumper takes the REPLAY bug down. If the replay runs out first, the bug times out on its own | |
| Always, if you turn it on (`agent.scorebug`, off by default) | **Score strip**: `WSH 24 · PHI 27`, `Q4 2:11`, `NEXT · KC @ BUF` | top right |
| Several games at once (`multiview.enabled`, Pulse TV 0.6) | A small label on each box of YouTube TV's Multiview: score chips, situation, clock, a RED ZONE tag, and a gold AUDIO tag on the box you hear. See [MULTIVIEW.md](MULTIVIEW.md) | each box's top left |
| Fantasy and other alerts | The plain banner, as before. It now sits at the top centre so the corners stay free | top centre |

Everything stays 5% in from each edge of the screen (TV-safe area) and is sized from the screen height, so it
looks the same at 720p, 1080p and 4K. The colours are Pulse red `#E10600`, gold `#FFC400` and near-black
`#0B0B0D`, set in bold condensed type, with the tags in bold italic capitals.

Settings live under `agent:` in the config. On the phone: Settings → Sharing the TV.

| Setting | Default | Does |
|---|---|---|
| `agent.overlay` | on | Master switch for everything drawn over the video |
| `agent.bumper` | on | Bumper on each switch |
| `agent.bumper_s` | 3.0 | How long the "next game" lower third stays once the game plays (0.5 to 5) |
| `agent.dim` | on | Covers the picture while the stream loads |
| `agent.replay_bug` | on | REPLAY bug during rewound replays |
| `agent.scorebug` | off | Score strip with what's up next |

None of this is drawn in dry run, because the channel doesn't actually change then.

## How it works (event flow)

```
engine.decide() ──► Decision(switch | replay)
   │  engine._show(): production.bumper(game, kind)  [+ production.replay(play) for a replay]
   ▼
tv.hold(): heads-up ── POST /overlay {kind:"headsup", seconds:5, capture_back:true, title, sub}
   ▼  (countdown ends, or Back/Stay cancels: plain "Staying on …" banner replaces the card)
control.submit(target, replay_back_s, show=…)
   ├─ POST /overlay {kind:"bumper", hold:true, hold_s:45, dim:true, seconds:3, title, line, meta, score,
   │                 away, home, away_score, home_score, away_color, home_color, poss}   (answers once covered)
   ├─ tune: VIEW intent to the RUNNING app (single top, never force-stopped); confirmed when the media
   │        session shows the NEW stream (tuners.landed: a gap, a new title, a state set after the link,
   │        or still playing 4 s later); "Who's watching" & co. are looked for from 2 s on, every 2.5 s
   ├─ replay? seek_back on the same stream (exact media-session seek, else rewind keys)
   ├─ POST /overlay {kind:"replay", seconds:<replay length>, title, line, meta, sub}   (replay)
   │   or POST /overlay {kind:"live"}                                                 (normal switch)
   ├─ log "switch to …: bumper up -> playing in 2.31s (reloaded)"; Outcome.switch_s; Controller.switch_stats()
   └─ failed tune: POST /overlay {kind:"clear", what:"bumper"}
engine._scorebug() every decide (only when changed, refreshed every 60 s):
     POST /overlay {kind:"scorebug", seconds:90, score, meta, sub}  /  {kind:"clear", what:"scorebug"}
```

* **Brain:** `redzone/production.py` writes the text. `Controller._show_cut`, `_cut_landed` and
  `_cut_failed` in `redzone/control.py` send it at the right moments. `AgentStick.graphic()` in
  `redzone/tuners/agent.py` posts it.
* With **two sticks**, graphics go to the stick that's about to be on screen, just before the TV input
  flips. The stick going to standby is cleared.
* If a newer command cancels a switch halfway through, its held bumper is cleared, so a bumper is never left
  up. A held bumper also gives up by itself after `hold_s`.
* **Old apps:** the stick lists what it can draw in `GET /info` (`"graphics": [...]`). The brain sends only
  those kinds. An app older than 0.3 lists none and keeps getting the plain banner, unchanged.
* **Stick side:** `Graphics.kt` holds the pure logic: it parses each request and works out what is on screen
  when (it is unit-tested). `TvGraphics.kt` draws it in one full-screen `TYPE_APPLICATION_OVERLAY` window.
  That window can't take focus or touches, so the remote still controls YouTube TV. It is also hidden from
  accessibility, and the screen reader skips it, so Pulse never mistakes its own `LIVE` tag for a
  "Watch live" button. The window is removed whenever nothing is showing.

## The clip box (highlights over the game)

Pulse TV apps that list `"clip"` in `GET /info` features play a highlight clip (mp4 or HLS, no DRM) in
Pulse's own box on top of the full-screen game. YouTube TV's video is never shrunk; the box sits over it.

* **Look:** a thin team-color frame, the video (16:9), and a slim strip under it: a team-color chip with the
  abbreviation, one short word (`TD`, `GOAL`, `HR`), the score, a small `HIGHLIGHT` / `REPLAY` tag, and a
  progress line. Few words: the picture tells the story (the spec's `sub` is accepted but not drawn).
* **Motion:** the box slides in from its nearest side edge over 350 ms (ease-out), or scales or fades
  (`enter`). While the clip loads it shows a team-color card with the abbreviation and the word, never a
  black box or spinner. The card fades to video only once the first frame is on screen. At the end the last
  frame holds 0.5 s and the box leaves (`exit`). A new clip while one plays loads behind it and crossfades.
* **Never in the way:** the box is the bottom layer of the graphics window, so the bumper cover and cards
  always draw above it. While it is in the top-right corner the score strip steps aside; while it is in the
  bottom-right corner the heads-up card moves to the bottom left. The window never takes focus, the player
  has no media session and never asks for audio focus, and sound is off unless `audio: true`.
* **Errors:** a 404, a decoder that won't start, or no first frame within 6 s: the box leaves quietly and
  `GET /clip` reports `state: "error"` with the reason in `err`.

```
POST /clip       {id, url, start_s, dur_s, title, sub, color, team, game, chip, box:{x,y,w,h}, audio, enter, exit}
POST /clip/stop  {id, exit}              (a no-op when that id isn't up; blank id = whatever is up)
GET  /clip       {id|null, state: idle|loading|playing|ended|error, pos_s, dur_s, err}
```

`box` is in fractions of the screen; the app keeps the box inside the TV-safe area and hugs the nearest
edges. Brain side: `AgentStick.clip(spec)`, `clip_stop(id, exit)`, `clip_state()`; check
`getattr(stick, "clips", False)` first (adb sticks and Samsung answer False / idle). The e2e fake TV
(`tests/pulse_tv_sim.py`) plays clips with the same states, and `PulseTV.clip_at(t)` says which clip showed
when. Code: `ClipBox.kt` (spec, layout, state; unit-tested in `ClipBoxTest.kt`) and `TvClip.kt`
(drawing and ExoPlayer). The field test (`firetv-test.bat`) plays two sample clips back to back and asks
about the slide, the crossfade and the remote. Unverified on a real TV: smoothness, decoding a clip while
YouTube TV decodes the game (two clips at once during a crossfade), and the type sizes.

## Testing on a real Fire TV

1. Build and install the 0.5 app: `cd android && ./gradlew assembleDebug`, then
   `.venv/bin/python scripts/doctor.py --agent-install <stick IP>` (or `adb install -r` the APK if the
   stick is already paired).
2. Make sure **Display over other apps** is on for the Pulse app. The setup screen on the TV shows ✅ next
   to *Draw over other apps*. If Fire OS has no screen for it, run
   `adb shell appops set com.redzone.agent SYSTEM_ALERT_WINDOW allow`.
3. Open YouTube TV on a live channel, then run
   `.venv/bin/python scripts/stick_graphics_demo.py` (or `… <stick IP> <token>`). It draws every graphic in
   turn without changing the channel. Check that:
   - each graphic slides in and out smoothly, with no stutter (watch the 4K sticks too);
   - nothing touches the edge of the screen, and nothing is cut off by overscan;
   - the TV never goes into split screen or Multi View, and the remote still pauses and plays YouTube TV
     while a graphic is up;
   - text fits: long play descriptions should end in "…" and not wrap.
4. Then do a real run. Turn dry run off with two live games on and watch a few switches:
   - the cover should come up before YouTube TV starts loading, hide the spinner completely, wipe away
     as the new game's picture starts, and the lower third should leave about 3 s later;
   - YouTube TV must change channel in place: no app restart, no "Who's watching";
   - the Pulse log shows `bumper up -> playing in …s` for every switch;
   - for a replay, tap Replay on a catch-up card on the phone (or wait for Auto to replay one at a break). You should see the REPLAY bumper, the
     same channel rewound, then the ● REPLAY bug, which goes away when Pulse cuts back to live;
   - during the heads-up, press Back on the remote. You should get "Staying on …" and the countdown card
     should go away.
5. Check `scripts/doctor.py` and the Pulse log if something doesn't show. A graphic the stick refuses is
   logged at debug level and never holds up a switch.

## Known limits and what's untested

* None of the drawing has been seen on a real TV yet. It is checked only by unit tests (the scheduling
  logic in `GraphicsTest.kt` and the brain's event flow in `tests/test_production.py`) and by building the
  APK. Animation smoothness, type sizes and overscan all need a look on a real Fire TV.
* Some Google TV builds limit or hide "Display over other apps" for sideloaded apps. If the toggle isn't
  there, grant it with the same `adb shell appops` command as above.
* The cover lifts when the stick's media session shows the new stream playing. How YouTube TV reports a
  channel change (a buffering gap, a new title, or nothing until 4 s pass) is untested on a real stick; the
  log line says which one it was (`reloaded`, `new title`, `new state`, `assumed`). If it's always
  `assumed`, every cut waits 4 s (`tuners.STALE_S`). If the stick reports *playing* before the first frame,
  you may see a flash of black after the wipe.
