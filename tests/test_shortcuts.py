"""`!cmd` and shortcuts: commands that never touch the model."""
import json
import os
import subprocess
import sys

from boop.shortcuts import check, direct, expand, suggestions

SC = {"gs": "git status --short", "kp": "lsof -ti tcp:{} | xargs kill", "serve": "python3 -m http.server"}


def test_bang_runs_as_typed():
    assert direct("!pwd", SC) == ("pwd", "runs exactly as typed")
    assert direct("! ls -la  ", SC)[0] == "ls -la"
    assert direct("!", SC) is None


def test_shortcuts_expand():
    assert direct("gs", SC)[0] == "git status --short"
    assert direct("kp 3000", SC)[0] == "lsof -ti tcp:3000 | xargs kill"
    assert direct("serve 9000", SC)[0] == "python3 -m http.server 9000"
    assert direct("kp", SC) is None                       # needs its port: the panel asks for it
    assert direct("gs please", SC)[0] == "git status --short please"   # words after are appended
    assert direct("find big files", SC) is None
    assert expand("echo {} and {}", "x") == "echo x and x"


def test_suggestions_as_you_type():
    assert [n for n, _ in suggestions("s", SC)] == ["serve"]
    assert [n for n, _ in suggestions("kp", SC)] == ["kp"]   # complete name, but it wants an argument
    assert suggestions("!s", SC) == [] and suggestions("", SC) == []


def test_bad_shortcuts_are_reported():
    assert check({"my shortcut": "ls"}) and check({"!x": "ls"}) and check({"x": ""})
    assert check(SC) == []


def boop(*args, config="", env=None, tmp=None):
    cfg = tmp / "config.toml"
    cfg.write_text(config)
    e = {**os.environ, "BOOP_BACKEND": "fake", "BOOP_FAKE": "{}", "BOOP_CONFIG": str(cfg), "BOOP_NO_INDEX": "1",
         **(env or {})}
    return subprocess.run([sys.executable, "-m", "boop.cli", *args], capture_output=True, text=True, env=e,
                          stdin=subprocess.DEVNULL)


def test_print_mode_skips_the_model(tmp_path):
    # the fake model knows nothing (BOOP_FAKE={}): any answer here came from ! or a shortcut
    conf = '[shortcuts]\ngs = "git status --short"\nkp = "lsof -ti tcp:{} | xargs kill"\n'
    assert boop("-p", "!pwd", config=conf, tmp=tmp_path).stdout.strip() == "pwd"
    assert boop("-p", "gs", config=conf, tmp=tmp_path).stdout.strip() == "git status --short"
    r = boop("-p", "kp", "3000", config=conf, tmp=tmp_path)
    assert r.stdout.strip() == "lsof -ti tcp:3000 | xargs kill" and "kills processes" in r.stderr   # still checked


def test_y_runs_a_shortcut_directly(tmp_path):
    out = tmp_path / "out"
    r = boop("-y", "--shell", "bash", "--out", str(out), "hello", config='[shortcuts]\nhello = "echo hi"\n',
             tmp=tmp_path)
    assert r.returncode == 0 and out.read_text() == "echo hi"


def test_bad_shortcut_name_is_a_config_error(tmp_path):
    r = boop("-p", "list files", config='[shortcuts]\n"my thing" = "ls"\n', tmp=tmp_path)
    assert "shortcut 'my thing': use one word" in r.stderr
