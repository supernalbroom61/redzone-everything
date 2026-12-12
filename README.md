# RedZone Everything

Your own RedZone for every sport. A program on your Mac watches every live NFL, NBA, NHL and MLB
game through free data feeds, scores how exciting each one is right now (0–100, with a plain-English
reason), and switches your TV to the best moment — **never in the middle of a play** — prioritizing
your Washington teams, your bets and your fantasy players. Commercials get filled with catch-up
replays of the big plays you missed. Your phone is the remote and the dashboard.

- Dry-run by default: it shows what it **would** do until you turn TV control on.
- $0: free data sources and free tools only.
- Runs on your Mac; portable to a Raspberry Pi later (no Mac-only code in the core).

---

## Share it with friends: the Windows installer

`Pulse-Setup.exe` installs Pulse with its own Python for one Windows user: no Python to install, no ZIP,
no admin. It starts with Windows and opens a "connect your phone" page (`/connect`, with a QR code). GitHub
builds it on every push (`.github/workflows/windows-installer.yml` runs `installer/build.ps1`, which also
starts Pulse once as a smoke test): Actions → **Windows installer** → the latest run → **Artifacts** →
Pulse-Setup. Friends follow **[FRIENDS.md](FRIENDS.md)**. The installer isn't code-signed yet, so Windows
shows "Windows protected your PC" (More info → Run anyway).

**SmartThings test:** `smartthings-test.bat` checks whether Samsung SmartThings (over the internet, no PC at
home) can open YouTube TV, press remote buttons and land on a channel. It writes `data\smartthings-report.txt`.

## 0a. No stick: Windows PC + Samsung TV

No Mac and no Fire TV stick? A Windows PC can run RedZone and drive a Samsung smart TV's own YouTube TV and
Prime Video apps over your Wi-Fi. Follow **[WINDOWS_SAMSUNG.md](WINDOWS_SAMSUNG.md)**: run
`start-windows.bat` once, then `pulse-start-with-windows.bat` (runs Pulse hidden and at every startup;
`pulse-stop.bat` stops it). Everything else is on the phone: **Connect your TV** finds and pairs the TV, links
channels and runs a switch test (`redzone/tvsetup.py`, `/api/tv/*`). A Samsung can't rewind live TV, so missed
big plays come back as the league's **highlight clip** in the TV's YouTube app (`redzone/highlights.py`).

