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

### 5. One-TV Multiview (built, off until you turn it on)
YouTube TV's Multiview (2–4 games at once) is now driven by Pulse on the Fire TV stick: it opens it when
several games you follow are close at once, moves the sound to the hottest box, goes full screen on a lone
scoring chance and leaves for crunch time. See [MULTIVIEW.md](MULTIVIEW.md). The Samsung's own Multi View is
a blind backup.

## Part 2. A big game with a small highlight box

You asked for this: your game stays big, and a big play from another game pops into a small box at the
side, so nobody misses the last drive of the game you're on. A Samsung app can't draw over another app,
so the box has to come from somewhere else. There are two ways.

### B. The phone pop-in (built)
When your game is in its finish (you tapped Stay, or it's crunch time) and a big play happens elsewhere,
the TV stays put and the clip pops up in a small player on the phone. It starts muted.
- **Got it**: you saw it, so it won't replay on the TV later.
- **On TV**: play it on the TV now.
- **×**: close it. It can still replay on the TV at the next break.

If the league hasn't posted the clip yet, the box says "Finding the clip…". Pulse looks again every
minute for up to 12 minutes. Settings → TV → **Big plays on this phone**: *During finishes* (the default),
*Every missed play*, or *Off* (`popin.mode` in the config).

### A. The Pulse Player on HDMI (planned: the real picture-in-picture)
A small computer plugged into the TV by HDMI shows Pulse's own full-screen page. The TV just sits on that
HDMI input.
- **Main box**: YouTube TV (or Prime Video) in Chrome, full screen, with the sound.
- **Side box**: a small corner box (about a quarter of the width) that plays the missed play's clip
  muted, then slides away. Pulse decides when it shows, using the same rule as the phone pop-in.
- **Switching gets fast**: changing channel in an open browser tab takes about 3 seconds instead of 15–24 on
  the TV's own app. Pulse can also keep the next-best game loaded in a hidden tab and swap to it at once.
- **Layouts**: one big game; big game plus corner box; two side by side; 2×2 for four games at once.

What it needs:
- **Hardware**: either an HDMI cable from your PC to Big Dom (free, but the PC is then tied to the TV), or a
  small mini-PC (about $150–250: an Intel N100 box with Windows or Linux) behind the TV.
- **Software**: Pulse opens Chrome in kiosk mode on that computer and controls the page itself. You sign in to
  YouTube TV once in that browser.
- **Caveats**: YouTube TV in a browser plays at up to 1080p, not the TV app's 4K, and it counts as one of your
  streams. Prime Video in Chrome is also 1080p at best. Two live games at once is two streams. The remote
  works through HDMI-CEC for basics; the phone does the rest.

How it would be built:
1. A `player` page (`/#player`) that Pulse fills: the live stream frame, the corner box, layouts.
2. A `PlayerScreen` that Pulse drives like a TV (tune, show clip, change layout), over the same link the
   phone uses.
3. A one-click setup for the mini-PC: start with Windows, Chrome kiosk, no sleep, no screen saver.

Recommendation: try the phone pop-in this week. If you find yourselves watching the phone more than the
TV, the HDMI Player is the next build, and it also fixes the slow switches.

## Part 3. More than one screen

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
