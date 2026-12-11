# Simple phone app Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cut the phone app to 3 tabs (Watch, Scores, Setup) with a cast button for picking a TV, without
removing any feature.

**Architecture:** This rearranges the existing screens. The tab bar shows `now` (Watch), `live` (Scores) and
`settings` (Setup). `follow`, `games`, `bets` and `lab` stay as screens, opened from those three, and get a back
bar. The one server change is choosing which TV is main.

**Tech Stack:** FastAPI (`redzone/web/server.py`, `redzone/control.py`), vanilla ES modules (`redzone/web/static`),
pytest, Playwright with mock mode.

**Spec:** `docs/superpowers/specs/2026-12-11-simple-phone-design.md`

## Global Constraints
- Every static import and `index.html` carry `?v=45` (bumped from 44 together).
- Plain words: "Pulse picks", "Stay here", "Show it more", "Never show this game", "Practice mode".
- No feature removed; each old control is reachable in at most 2 taps from its new tab.
- `#now #live #follow #games #bets #settings #lab` keep working.
- Mock mode (`?mock=1`) keeps working.

## Review Focus
- No TV set up: Watch must still work and offer "Connect a TV". Pinned in Task 2's Playwright check.
- A picked TV that has been unplugged or removed from `devices.json`: Pulse falls back to the first usable
  TV. Pinned by `test_use_unknown_host_falls_back`.
- Nothing on the TV (idle): Watch shows the idle screen and "Pick a game" in place of Change/Stay.
- Practice mode: changing TV saves the choice but touches no TV. The existing dry-run gate in `submit`
  handles this.
- Paused: the status pill says Paused and tapping it resumes.

---

### Task 1: Server: pick which TV is main
**Files:** Modify `redzone/control.py` (`load_devices`, new `use`) and `redzone/web/server.py` (new route).
Add `redzone/tvsetup.py` `set_use`. Test: `tests/test_tv_use.py`.

**Produces:**
- `Controller.use(host: str) -> bool` sets `active` to that stick's index. It is False when the host is unknown.
- `tvsetup.set_use(devices_path, host)` writes top-level `"use": host`.
- `load_devices` sets `active` from `"use"` when that host is present, else 0.
- `POST /api/tv/use {host}` returns `{"ok", "message", "tvs"}`. It re-tunes `decider.current` through
  `engine._act_manual`, then broadcasts.
- `status()` rows gain `"in_use": s is self.main`.

- [ ] Tests:
  - `test_use_sets_main_and_persists`: two samsung sticks in devices.json, `use("10.0.0.2")` → main host is
    10.0.0.2. After a fresh `load_devices()` it still is.
  - `test_use_unknown_host_falls_back`: `use("9.9.9.9")` is False, and `"use"` naming a missing host loads with
    main = first.
  - `test_api_tv_use`: TestClient POST `/api/tv/use` → ok, and the message names the TV.
- [ ] Run → fail. Implement. Run `pytest tests/test_tv_use.py -q` → pass. Commit.

### Task 2: Watch screen and tab bar
**Files:** `index.html` (3 tabs, a `#subback` bar), `app.js` (`BAR` and `PARENT` maps, back bar, hide the
dry pill on now), `rz-now.js` (new layout and sheets), `rz-tvsetup.js` (the cast sheet, reusing
`tvsOf`), `app.css`, `rz-mock.js` (`/api/tv/use`, a second mock TV).

**Interfaces:**
- `BAR = ["now", "live", "settings"]`.
- `PARENT = {follow: "settings", lab: "settings", games: "live", bets: "live"}`. The tab indicator uses the
  parent's index, and `#subback` shows "‹ Scores" or "‹ Setup".
- Actions:
  - `open-cast`, `cast-use` (`data-host`)
  - `open-change`, `change-pick` (`data-a` = auto | skip | back, or `data-gid`)
  - `stay-toggle`
  - `open-missed`
  - `pill-act`

- [ ] Watch, top to bottom:
  1. `wtop`: the cast button (TV name and a dot), plus a status pill shown only for no TV, not answering,
     practice or paused.
  2. Suggestion cards.
  3. The hero or the idle screen.
  4. `wacts`: Change game and Stay here, or just "Pick a game" when idle.
  5. The Up next row (standby merged in as "ready ✓").
  6. The "N big plays you missed" row.
  7. A small "More" link.
- [ ] Removed from Watch: `tvCard`, `modeRow`, `dock`, `moreLink`.
- [ ] More sheet gains Pause/Resume, Remote, TV view and "Pick which games" (`open-autolist`), and is renamed
  per Global Constraints. Lock moves out of it (Stay here is on the screen).
- [ ] Bump `v=45` everywhere.
- [ ] Playwright, iPhone 13 profile, mock mode:
  - Watch fits in 844 px with a game on.
  - The cast sheet lists 2 TVs, and tapping the second toasts.
  - The Change sheet opens.
  - With no TV (mock `?notv=1`): the pill reads "Connect a TV".
  - No page errors.
  - Commit.

### Task 3: Scores and Setup
**Files:** `rz-live.js`, `rz-settings.js`, `rz-home.js` (betsBlock gets "Scan a slip"), `app.css`.

- [ ] Scores: the head reads "Scores", in this order:
  1. Fantasy board and fantasy card.
  2. Bets block, with a "Scan a bet slip" button and "All bets ›" going to `bets`.
  3. Big plays.
  4. Live games (up to 6 rows, then "All games ›" going to `games`).
  5. Top players and FPL.
  6. Your sports.
- [ ] Setup: the head reads "Setup".
  - **Checklist card**:
    - TV (opens TV setup)
    - Changing the TV (switch)
    - Teams and players (goes to `follow`)
    - Fantasy (a `<details>` holding today's fantasy fields)
    - Channels (a `<details>` holding `channelsCard()`)
    Each row shows ✓ when done.
  - **Everyday**: Big plays on this phone, `sharingCard()`, Announcer.
  - **Advanced** (a `<details>`, kept in `ui.setAdv`): your teams, leagues, college football, March Madness
    and golf, follow card, FPL, how it picks with undo, Sunday Ticket, microphone, health, Lab.
- [ ] Playwright:
  - Setup is under 3 screens tall with Advanced closed.
  - Every row of the spec's map is reachable.
  - No page errors.
- [ ] Full `pytest`, then `node --check` on every JS file. Commit and push.

### Task 4: Ship
- [ ] Update the README "phone" lines.
- [ ] Build `Pulse.zip` and send it.
- [ ] Update the memory note.
- [ ] Summarize for the user.
