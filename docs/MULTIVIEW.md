# Several games at once

Written 2026-12-12. Built, tested with fakes, and **not yet tried on a real TV**.

When two to four games you follow are close at the same time, Pulse can show them together on one TV and
run it like RedZone: the sound follows the hottest game, a lone scoring chance goes full screen and comes
back after, and crunch time goes back to one game. It's off until you turn it on: on the phone, Setup →
Everyday → **Show several games at once**, or `multiview: {enabled: true}` in `data/config.yaml`.

## Which way works best, and why

| Route | What it is | Can Pulse see it? | Sound | Labels | Verdict |
|---|---|---|---|---|---|
| **YouTube TV's Multiview** on the Fire TV stick (default) | YouTube TV plays up to 4 games in one player | Yes: it reads the stick's screen | Yes: the highlighted box is the one you hear, so Pulse moves the highlight with the D-pad | Yes: the Pulse app draws over the boxes | **Use this one** |
| **Samsung Multi View** (two HDMI inputs side by side) | The TV's own split screen | No: the TV gives no way to read its screen | No: picked in Multi View's own menu | Only inside each stick's half | A backup, blind |
| Pulse drawing its own split screen | — | — | — | — | Not possible: a Fire TV app can't draw another app's video |

YouTube TV's Multiview wins because the games come from one app in one player: they stay in sync, changing
the sound is a key press inside the app (no tune, no black, no loading), and Pulse can see where everything is.
It also counts as one YouTube TV stream. The Samsung route can only press keys and hope (see below).

## What the viewer sees

* **Several games close at once:** after the reason holds for 20 s, and at a safe moment in the game on screen
  (no play running, the same rule as a one-game cut), Pulse's cover goes up: a small grid (as many cells as
  boxes) and each game's score chips in team colors, no words. YouTube TV's panel, builder and boxes are all
  worked behind it, and it wipes away only once the boxes really show on screen. If YouTube TV won't build it,
  Pulse backs out of its menus and goes back to the game that was on, still under the cover.
* **Labels, not sentences:** each box gets a small label in its top-left corner: the score chips in team colors,
  the clock, and a short red **RED ZONE** (or PENALTY, 5-ON-3, CRUNCH TIME) tag. The box you hear has a gold edge
  and a small gold speaker. Labels go only on boxes read off the screen after a move lands; every move drops the
  old ones first, so a label never sits over the wrong box after a new lineup.
* **The sound follows the action:** it moves to a box that's clearly hotter (10 points on Pulse's 0–100) once
  the current box has had 15 s, and within 4 s to a box with a scoring chance when the one you hear has none.
* **One scoring chance:** that box goes full screen (Select) with a short RED ZONE card, at least 20 s. Once the
  drive ends, Pulse waits 12 s more (for the score and the replay), then goes back to the boxes (Back).
  A scoring chance in another box brings the boxes back at once, with that box's sound.
* **Two red zones at once** is the best case: both boxes stay up and you hear the hotter one.
* **Crunch time or the two-minute drill in a box:** one covered cut to that game: the cover goes up with its
  card, Back leaves Multiview, the game is tuned, and the cover lifts once it plays.
* **One owner of the TV:** while Multiview is up, the one-game Auto doesn't switch and doesn't replay (a replay
  it wanted goes back in the queue for later). An urgent moment or a score cut in one of the boxes moves the
  sound there; one in a game outside the boxes ends Multiview under that cut's own cover. Picking a game on the
  phone does the same. Multiview never starts while a cut, its heads-up or a replay is on, nor within 60 s of the
  last cut.
* **No side clips** while several games are up: a playing clip is stopped before going in, and the clip box
  checks `engine.multiview.clips_ok()` before starting one.
* **A game ends:** after 90 s in Multiview, Pulse builds a new lineup with the next game worth a box, or goes
  back to one game if there's none.
* **No flip-flopping:** at least 60 s on one game before Multiview, 90 s in Multiview before leaving (crunch time:
  15 s), and at most 6 Multiview changes in 5 minutes. If opening it fails, Pulse says why on the phone and waits
  10 minutes before trying again.
* Pausing Auto, locking a game, or picking a game yourself stops Multiview from making new moves.
* In practice mode (dry run) the phone shows what it would do; the TV isn't touched.

## How Pulse opens YouTube TV's Multiview

YouTube TV has no link that opens a chosen set of games, so Pulse gets there the way you would with the remote,
reading the stick's screen before each step (`redzone/tuners/yttv_multiview.py`):

1. Tune the first game with its normal channel link (the part that already works).
2. Press down to show the player's panel, find the **Multiview** / **Watch in multiview** button, move to it and
   press Select.
3. In the builder, find each other game's tile by its team names (the same matching the Prime navigator uses)
   and press Select on it.
4. Press **Watch**, and wait for the stick to report playing.
5. Read where the boxes are, so the labels sit on them. If the boxes can't be read, it uses YouTube's usual
   layouts (2 side by side; 3 = one big on the left, two stacked on the right; 4 = a 2×2 grid).