**How Pulse picks the big plays and fills a break.** You never pick highlights. Pulse judges every play
the way a fan would (`redzone/scoring/importance.py`): how far it swung the win chance, a lead change, a
go-ahead or tying score late in a close game, a game-winner or overtime goal, a long TD, a pick-six. Routine
plays (an extra point, a garbage-time score, an early field goal, an empty-net goal) don't make the list.
Each missed play keeps a few words on why ("go-ahead TD, 0:40 left"), which the phone shows under it.
How many replays a break gets depends on how long it is: a regular commercial gets the best one or two,
best first; halftime and other long breaks get them all, in the order they happened, like a recap. If the
game comes back early, no new clip starts. On the Samsung, Pulse starts looking for each missed play's
clip as soon as it's missed (and every minute after), so a break only plays clips that are ready.
No banners on the TV and no remote shortcuts; the phone does the heads-up and Stay. **Quick resume**
(`"resume": true`, turned on by the phone's "Try faster switching" test) keeps apps open behind each other,
so going back to a game takes seconds. **YouTube TV stays open behind Prime:** coming back to the same channel brings it to the front in seconds.
A different channel on a Samsung TV needs a fresh start of YouTube TV (the TV ignores a channel sent to the open
app, and YouTube's cast link doesn't work on the S90C); a Fire TV Stick changes channel in place. **Replays come from the game's own YouTube TV stream**:
switch to it and rewind with the remote key the same test finds (`can_rewind`, `rewind_key`, `rewind_step_s`).
The YouTube app's clips are off (`highlights.youtube_app`): they come late, and the app over YouTube TV starts
the Samsung's split screen. Coming back from a highlight clip is always a quick resume (YouTube TV
stays open behind the clip), checked on screen, with a fresh start if the TV doesn't show it. Each clip plays
for its own length and a beat, so YouTube's end screen never sits on the TV, and a break fits as many clips
as their real lengths allow. While your game is in its finish, a big play elsewhere pops up
as a small clip **on the phone** instead of moving the TV (Setup → *Big plays on this phone*). Plans for several screens: [docs/MULTI_SCREEN.md](docs/MULTI_SCREEN.md). **Several games at once on one TV** (YouTube TV's Multiview on the Fire TV stick, opt-in: Setup → *Show several games at once*): [docs/MULTIVIEW.md](docs/MULTIVIEW.md).
What counts as a highlight in each sport, when Pulse wants to be on a game live, and how the players in
your bets move it: [docs/HIGHLIGHTS_AND_MOMENTS.md](docs/HIGHLIGHTS_AND_MOMENTS.md).

**The phone app has 4 tabs** ([design](docs/superpowers/specs/2026-12-11-simple-phone-design.md)):
- **Watch**: the game on the TV, **Switch game** (put another game on the TV) and **Stay here**, what's up next and the big plays you missed.
  **Pulse follows** (top) opens the list of games Auto switches between (My stuff / Every game / Only games I pick).
  The **cast button** (top left) picks which TV Pulse drives (`POST /api/tv/use`, saved as `"use"` in
  `devices.json`). Pause, Remote, TV view, Pick which games, Show it more, Never show this game, Fix the channel and
  the votes are under **More controls**.
- **Scores**: fantasy, a short list of your bets, big plays, live games and your sports. *All games* opens the full list.
- **Bets**: every bet and parlay with its chance to cash, Scan a bet slip, and Type it in. **In games you bet on, switch the
  TV for** (`bets.follow`): *Plays that help my bet* (your side scores or takes the ball away; any score for an over, a
  takeaway for an under; your prop player's plays), *Every big play*, or *Neither* (`redzone/bets.py` `bet_play_labels`).
- **Setup**: a checklist (your TV, practice mode or for real, teams and players, **games Pulse follows**, **your fantasy
  team**, channels), the everyday
  switches and Sharing the TV. Everything else (leagues, how it picks, Sunday Ticket, health, Lab) is under **Advanced**.
**Your fantasy team** (Setup or Scores): pick **Sleeper** (username) or **ESPN** (league ID; a private league also needs
the `espn_s2` and `SWID` cookies, pasted on the phone and saved in `.env` on the PC by `POST /api/fantasy/espn-login`).
Older docs below still say "Settings": that is now Setup (often under Advanced).

## 0. First night checklist (stick arrives → games tonight)

**New here? Follow [FIRST_NIGHT.md](FIRST_NIGHT.md):** every step from a fresh Mac to the first game
night, with dry run first, a test of each TV feature, and what to write down. The short version:

**When the stick arrives (~20 minutes):**
1. Plug the Fire TV Stick 4K Plus into the TV, finish Amazon's setup, sign in to YouTube TV and Prime Video once.
2. On the stick: Settings → My Fire TV → About → click the name 7 times → back → Developer Options → ADB Debugging **ON**.
3. On the Mac: `.venv/bin/python scripts/doctor.py` → on the TV pick **Always allow** → run it again until it shows the stick's model, OS and apps.
4. Test a tune (dry run off for this one command only): `.venv/bin/python scripts/rz.py now` then `scripts/rz.py tune espn`.
5. Speed check: `.venv/bin/python scripts/rz.py bench`.
6. DRM check: `.venv/bin/python scripts/rz.py screencap` (black = expected; the app uses the stick's playback reports instead).

**Tonight (7:00 NBA/NHL, 8:15 MNF):**
1. Start it: `.venv/bin/python -m redzone`, open the phone page from the QR code.
2. Leave **Dry run on** for the first 15 minutes: watch what it *would* do and why.
3. Tap **"I just saw it"** right as plays end, 3–4 times per app (YouTube TV, Prime). That measures your real delay.
4. Turn TV control on (Settings → confirm). Tap 👍/👎 whenever it does something you like or hate.
5. Optional: `.venv/bin/python scripts/screen_lab.py` in a second window while you tap Game / Commercial / Loading in the Lab tab — this teaches the app what the stick's signals mean.
6. Everything is recorded (feed speed per source, every decision) for tomorrow's tuning.

## 1. Setup (Phase 0 — about 30 minutes, once)

1. **Mac tools and the code:** Python 3.12, git and `adb` (Homebrew from https://brew.sh first if you don't
   have it), then get the code and install what it needs:
   ```bash
   brew install python@3.12 git
   brew install --cask android-platform-tools
   git clone https://github.com/supernalbroom61/redzone-everything.git && cd redzone-everything
   python3.12 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
   Every command below runs from this folder. To update later: `git pull`, then restart it.
2. **Turn on ADB on each Fire TV stick** (with the TV remote):
   1. Settings → My Fire TV → About → click the device name **7 times** ("You are now a developer").
   2. Back → Developer Options → **ADB Debugging: ON**.
   3. Keep the TV on — the first connection shows "Allow USB debugging?" → choose **Always allow** → OK.
3. **Same Wi-Fi:** the Mac, both sticks and the TV must be on your home Wi-Fi. If a VPN is on, turn it off
   while using RedZone (Tailscale is usually fine).
4. **Run the setup checker** — it finds your sticks and TV, reads each stick's model and OS (Vega OS sticks
   can't be controlled, so you'd get single-stick mode), finds the app package names, and which HDMI port
   each stick is on:
   ```bash
   .venv/bin/python scripts/doctor.py
   ```
   If a stick isn't found, add it by IP (Settings → My Fire TV → About → Network on the stick):
   ```bash
   .venv/bin/python scripts/doctor.py --ip 192.168.1.42
   ```
5. **Check your YouTube TV channels**: many national channels link themselves (see "Channels that link
   themselves" below). For any that say **Needs link** (local ABC, CBS, FOX, NBC; NFL RedZone, TNT, TBS,
   NHL Network...), or that show the wrong channel: on your computer open tv.youtube.com → Live,
   hover a channel → right-click → Copy link → paste it in the phone page under Settings → Channels
   (or `scripts/rz.py link espn "<link>"`). Sunday Ticket games and Prime/ESPN+ events are found
   automatically each day.
5b. **Prime games with no link (Fire TV over adb):** Prime opens a game only from its own link (a "gti").
   Pulse looks those up online every 5 minutes (`redzone/sources/eventlinks.py`), but when it has none, a
   Fire TV stick connected over adb finds the game on screen instead (`redzone/tuners/prime_nav.py`): it opens
   Prime, picks your profile, reads the screen (`uiautomator dump`: each tile's text and position), finds the
   tile naming both teams ("Packers at Lions", "GB @ DET" with a LIVE badge, or the one LIVE "Thursday Night
   Football" tile), moves to it with the D-pad, presses select and then **Watch Live** (never "from
   beginning"), and counts it done only when the stick reports Prime playing. Not on the home screen: it opens
   the Sports / Live TV tab, then scrolls. A deep link that doesn't play falls back to the same search. If the
   stick reveals the game's link while it plays, Pulse saves it, so the next switch to that game opens it
   directly. **Only tested against hand-made screens so far** (tests/fixtures/prime_ui/); try it on your stick:
   ```bash
   .venv/bin/python scripts/rz.py prime-find Packers Lions nfl    # away team, home team: watch the TV
   .venv/bin/python scripts/rz.py uidump                          # if it can't find the game: save the screen
   ```
   Tiles that are pictures with no text, or a screen that never stops animating (uiautomator can't dump it),
   defeat it; it then says so and stays on Prime. The RedZone Agent app can't do this yet (it would need a
   "screen with positions" call); a Samsung TV can't at all (below).
   **Samsung TVs:** the TV gives other devices no way to read its screen, so Pulse can't see Prime's tiles,
   where focus is, or whether the game started. It can open Prime (and press OK once for the profile page),
   and open a game's own link where the TV takes one; with no link you pick the game on the phone's remote.
   Pressing keys blind (e.g. "down, OK" for the first tile) would land on whatever Prime promotes that night,
   so Pulse doesn't.
6. **Optional — fantasy (follow your players):** Settings → Fantasy.
   - **Sleeper:** just your username (and optionally one league ID; empty = all your NFL leagues). No login.
   - **ESPN:** your league ID. Private league: copy the `espn_s2` and `SWID` cookies from fantasy.espn.com
     into `.env` (see `.env.example`).
   See "Following your fantasy players" below for what it does.
6b. **Optional — the RedZone Agent app on the stick** (recommended once it's working with adb): replaces adb
   with a small Fire TV app, and adds an on-screen banner when your fantasy players make a play.
   `cd android && ./gradlew assembleDebug`, then `scripts/doctor.py --agent-install <stick-ip>`.
   No Android tools on the Mac? Use a ready-built `RedZone-Agent.apk` instead:
   `scripts/doctor.py --agent-install <stick-ip> --apk ~/Downloads/RedZone-Agent.apk`.
   Details and limits: `android/README.md`.
7. **Optional — two-stick mode:** needs both sticks on Fire OS and the TV's HDMI-CEC (Anynet+) on.
   If input switching over CEC doesn't work on your TV, add a SmartThings token to `.env`.

## 2. Running it

```bash
.venv/bin/python -m redzone
```
It prints your phone address (`http://<your-mac>.local:8777`) and a QR code. Open it on your iPhone.

Start automatically at login (and restart if it ever crashes):
```bash
scripts/install_service.sh          # install
scripts/install_service.sh remove   # uninstall
```
Logs: `data/redzone.log`.

**Keep the MacBook lid open** (or plugged into a display): closing the lid puts the Mac to sleep and
the TV stops switching. While games are live the app runs `caffeinate`, so the Mac won't idle-sleep; when
nothing is live it lets the Mac sleep normally.

## 3. Using the phone page

- **Now** (home) is only for running the TV, top to bottom:
  - **Your TV**: shown only when something needs you ("Connect your TV", "Your TV isn't answering", or the
    dry-run reminder);
  - **Mode** (Autopilot / Focus) with the **Auto** button, **TV view** and **Remote**;
  - **Auto**: three choices — **My stuff** (your fantasy players, teams and bets), **Every game**, or
    **Only games I pick** (starts with nothing on). Under **All at once**: all your bet slips, your fantasy
    teams (open one to pick single players on it) and your teams. Then today's games **by league** (tap a league to open or
    close its list, or Open/Close all leagues), with an "All" switch per league and an Auto switch and channel per game;
  - **"Just started: add to Auto?"** cards when a game with your team, players or bet goes live;
  - the game on your TV and why (a highlight clip shows its title), with Go back · Skip · Pause · More
    (Lock, Mute, Boost, 👍/👎, "I just saw it");
  - what's next, and the queue of missed big plays (tap ▶ to replay one);
  - a 🔥 flame on any game that is close and late (**Close late**) or down to the wire (**Down to the wire**: crunch time), on the game cards, Switch game and the Auto list, so you can spot one worth putting on;
  - a link to **Live**.
- **Live** — scores and everything to read: fantasy scoreboard and points, your bets, big plays, top
  players, Fantasy Premier League and your sports (pick teams, players, "Any live game", Deselect all).
- **TV view** — the TV button next to Mode (or open the page at `/#tv`) fills the screen with the game on,
  the score, your fantasy scores, big plays and a row of live games. It works with a TV remote, a keyboard
  or a tap: arrows move, OK/Enter watches the highlighted game or presses the button, Back/Escape leaves.
  Shortcuts: Space or Play/Pause pauses, N or Next skips, P or Previous goes back, F toggles full screen.
  Open it in a browser on the TV (Silk on Fire TV), on a PC, or on a phone held sideways.
  Default teams are empty (`teams.nfl` etc.), so pick your teams once.
- **Follow** — the same choices for every sport on one page: one search for any team or player, today's
  games, and everything you follow.
- **Focus** — *Autopilot* (best game anywhere), *Focus on a game* (stay on it during action; visit other
  games/replays only during its breaks, back before the next snap), *Focus + must-see* (also leave for
  something huge elsewhere).
- **"I just saw it"** — tap the instant a play ends on your TV. That measures your stream delay, which is
  how the app knows what your screen is showing. Do it 3–4 times on each app the first night.
- **👍/👎** — every vote is training data for the tuner.
- **Bets** — **Scan a bet slip**: paste the slip's text from iPhone Live Text (Photos → Live Text button →
  Select All → Copy), from any sportsbook app or a casino ticket. Spreads, moneylines, totals, props, ladder
  props ("50+ yards") and parlays (one bet per leg), with stake and to-win (`redzone/betslip.py`,
  `/api/bets/scan`, `/api/bets/slip`). A picture also works if the PC has the optional OCR package
  (`pip install rapidocr onnxruntime`). Or **Type it in** in ~20 seconds. Games where your bet is sweating get boosted. Each bet shows covering /
  behind / hit / missed and its **chance to cash** (score, clock and the pre-game line; ESPN's win probability
  for moneylines). Parlays stay together: legs hit, chance it all cashes, today's fair price; the last leg
  sweats extra and a dead parlay stops boosting. Props: Hit / Miss once final.
- **Fantasy outlook** (Live tab) — Sleeper/ESPN projections per starter: projected finals, **chance to win**,
  what you need and the players who'll swing it. A close matchup boosts those players' games
  (`score.personal.fantasy_swing`, default 6; `redzone/fantasy/outlook.py`).
- **Lab** (Settings → Lab) — backtest report cards, the auto-tuner, the Screen Lab buttons, and the log of recent switches.

## 4. How it decides (plain English)

1. **Score every game every second.** Score = how much the game matters (records, spread, rivalry,
   your teams, bets, fantasy) × how intense this moment is (field position, down & distance, time, score,
   power plays, leverage, runs, comebacks). Neutral games top out at 90; 90–100 is for games you care
   about. Blowouts and stoppages score low.
2. **Know what your screen shows.** Feeds report each play ~5–10 s after it happens; your stream shows it
   ~35–60 s after it happens. The app tracks that delay per channel, so it knows when a play is airing on
   *your* screen.
3. **Hard rules:** never cut while a play is on screen; never leave a locked moment (red-zone drive, power
   play, final two minutes of a close game) except for something much bigger; stay at least ~45 s; switch
   only for a clear margin; at most a few switches per 5 minutes; freeze if it starts flip-flopping.
4. **Commercials:** when your game goes to break, visit the best live moment elsewhere or play catch-up
   replays of big plays you missed, then come back just before your game resumes.
5. **Catch it live:** when a big play happens in another game, the app has a ~30 s head start before it
   airs — if it's safe to leave, it goes there so you see it live.

## 4b. Following your fantasy players

Every play-by-play line names who made the play. RedZone matches those names to your fantasy starters
(by ESPN athlete id, which both Sleeper and ESPN fantasy provide), across all your leagues:

- **Your starter makes a play** (a TD, a turnover, or a gain of `fantasy.follow.min_yards`+, default 15):
  the feed has it ~30 s before your stream shows it. If it's safe to leave what you're watching, RedZone
  switches over and you see the play **live**; if not, it's queued as a **catch-up replay** for the next break.
- **Your opponent's starters**: TDs only by default (`fantasy.follow.opponent`: `td_only` | `all` | `off`).
- **Red zone**: a game gets a boost while one of the matchup's starters has the ball inside the 20.
- With the agent app on the stick, a banner shows on the TV **after the play has aired** (no spoilers):
  "🏈 your WR Chase: 34-yd catch · CIN @ BAL". The phone's Fantasy card lists the latest ones.

**Choose who to follow** (Settings → Who to follow):
- **Fantasy teams:** in several leagues? Switch off the teams you don't want followed (default: all).
- **Your starters:** follow only some of them, e.g. just your QB and WR1 (default: all your starters).
- **Also follow any player:** search any NFL player and tap Follow, on your fantasy team or not.
  Works with no fantasy league at all.
- Players you choose (the last two) also pull the TV toward their game while their team has the ball
  (`score.personal.picked_on_field`, default 6), so it leans toward following them drive by drive.

All the usual rules still apply: never mid-play, never out of a locked moment for something small.

**Basketball and hockey fantasy** (Settings → Fantasy → Basketball and hockey): ESPN fantasy basketball
and hockey leagues by league ID (private leagues use the same ESPN cookies), and your Sleeper basketball
leagues from your Sleeper username (Sleeper has no hockey). They sit next to your football leagues in
Who to follow.
- A live NBA or NHL game gets `score.personal.fantasy_live_player` (3) for each of your starters in it,
  `fantasy_live_opponent` (1.5) for each of your opponent's, up to `fantasy_live_cap` (12). No red zone in
  these sports: every minute your players are on the floor or the ice is points.
- **Hockey:** your players' goals and assists are follow plays (caught live or replayed, with a 🏒
  banner). Your opponent's: goals only, as with football.
