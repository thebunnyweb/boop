"""Commands that skip the model: `!anything` runs as typed, and your own shortcuts from the config.

    [shortcuts]
    gs   = "git status --short"
    kp   = "lsof -ti tcp:{} | xargs kill"      # kp 3000  →  lsof -ti tcp:3000 | xargs kill
    serve = "python3 -m http.server"           # serve 9000 → python3 -m http.server 9000 (words are appended)

They still go through boop's safety checks: a risky one asks for `yes` like any other command.
"""
from __future__ import annotations

import re

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,31}$")


def load(raw: dict | None = None) -> dict[str, str]:
    from . import config
    raw = config.load_file() if raw is None else raw
    config.validate(raw)                                 # a typo is reported, never silently ignored
    return dict(raw.get("shortcuts") or {})


def expand(template: str, args: str) -> str:
    """`{}` takes everything after the name; without one, the extra words go at the end."""
    if "{}" in template:
        return template.replace("{}", args).strip()
    return f"{template} {args}".strip() if args else template


def direct(request: str, shortcuts: dict[str, str]) -> tuple[str, str] | None:
    """(command, why) when the request needs no model, else None."""
    text = request.strip()
    if text.startswith("!"):
        cmd = text[1:].strip()
        return (cmd, "runs exactly as typed") if cmd else None
    name, _, args = text.partition(" ")
    if name in shortcuts:
        template = shortcuts[name]
        if "{}" in template and not args.strip():
            return None                                  # needs its argument: let the panel prompt for it
        return expand(template, args.strip()), f"your shortcut “{name}”"
    return None


def suggestions(request: str, shortcuts: dict[str, str]) -> list[tuple[str, str]]:
    """Shortcuts whose name starts with what's typed so far: [(name, template)]."""
    word = request.strip().split(" ", 1)[0]
    if not word or word.startswith("!"):
        return []
    return [(n, t) for n, t in sorted(shortcuts.items()) if n.startswith(word) and n != word] + \
        ([(word, shortcuts[word])] if word in shortcuts and "{}" in shortcuts[word] and " " not in request.strip()
         else [])


def check(shortcuts) -> list[str]:
    """Config problems, in words."""
    if not isinstance(shortcuts, dict):
        return ["[shortcuts] must be a table of  name = \"command\""]
    out = []
    for name, cmd in shortcuts.items():
        if not NAME.match(name):
            out.append(f"shortcut '{name}': use one word (letters, digits, - _ .), not starting with ! or a space")
        if not isinstance(cmd, str) or not cmd.strip():
            out.append(f"shortcut '{name}': the command must be a non-empty string")
    return out
