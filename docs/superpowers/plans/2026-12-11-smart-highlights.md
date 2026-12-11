# Smart Highlights Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pulse judges each play's importance on its own (win-chance swing plus rules) and fills each break with as many clips as fit.

**Architecture:** A new pure module `redzone/scoring/importance.py` scores a play from the game state around it. `Timeline.observe` stores the score and reason on each `Event` and uses it for "big". The decider uses it as the replay value, caps regular commercials at two clips, orders long-break reels by time, and in clip mode (a TV that can't rewind) costs clips at their real length and only picks plays whose clip is found. The engine looks for clips as soon as a play is queued.

**Tech Stack:** Python 3.13, pytest, existing vanilla-JS phone UI.

**Spec:** `docs/superpowers/specs/2026-12-11-smart-highlights-design.md`

## Global Constraints

- New config keys live in `redzone/default_config.yaml`: `highlights.big_at: 50`, `highlights.clip_s: 35`, `replay.reel.commercial_max: 2`, `replay.reel.long_break_s: 240`.
- Must work with no win-chance data (hockey, soccer, missing feeds).
- `tests/test_backtest.py` and every existing test keep passing.
- Clip matching in `redzone/highlights.py` stays as strict as it is.
- Late = last 300 s of football (period ≥ 4), last 180 s of basketball (NBA period ≥ 4, college period ≥ 2), last 300 s of hockey (period ≥ 3), minute ≥ 80 in soccer, inning ≥ 8. Overtime is always late.
- Win-chance swing of 0.15 adds 30 value (linear, 200 × swing, capped at 45).

## Review Focus

- A play with no win chance and no score change (hockey, soccer, a missing feed): judged by rules, never crashes, never all-zero for a touchdown. Test in Task 2.
- The game resumes mid-break: no new clip starts. Test in Task 4.
- A Samsung break where no clip is found yet: Pulse stays live instead of "replaying" nothing. Test in Task 4.
- Garbage time: a 60-yard touchdown when up 30 in the 4th still counts (spectacle) but ranks below a go-ahead score. Test in Task 2.
- Basketball: an ordinary basket is not big; a go-ahead basket with 20 s left is. Test in Task 2.

---

### Task 1: Win chance per play from ESPN

**Files:**
- Modify: `redzone/models.py` (`Play`: add `wp: float | None = None`, home win chance 0-1 after the play)
- Modify: `redzone/sources/espn.py` (~line 491: also set `pl.wp` on each play in `g.recent_plays` and `g.last_play` from `wp_by_play`)
- Test: `tests/test_importance.py`

- [ ] **Step 1: Failing test** `test_espn_sets_win_chance_per_play`: feed `espn.parse_summary` (whichever function holds line 491) a summary with two plays and `winprobability` entries `{"playId": id1, "homeWinPercentage": 0.40}`, `{"playId": id2, "homeWinPercentage": 0.71}`; assert `[p.wp for p in g.recent_plays] == [0.40, 0.71]` and `g.last_play.wp == 0.71`.
- [ ] **Step 2:** Run `.venv/bin/python -m pytest tests/test_importance.py -q`: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command: PASS; full suite still passes.
- [ ] **Step 5:** Commit "Keep ESPN's win chance on each play".

### Task 2: The importance judge

**Files:**
- Create: `redzone/scoring/importance.py`
- Test: `tests/test_importance.py`

**Interfaces:**
- Produces: `judge(g: GameState, play: Play, prev_diff: int | None, prev_wp: float | None) -> tuple[float, str]` — importance 0-100 and a short reason (≤ 40 chars, e.g. "go-ahead TD, 0:40 left", "pick-six", "60-yd TD"). `g` is the game state at the poll that brought the play (its score is after the play). `prev_diff` is home minus away before the play; `prev_wp` the home win chance before it.
- Produces: `is_late(g: GameState) -> bool` (per Global Constraints).
- Base values: `REPLAY_BASE` moves here from `decider.py` (decider imports it): td 75, goal 75, safety 70, turnover 65, hr 60, fg 35, other 40; basketball basket 20.
- Adds: win-chance swing (Global Constraints); +25 lead change, +15 go-ahead/tying score when late; +30 game-winner (scoring play in the final period's last 10 s, walk-off in inning ≥ 9, any OT goal); +15 TD of 40+ yards; +15 defensive/special-teams TD or pick-six ("intercept"/"fumble"/"punt"/"kickoff"/"blocked" with td); +10 fourth-down stop ("4th" + turnover on downs); +20 late goal in soccer or hockey that ties or leads; red card +10.
- Subtracts: −30 when `garbage.is_garbage(g)`; extra point/two-point try → 15 total; field goal not late → 25 total; empty-net goal −25.
- Clamp to 0-100.

- [ ] **Step 1: Failing tests** (build `GameState`/`Play` directly):
  - `test_go_ahead_late_beats_early_field_goal`: NFL, period 4, clock 40, td giving the lead (prev_diff −3 → +4), wp 0.30 → 0.78 scores ≥ 90 and its reason contains "go-ahead"; a period-1 field goal scores ≤ 30.
  - `test_basket_only_matters_late`: NBA ordinary basket, period 2 → < 50; period 4, clock 20, go-ahead basket → ≥ 50.
  - `test_no_win_chance_still_judged`: NHL goal period 3 clock 120 tying the game, `wp` None everywhere → ≥ 70; soccer goal minute 85 that leads → ≥ 70.
  - `test_garbage_spectacle`: NFL period 4, up 30, 60-yard td → between 50 and 80, and lower than the go-ahead case.
  - `test_empty_net_and_pat_are_small`: empty-net goal < 50; extra point < 50.
- [ ] **Step 2:** Run: FAIL (module missing).
- [ ] **Step 3:** Implement `judge` and `is_late`.
- [ ] **Step 4:** Run: PASS.
- [ ] **Step 5:** Commit "Judge each play's importance: win-chance swing plus rules".

### Task 3: Timeline and replays use it

**Files:**
- Modify: `redzone/decider/screen.py` (`Event`: add `importance: float = 0.0`, `why: str = ""`; `Timeline.observe`: keep `_last_wp`; for each new action play call `judge(g, p, prev_diff, self._last_wp)`; `big = importance >= cfg highlights.big_at` — pass the threshold in as `Timeline(league, clock, big_at=50.0)`; score-change-only events get `judge` with a synthetic `Play(kind="score")`)
- Modify: `redzone/decider/decider.py` (`Missed`: add `why: str = ""`; `_scan_missed`: `value = e.importance + min(25, personal) + fantasy bonus`, `why = e.why`; `timeline()` passes `big_at`)
- Modify: `redzone/engine.py` (`_queue_item`, popin items and `highlight_now` carry `why`)
- Modify: `redzone/default_config.yaml` (`highlights:` block with `big_at: 50`, `clip_s: 35`)
- Test: `tests/test_importance.py`

- [ ] **Step 1: Failing tests**
  - `test_timeline_marks_only_important_plays_big`: observe an NBA game twice; a period-2 basket is not `wanted`; a period-4, clock-15 go-ahead basket is, with `why` set.
  - `test_missed_value_ranks_clutch_first`: two missed NFL plays (early FG-like td in a blowout vs late go-ahead td) end up in `decider.queue` with the clutch one first by value, and `snapshot()["queue"][0]["why"]` is non-empty.
- [ ] **Step 2:** Run: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the new tests and the full suite (`tests/test_backtest.py` included): PASS. If a backtest expectation moves, check the new pick is the more important play before changing the expectation.
- [ ] **Step 5:** Commit "Big plays and replay values come from importance".

### Task 4: Break-sized reels and clip mode in the decider

**Files:**
- Modify: `redzone/decider/decider.py`
- Modify: `redzone/default_config.yaml` (`replay.reel.commercial_max: 2`, `replay.reel.long_break_s: 240`)
- Test: `tests/test_reel.py`

**Interfaces:**
- Produces on `Decider`: `clip_mode: bool = False` (engine sets it: TV can't rewind); `clips_ready: set[str]` (pids whose clip is found); `_long_break(gid) -> bool` (stop label halftime/intermission, or `break_lengths_s` typical ≥ `long_break_s`); `_reel_count` reset when a new `stop_start` begins on the home game.
- Behaviour: `_best_replay` — in clip mode drop plays not in `clips_ready`; at a long break rank by `m.t` (oldest first) instead of value; at a regular break stop after `commercial_max` replays. `_replay_cost` in clip mode = tune cost + `highlights.clip_s` (no seek); `_replay_overrun` returns 0 in clip mode.

- [ ] **Step 1: Failing tests** (drive `Decider` with synthetic timelines like `tests/test_decider.py` does):
  - `test_commercial_shows_at_most_two`: four missed plays, a 150 s score break → exactly two replays, then back home.
  - `test_halftime_reel_in_order`: four missed plays, halftime → all four replay, oldest first.
  - `test_resume_stops_the_reel`: halftime with three missed; after the first replay a `stop_end` arrives → no second replay starts.
  - `test_clip_mode_needs_a_found_clip`: `clip_mode=True`, empty `clips_ready` → no replay during a break; after adding the pid → it replays, and `replay_until - now ≈ tune + 35`.
- [ ] **Step 2:** Run `.venv/bin/python -m pytest tests/test_reel.py -q`: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the new tests and the full suite: PASS.
- [ ] **Step 5:** Commit "Fill each break with clips sized to it".

### Task 5: Clips found ahead, engine wiring, phone and docs

**Files:**
- Modify: `redzone/engine.py` (each decide: `dec.clip_mode = not self._rewinds()`; in clip mode start one background lookup per queued pid, retry every 60 s while it's in the queue (reuse the loop in `_find_popin_clip`), add the pid to `dec.clips_ready` when found; `_play_highlight` uses the cached clip)
- Modify: `redzone/web/static/rz-now.js` (missed sheet rows show `why` under the label), `redzone/web/static/rz-popin.js` (show `why`), `redzone/web/static/rz-mock.js` (mock queue items get `why`), bump `?v=` to 46 everywhere in `redzone/web/static`
- Modify: `README.md` (one paragraph: how Pulse picks big plays and fills breaks)
- Test: `tests/test_highlights.py`

- [ ] **Step 1: Failing test** `test_clip_found_ahead_of_the_break`: engine with a TV that can't rewind and a fake `HighlightFinder.find` returning a clip; after a play is queued and the loop runs once, its pid is in `decider.clips_ready`.
- [ ] **Step 2:** Run: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Full suite PASS; `node --check` every changed JS file; Playwright on the mock: the missed sheet shows a reason line, no page errors.
- [ ] **Step 5:** Commit "Find clips ahead of the break and show why each play matters"; push; rebuild the preview, republish, send Pulse.zip.
