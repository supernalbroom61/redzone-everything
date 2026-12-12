# Highlights and key moments

This page covers how Pulse decides what matters in a game:

1. **Highlight plays**: which plays get replayed, how they're graded, and how long the replay runs.
2. **Key moments**: when Pulse wants to be on a game live.
3. **Your players**: the players in your bets and fantasy lineup, and the line Pulse puts on the TV
   to say why it's on a game.

The rules are in `redzone/scoring/plays.py`, `redzone/scoring/moments.py` and
`redzone/scoring/players.py`. You can change the numbers in `redzone/default_config.yaml`.

## Grades

| Grade | Meaning | Importance floor | What Pulse does |
|---|---|---|---|
| **A** | Must-see | 80 | Replays it if you missed it, even in the middle of a game. Goes to the front of a break's reel. |
| **B** | Worth a replay | 60 | Replays it when there's time, like a commercial or a slow stretch. |
| **C** | Nice to have | 40 | Shows it on the phone and in a long break's reel. Never worth leaving live action for. |

A play counts as big at importance 50 (`highlights.big_at`). The grade sets the lowest importance a play can
have. On top of that Pulse adds how much the play changed each team's chance of winning, lead changes, and
go-ahead or tying scores late. In garbage time the grade no longer sets that floor, so a play there is named but
not chased. Golf plays are graded only for the on-screen banner, because they show up in the feed after
they've aired.

You can regrade a play type or switch it off with `highlights.regrade`, for example `{fight: "off", dunk: "B"}`.
You can lengthen or shorten every replay of one grade with `highlights.grades.A.replay_scale`.

## Highlight plays

### NFL and college football

| Play | Grade | Replay |
|---|---|---|
| Pick-six | A | 30 s |
| Fumble returned for a TD | A | 30 s |
| Punt or kick return TD | A | 30 s |
| Blocked punt or kick | A | 25 s |
| Safety | A | 25 s |
| TD of 40+ yards | A | 30 s |
| Touchdown | A | 25 s |
| Interception | A | 20 s |
| Fumble lost | A | 20 s |
| Sack on 4th down | B | 15 s |
| 4th-down stop (including turnover on downs) | B | 15 s |
| 4th-down conversion | B | 15 s |
| Field goal of 50+ yards | B | 15 s |
| Missed field goal in the last 5:00, within 8 | B | 15 s |
| Sack on 3rd down | B | 12 s |
| Gain of 40+ yards | B | 15 s |
| Gain of 20+ yards | C | 12 s |
| Any other sack | C | 10 s |

Extra points don't count. A field goal under 50 yards before the 4th quarter is treated as routine.

### NBA, men's and women's college basketball

