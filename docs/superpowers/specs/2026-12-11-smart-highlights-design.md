# Smart highlights: Pulse knows a big play, and shows the clips on its own

Date: 2026-12-11. Status: waiting for the owner's approval.

## Why

The owner doesn't want anyone (owner, couch, guests) choosing highlights. Pulse should know on its own
which plays are worth seeing, and show the clips of the ones you missed at the right moments, fitting
as many as the break allows. Today Pulse judges a play mostly by its type: every touchdown, turnover,
goal or home run is "big", and a first-quarter field goal in a blowout can rank close to a go-ahead
touchdown with 40 seconds left.

## How it works today (what this changes)

- `redzone/decider/screen.py` `Timeline.observe`: a play is `big` if its kind is td/turnover/goal/hr/
  red_card, or it scored (not in basketball). Plays of followed fantasy players get `follow`.
- `redzone/decider/decider.py` `_scan_missed`: a big play you didn't see becomes a `Missed` with
  `value = REPLAY_BASE[kind] + personal (max 25) + fantasy bonus`.
- During a break, `_replay_option` / `_after_replay` chain replays while the estimated break left
  (`_break_remaining`, from `break_lengths_s`) covers each replay's cost
  (tune + `replay.seek_s` + `replay.clip_s`).
- On YouTube TV a replay rewinds the live stream. On the Samsung, `engine._play_highlight` looks the
  clip up only when the replay starts (`highlights.HighlightFinder.find`), plays it for
  `highlights.clip_s` (35 s, not in default_config), and drops the replay if there's no clip yet.

## Goals

1. **A play's importance, worked out automatically (0-100), with a short reason.**
   - Starts from the play type, as now (`REPLAY_BASE`).
   - **Win-chance swing** (the owner's pick): how much the play moved the chance of winning.
     ESPN's summary gives the home team's win chance after each play (`winprobability`, already read
     in `sources/espn.py` for the latest value only). Keep it per play (`Play.wp`), and take the swing
     as the difference from the play before. Used where ESPN has it (NFL, college football, NBA,
     college basketball); MLB uses the leverage index it already has.
   - **Rules** for what the win chance misses or where there's none:
     - more: lead change, go-ahead or tying score in the last part of a game; game-winner, walk-off,
       buzzer-beater, overtime goal; long plays (40+ yard touchdown, 50+ yard gain); defensive or
       special-teams touchdown, pick-six, blocked kick, safety, fourth-down stop; late goals and red
       cards in soccer; late tying goal in hockey.
     - less: garbage time (the existing `scoring/garbage.py`), extra points, early field goals,
       empty-net goals, ordinary baskets (basketball plays count only when they matter late).
   - Your stuff stays on top: fantasy players, bets and your teams add to the value as they do now.
   - A play is "big" (worth catching live or replaying) when its importance passes a threshold. This
     replaces the type-only `big` flag in `Timeline.observe`.
   - Each play keeps a short reason ("go-ahead TD with 0:40 left", "pick-six", "your WR Chase") that
     the phone's missed list and the TV's clip banner show.

2. **Clips fill the break, sized to it.**
   - Keep the existing chain (replay after replay while break time is left), using
     `break_lengths_s` minus the time already gone.
   - **Regular commercials** (timeouts, TV timeouts, after a score): the best one or two clips,
     best first (`replay.reel.commercial_max: 2`).
   - **Long breaks** (halftime, hockey intermissions, end of a quarter where the sport's typical
     break is long): as many as fit, in the order they happened, like a recap.
   - **Each clip is costed at its real length**: on the Samsung, the clip's length
     (`highlights.clip_s`, added to default_config, or the video's own length when the source gives
     it); on YouTube TV, `replay.clip_s` as now.
   - **If the game comes back early** (the data shows play resumed), no new clip starts; the one
     playing finishes under the existing mid-play guards, then back to live.

3. **Clips are ready before the break.** On a TV that can't rewind (the Samsung), start looking for a
   missed play's clip as soon as it's queued, and retry every minute (the leagues post clips a few
   minutes after the play). When choosing what to show in a break, only plays whose clip is found
   count, so a break isn't spent on "no clip yet".

4. **The phone just shows it.** The missed list and the pop-in show each play's reason. No new
   settings or buttons for picking highlights.

## Non-goals

- Anyone picking, searching or ordering highlights by hand.
- Learning from thumbs up/down or skipped clips (approach 3, maybe later).
- New clip sources beyond the leagues' YouTube channels and search.
- Changes to the Fire TV agent app.

## Anti-goals (a failure even if it works)

- Cutting away from live action mid-play, or coming back to a game after its restart because a
  reel ran long.
- Replaying a play you already saw live (outside the existing "instant replay when everything is on
  a break").
- Showing the wrong clip (keep the strict name/team matching).
- Routine plays making the list (every basket, every extra point).

## Constraints

- The Samsung can't rewind; YouTube TV can. Both paths must work.
- The existing mid-play guards and the backtest scorecard (`tests/test_backtest.py`,
  `scripts/backtest.py`) must not get worse.
- Win-chance data exists only for some leagues and some games; everything must still work without it.
- New config keys go in `redzone/default_config.yaml`. Works offline (no clip = no replay, as now).

## Approaches considered

1. **Win-chance swing plus rules** (picked by the owner): judges situations the way a fan does;
   more to build.
2. Rules only: quicker but blunt, and each sport needs hand tuning.
3. Learn from the owner's reactions: needs weeks of game days to learn anything; later.

## Decided

- Approach 1.
- Number of clips depends on the break's expected length; one or two in regular commercials, a full
  reel at halftime and other long breaks.
- Fully automatic: no user choices.

## Left to the builder (marked as Claude's calls)

- The exact weights, the "big" threshold and what counts as "late" per sport: set them so the
  backtests and new unit tests show clutch plays ranking above routine ones. (Claude's call: start
  with a win-chance swing of 15 points ≈ +30 value, and late = last 5 minutes of football, last
  3 minutes of basketball, last 5 minutes of hockey, 80th minute on in soccer, 8th inning on.)
- Which breaks count as long: halftime, intermission, and any break whose typical length is
  4 minutes or more. (Claude's call.)
- Chronological order for long-break reels, best-first for commercials. (Claude's call.)