- **Basketball:** a made basket is too common to chase, so by default only clutch buckets count (last
  2:00 of the 4th or overtime, within 5). `fantasy.follow.nba_plays`: `clutch` | `threes` (also threes and
  dunks any time) | `off`.
- "Also follow any player" search is still NFL only.

## 4c. College sports and golf (teams and players you pick, not fantasy)

**College basketball** (men's, ESPN) is a sport of its own, built for the NCAA tournament:
- **Which games count** (Settings → March Madness & golf): `tournament` (NCAA tournament only),
  `ranked` (also any top-25 team, the default) or `all`. Tournament games and teams you follow always count.
- **Your bracket picks:** star college teams in Games → Teams (search by name; tournament teams are
  listed first). Their games get the your-team boost, plus `score.personal.pick_in_trouble` (10) while
  your pick is behind in the 2nd half.
- **Upset alert:** an underdog (3+ seed lines apart, or a 4+ point spread) ahead or within 4 in the 2nd half
  gets `score.ncaam.upset_alert` (22), more for bigger seed gaps. Late in the game it's flagged
  "upset brewing" so the TV gets there early. Every tournament game also gets win-or-go-home stakes.
- The excitement model is the NBA one with halves mapped onto quarters (the last 10:00 of the 2nd half
  plays like the 4th quarter). Garbage time, crunch time and the 30-second shot clock work the same way.
- CBS, TBS, TNT and truTV games go to those YouTube TV channels.
- **Women's college basketball** counts **NCAA tournament games only** (no regular season, whatever
  `ncaam.scope` says). Star women's bracket picks the same way (Teams → Women's NCAA). It uses the same
  upset alerts and pick-in-trouble boost on its four 10-minute quarters (the "second half" is Q3 on).
  Most of the women's tournament is on ESPN, ESPN2 and ABC.

