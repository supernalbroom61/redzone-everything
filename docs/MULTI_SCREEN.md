# Multi-screen and smooth switching: the plan

Written 2026-12-11. Part 1 is about one TV, and the first step of it is built. Part 2, more than one
screen, is a plan; nothing in it is built yet.

## Part 1. Smoother switching on one Samsung TV

### Where the time goes now
On the S90C a switch takes 15–24 s. YouTube TV ignores a channel sent while it's open, so Pulse closes it
and starts it fresh. A fresh start brings up "Who's watching?", so Pulse waits 9–14 s and presses OK.
Going to Prime closes YouTube TV too. So every switch, including going back to the game you were just
watching, pays for a full restart.

### 1. Quick resume (built, off until you test it)
If an app is still open behind and showing what we want, bring it to the front instead of restarting it.
That should take about 3 s, with no account page.
- YouTube TV on ESPN → Prime (TNF) → back to ESPN: the return is a resume.
- ESPN → highlight clip in YouTube → back to ESPN: the return from every highlight is a resume.
- ESPN → FS1 still needs a fresh start (YouTube TV can't change channel from outside).

To make this work, Pulse leaves YouTube TV open behind Prime instead of closing it. To make up for the
slower start that causes, it waits a little longer before pressing OK.

**Not tested on your TV yet.** The TV might close apps behind by itself, or bring YouTube TV back paused or
behind live. So it's off until you run **Your TV → Test switching → Try faster switching**. That test
switches ESPN → Prime → back, and asks whether it came back live. Answer yes and it stays on
(`"resume": true` in `data\devices.json`).

### 2. Highlight reels during long breaks (next)
At halftime or a long commercial break, play 2–3 missed clips back to back in YouTube, then go back once.
That's one trip out and one back instead of three. It needs to know whether YouTube takes a new video
while it's already open (most TVs do). The switch test can check that the same way.

### 3. Leave earlier on a slow TV (small tweak)
Auto already only leaves a game at a dead ball and counts switch time (now learned on your TV). With a
15 s switch it should begin leaving as soon as the dead ball starts, not partway through it. That way the
new game is on screen before the next snap. This only changes the tuning numbers.

### 4. Hide the ugly part (optional)
Mute at the start of a switch and unmute once the new game is up. The loading screen and "Who's
watching?" then pass silently. It costs two key presses. Turn it on only if the switch noise bothers you.

### 5. One-TV Multiview (needs testing)
YouTube TV on the S90C has Multiview (2–4 games at once). There's no known link to open a chosen set of
games. It may be reachable with remote key presses from a playing game. If it works, Pulse could switch
to Multiview when 3+ games are close at once, instead of bouncing between them.

## Part 2. More than one screen

### The idea
Every screen you connect gets a **role**, and the phone controls them all:

| Role | What it shows | How it changes |
|---|---|---|
| **Main** | The best moment anywhere (today's Auto) | Switches like now, has the sound |
| **Next up** | The second-best game | Changes slowly. When Main wants that game, Pulse **moves the sound** instead of retuning |
| **Highlights** | Missed big plays, one after another | Plays clips nonstop, never live games |
| **Pinned** | One game you locked | Never changes by itself |

The big win is **Next up**. With two TVs, the switch Main is about to make is usually to the game already
showing on the second TV. Pulse mutes Main and unmutes the other (key presses, under a second), then
quietly moves Main to the next-best game. Switching becomes instant, the way RedZone feels, even on a
TV that takes 20 s to change channel.

### Screens you could use

| Screen | What it needs | Roles it can take |
|---|---|---|
| Another Samsung (2018 or newer) | Nothing new: same pairing as Big Dom | All |
| A TV with a Fire TV stick | The Pulse agent app (already built) | All; it can also rewind |
| Any browser: laptop, iPad, old monitor, a TV's web browser | Open `http://<PC>:8777/#reel` | Highlights (and the scoreboard view that exists today) |

The browser screen is the cheapest start. A **Highlights reel** page can play clips with YouTube's
embedded player, so it needs no TV control at all.

### Stream limits
YouTube TV's base plan allows about 3 streams at once at home, and Prime Video about 3. So 3 live TVs at
most, plus any number of highlight screens (those use YouTube, not YouTube TV).

### What changes in the code
- `Controller` keeps a list of **Screens** (each its own TV, role, current channel and sound state) instead
  of one main TV. Each screen gets its own switch queue, so two TVs can change at once. Two-stick standby
  on Fire TV becomes one case of this.
- The decider already ranks every game. A small **allocator** assigns the top games to screens by role
  (no game on two screens) and decides "move the sound" versus "retune".
- Highlights: the queue of missed plays feeds the Highlights screen instead of interrupting Main, when you
  have one.
- Phone: Now shows a strip of your screens. Tap one to give it the sound; long-press a game for "Put on TV 2".
  Each screen has its own Auto switch.

### Order to build it
1. **Highlights reel page** (`/#reel`) on any browser. No new hardware. About a day.
2. **Second Samsung as "Next up" with sound-follow.** Needs a second TV on the Wi-Fi.
3. **Any number of screens with roles**, the screens strip on the phone, and a "bar mode" preset.

### Questions for you
- How many TVs, and are they in the same room? Moving the sound only makes sense in one room.
- Which TVs: another Samsung, something with a Fire TV stick, or a laptop or monitor for highlights?
- Does your YouTube TV plan include unlimited streams at home (4K Plus), or the standard 3?
