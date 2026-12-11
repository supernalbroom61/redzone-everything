"""Connecting fantasy from the phone: ESPN private-league sign-in is saved in .env, other lines kept."""
from redzone import tvsetup


def test_set_env_keeps_other_lines_and_replaces_ours(tmp_path):
    env = tmp_path / ".env"
    env.write_text("SMARTTHINGS_TOKEN=abc\nESPN_S2=old\n")
    tvsetup.set_env({"ESPN_S2": "new", "ESPN_SWID": "{X-1}"}, env)
    assert env.read_text().splitlines() == ["SMARTTHINGS_TOKEN=abc", "ESPN_S2=new", "ESPN_SWID={X-1}"]
    tvsetup.set_env({"ESPN_S2": "", "ESPN_SWID": ""}, env)
    assert env.read_text().splitlines() == ["SMARTTHINGS_TOKEN=abc"]
