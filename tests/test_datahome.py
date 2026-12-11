"""Saved channels survive a new Pulse folder: one shared data folder, found again from old copies."""
import json
import os

from redzone import datahome


def _link(link, target):
    os.symlink(target, link, target_is_directory=True)   # stands in for a Windows junction
    return True


def _save(d, codes):
    d.mkdir(parents=True, exist_ok=True)
    (d / "channels.json").write_text(json.dumps({"codes": codes}))


def test_a_fresh_copy_finds_the_channels_saved_by_an_old_copy(tmp_path):
    home, shared = tmp_path / "home", tmp_path / "appdata" / "Pulse" / "data"
    _save(home / "Downloads" / "Pulse" / "data", {"acc": "AaAaAaAaAaA", "espnu": "BbBbBbBbBbB"})
    (home / "Downloads" / "Pulse" / "data" / "tv_token.txt").write_text("tok")
    new = home / "Downloads" / "Pulse (2)" / "Pulse"
    new.mkdir(parents=True)
    got = datahome.ensure(new, shared, home, _link)
    assert got == shared and (new / "data").is_symlink()
    assert json.loads((new / "data" / "channels.json").read_text())["codes"]["acc"] == "AaAaAaAaAaA"
    assert (new / "data" / "tv_token.txt").read_text() == "tok"
    # Saving from the new copy lands in the shared folder, so the next copy has it too.
    _save(new / "data", {"acc": "CcCcCcCcCcC"})
    newer = home / "Desktop" / "Pulse"
    newer.mkdir(parents=True)
    datahome.ensure(newer, shared, home, _link)
    assert json.loads((newer / "data" / "channels.json").read_text())["codes"] == {"acc": "CcCcCcCcCcC"}


def test_a_copy_that_already_has_data_moves_it_over_and_nothing_is_lost(tmp_path):
    root, shared = tmp_path / "Pulse", tmp_path / "shared"
    _save(root / "data", {"fox": "FfFfFfFfFfF"})
    datahome.ensure(root, shared, tmp_path / "nohome", _link)
    assert (root / "data").is_symlink() and datahome._codes(shared) == 1
    assert not list(root.glob("data-old-*"))
    assert datahome.ensure(root, shared, tmp_path / "nohome", _link) == shared     # second start: nothing to do


def test_when_the_link_cant_be_made_the_copy_keeps_its_own_data(tmp_path):
    root, shared = tmp_path / "Pulse", tmp_path / "shared"
    _save(root / "data", {"fox": "FfFfFfFfFfF"})
    assert datahome.ensure(root, shared, tmp_path, lambda a, b: False) == root / "data"
    assert datahome._codes(root / "data") == 1 and not (root / "data").is_symlink()


def test_mac_and_linux_without_pulse_data_are_left_alone(tmp_path, monkeypatch):
    monkeypatch.delenv("PULSE_DATA", raising=False)
    monkeypatch.setattr(datahome.sys, "platform", "linux")
    assert datahome.shared_dir() is None and datahome.ensure(tmp_path) == tmp_path / "data"
