# First night with RedZone: a checklist

> **First real night on the Fire TV stick with a Windows PC?** Use the short checklist in [docs/FIRST_NIGHT.md](docs/FIRST_NIGHT.md).

> **Windows PC and a Samsung TV, no stick?** Use [WINDOWS_SAMSUNG.md](WINDOWS_SAMSUNG.md) instead.

Do **Part A** once, any time before a game night (about 45 minutes). Do **Part B** on the night, while
games are on. Leave dry run on at first: the app shows what it *would* do and doesn't touch the TV until
you say so.

You need: your Mac, your phone, the Fire TV stick (a Fire OS one, see the end), and YouTube TV.
Everything on the same home Wi-Fi.

---

## Part A: set up (once)

### A1. The Mac (15 min)

1. Install the tools. In Terminal:
   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"   # skip if you have Homebrew
   brew install python@3.12 git
   brew install --cask android-platform-tools                  # adb, used once to install the TV app
   ```
2. Get the code (it's a private repo, so sign in to GitHub when asked):
   ```bash
   cd ~
   git clone https://github.com/supernalbroom61/redzone-everything.git
   cd redzone-everything
   git checkout claude/focused-galileo-b3sdba
   ```
3. Set it up:
   ```bash
   python3.12 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
4. Check it starts: `.venv/bin/python -m redzone`. It prints an address like
   `http://your-mac.local:8777` and a QR code. Press Ctrl+C to stop it for now.

- [ ] The Mac part is done

### A2. The Fire TV stick (10 min)

1. With the TV remote: **Settings → My Fire TV → About**, click the device name **7 times**
   ("You are now a developer"). Back → **Developer Options → ADB Debugging: On**.
2. Note the stick's IP address: **Settings → My Fire TV → About → Network**.
3. On the Mac: `.venv/bin/python scripts/doctor.py`. On the TV, choose **Always allow** → OK.
   Run it again until it shows the stick's model, Fire OS version and apps.

- [ ] doctor.py shows the stick

### A3. The RedZone app on the stick (5 min)

1. Save **RedZone-Agent.apk** (the file Claude sent) into your Downloads folder.
2. On the Mac, with your stick's IP:
   ```bash
   .venv/bin/python scripts/doctor.py --agent-install 192.168.1.42 --apk ~/Downloads/RedZone-Agent.apk
   ```
3. The TV shows **"RedZone is connected 🏈"**.
4. On the stick: **Settings → Accessibility → RedZone Agent**: turn it **off, then on**. That lets it see
   the remote's buttons (for the shortcuts, Back during a heads-up, and backing off when you use the TV).

- [ ] "RedZone is connected" showed on the TV

### A4. YouTube TV channels (10 min)

On your computer, open tv.youtube.com → **Live**. For each channel: right-click it → **Copy link** →
paste it on the phone page under **Settings → YouTube TV channels**. Do ESPN, ESPN2, ABC, CBS, FOX, NBC,
NFL Network, NFL RedZone, TNT, truTV, TBS, NBA TV, NHL Network, FS1 (and your local sports channel,
e.g. Monumental). Sunday Ticket, Prime Video and ESPN+ games are found by themselves.

- [ ] Channels linked

### A5. Your phone (5 min)

1. Start the Mac part again: `.venv/bin/python -m redzone` (leave it running).
2. Scan the QR code with the phone, or type the address. Then:
   **iPhone (Safari):** Share → Add to Home Screen. **Android (Chrome):** ⋮ → Add to Home screen.
3. Pick what you care about:
   - **Your sports** on the home screen: tap your teams in each sport (none are picked at first).
   - **Settings → Fantasy**: your Sleeper username and/or ESPN league ID.
   - **Auto list**: leave it on **Every game** for the first night.
4. Optional, so it starts by itself when you log in: `scripts/install_service.sh`.

- [ ] Phone page open, teams picked

---

## Part B: game night

### B1. Dry run (first 30–60 minutes)

The top of Settings should say **Dry run**. The TV isn't touched; the phone shows what Auto *would* do.

1. Watch the home screen: the top card is the game it would put on, and why.
2. Tap **👍 / 👎** (under **More** on the home screen) whenever you agree or disagree. These votes teach it.
3. Tap **"I just saw it"** (More, on the home screen) the moment a play ends *on your TV*, 3–4 times on
   YouTube TV and 3–4 times on Prime if you use it. This measures your stream delay, which is how it avoids
   cutting away mid-play.
4. **Settings → Health** should be green. Yellow or red: tell Claude what it says.

- [ ] Its picks mostly make sense
- [ ] "I just saw it" tapped 3–4 times per app

### B2. Turn on TV control

**Settings → Control the TV** → confirm. Now try each of these once:

- [ ] It switches by itself, with the banner "Switching to … in 5s · press Back to stay" on the TV first
- [ ] Press **Back** during that banner: it stays on your game
- [ ] Hold **▶❚❚** for a second: "Auto paused". Hold again: "Auto is back on"
- [ ] Hold **⏩**: it skips the game
- [ ] Open another app (Netflix, YouTube): the phone says "Paused: you're using the TV"; tap Resume
- [ ] Tap a game on the phone → Watch now: the TV goes there and stays for a minute

**To stop at any time:** tap **Pause** on the phone, hold ▶❚❚ on the remote, or turn dry run back on in
Settings. Ctrl+C in Terminal stops everything.

---

## What to tell Claude afterwards

Write down anything odd as it happens, in plain words. The more of these, the better:

| When | Which game | What happened | What you expected |
|---|---|---|---|
| 8:42 | KC @ DAL | switched away just as a touchdown started | stay until the play ended |
| 9:10 | – | paused when I only looked at the guide | keep going |

Also handy (Claude can read them if you paste them in):

- **Lab tab → Recent switches**: every switch and the reason it gave.
- The log on the Mac: `data/redzone.log` (send the last part).
- Layout or wording ideas: comment on the preview page as before.

To get fixes: `git pull`, then restart (`.venv/bin/python -m redzone`, or it restarts by itself if you
ran install_service.sh). If the TV app changed, Claude will send a new .apk; repeat step A3.

---

## If something goes wrong

| Problem | Try |
|---|---|
| Phone page won't load | Same Wi-Fi? Try the Mac's IP instead of `.local`: System Settings → Wi-Fi → Details |
| doctor.py doesn't find the stick | `.venv/bin/python scripts/doctor.py --ip <stick IP>`; the TV must be on |
| "unauthorized" | Choose **Always allow** on the TV prompt, run doctor.py again |
| Wrong channel for a game | Tap the game → **Set channel**. It remembers |
| It cut away mid-play | Tap 👎 right away, then do "I just saw it" a few more times |
| It pauses too easily | Settings → Sharing the TV: turn off **Back off when I use the TV**, or tell Claude |
| Nothing switches | Settings: is it still on Dry run? Is Auto paused (banner on the home screen)? |
| The stick can't install the app | Newer **Vega OS** sticks (Fire TV Stick 4K Select, HD, 2025–26 4K) can't run it. Without the app, adb still changes channels, but there are no banners, shortcuts or back-off |
