# Pulse tonight: Windows PC + iPhone + Samsung TV (no stick)

The PC runs Pulse and talks to the TV over your Wi-Fi. The iPhone is your remote and scoreboard.
YouTube TV and Prime Video stay on the TV itself. About 30 minutes the first time, almost all of it on the phone.

What you need: the Windows PC, the iPhone and the Samsung TV, all on the **same Wi-Fi**, plus your
YouTube TV, Amazon (Prime) and Sleeper sign-ins.

---

## 1. The PC (15 min)

1. **Install Python 3.13.** Open the **Microsoft Store**, search **Python 3.13**, and click **Get**.
   (Or python.org → Downloads → Windows → Python 3.13 → "Windows installer (64-bit)", and tick
   **Add python.exe to PATH** on the first screen.)
2. **Get Pulse.** Download the ZIP Claude sent you (or GitHub → this repo → branch
   `claude/focused-galileo-b3sdba` → Code → Download ZIP). Right-click it → **Extract All** →
   put it somewhere easy, like `Documents\Pulse`.
3. In that folder, **double-click `start-windows.bat`**.
   - If Windows says "Windows protected your PC": **More info → Run anyway** (it's the file you just extracted).
   - The first run installs what it needs (2–3 minutes).
   - A **Windows Firewall** box appears: tick **Private networks** and click **Allow**. This lets the iPhone reach the PC.
   - When it prints `On your phone (same Wi-Fi): http://192.168.x.x:8777`, setup worked.
     **Close the window for now** (step 2 has to run first).
4. **Keep the PC awake on game nights:** Settings → System → Power (& battery) → Screen and sleep →
   "When plugged in, put my device to sleep after" → **Never**.
5. If your Wi-Fi shows as a **Public** network: Settings → Network & internet → Wi-Fi → your network →
   **Private network**. On Public, the firewall blocks the iPhone.

- [ ] Python installed, `start-windows.bat` ran once

## 2. Run Pulse in the background (2 min)

**Double-click `pulse-start-with-windows.bat`.** Pulse now runs quietly with no window, and starts again
whenever the PC turns on. Its log goes to `data\pulse.log`.
To stop it, double-click `pulse-stop.bat` (it asks whether to stop it starting with Windows too).

(You can still use `start-windows.bat` instead if you'd rather see the window.)

- [ ] Pulse running in the background

## 3. Everything else happens on the iPhone (15 min)

1. On the iPhone, open **Safari** and type `http://<the PC's address>:8777` (the address
   `start-windows.bat` showed, e.g. `http://10.2.8.97:8777`). Then **Share → Add to Home Screen**.
2. **Connect the TV.** On **Now**, tap **Connect your TV** (or Settings → Your TV → Set up).
   - **Find my TV**: Pulse looks on your Wi-Fi. With one Samsung found it pairs straight away; the TV shows a box
     asking to allow "Pulse": pick **Allow** with the TV remote.
   - Not found? Type its address (TV: Settings → General → Network → Network Status) and tap **Pair**.
3. **Link your channels.** Same sheet, step 2 (or Settings → YouTube TV channels). Channels with games
   today are at the top. For each: open tv.youtube.com → LIVE → tap the channel → copy the address → paste.
   On a PC browser, the **grab all channels** bookmark does them all at once.
   **Thursday Night Football and other Prime games** need no link: pick Prime on the game's channel chip.
4. **Test switching.** Step 3: Pulse switches the TV four times (a channel, another channel, Prime, back) and asks
   after each one whether it worked. When it's done, tap **Turn on TV control**.
   Then tap **Try faster switching**: if your TV keeps YouTube TV open behind Prime, going back to a game
   (or back from a highlight) takes about 3 seconds instead of 15–20.
5. **Settings → Fantasy:** your **Sleeper username**. Save.
6. **Auto** (on Now): pick **My stuff** (your fantasy players, teams and bets), **Every game**, or
   **Only games I pick**.

- [ ] TV paired and tested from the phone, Sleeper added

## 4. Watching

1. **Now** is just for running the TV: what's on, why, what's next, and the buttons
   (**Go back · Skip · Pause · More**). Scores, fantasy and big plays are on the **Live** tab.
2. **Before each switch** the phone shows "Switching to … in 5s" with a **Stay** button.
3. **Missed a big play?** During the next quiet moment Pulse plays that play's **highlight clip** in the
   YouTube app on the TV (the league's own clip), then goes back to live. The phone shows which clip.
   If no clip is up yet, Pulse just stays on the game. Big plays are on the **Now** queue too: tap ▶ to play one.
4. **Bets:** Bets tab → **Scan a bet slip**. Open the slip's screenshot in Photos (or point the Camera at a
   casino ticket), tap the **Live Text** button, **Select All → Copy**, then paste it in Pulse and tap **Read it**.
   Check the bets it found and tap **Add**. Close games you have money on get a big boost.
   Each bet shows whether it's covering and its **chance to cash**; a parlay shows its legs and the chance it
   all cashes, and its **last leg** gets an extra boost. Props: tap **Hit** or **Miss** when the game ends.
5. **Fantasy:** the Live tab shows your **chance to win** this week, the projected final for both teams, and
   which players will decide it. A close matchup boosts the games those players are in.
6. **Taking the TV back:** **Pause** on the phone. Opening Netflix or the TV's home screen also pauses Auto
   by itself. The **Remote** button on Now works the TV from the phone.
7. Pulse learns how long each app takes to switch on your TV and weighs that when choosing.

### What a Samsung can't do (a Fire TV stick can)
- Show banners on the TV, or let the TV remote's Back button cancel a switch. Use the phone's **Stay** instead.
- Hold-button shortcuts on the TV remote. Use **Pause** / **Skip** on the phone instead.
- Confirm the video is actually playing, or notice you changed channels inside YouTube TV.
- Rewind live TV: missed plays come back as **highlight clips** instead (they appear a few minutes after the play).
- **iPhone alerts** (banner notifications) need a secure (https) address, so at home they show on the page only.

## Updating Pulse

Extract the new Pulse.zip anywhere, even into a new folder. Your channels, TV pairing and settings are
kept in one place on this PC (`%LOCALAPPDATA%\Pulse\data`), and every Pulse folder uses it, so you never
enter them again. The first time, Pulse finds the channels an older Pulse folder saved (in Downloads,
Desktop or Documents) and brings them over.

## If something's off

| Problem | Fix |
|---|---|
| iPhone can't open the page | Same Wi-Fi as the PC? Wi-Fi set to **Private** (step 1.5)? Windows Security → Firewall → "Allow an app through firewall" → **Python**, Private ticked. |
| `start-windows.bat` says Python isn't installed | Install Python 3.13 (step 1.1), then run it again. |
| TV not found | TV **on** (not standby), same Wi-Fi, no VPN on the PC. Type its address in the TV sheet (step 3.2). |
| You pressed Deny on the TV | TV: Settings → General → External Device Manager → Device Connection Manager → Device List → remove Pulse. Pair again from the phone. |
| Highlight clips don't open | Open YouTube (the regular app) on the TV once and sign in. Send Claude the end of `data\pulse.log`. |
| A bet slip isn't read right | Fix the pasted text (one bet per line helps) or use **Type it in**. Send Claude the text so it can learn that book's layout. |
| Channel jumps didn't work | Auto can still flip between Prime and YouTube TV, but can't pick the YouTube TV channel. Send Claude the results table. |
| YouTube TV or Prime stops on **Who's watching?** | Press OK on the TV remote once. If it keeps happening, open `data\devices.json` in Notepad, add `"picker_ok_s": 12.0,` (YouTube TV) or `"prime_ok_s": 14.0,` (Prime) under your TV, then restart Pulse. Bigger = slower but surer. |
| Auto switched when you didn't want it | Tap **Pause** on the phone, or take that game off the **Auto list**. |
| Anything else | Send Claude the last lines of `data\pulse.log` (or of the Pulse window). |
