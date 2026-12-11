# Pulse phone app: super simple to use

## Why
The user wants Pulse to be "super simple to use". Over many builds the phone grew to 6 tabs. Before you
scroll, the Now screen has about 16 buttons, and Settings is about 20 phone screens long with about 50 controls.
Nobody ever decided what a person needs on game day.

## Who uses it (from the user)
**One phone controls the TV**, and three kinds of people hold it:
1. The owner, setting Pulse up and tuning it.
2. Whoever is on the couch, who mostly leaves it alone.
3. A guest who has never seen it and just wants to change the game.

So the first screen has to make sense to someone who has never seen it. The owner's setup must not get in
their way, and must still be easy for the owner to find.

## Approaches considered
1. **One simple app for everyone, with setup tucked away: chosen.** There are 3 tabs. Everyone shares the same
   calm Watch screen, and setup lives in its own tab.
2. A separate guest link, with the full app kept for the owner. Ruled out: there is only one phone in control,
   and the owner's own screens would stay busy.
3. Clean up in place, keeping 6 tabs. Ruled out: a first-timer still faces 6 tabs and a long Settings.

## Goals
- 3 tabs: **Watch · Scores · Setup**.
- Watch shows what's on, a plain sentence saying why, and two big buttons: **Change game** and
  **Stay here**. Everything else is one tap away, not on the screen.
- Plain words everywhere. "Autopilot", "Focus", "Lock" and "Boost" become "Pulse picks", "Stay on this
  game" and "Show it more".
- Setup opens as a short checklist (TV, teams, fantasy, channels). An item that's done shrinks to one line
  with a ✓. Rarely used controls go under one **Advanced** section that starts closed.

## Non-goals
- No change to how Pulse picks games, or to the server's actions and settings. Only the phone screens change.
- No feature is removed. Each one moves to Watch's More sheet, to Scores, or to Setup.
- No PIN or guest lock (my call: with one phone in the room, a lock adds a step for everyone).

## Anti-goals (a failure even if it works)
- The owner can't find something they used before. Every old control must have one obvious new home (see
  the map below).
- A guest taps something and the TV does something surprising. Anything that stops Pulse or hides a game
  asks first, as it does today.

## The screens

### Watch (was Now)
```
 PULSE                       ● Changing the TV ▸
 ┌──────────────────────────────────────────┐
 │  (game card as today: score, field, why)  │
 │                                           │
 │  [ ⇄ Change game ]     [ 📌 Stay here ]    │
 └──────────────────────────────────────────┘
  Up next: BOS @ WSH · 5:12 left in Q4   (ready ✓)
  ▶ 3 big plays you missed                  ›
                                     More ···
```
- **Cast button** (top right, the usual cast icon, as in YouTube TV) opens "Which TV?":
  - Every TV Pulse knows, with the one in use ticked and a dot for connected or not answering.
  - Tap another TV to move Pulse there. That TV gets the current game and the old TV is left as it is.
    The choice is saved, so after a restart Pulse comes back to the TV you last picked.
  - "Add a TV" runs today's find-and-pair flow. On a first connect, the user presses Allow on the TV once.
  - With no TV yet, the button reads "Connect a TV" and opens the same flow.
  - Server: `POST /api/tv/use {host}` sets the main TV (`Controller.active`). It is saved as `"use"` in
    `devices.json` and re-tunes the current game on the new TV. TVs in different rooms must never be treated
    as the two-stick standby pair; that pair still needs `hdmi` set on both sticks, as today.
- **Status pill** (next to the cast button) gives one sentence for the TV's state, in this order: "Connect your TV",
  "TV isn't answering", "Practice mode: the TV isn't touched", "Paused", "Changing the TV". Tapping it goes to
  the matching fix: a TV problem or practice mode → Setup; Paused → resume. It replaces the big dry-run banner,
  the Mode row and the state text.