Moving the sound: the D-pad presses from one box to another are worked out from the boxes' positions, and
checked on screen when the highlight can be seen (one correction if it landed somewhere else). Full screen is
Select on the box; back is Back; leaving is Back (twice from full screen).

Reading the screen needs **Pulse TV 0.6** (its new `/ui` call reads the screen through the app's accessibility
service) or ADB debugging on the stick. Without either, Pulse doesn't try: pressing keys blind could land on
whatever YouTube TV promotes.

## The Samsung route (blind)

The S90C's Multi View puts two sources side by side, for example the Fire TV stick and a second stick. Pulse can
press the TV's remote keys over Wi-Fi, but Samsung documents no key for Multi View, Pulse can't see the screen,
and the side you hear is picked in Multi View's own menu. So:

* `scripts/multiview_test.py --samsung` presses the keys that might open it (`KEY_MULTI_VIEW`, then
  `KEY_PIP_ONOFF`) one at a time and asks you whether it opened. If one did, save it:
  `multiview: {route: samsung, samsung_keys: [KEY_MULTI_VIEW]}`.
* With two sticks set up, Pulse tunes the second stick to the second game, then presses the key. It can't change
  the sound or go full screen; it says so instead of guessing.
* If no key opens it, this route can't be used from the network on your TV.

## Trying it on the real TV

1. Install Pulse TV 0.6 on the stick (`cd android && ./gradlew assembleDebug`, then
   `scripts/doctor.py --agent-install <stick IP>`), and keep the accessibility service on (the setup screen on the
   TV shows it).
2. Run the field test with a live game on YouTube TV, and answer its questions:
   `.venv/bin/python scripts/multiview_test.py`. It writes `data/multiview_report.txt` and saves each screen it read
   as `data/mv_*.xml`. Send both back if anything says NOT FOUND or "no".
3. If the first press after the highlight fades only shows it, set `multiview.wake_key` to the key that only shows it.
4. Turn on **Show several games at once** and watch a busy Sunday window with dry run off. Check that:
   - the labels sit on the right boxes and name the right games (if they're swapped, the boxes' order isn't the
     order Pulse added them: send `data/mv_boxes.xml`);
   - the gold AUDIO tag is on the box you hear;
   - full screen and back happen at the right moments and never more than once or twice a drive;
   - crunch time goes back to one game cleanly, with no Multiview left behind.

## Settings (`multiview:` in the config)

| Setting | Default | Does |
|---|---|---|
| `enabled` | off | The phone's "Show several games at once" |
| `route` | auto | `youtubetv`, `samsung`, or auto (YouTube TV on a stick, else the Samsung if its keys are set) |
| `labels` | on | Labels on each box (Pulse TV 0.6) |
| `full_screen` | on | A lone scoring chance goes full screen |
| `max_games` | 4 | Boxes at most (2 to 4) |
| `min_score`, `close_at` | 45, 0.6 | What makes a game worth a box: close, or at least this exciting |
| `enter_confirm_s`, `exit_confirm_s` | 20, 30 | How long a reason must hold before going in or out |
| `min_single_s`, `min_multi_s`, `crunch_exit_s` | 60, 90, 15 | Minimum stays |
| `full_after_s`, `min_full_s`, `full_hold_s`, `full_min_other_s` | 8, 20, 12, 8 | Full screen timing |
| `audio_min_s`, `audio_margin`, `audio_threat_s` | 15, 10, 4 | When the sound moves |
| `rebuild_min_s` | 90 | A game ended: new lineup no sooner than this |
| `max_changes_5min` | 6 | Multiview changes per 5 minutes, at most |
| `fail_cooldown_s` | 600 | After a failed open |
| `safe_wait_s` | 25 | Going in or out waits this long at most for a safe moment (in: then it's called off, no back-off) |
| `settle_s`, `max_reads`, `wake_key` | 0.7, 12, "" | Screen reading and the highlight |
| `samsung_keys`, `samsung_close_keys` | [] | The Samsung route's keys, from the field test |

## Not verified yet

* All of it is tested only against made-up screens (`tests/fake_multiview.py`), not dumps of the real YouTube TV
  app. The button wording ("Multiview", "Watch in multiview", "Watch"), whether the builder lists the games by team
  name, and whether YouTube TV shows the boxes and their highlight to the screen reader at all are unknown.
* YouTube TV offers Multiview only for some games and channels, and on supported devices. If it isn't offered for a
  game, Pulse says "no Multiview button" and backs off for 10 minutes.
* The order of the boxes after Watch is assumed to be the order the games were added (first game top left), unless
  the boxes name their games.
* Whether a channel link sent while Multiview is open leaves it cleanly. Pulse presses Back first to be safe.
* While Multiview is on, the game you hear counts as "the game on screen" for replays. Plays in the other boxes
  (seen, without sound) can still be offered as catch-up replays afterwards.
* How YouTube TV's Back from the boxes behaves (which game plays after it) is assumed; leaving always tunes the
  next game under the cover, so it doesn't matter for what you see, only for how long the cover stays up.
* The grid card and the speaker mark need Pulse TV built from this branch; an older app shows a plain bumper
  with the score lines and the gold AUDIO tag.