**College football** (all of Division I, FBS and FCS, from ESPN) runs on the NFL model: downs, the red zone, the two-minute drill and
overtime all count the same way.
- **Which games count** (Settings → College football): `playoff` (the College Football Playoff and bowl
  games, plus the FCS playoffs), `ranked` (also any top-25 team) or `all` Division I games (the default).
  The Playoff, bowls, your teams and your players' teams always count.
- **Your teams:** star them in Games → Teams → College Football. They get the your-team boost.
- **Players you follow:** search this week's teams in Settings → College football, or open a team and
  tap Follow on its roster. Their touchdowns, big gains (`fantasy.follow.min_yards`) and turnovers are
  caught live or replayed, like your NFL fantasy players. Their game gets a boost while they have the ball,
  more in the red zone. Not fantasy: no league needed.
- **Upset alert:** an unranked team against a ranked one, ranks 10+ apart, or a 7+ point underdog, ahead
  or within a score late (`score.ncaaf.upset_alert`, 20). Playoff games get win-or-go-home stakes.
- SEC Network, ACC Network, Big Ten Network and The CW are YouTube TV channels to set up in Settings →
  Channels like the others. Games on ESPN+ or Peacock work as they do for other sports.

**Golf** (PGA Tour, ESPN) treats each tournament as one "game" with a leaderboard:
- **How exciting:** the round (the final round counts most, a playoff most of all), how tight the top
  of the board is, and the leaders reaching the back nine and closing holes on Sunday. The majors and
  THE PLAYERS get extra stakes.
