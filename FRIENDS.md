# Try Pulse at your place

Pulse puts the best game on your TV by itself, the way NFL RedZone does, and replays the big plays you
missed during the next commercial. You run it from your phone.

**What you need**
- A **TV**: either a **Fire TV or Google TV stick** (best: big plays show up over the game), or a
  **Samsung smart TV** (2018 or newer) with no stick. Either one needs **YouTube TV** on it (Prime Video too,
  for Thursday games)
- A **Windows PC** on the same Wi-Fi that stays on during games
- An **iPhone or Android phone**, same Wi-Fi

About 10 minutes, most of it on the phone.

---

## 1. Install it on the PC (2 minutes)

1. Open the **Pulse-Setup.exe** you were sent.
2. Windows may say **"Windows protected your PC"**. That's because Pulse is new and not signed yet.
   Click **More info**, then **Run anyway**.
3. Click **Next** until it's done. Keep **Start Pulse when Windows starts** ticked.
4. If Windows asks whether to let Python on your network, tick **Private networks** and click **Allow**.
   That's how your phone reaches Pulse.
5. A page opens in your browser with a **QR code**. Leave it open for step 2.

Also set the PC to stay awake when plugged in: Settings → System → Power → Screen and sleep → **Never**.

## 2. Connect your phone (1 minute)

1. Point your phone's camera at the QR code and open the link (or type the address shown under it).
2. On iPhone: **Share → Add to Home Screen**. Now Pulse is an app icon.

Lost the page? Open **Pulse** from the Windows Start menu and it comes back.

## 3. Set it up on the phone (5 minutes)

Open **Setup** in Pulse and follow the checklist:
1. **Your TV.** Pulse asks which TV you have. With a stick, see "Using a Fire TV or Google TV stick" below.
   With a Samsung, the TV asks whether to allow "Pulse": pick **Allow** with the TV remote.
2. **Link your channels.** Pulse shows which channels have games today. Use the button it gives you
   to grab them from YouTube TV.
3. **Test switching.** Pulse changes the TV a few times and asks whether each one worked.
4. Add your **Sleeper** or **ESPN** fantasy league if you have one, and pick what **Auto** follows.

Then just watch. Pulse switches only at a dead ball, never in the middle of a play.

---

## Using a Fire TV or Google TV stick (10 minutes, with the TV remote)

This is the best way: Pulse can show the big plays you missed right over the game.
(The newest Fire TV sticks from 2025, called "Select" or "HD", can't run it. Older ones and Google TV can.)

**Put Pulse on the stick**
1. On the stick, search for **Downloader** and install it. It's free.
2. In Pulse on your phone: **Setup → Your TV → Fire TV or Google TV stick → Show me how**.
   It shows a short address, like `192.168.1.20:8777/tv`.
3. Open Downloader on the TV, type that address and press **Go**. Then **Install**, then **Open**.
   - Fire TV says it can't install? Settings → My Fire TV → Developer options → Install unknown apps →
     Downloader → On. No Developer options? Settings → My Fire TV → About, and press the stick's name 7 times.

**Connect it**
4. The TV now shows a big code and a square QR code.
5. Point your phone's camera at the QR code and open the link. Pulse connects by itself.
   (Or type the code on the phone and press **Connect**.) The TV says **Connected to Pulse**.

**Let it work**
6. The phone lists a few things to turn on. On a Google TV, press each button on the TV screen and turn
   on Pulse. On a Fire TV, it's easiest to let the PC do it: turn on **ADB debugging** (Settings → My Fire TV →
   Developer options), press **Let this computer turn them on** on the phone, and on the TV choose **Allow**.
7. Link two YouTube TV channels (Setup → Channels), then press **Test: 3 switches** and answer yes or no.
8. Press **Turn on TV control**. Then press Home on the TV remote and watch. Pulse runs in the background.

---

**Something not working?** Take a photo of the screen and send it to whoever sent you Pulse.
To stop Pulse, open **Stop Pulse** from the Start menu. To remove it: Windows Settings → Apps → Pulse → Uninstall.
