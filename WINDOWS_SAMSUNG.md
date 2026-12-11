# Pulse tonight: Windows PC + iPhone + Samsung TV (no stick)

The PC runs Pulse and talks to the TV over your Wi-Fi. The iPhone is your remote and scoreboard.
YouTube TV and Prime Video stay on the TV itself. About 45 minutes the first time.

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

## 2. The Samsung TV (15 min)

1. Turn the TV on. Open **YouTube TV** and **Prime Video** on the TV once each and make sure you're signed in.
2. On the PC, open **tv.youtube.com** in a browser and sign in. You'll copy two channel links from it in a moment.
3. **Double-click `samsung-test.bat`.** It asks you questions; answer with `y` or `n` and Enter.
   - **Pairing:** the TV shows a box asking to allow "Pulse". Pick **Allow** with the TV remote.
   - **Two channel links:** in tv.youtube.com click **LIVE**, click a channel's logo (say ESPN) so it plays,
     copy the address bar (`tv.youtube.com/watch/…`), and paste it. Do it for a second channel too.
   - **Channel jumps:** it opens YouTube TV on the TV a few different ways. Each time, look at the TV and
     say whether it landed on the right channel.
   - **Prime Video:** it opens Prime and asks if it opened.
4. Write down what it said:

| Test | Result |
|---|---|
| Paired | |
| YouTube TV channel jump worked (which try?) | |
| TV says which app is on screen | |
| Prime opened | |

If the TV isn't found: find its address on the TV (Settings → General → Network → Network Status),
then open a Command Prompt in the Pulse folder and run `samsung-test.bat --ip 192.168.1.50` (use your address).

- [ ] Samsung test done, results written down

## 3. The iPhone (10 min)

1. On the PC, **double-click `start-windows.bat`** again and leave it open.
2. On the iPhone, open **Safari** and type the address it shows (`http://192.168.x.x:8777`).
   Then **Share → Add to Home Screen**, so it opens like an app.
3. **Tip:** you can also open `http://localhost:8777` in a browser **on the PC**. It's the same page and
   easier for pasting links.
4. **Settings → Fantasy:** type your **Sleeper username** (the league ID can stay empty). Save.
5. **Settings → YouTube TV channels:** paste the links for the channels with games tonight. For NBA/NHL/college
   that's usually ESPN, ESPN2, TNT, TBS, truTV, FS1, NBA TV, NHL Network and your local sports channel.
   Get each one the same way as in step 2: tv.youtube.com → LIVE → click the channel → copy the address.
   **Thursday Night Football on Prime is found by itself**; no link needed.
6. **Home:** tap the teams you care about in each sport. On the **Auto list**, choose what Auto may
   switch between (or **Every game** for the first night).

- [ ] Phone page open, Sleeper added, channels linked

## 4. Watching tonight

1. **Dry run first (10 minutes).** Pulse starts in dry run: the phone shows what it *would* switch to,
   and the TV isn't touched. Check that the picks make sense.
2. **Turn it on:** phone → **Settings → TV control** → **On air**.
3. **Thursday Night Football:** when Auto goes to the game, Prime Video opens on the TV. The first time,
   **pick the game with the TV remote**. Going back to Prime later usually picks up where it was.
4. **Before each switch** the phone shows "Switching to … in 5s" with a **Stay** button.
   (A Samsung can't show that on the TV itself.)
5. **Taking the TV back:** tap **Pause** on the phone. If the test said the TV reports which app is on
   screen, opening Netflix or going to the TV's home screen also pauses Auto by itself.
6. **To stop:** close the Pulse window on the PC.

### What a Samsung can't do (a Fire TV stick can)
- Show banners on the TV, or let the TV remote's Back button cancel a switch. Use the phone's **Stay** instead.
- Hold-button shortcuts on the TV remote. Use **Pause** / **Skip** on the phone instead.
- Confirm the video is actually playing, or notice you changed channels inside YouTube TV.
- **iPhone alerts** (banner notifications) need a secure (https) address, so at home they show on the page only.

## If something's off

| Problem | Fix |
|---|---|
| iPhone can't open the page | Same Wi-Fi as the PC? Wi-Fi set to **Private** (step 1.5)? Windows Security → Firewall → "Allow an app through firewall" → **Python**, Private ticked. |
| `start-windows.bat` says Python isn't installed | Install Python 3.13 (step 1.1), then run it again. |
| TV not found | TV **on** (not standby), same Wi-Fi, no VPN on the PC. Use `--ip` (step 2). |
| You pressed Deny on the TV | TV: Settings → General → External Device Manager → Device Connection Manager → Device List → remove Pulse. Run `samsung-test.bat` again. |
| Channel jumps didn't work | Auto can still flip between Prime and YouTube TV, but can't pick the YouTube TV channel. Send Claude the results table. |
| YouTube TV or Prime stops on **Who's watching?** | Press OK on the TV remote once. If it keeps happening, open `data\devices.json` in Notepad, add `"picker_ok_s": 12.0,` (YouTube TV) or `"prime_ok_s": 14.0,` (Prime) under your TV, then restart Pulse. Bigger = slower but surer. |
| Auto switched when you didn't want it | Tap **Pause** on the phone, or take that game off the **Auto list**. |
| Anything else | Copy the last lines of the Pulse window and send them to Claude. |