Crunch time means the last 5:00 of the 4th quarter (or of the 2nd half in men's college), or overtime, within 5 points.

| Play | Grade | Replay |
|---|---|---|
| Buzzer-beater in the final period or OT, within 3 | A | 20 s |
| Go-ahead or tying basket in the last minute | A | 20 s |
| Three in crunch time | A | 15 s |
| Shot at the buzzer to end any quarter | B | 15 s |
| Lead change in the last 5:00 | B | 15 s |
| And-one in crunch time | B | 12 s |
| Alley-oop in a game within 10 | B | 12 s |
| Dunk within 5 in the second half | B | 10 s |
| Block in crunch time | B | 10 s |
| Any other and-one, dunk or alley-oop | C | 10 s |
| Any other block | C | 8 s |

Ordinary baskets don't count. Basketball scores dozens of times a game, so a basket matters only when it changes
the lead or the result late.

### NHL

| Play | Grade | Replay |
|---|---|---|
| Penalty shot (goal or save) | A | 25 s |
| Shootout goal | A | 15 s |
| Overtime winner | A | 30 s |
| Shorthanded goal | A | 25 s |
| Power-play goal | A | 20 s |
| Goal | A | 20 s |
| Breakaway | B | 12 s |
| Empty-net goal | C | 12 s |
| Save in the last 5:00 of a one-goal game | C | 10 s |
| Fight (turn it off with `regrade: {fight: "off"}`) | C | 15 s |

### MLB

| Play | Grade | Replay |
|---|---|---|
| Walk-off | A | 35 s |
| Grand slam | A | 30 s |
| No-hitter, final out | A | 30 s |
| Go-ahead or tying homer, 7th inning on | A | 25 s |
| Home run | A | 25 s |
| Go-ahead or tying hit, 7th inning on | A | 20 s |
| Strikeout with the bases loaded, 6th on, within 3 | B | 12 s |
| Strikeout with a runner in scoring position, 7th on, within 2 | B | 12 s |
| Double play, 7th on, within 2 | B | 12 s |
| Robbed homer, diving or leaping catch | B | 12 s |
| Steal of home | B | 12 s |
| Triple | C | 12 s |
| Any strikeout, 7th on, within 2 | C | 8 s |

### Soccer (Premier League, Champions League, MLS)

| Play | Grade | Replay |
|---|---|---|
| Late winner or equaliser (85th minute on) | A | 35 s |
| Goal | A | 30 s |
| Penalty scored | A | 25 s |
| Penalty saved or missed | A | 25 s |
| Own goal | A | 25 s |
| Red card (including a second yellow) | A | 20 s |
| VAR review | B | 20 s |
| Shot off the post or bar | B | 12 s |
| Big chance | B | 12 s |

Yellow cards and substitutions don't count.

### Golf

| Play | Grade | Replay |
|---|---|---|
| Hole-in-one | A | 20 s |
| Albatross | A | 20 s |
| Eagle (often a hole-out) | A | 15 s |
| Birdie in a playoff | A | 15 s |
| Birdie by the leader, or by someone one shot back, on the final-round back nine | B | 12 s |
| Bogey by someone within 2 of the lead on the final-round back nine | B | 12 s |
| Birdie within 3 of the lead, weekend | C | 10 s |

## Key moments: when to be on a game live

The line on the TV and the phone names the moment. Most of a moment's weight comes from the main score for each
league in `scoring/engine.py`. That score covers time left, field position, down, power plays, leverage index,
match minute and the round. A few moments it misses add extra points (`score.moments`).

### NFL and college football

| Moment | When | Extra points |
|---|---|---|
| Overtime | Any OT | |
| 1st/3rd/4th & goal, goal-to-go | Goal to go | |
| 4th & short | 4th & 3 or less in opponent territory, or trailing in the 4th | |
| Two-minute drill | Last 2:00 of the half, or of the game with the offense trailing by one score or tied | |
| Red zone | The offense inside the opponent's 20 | |
| One-score game, late | Last 5:00, within 8 | |
| Coin-flip game | 4th quarter, the win chance between 35% and 65% | |

Pulse also never cuts away from a red-zone drive or from the final two minutes of a one-score game. It flags
4th downs, 3rd and 4th & goal, and the two-minute warning so it can switch at the stoppage just before them.

### Basketball (NBA, March Madness)

| Moment | When | Extra points |
|---|---|---|
| Overtime | Any OT | |
| Last-shot possession | Final 24 seconds, within 3 | |
| One-possession game, final minute | Final minute, within 3 | |
| Crunch time | Final 5:00, within 5 | |
| End of the quarter or half | Last 24 seconds of Q1 to Q3, or of the first half, with the ball live | +6 |
| Upset watch (college) | An underdog (3+ seed lines or a 4+ point spread) ahead or within 4 in the 2nd half | |

### NHL

| Moment | When | Extra points |
|---|---|---|
| Penalty shot | A penalty shot awarded | +40 (`score.nhl.penalty_shot`), and Pulse won't cut away |
| Shootout / overtime | | |
| 6-on-5 | A goalie pulled | |
| 5-on-3 | Two-man advantage | |
| Power play | Shown as "one-goal game" in the 3rd when within 1 | |
| One-goal game, late | Last 5:00 of the 3rd, within 1 | |

### MLB

| Moment | When | Extra points |
|---|---|---|
| Walk-off spot | Bottom 9th on, the tying or winning run at the plate or on base | |
| No-hitter watch | 7th inning on | |
| Tying run at the plate or on base | 8th on, the batting team trailing | +5 |
| Bases loaded, late | 7th on, within 3 | |
| RISP, 2 outs | 7th on, within 2 | +6 |
| Save situation (closer in) | 9th on, the fielding team ahead by 1 to 3 | +5 |
| Extra innings | | |

### Soccer

| Moment | When | Extra points |
|---|---|---|
| Penalty shootout / extra time | | |
| Penalty coming | Penalty given, not yet taken | |
| VAR check | The live commentary says VAR is checking (a goal, a penalty, a red card) and there is no decision yet | +15, and Pulse won't cut away |
| Stoppage time | 90th minute on | |
| Level or one goal in it, late | 80th minute on, within 1 | |
| Down to 10 | A red card | |

### Golf

| Moment | When |
|---|---|
| Playoff | Any playoff |
| Closing holes | Final round, leaders on holes 15 to 18 |
| Sunday back nine | Final round, leaders on holes 10 to 14 |

## Your players: the big players for your bets

A prop leg names a player and a stat, so he matters to you more than anyone else on the field. Pulse reads the leg
from your bet slip, gets his live stat from ESPN's box score, and adds points to his game while he's involved.
The points come from `score.personal.star_*`.

| Sport | Leg | When Pulse adds points | Points |
|---|---|---|---|
| Football | Anytime TD | His team at the 5 or closer, or goal-to-go | 18 (+2.5 if he just touched the ball) |
| | | His team in the red zone | 12 |
| | | His team has the ball | 5 |
| | Yards, catches, passing TDs (over) | Within reach of the line (15 yds rushing/receiving, 30 passing, 1 catch or TD) in the 2nd half | up to 14, half when his team doesn't have the ball |
| Basketball | Points, rebounds, assists, threes, PRA | Within 4 points, 2 boards or assists, 1 three or 5 PRA, from the middle of the 3rd quarter on | up to 14 |
| Hockey | Anytime goal, points, shots | His team on the power play | 12 |
| | | The other team's net empty | about 10 |
| Soccer | Anytime goal | A penalty given to his team | 18 |
| | | His team level or behind in the last quarter of the match | 5 |
| Baseball | Hits, total bases, homer | He's at the plate, 6th inning on | up to 12 |
| | Strikeouts (pitcher) | One K away | up to 14 |

A leg that has already cashed, or can no longer win, stops adding points. It also stops counting toward the
game's bet sweat. The last leg of a parlay that's still alive counts 1.3 times (`star_last_leg`). A dead
parlay counts nothing. Fantasy starters work the same way through the fantasy settings. For example, your RB
in the red zone adds 12 to his game, and your NBA or NHL starters add points while they're playing.

## "Why we're here"

Every game's score carries a short line for the TV's lower third and the phone. The game item calls it `why`, and
the bumper shows it under the situation. The most personal reason comes first:

| You have... | The line reads |
|---|---|
| A player in your bets who's in the moment | `Your Kelce TD leg · goal-to-go` |
| | `Your James 27.5 pts leg · needs 3 pts, 2:10 left` |
| | `Last leg: Salah goal · penalty coming` |
| A game bet that's sweating | `Your bet KC -3.5 · needs 2 · two-minute drill` |
| A fantasy player involved | `Your RB Chase in the red zone` |
| Your team playing | `KC · crunch time` |
| Nothing at stake | `Crunch time · LAL up 2 (101-99)` |

Replays carry their own line, which is the highlight's name or what it did to the game. For example,
`go-ahead TD, 0:40 left`, `pick-six` or `4th-down stop`.
