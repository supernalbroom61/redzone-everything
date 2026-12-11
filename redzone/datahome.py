"""Keep your saved things (channels, TV pairing, settings, history) in one place on the PC, whatever folder
Pulse runs from.

Updating by extracting a new Pulse.zip often makes a NEW Pulse folder (Windows' "Extract All" does), and
everything was saved in <Pulse folder>/data, so a fresh copy started empty: channels, TV pairing and all.
On Windows the data now lives in %LOCALAPPDATA%\\Pulse\\data, and the copy's own "data" folder is a link
(a junction, no admin needed) to it, so every copy, old or new, reads and writes the same things.

The first time, whatever this copy had in its data folder is moved there, and older Pulse folders in the
usual places (Downloads, Desktop, Documents, the installer's folder) are searched for saved channels.
PULSE_DATA=<folder> picks another place (any OS); without it, Mac/Linux keep <Pulse folder>/data.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
MARK = ".pulse-data"          # a file in the shared folder, so it's never mistaken for an old copy


def shared_dir() -> Path | None:
    if os.environ.get("PULSE_DATA"):
        return Path(os.environ["PULSE_DATA"])
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "Pulse" / "data"
    return None


def _same(a: Path, b: Path) -> bool:
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except OSError:
        return False


def _codes(data: Path) -> int:
    try:
        return len(json.loads((data / "channels.json").read_text()).get("codes") or {})
    except (OSError, ValueError, AttributeError):
        return 0


def merge(src: Path, dst: Path) -> int:
    """Copy src's files into dst: missing ones, and ones newer than dst's. Returns how many were copied."""
    n = 0
    for f in src.rglob("*"):
        if not f.is_file():
            continue
        to = dst / f.relative_to(src)
        try:
            if to.exists() and to.stat().st_mtime >= f.stat().st_mtime:
                continue
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, to)
            n += 1
        except OSError as e:
            log.info("data: couldn't copy %s: %s", f, e)
    return n


def old_copies(home: Path | None = None) -> list[Path]:
    """data folders of other Pulse copies in the usual places, most channels first."""
    home = home or Path.home()
    places = [home / p for p in ("Downloads", "Desktop", "Documents", "OneDrive/Desktop", "OneDrive/Documents")]
    if os.environ.get("LOCALAPPDATA"):
        places.append(Path(os.environ["LOCALAPPDATA"]) / "Programs")
    found = []
    for base in places:
        if not base.is_dir():
            continue
        for depth in ("*/data", "*/*/data", "*/*/*/data"):
            for d in base.glob(depth):
                if (d / "channels.json").is_file() and not (d / MARK).exists():
                    found.append(d)
    found = list(dict.fromkeys(found))
    return sorted(found, key=lambda d: (_codes(d), (d / "channels.json").stat().st_mtime), reverse=True)


def _junction(link: Path, target: Path) -> bool:
    try:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
        return True
    except Exception:
        pass
    try:
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, timeout=10)
        return r.returncode == 0
    except Exception:
        return False


def ensure(root: Path = ROOT, shared: Path | None = None, home: Path | None = None, link=_junction) -> Path:
    """Make root/data the shared folder (see the module doc). Returns where the data really is."""
    local = root / "data"
    shared = shared or shared_dir()
    if shared is None:
        return local
    if _same(local, shared):
        return shared
    shared.mkdir(parents=True, exist_ok=True)
    (shared / MARK).write_text("Pulse keeps your channels, TV pairing and settings here.\n")
    if local.is_dir():
        merge(local, shared)
    if _codes(shared) == 0:
        for d in old_copies(home):
            if not _same(d, local) and _codes(d):
                log.info("data: brought your saved channels over from %s", d)
                merge(d, shared)
                break
    backup = root / f"data-old-{int(time.time())}"
    moved = False
    if local.exists():
        try:
            local.rename(backup)
            moved = True
        except OSError as e:
            log.info("data: couldn't move %s aside (%s); this copy keeps its own data folder", local, e)
            return local
    if link(local, shared):
        if moved:
            shutil.rmtree(backup, ignore_errors=True)     # everything in it was copied over first
        return shared
    if moved:
        backup.rename(local)                              # no link: put it back as it was
    return local