- **Golfers you follow** (Settings → March Madness & golf, search this week's field): their tournament
  gets `score.personal.golfer` (6) while they're on the course and `golfer_contending` (20) when they're
  within 3 shots of the lead on the weekend. The board on the phone always shows them, starred.
- **Birdie banners:** a TV banner whenever a golfer you follow makes a birdie or better (`golf.announce`).
  Golf scores reach the feed after the shot has aired, so these are banners only: RedZone never switches
  to "catch" a golf shot or replays one.
- Golf goes to Golf Channel when the feed lists no TV (`golf.channel`). Set CBS/NBC by hand on weekend
  afternoons.

The college and golf feed formats (college football included) were written from ESPN's usual (undocumented) response shapes but **not yet checked
against a live tournament**: watch the first one before relying on it.

## 4d. Soccer and Fantasy Premier League

**Soccer** (ESPN) covers the Premier League, the Champions League and MLS (`soccer.competitions`; add
any ESPN league code such as `esp.1` or `uefa.europa`). Star clubs in Games → Teams → Soccer.
- **How exciting:** the minute (85'+ and stoppage time count most, then extra time and a shootout), how
  close it is, a team down to 10 men (`score.soccer.man_down`), and a goal just scored.
- **Penalties:** when the live commentary shows a penalty awarded and not yet taken, the match gets
  `score.soccer.penalty` (45), the TV goes there and locks until the kick is taken. That's the one soccer
  moment you can see coming, like a red-zone drive.
- Garbage time is a 3-goal lead in the last 20 minutes.

**Fantasy Premier League** (Settings → Fantasy Premier League): type your team ID (the number in your
FPL Points page's web address; nothing to log in to). Your squad for the gameweek loads, captain included:
- A live match with your players in it gets `score.personal.fpl_player` (4) each, your captain double,
  up to `fpl_cap` (16).
- Goals, assists and (optionally) cards by your players become fantasy follow plays: a TV banner
  ("your captain Salah: goal"), and RedZone catches or replays them like your NFL players' touchdowns.
- `fantasy.fpl.bench` also follows your bench. Search for any other Premier League player to follow too.
- FPL and ESPN share no player IDs, so players are matched by name and club (accents, nicknames like
  "Gabriel", and different club codes are handled). Tell me if one of yours is missed.

**Where it's on:** most US Premier League games are on Peacock or USA, the Champions League on
Paramount+ (some on CBS), and MLS on Apple TV. Games on USA, CBS, FOX or ESPN go to YouTube TV as usual.
For a game that's only on Peacock, Paramount+ or Apple TV, open the game on the phone → Channel and
paste the game's link from that app's website. The Fire TV app then opens it in that app. These links
are **experimental**: the apps don't publish deep links, so check one on your stick before a big match.

The soccer and FPL formats were written from the services' usual (undocumented) shapes and are **not yet
checked against a live matchday**.

## 4e. The cloud version (accounts and subscriptions)

`python -m redzone.cloud` runs the brain once for every subscriber instead of once on your Mac. People
sign up on the web page and link their Fire TV by typing the code it shows. They can pay through
Stripe with a monthly subscription or a season pass, and they control everything from the same phone
page. The TV app connects out to the server, so no port forwarding is needed at home. See
[deploy/cloud.md](deploy/cloud.md) for Docker, HTTPS, Stripe, and what to sort out before you charge
anyone (licensed data, the name).

## 4f. Channels that link themselves

Each YouTube TV channel opens at `tv.youtube.com/watch/<code>`. Pulse needs that code per channel, and
pasting links one by one is too much to ask, so it fills them in three ways. Your own pasted link
always wins over all of them.

1. **Built-in table** (`redzone/yttv_channels.json`): codes for 15 national channels (ESPN, ESPN2, ESPNU,
   ESPNews, FS1, FS2, NFL Network, NBA TV, Golf Channel, SEC Network, ACC Network, Big Ten Network, CBS
   Sports Network, truTV, USA). **None is verified.** Each was copied from public GitHub projects that list
   codes from their own accounts (source links are in the file), and kept only when two or more unrelated
   projects list the same code. Codes are not the same for every subscriber: some channels show up with
   several different codes across projects (ESPN with six), so a built-in code can be wrong for your
   account. Local stations differ by market and aren't in the table. TNT and TBS aren't either: the sources
   split evenly between two codes.
2. **Learned from playback**: when a YouTube TV channel starts playing on the TV (the stick confirms the video
   started), Pulse records that code as working (`ChannelMap.learn`). Other ways of noticing what's playing
   can call the same hook later.
3. **Shared table** (opt-out): Pulse installs share the codes that worked for them through the Pulse server.
   The brain fetches the merged table at startup and daily (cached in `data/yttv_shared.json`). A code is
   used only once **two or more different installs** report it; when installs disagree, most installs win,
   then the most recent report. **What is sent:** a random install id made on your machine (not your
   account, email, name or TV; it only lets the server count installs) and channel + code pairs that played
   on your TV. Only codes you pasted or Pulse learned are sent, never ones that came from the tables
   themselves (a wrong code can't vote for itself). Channels you added by name aren't sent. The server
   keeps a salted hash of the install id and no IP address. Settings in `data/config.yaml`:
   ```yaml
   channel_sharing:
     enabled: true     # false = nothing fetched or sent, and the cached table isn't used
     url: ""           # the Pulse server (empty = none: built-in table only)
     refresh_h: 24
   ```
   The cloud version's own subscribers share straight into the server's table.

On the phone, channels linked this way say **Linked automatically** with a **Wrong channel? Fix** button,
which is the same paste as linking by hand.

Not yet checked against real TVs: whether the built-in codes play the right channels for other accounts, and
the server's table with many installs. A "confirmed" tune means the video started, not that it was the right
channel.

## 5. Tuning the weights

Everything lives in `redzone/default_config.yaml`; your changes are saved to `data/config.yaml`
(validated, versioned, one-tap undo). Edit from the phone (Settings → Advanced) or the file.

Most useful knobs:

| Setting | What it does |
|---|---|
| `score.personal.my_team` | Washington boost (default 25) |
| `score.personal.bet_max` | how much a sweating bet adds (20) |
| `decider.switch_margin` | how much better another game must be to switch (10) |
| `decider.min_dwell_s` | minimum time on a game (45 s) |
| `decider.max_switches_per_5min` | busy-ness cap (4) |
| `decider.break_destination_min` | what's worth visiting during a commercial |
| `replay.*` | catch-up replays: window, clip length, rewind step |
| `replay.reel.commercial_max` | most replays in a regular commercial (2); halftime gets them all |
| `highlights.big_at` | how important (0-100) a play must be to count as big (50) |
| `highlights.clip_s` | how long a highlight clip plays when its length isn't known, on a TV that can't rewind (35) |
| `highlights.clip_max_s` | a longer clip (a whole recap) is cut here; shorter ones end when the clip does (60) |
| `delay.default.*` | starting stream delay per app before you calibrate |
| `fantasy.follow.min_yards` | how long a gain by your player must be to chase/replay it (15) |
| `replay.fantasy_bonus` | extra replay priority for your players' plays (15) |

**Test a change before it touches your TV** — replay real past games through the brain:
```bash
.venv/bin/python scripts/eval.py --slates          # NFL: 16 real 2025 Sundays
.venv/bin/python scripts/eval_sports.py nba        # NBA: every archived night
.venv/bin/python scripts/eval_sports.py nhl
.venv/bin/python scripts/backtest.py 20251214      # one slate, with a "would have switched" timeline
.venv/bin/python -m redzone.lab.optimize           # auto-tuner (search settings on past games)
```
Report cards grade: mid-play cuts (must be 0), commercial time, big plays seen (live or replay),
crunch-time plays seen live, your team's crunch time, switches per hour.

## 5b. Sharing the TV with Auto

Auto should never fight you for the remote. With the RedZone app on the stick (not adb):

- **It backs off when you use the TV.** Open another app (Netflix, YouTube…), go to the home screen, change
  the channel, or keep pressing buttons, and Auto pauses itself. The phone says "Paused: you're using the TV"
  with a Resume button. In Settings → Sharing the TV you choose how it comes back: when you tap Resume (or
  hold ▶❚❚), or by itself after 5 or 15 minutes back on a game (`remote.resume_after_min`).
  The screensaver and pop-ups don't count; neither does anything during the few seconds after Auto's own tune.
- **Remote shortcuts** (`remote.shortcuts`): hold ▶❚❚ for about a second to pause or resume Auto; hold ⏩ to
  skip the game. Short presses still pause or fast-forward the video.
- **Heads-up before each switch** (`remote.heads_up_s`, default 5 s): a banner on the TV says
  "Switching to KC @ DAL in 5s · press Back to stay". Press Back on the remote (the app keeps that press, so
  YouTube TV doesn't leave the player) or tap Stay on the phone, and it stays put for a minute. Off = 0.
- The TV view (`/#tv`) shows the same banner and a Stay button; A or ≡ on the focused game turns its
  Auto switch on or off.

After updating, reinstall the agent app on the stick (`scripts/doctor.py --agent-install`) and turn its
Accessibility service off and on once, so Fire OS grants it the remote's keys.

## 6. Safety rails

- Dry-run default; TV control needs a confirmed tap.
- LAN only: the server refuses anything not on your home network. Secrets live in `.env` (git-ignored).
- Kill switch: Pause (phone, TV view, or hold ▶❚❚ on the remote). Auto also pauses itself when you use the
  TV (section 5b). Safe mode kicks in after 3 errors in 5 minutes and holds still until you tap Resume.
- Every tune is confirmed by the stick's own playback report; a failed tune retries once, then reports.
- Config edits are validated against limits and versioned; a broken file falls back to defaults.
- Feeds: polite polling, caching, backoff on 403/429; a source that goes backwards gets benched.
- Two-stick mode flips the TV input only at a safe moment, and drops to single-stick if a flip fails.
- Nothing records, saves, or rebroadcasts stream video. Optional microphone calibration keeps only
  loudness numbers in memory.

## 7. Data sources (all free, unofficial — they can change without notice)

ESPN site API (scoreboards, play-by-play with timestamps, win probability), NBA liveData (S3 mirror),
NHL api-web (power plays, empty nets), MLB statsapi (leverage), ESPN Fastcast (push), Apple TV / ESPN
Watch event listings (Prime Video and ESPN+ event links), ESPN men's college basketball, PGA Tour golf and soccer, and the public Fantasy Premier League API. Real Sports is not used: it requires a login
and its terms forbid automated access.

## 8. Project layout

```
redzone/
  engine.py        the producer loop (poll → merge → score → decide → act → phone)
  scoring/engine.py   0–100 excitement + reasons
  decider/         switch brain (decider.py) and "what's on my screen" (screen.py)
  sources/         ESPN, league feeds, merge/race, event links, http
  tuners/          adb Stick + per-app tuners (YouTube TV, Prime Video, ESPN); prime_nav finds a game in Prime on screen
  control.py       single-stick and two-stick hot standby
  tv.py            Samsung input + volume
  channels.py      which channel/app each game is on (your market, Sunday Ticket, overrides)
  yttv_channels.json  built-in YouTube TV channel codes (unverified, with sources)
  sharing.py       fetches/reports the shared channel-code table (opt-out)
  bets.py          bet sweat boosts
  betslip.py       reads a bet slip's text (Live Text paste, casino ticket, optional OCR)
  highlights.py    finds a missed play's clip on the league's YouTube channel (for TVs that can't rewind)
  tvsetup.py       find and pair a Samsung TV from the phone
  sources/golf.py  PGA Tour leaderboard -> one "game" per tournament; birdies from leaderboard changes
  scoring/golf.py  golf excitement: round, tight leaderboard, closing holes, golfers you follow
  fantasy/         ESPN + Sleeper rosters, follow-your-players play tagging
  tuners/agent.py  talks to the on-stick agent app instead of adb
  recorder.py      flight recorder: real feed lag per source
  lab/             backtests, graders, optimizer
  web/             FastAPI server + phone page
  cloud/           hosted version: accounts, TV linking, WebSocket relay, Stripe, one brain per user
  cloud/yttv_share.py  the anonymous shared channel-code table (/api/yttv/table, /api/yttv/report)
android/           RedZone Agent: the Fire TV app (Kotlin)
scripts/           doctor, rz (stick tools), screen_lab, eval, backtest, downloads, service install
tests/             pytest (scorer, decider, sources, control, app, audio, fantasy)
```

## 9. Troubleshooting

- **Phone page won't load:** same Wi-Fi? Try the Mac's IP instead of the `.local` name.
- **"unauthorized" stick:** approve the prompt on the TV (pick Always allow), rerun `scripts/doctor.py`.
- **Wrong game/channel:** tap the game → Set channel. The app remembers your correction.
- **It cut mid-play:** tap 👎 right away, then calibrate with "I just saw it" a few times.
- **Prime says unavailable in your region:** that game is blacked out for your area; the app marks it.
