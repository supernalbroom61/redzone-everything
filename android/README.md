# RedZone Agent (Fire TV app)

A small app that runs **on the Fire TV stick**. The RedZone brain on your Mac tells it what to do over your
home Wi-Fi, instead of controlling the stick through adb:

| The brain asks… | adb used to… | The agent does it with… |
|---|---|---|
| tune to a channel | `am start -d <deep link>` | an Android intent (only to YouTube TV, Prime Video, ESPN, YouTube) |
| is video playing? | `dumpsys media_session` | the stick's media sessions (needs *Notification access*) |
| what's on screen? | `uiautomator dump` | an accessibility service (needs *Accessibility*) |
| press OK / Down | `input keyevent` | the accessibility service (focused button) and media keys |
| your remote presses | (not possible) | the accessibility service's key filter: hold ▶❚❚ / ⏩ shortcuts, Back during a heads-up, "you're using the TV" (`GET /remote_events`) |
| rewind for a replay | N × rewind key | an exact seek in the app's own player, else rewind keys |
| — | — | **a banner over the video**: "🏈 your WR Chase: 34-yd catch · CIN @ BAL" (needs *Draw over apps*) |
| — | — | **TV graphics over YouTube TV** (0.3+): a lower-third bumper on every switch, a REPLAY bug during rewound replays, the heads-up countdown, an optional score strip. One overlay window, never split screen. See [../docs/STICK_PRODUCTION.md](../docs/STICK_PRODUCTION.md) |

Security: the agent answers only devices on your home network (and Tailscale) that send its pairing token,
it opens only the streaming apps listed above with `https://` links, and it runs no shell commands.

## Cloud mode

Build with `-PrzCloudUrl=https://your-server` and the app shows **Sign in** with a code to type at
`https://your-server/link`. After that it keeps a WebSocket open to the RedZone cloud
(see [../deploy/cloud.md](../deploy/cloud.md)), and the brain there drives the TV the same way the Mac
does over Wi-Fi. Commands still go through the same allow-list: only the streaming apps, only
`https://` links, no shell. Without `rzCloudUrl` the app works only on the home network, as below.

## Install from the phone (no computer commands)

The app is called **Pulse** on the TV. Testers sideload it with the Downloader app (see
[../docs/STICK_SIDELOAD.md](../docs/STICK_SIDELOAD.md)); CI builds it (`.github/workflows/android-apk.yml`).
Its first screen shows the pairing code big, plus a QR code that opens Pulse on the phone with the code and the
stick's address filled in (`http://<pc>:8777/?stick=CODE&at=IP`). The app finds Pulse on the Wi-Fi by asking
port 8777 for `/api/hello`. The phone sends the code to `/api/tv/stick/pair`, which tries it on the stick
(or on every stick it finds on the /24 network) and saves it to devices.json. Permissions: Google TV has
screens for all three; on Fire TV the phone's "Let this computer turn them on" grants them over adb from the
PC (`/api/tv/stick/grant`, needs ADB debugging on).

## Install with adb (developers, about 5 minutes)

You need adb once, for the install and to grant the permissions Fire TV has no settings screen for.

```bash
cd android && ./gradlew assembleDebug          # builds app/build/outputs/apk/debug/app-debug.apk
cd .. && .venv/bin/python scripts/doctor.py --agent-install 192.168.1.42   # your stick's IP
```

`--agent-install` installs the app, grants Notification access, Accessibility and Draw-over-apps, opens it,
reads its pairing token and pairs. Look for "RedZone is connected 🏈" on the TV.

After that, adb isn't used for this stick any more (you can turn ADB Debugging off). The app starts itself
after a reboot. To pair by hand: open **RedZone Agent** on the stick and run the command it shows:

```bash
.venv/bin/python scripts/doctor.py --agent <ip> <token>
```

## Limits (honest)

- **Vega OS sticks** (2025–26 Fire TV Stick 4K Select / HD / 4K) can't run Android apps. Fire OS sticks only.
- **Two-stick mode**: apps can't send HDMI-CEC, so with two agent sticks the TV input is switched with the
  Samsung TV's network remote or SmartThings (see the main README).
- **Pressing OK** clicks whatever button has focus. If a streaming app redesigns its prompts, the tuner's
  prompt list (`redzone/tuners/tuners.py`) may need a new entry, same as with adb.
- Fire OS may ask "Allow RedZone Agent to start?" after a big system update: open the app once.

## Develop

```bash
./gradlew testDebugUnitTest lintDebug assembleDebug
```
The HTTP protocol lives in `Router.kt` (unit-tested with a fake device in `RouterTest.kt`), and its Python
twin is `redzone/tuners/agent.py` (`tests/test_agent.py`).