- **Change game** opens a sheet:
  - "Let Pulse pick" (autopilot).
  - "Next best game" (today's Skip).
  - "Back to <last game>" (today's Go back), when there is one.
  - The live games, mine first. Tapping one keeps it on (focus).
  - At the bottom: "Starting soon".
  - The focus style choice ("only its breaks" / "+ must-see") is under the list in small type.
- **Stay here** toggles the lock on the current game. When it's on, it reads "Staying · tap to let Pulse
  move".
- **Up next** is one row. It joins today's On deck (hidden stick) and Next up rows; the "ready" tick shows
  when the stick is ready.
- **Big plays you missed** is one row with a count. It opens the catch-up list in a sheet, with the play
  buttons as today. The row is hidden when there are none.
- **More** (small text button) opens today's More sheet, plus the items taken off the screen:
  - Pause Pulse / Resume
  - Remote
  - TV view
  - Pick which games Pulse uses (the Auto list)
  - I just saw it
  - Show it more (boost) / Never show this game (mute)
  - Set channel
  - Good switch / Bad switch
- **Kept as is**: the "Add to Auto?" card, because it asks a question; the idle screen (countdown and
  tonight); the phone pop-in.
- **Removed from Watch**: the "Scores, fantasy & big plays" link, since Scores is a tab now.

### Scores (merges Live, Games and Bets)
One scrolling page, in this order:
1. Your fantasy matchup (with the win chance).
2. Your bets and parlays, with "Scan a bet slip".
3. Big plays.
4. Live games.
5. Later today.
6. Top players and FPL, when there is any.

Each part starts with a small heading. Empty parts are hidden, apart from bets: those show a short "Add a bet"
row. The tab badge carries today's Bets badge.

### Setup (merges Follow and Settings)
1. **Checklist** (each done item is one line with ✓ and a summary; a tap opens it):
   - TV: connect and test (today's TV setup flow); shows "Big Dom · connected".
   - Changing the TV: the practice-mode switch, shown as "On / Practice".
   - Your teams and players: today's Follow screen, opened as a full sheet.
   - Fantasy: today's fantasy logins card.
   - Channels: today's Channels card.
2. **Everyday**, the few switches people change:
   - Big plays on this phone
   - Sharing the TV (back off when someone takes over, and resume)
   - Heads-up before a switch
   - Announcer
3. **Advanced** (closed by default). Everything else from today's Settings, in today's order:
   - leagues
   - college football and March Madness or golf picks
   - FPL
   - how it picks (sliders)
   - remote shortcuts
   - microphone
   - Sunday Ticket
   - health
   - Lab

## Later, a separate project: TVs at other people's places
The user chose the **pocket stick**. It is a Fire TV or Google TV stick with the Pulse agent app and YouTube TV
on it. At a friend's place it is plugged into their TV and joins their Wi-Fi, and the TV shows a code that the
phone enters once. This runs through the hosted cloud server (`redzone/cloud`, already written, not yet
online). Linked stick TVs then show up in the same "Which TV?" list. It is not part of this build.

## Change after the first build (user, 2026-12-11)
The user liked the cleaner Setup but missed betting, so **Bets is a tab again**. That makes 4 tabs: Watch, Scores,
Bets, Setup. Scores keeps a short bets list that links to it.

## Where every old control goes
| Today | New home |
|---|---|
| Mode row (Autopilot / Focus) | Watch → Change game |
| Auto follows button | Watch → More → Pick which games Pulse uses |
| TV view, Remote | Watch → More |
| Go back, Skip | Watch → Change game |
| Pause | Watch → More, and Resume from the status pill |
| More sheet | Watch → More (same tiles) |
| On deck, Next up | Watch → Up next row |
| Catch-up | Watch → Big plays you missed |
| Live tab, Games tab, Bets tab | Scores |
| Follow tab | Setup → Your teams and players |
| Settings cards | Setup: checklist, Everyday or Advanced |
| (new) Pick which TV | Watch → cast button |
| Dry-run banner | Watch status pill, Setup → Changing the TV |

## Constraints
- iPhone Safari, phone-first. The user updates by unzipping, so bump the `?v=` cache version.
- The front end is the existing ES-module set (`rz-*.js`). Reuse today's render functions and sheets. This is
  rearranging, not a rewrite.
- `#now`, `#live`, `#follow`, `#games`, `#bets` and `#settings` links keep working: they redirect to the new tab
  (and to the right sheet for Follow).
- Mock mode (`?mock=1`) keeps working for the preview.

## Left to the builder
- Exact spacing and icons, within today's red, gold and black style.
- Whether Scores parts collapse. Default: they don't.
- How the Setup checklist decides "done" for each item: TV paired and test passed; control on; at least one
  team or player followed; a fantasy league linked; every live game has a channel.

## Checks
- Playwright on the iPhone 13 profile, in mock mode:
  - Every tab renders with no page errors.
  - Each row of the map above can be reached in at most 2 taps from its tab.
  - Watch fits on one screen without scrolling when a game is on.
- Python tests still pass (the server doesn't change).
