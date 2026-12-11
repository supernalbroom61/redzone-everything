"""Can Pulse run your TV through Samsung SmartThings (from the internet, with no PC at home)?

This asks SmartThings what your TV can do, then (if you say yes) tries three things on it:
  1. open YouTube TV,
  2. press a remote button,
  3. open YouTube TV straight on a channel (the one that decides whether this can work).
It writes a report to data/smartthings-report.txt (no token in it) for you to send to Claude.

You need a SmartThings token: https://account.smartthings.com/tokens -> Generate new token, tick
"Devices" (all boxes under it), and copy the token. It's only used here, and it expires by itself.
The TV must be on and signed in to SmartThings (it shows up in the SmartThings phone app).
"""
from __future__ import annotations

import getpass
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.smartthings.com/v1"
YTTV = "PvWgqxV3Xa.YouTubeTV"     # YouTube TV's app id on Samsung TVs (found on Big Dom)
DATA = Path(__file__).resolve().parent.parent / "data"
REPORT = DATA / "smartthings-report.txt"


def channel_code() -> tuple[str, str]:
    """A YouTube TV channel Pulse already knows the code for (FS1 or ESPN if it has them)."""
    try:
        codes = json.loads((DATA / "channels.json").read_text()).get("codes", {})
    except (OSError, ValueError):
        codes = {}
    for key in ("fs1", "espn", *codes):
        if codes.get(key):
            code = codes[key].split("v=")[-1].split("&")[0].rsplit("/", 1)[-1]
            return key.upper(), code
    return "", ""
lines: list[str] = []


def say(s: str = "") -> None:
    print(s)
    lines.append(s)


def call(token: str, method: str, path: str, body: dict | None = None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except ValueError:
            return e.code, None
    except OSError as e:
        return 0, {"error": str(e)}


def ask(q: str) -> bool:
    return input(f"{q} [y/n] ").strip().lower().startswith("y")


def command(token: str, dev: str, cap: str, cmd: str, args: list | None = None, component: str = "main"):
    status, out = call(token, "POST", f"/devices/{dev}/commands",
                       {"commands": [{"component": component, "capability": cap, "command": cmd,
                                      "arguments": args or []}]})
    say(f"  -> {cap}.{cmd}({', '.join(map(repr, args or []))}): HTTP {status} {json.dumps(out)[:300]}")
    return status


def main() -> None:
    print(__doc__)
    token = getpass.getpass("Paste your SmartThings token (it won't show) and press Enter: ").strip()
    if not token:
        sys.exit("No token, nothing to do.")
    say(f"SmartThings test, {time.strftime('%Y-%m-%d %H:%M')}")
    status, devs = call(token, "GET", "/devices")
    if status != 200:
        say(f"Couldn't list devices: HTTP {status} {devs}. Check the token has the Devices boxes ticked.")
        return finish()
    items = devs.get("items", [])
    tvs = [d for d in items if "tv" in json.dumps(d.get("ocf", {})).lower()
           or any(c.get("id") in ("tvChannel", "custom.launchapp", "samsungvd.remoteControl")
                  for comp in d.get("components", []) for c in comp.get("capabilities", []))]
    say(f"{len(items)} devices on the account, {len(tvs)} look like TVs:")
    for d in tvs:
        say(f"  {d.get('label') or d.get('name')}  ({d.get('ocf', {}).get('modelNumber', '?')})")
    if not tvs:
        say("No TV found. Is the TV added in the SmartThings app on your phone?")
        return finish()
    tv = tvs[0]
    if len(tvs) > 1:
        for i, d in enumerate(tvs):
            print(f"  {i + 1}. {d.get('label') or d.get('name')}")
        pick = input("Which one is Big Dom? Number: ").strip()
        tv = tvs[int(pick) - 1] if pick.isdigit() and 0 < int(pick) <= len(tvs) else tv
    dev = tv["deviceId"]
    say(f"\nUsing: {tv.get('label') or tv.get('name')}")

    say("\nWhat it can do (capability: commands):")
    for comp in tv.get("components", []):
        for c in comp.get("capabilities", []):
            st, info = call(token, "GET", f"/capabilities/{c['id']}/{c.get('version', 1)}")
            cmds = ", ".join(f"{n}({', '.join(a.get('name', '') for a in v.get('arguments', []))})"
                             for n, v in ((info or {}).get("commands") or {}).items()) if st == 200 else f"HTTP {st}"
            say(f"  [{comp['id']}] {c['id']}: {cmds or '-'}")
    st, state = call(token, "GET", f"/devices/{dev}/status")
    main_state = (state or {}).get("components", {}).get("main", {})
    for cap in ("switch", "custom.launchapp", "samsungvd.mediaInputSource", "tvChannel"):
        if cap in main_state:
            say(f"  now: {cap} = {json.dumps(main_state[cap])[:200]}")
    caps = {c["id"] for comp in tv.get("components", []) for c in comp.get("capabilities", [])}

    if not ask("\nTry it on the TV now? (it will open YouTube TV and press OK)"):
        return finish()
    if "custom.launchapp" in caps:
        say("\n1. Open YouTube TV")
        command(token, dev, "custom.launchapp", "launchApp", [YTTV, "YouTube TV"])
        time.sleep(12)
        say(f"   You said: did YouTube TV open? {'yes' if ask('Did YouTube TV open on the TV?') else 'no'}")
    else:
        say("\n1. No custom.launchapp on this TV: SmartThings can't open apps here.")
    if "samsungvd.remoteControl" in caps:
        say("\n2. Press OK on the remote (picks the account on 'Who's watching?')")
        command(token, dev, "samsungvd.remoteControl", "send", ["OK", "PRESS_AND_RELEASED"])
        time.sleep(4)
        say(f"   You said: did the TV react? {'yes' if ask('Did the TV react to OK?') else 'no'}")
    else:
        say("\n2. No samsungvd.remoteControl: SmartThings can't press remote buttons here.")
    name, code = channel_code()
    if "custom.launchapp" in caps and not code:
        say("\n3. Skipped: Pulse doesn't know any YouTube TV channel codes on this PC yet.")
    elif "custom.launchapp" in caps:
        say(f"\n3. Open YouTube TV straight on a channel ({name}), a few ways")
        for args in ([YTTV, "YouTube TV", f"v={code}"], [YTTV, "YouTube TV", {"v": code}],
                     [f"{YTTV}?v={code}", "YouTube TV"]):
            command(token, dev, "custom.launchapp", "launchApp", args)
            time.sleep(14)
            if ask(f"Is the TV now on {name} (or any channel it wasn't on before)?"):
                say("   You said: YES, it changed channel")
                break
            say("   You said: no")
    return finish()


def finish() -> None:
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nReport saved: {REPORT}\nSend that file (or a photo of this window) to Claude.")


if __name__ == "__main__":
    main()
