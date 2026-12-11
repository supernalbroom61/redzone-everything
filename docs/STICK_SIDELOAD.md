# Getting the Pulse TV app onto a stick (testers)

Pulse isn't in the Amazon Appstore or Google Play yet, so testers install it by hand ("sideload").
It takes about 5 minutes with the TV remote. Nothing needs a computer cable.

**Which sticks:** Fire TV sticks with Fire OS (Fire TV Stick 4K, 4K Max, Lite, Cube), and Google TV
(Chromecast with Google TV, Google TV Streamer, most Android TVs).
**Not** the 2025-26 Fire TV sticks with Vega OS (Fire TV Stick 4K Select, HD and 4K 2025): they can't run the app.

## Where the app comes from

| Where | Address to type in Downloader | Good for |
|---|---|---|
| The PC running Pulse | `<PC address>:8777/tv` (the phone shows the exact one in Setup → Your TV → stick → Show me how) | Friends who installed Pulse-Setup.exe. Works on the home Wi-Fi only. |
| The `tv-app` release on GitHub | `https://github.com/<owner>/<repo>/releases/download/tv-app/Pulse-TV.apk` | Only if the repository is public. Shorten it with a link shortener, or make an AFTVnews code at aftv.news. |
| A GitHub Actions run | Download **Pulse-TV** from the run's Artifacts (it's a zip with the APK inside) | The owner, to put the APK on the PC (`data/Pulse-TV.apk`) or upload it somewhere. |

How each gets built:
- **"TV app (APK)"** workflow (`.github/workflows/android-apk.yml`) builds `Pulse-TV.apk` on every push that
  touches `android/`. Run it by hand from the Actions tab with **publish** ticked to also put it on the
  `tv-app` release (a fixed address that always has the newest build).
- **"Windows installer"** workflow builds the TV app too and puts it inside Pulse-Setup.exe, so the PC can
  hand it to the stick at `:8777/tv`. It also brings adb, which the phone's **Let this computer turn them on**
  button uses.
- On a PC with Pulse from the ZIP: put any `Pulse-TV.apk` at `data/Pulse-TV.apk` and `:8777/tv` serves it.

## On a Fire TV

1. Home → **Find** (magnifier) → search **Downloader** → install it (orange icon, free).
2. Let it install apps: Settings → **My Fire TV** → **Developer options** → **Install unknown apps** →
   **Downloader** → On.
   No Developer options? Settings → My Fire TV → **About**, then click the stick's name 7 times until it says
   you're a developer. Go back: Developer options is there now.
3. Open Downloader, select the address box, type the address from the table above, press **Go**.
4. When it's downloaded, press **Install**, then **Open**.
5. The TV shows **Type this code on your phone** with a big code and a QR code. On the phone: scan the QR
   code with the camera (it connects by itself), or open Pulse → **Setup** → **Your TV** →
   **Fire TV or Google TV stick** and type the code.
6. The phone then lists what to turn on. Fire TV has no settings screen for some of them, so either:
   - press **Let this computer turn them on** on the phone. That needs ADB debugging on, once:
     Settings → My Fire TV → Developer options → **ADB debugging** → On. The TV asks to allow the computer:
     tick **Always allow** and choose **Allow**. (Needs Pulse-Setup.exe, which brings adb, or adb on the PC.)
   - or press the buttons on the TV app's screen; any that open a settings page can be turned on there.
7. Back on the phone: **Check again**, link two YouTube TV channels, then **Test: 3 switches**.

## On Google TV

1. Install **Downloader** from Google Play on the TV.
2. Let it install apps: Settings → Apps → **Security & restrictions** → **Unknown sources** → Downloader → On.
   (Older Android TV: Settings → Device Preferences → Security & restrictions.)
3. Steps 3-5 as for Fire TV.
4. Google TV has settings screens for all three permissions: press each button on the TV app's screen and
   turn on Pulse.

## If something goes wrong

- **"App not installed"**: an older Pulse/RedZone Agent signed with a different key is already there.
  Uninstall it (Settings → Applications → Manage installed applications) and install again.
- **The phone says it can't find the stick**: the TV app must be open (or have been opened once since the
  stick started), and the stick and the PC must be on the same Wi-Fi network (not a guest network).
- **The TV says "Pulse isn't running on this Wi-Fi yet"**: start Pulse on the PC. The TV keeps looking every
  20 seconds.
- Updating: install the new APK the same way. Pairing and permissions stay.

## What's honest about this

- The APK is a **test build**, signed with a test key that's in the repository
  (`android/app/pulse-test.keystore`), so every build from any machine installs over the last one. It is not
  secret and must not be used for an app-store release; that needs a real signing key (not set up).
- Nothing here has been tried on a real stick yet. The pairing, the code check and the phone screens were
  tested against a fake stick; the permission grant over adb was not run at all. The Fire OS menu names
  above may differ slightly between Fire OS versions.
