# First night with Pulse on the Fire TV stick

A short checklist for the first real game night. You need the Windows PC, your phone and the TV with the
Fire TV stick, all on the same Wi-Fi. No typing commands: everything is double-clicking or tapping.

Pulse starts in **"First night: play it safe"** mode. That means it:

- stays on each game at least 2 minutes before switching,
- only replays must-see plays (touchdowns, turnovers, goals...),
- never shows several games at once,
- still cuts in when a score is about to happen in another game,
- writes a note about every switch into a file you can send afterwards.

You can turn this off any time on the phone: **Setup → First night: play it safe**.

---

## Before the games (about 15 minutes)

1. **Get the new Pulse.** Right-click **Pulse.zip** → **Extract All** → **Extract**.
   Open the Pulse folder it makes. (Your channels and TV pairing are kept: they live outside this folder.)
   - [ ] Extracted
2. **Start Pulse.** If Pulse already runs in the background, double-click **pulse-stop.bat** first.
   Then double-click **start-windows.bat**. Leave its window open all night.
   - If Windows says "Windows protected your PC": **More info → Run anyway**.
   - It should say **"First night: on"** and show an address like `http://192.168.x.x:8777`.
   - [ ] Pulse is running, window open
3. **Turn on the TV** and switch to the Fire TV stick's input.
4. **Test the stick.** Close the Pulse window for a moment (the test needs the stick to itself), then
   double-click **firetv-test.bat**. It takes about 6 minutes. Answer **y** or **n** about what you see on
   the TV. When it's done it says which file to send (`data\firetv_report.txt`).
   Then double-click **start-windows.bat** again.
   - [ ] Fire TV test finished, Pulse started again
5. **On the phone,** open the address from step 2. Go to **Setup** and check:
   - **First night: play it safe** is **on**.
   - The TV is connected (it shows the Fire TV stick).
   - [ ] Phone shows Pulse and the stick

## During the games

6. Turn on **Auto** on the phone. Watch. Use the TV remote or the phone as usual:
   - **Back** on the remote (or **Stay** on the phone) while the TV says where it's going keeps you on
     the game you're watching.
   - Picking a game yourself on the phone pauses Auto for a minute.
7. **Note anything odd** in a few words with the time, for example: *"8:42 black screen for 10 seconds"*,
   *"9:15 replay started in the wrong place"*, *"9:30 a box with no letters in it"*. A note on your phone
   is perfect.
   - [ ] Watched at least a quarter or two with Auto on

## After the games

8. Leave Pulse running, or close its window. Nothing is lost either way.
9. **Send these files to Claude.** Open the Pulse folder, then the **data** folder:
   - `first_night_log.txt` (one line for each switch: when it decided, how long the TV took, why it switched,
     and where a replay landed)
   - `firetv_report.txt` (from step 4)
   - your notes from step 7
   - [ ] Files sent

## Turning first night off

When things look right, turn it off on the phone: **Setup → First night: play it safe**. Your own settings come
back (shorter stays, more replays, several games at once if you turned that on).
It also turns off by itself when **firetv-test.bat** passes every check *after* a night has been watched with
it, so running the test before your first night (step 4) leaves it on for that night.

## If something goes wrong

- **The phone can't reach Pulse:** make sure the PC and phone are on the same Wi-Fi, and the Pulse window
  is still open. In Windows, the Wi-Fi network should be **Private**, not Public.
- **The TV stops switching:** check the Pulse window is open and Auto is on. Pressing **Resume** on the phone
  restarts Auto.
- **You want the TV to yourself:** turn Auto off on the phone. Nothing switches until you turn it back on.
