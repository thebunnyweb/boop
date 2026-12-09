"""boop --setup: choose the model boop uses, try it, save it. Also runs by itself the first time boop starts.

It looks for model servers already running on this machine (Ollama, LM Studio, MTPLX, vLLM, llama.cpp…), lists
their models, and offers boop's own offline model and the cloud providers. The choice is written to the config
file (other settings in it are kept, and the old file is saved as config.toml.bak), then tried on a real request.
"""
from __future__ import annotations

import getpass
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from dataclasses import dataclass, field

from . import config as cfg

# where local servers listen by default: (port, name for the config, what to call it)
LOCAL_SERVERS = [
    (11434, "ollama", "Ollama"),
    (1234, "lmstudio", "LM Studio"),
    (8000, "server8000", "server on port 8000"),          # MTPLX, vLLM, mlx-lm, LiteLLM… named from /v1/models
    (8080, "llama-server", "llama.cpp server"),
    (1337, "jan", "Jan"),
]
CLOUD = [  # preset, label, where to get a key
    ("gemini", "Gemini (free tier)", "https://aistudio.google.com/apikey"),
    ("openai", "OpenAI", "https://platform.openai.com/api-keys"),
    ("anthropic", "Anthropic Claude", "https://console.anthropic.com/settings/keys"),
    ("openrouter", "OpenRouter", "https://openrouter.ai/keys"),
    ("groq", "Groq", "https://console.groq.com/keys"),
]
TEST_REQUEST = "list the files here"


@dataclass
class Choice:
    name: str                                   # [providers.NAME] and use = "NAME"
    label: str
    table: dict = field(default_factory=dict)   # what goes in [providers.NAME]
    models: list[str] = field(default_factory=list)


def _get_json(url: str, headers: dict | None = None, timeout: float = 0.8):
    req = urllib.request.Request(url, headers={"User-Agent": "boop-cli", **(headers or {})})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # local: never through a proxy
    with opener.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


def list_models(base_url: str, headers: dict | None = None, timeout: float = 0.8) -> list[str] | None:
    """Model ids from an OpenAI-compatible /models, or None when nothing answers there."""
    try:
        data = _get_json(base_url.rstrip("/") + "/models", headers, timeout)
    except Exception:
        return None
    items = data.get("data", data.get("models", [])) if isinstance(data, dict) else data
    ids = [m.get("id") or m.get("name") for m in items if isinstance(m, dict)] if isinstance(items, list) else []
    return [i for i in ids if i]


def _owner(base_url: str) -> str:
    try:
        data = _get_json(base_url.rstrip("/") + "/models")
        return " ".join(str(m.get("owned_by", "")) for m in data.get("data", [])).lower()
    except Exception:
        return ""


def find_local(host: str = "127.0.0.1", servers=None) -> list[Choice]:
    """Model servers running here right now, each with its models."""
    found = []
    for port, name, label in (LOCAL_SERVERS if servers is None else servers):
        base = f"http://{host}:{port}/v1"
        models = list_models(base)
        if models is None:
            continue
        if name.startswith("server"):                     # a port many servers use: name it from /v1/models
            owner = _owner(base)
            for known in ("mtplx", "vllm", "mlx", "litellm"):
                if known in owner:
                    name, label = known, {"mtplx": "MTPLX", "vllm": "vLLM", "mlx": "MLX server",
                                          "litellm": "LiteLLM"}[known]
                    break
        found.append(Choice(name, label, {"preset": "openai", "base_url": base}, models))
    return found


# ---- talking: a plain version (pipes, tests, dumb terminals) and boop's own -----------------------

class Plain:
    """Numbered menus on stdin/stdout."""
    fancy = False

    def say(self, text: str = "") -> None:
        print(text, flush=True)

    def ask(self, prompt: str, default: str = "") -> str:
        shown = f" [{default}]" if default else ""
        return input(f"{prompt}{shown}: ").strip() or default

    def secret(self, prompt: str) -> str:
        return getpass.getpass(prompt).strip()

    def sniff(self, fn):
        self.say("looking for model servers on this machine…")
        return fn()

    def thinking(self, fn):
        return fn()

    def choose(self, title: str, rows: list[tuple[str, str]], default: int = 0, *, free: bool = False):
        """Index of the pick. Typing text filters (one match picks it); with `free`, text that matches nothing
        comes back as typed (a model name the server didn't list)."""
        options = [f"{a} · {b}" if b else a for a, b in rows]
        shown = options
        while True:
            self.say(f"\n{title}")
            limit = 25
            for i, o in enumerate(shown[:limit], 1):
                self.say(f"  {i:>2}  {o}")
            if len(shown) > limit:
                self.say(f"      … {len(shown) - limit} more: type part of a name to narrow it down")
            reply = self.ask("pick", str(default + 1) if shown is options else "")
            if reply.isdigit() and 1 <= int(reply) <= min(len(shown), limit):
                return options.index(shown[int(reply) - 1])
            names = [a for a, _ in rows]
            if reply in names:
                return names.index(reply)
            matches = [o for o in options if reply.lower() in o.lower()] if reply else options
            if len(matches) == 1:
                return options.index(matches[0])
            if not matches and free and reply:
                return reply
            if not matches:
                self.say("  nothing matches that")
            shown = matches or options

    def happy(self, lines: list[str]) -> None:
        self.say("\n".join(lines))

    def sad(self, lines: list[str]) -> None:
        self.say("\n".join(lines))


FACE, BLINK, HAPPY, SAD, SNIFF = "(•ᴥ•)", "(-ᴥ-)", "(ᵔᴥᵔ)", "(╥ᴥ╥)", "(•ᴥ•)づ"


class Boop(Plain):
    """boop's own voice: the face, a sniffing nose while it looks around, arrow-key menus that filter as you type.
    Everything goes to the terminal device, so it works inside the shell integration too."""
    fancy = True

    def __init__(self, term):
        from . import ui
        self.t, self.ui = term, ui
        self.calm = bool(os.environ.get("BOOP_NO_ANIM"))

    def c(self, text: str, code: str) -> str:
        return self.ui.style(text, code)

    def say(self, text: str = "") -> None:
        self.t.write(text)

    def typed(self, text: str, code: str = "") -> None:
        """Types itself out, like someone's there."""
        import time
        if self.calm:
            return self.say(self.c(text, code) if code else text)
        for ch in text:
            self.t.out.write(self.c(ch, code) if code else ch)
            self.t.out.flush()
            time.sleep(0.012)
        self.t.write()

    def hello(self) -> None:
        a, g = self.ui.ACCENT, self.ui.GREY
        self.say()
        self.say(f"  {self.c(FACE, a)}  {self.c('boop', '1;' + a)}")
        self.typed("        hi! I turn plain English into shell commands.")
        self.typed("        first, which brain should I think with?", g)
        self.say()

    def _animate(self, fn, frames: list[str], min_seconds: float = 0.0):
        import threading
        import time
        box, done = {}, threading.Event()

        def work():
            try:
                box["v"] = fn()
            except BaseException as e:                       # re-raised below, on this thread
                box["e"] = e
            done.set()
        threading.Thread(target=work, daemon=True).start()
        start, i = time.time(), 0
        while not done.is_set() or time.time() - start < min_seconds:
            self.t.out.write("\r\033[K  " + frames[i % len(frames)])
            self.t.out.flush()
            i += 1
            done.wait(0.13)
            if self.calm and done.is_set():
                break
        self.t.out.write("\r\033[K")
        self.t.out.flush()
        if "e" in box:
            raise box["e"]
        return box.get("v")

    def sniff(self, fn):
        a, g = self.ui.ACCENT, self.ui.GREY
        sniffs = [f"{self.c(f, a)} {self.c(w, g)}" for f, w in
                  [(FACE, "sniff"), (SNIFF, "sniff sniff"), (BLINK, "sniff sniff…"), (FACE, "looking for models on this machine")]]
        found = self._animate(fn, sniffs, min_seconds=0.0 if self.calm else 1.1)
        if found:
            for ch in found:
                n = len(ch.models)
                where = ch.table["base_url"].split("//")[1].split("/")[0]
                detail = f"on {where} · {n} model{'s' if n != 1 else ''}"
                self.say(f"  {self.c('✓', self.ui.GREEN)} found {self.c(ch.label, '1')} {self.c(detail, g)}")
        else:
            self.say(f"  {self.c(BLINK, a)} {self.c('no model servers running here (Ollama, LM Studio, MTPLX…)', g)}")
        return found

    def thinking(self, fn):
        a, g = self.ui.ACCENT, self.ui.GREY
        frames = [f"{self.c(f, a)} {self.c('thinking' + d, g)}" for f, d in
                  [(FACE, ""), (FACE, "."), (BLINK, ".."), (FACE, "...")]]
        return self._animate(fn, frames)

    def ask(self, prompt: str, default: str = "") -> str:
        got = self.t.line(f"  {self.c('❯', self.ui.ACCENT)} {prompt}" + (self.c(f" ({default})", self.ui.GREY) if default else "") + " ")
        if got is None:
            raise KeyboardInterrupt
        return got.strip() or default

    def secret(self, prompt: str) -> str:
        return getpass.getpass(f"  {prompt}").strip()

    def _key(self) -> str:
        """up / down / enter / back / esc / a character."""
        if self.ui.IS_WINDOWS:
            import msvcrt
            ch = msvcrt.getwch()
            if ch in ("\x00", "\xe0"):
                return {"H": "up", "P": "down"}.get(msvcrt.getwch(), "")
        else:
            import select
            import termios
            import tty
            fd = self.t.inp.fileno()
            old = termios.tcgetattr(fd)
            try:
                tty.setcbreak(fd, termios.TCSANOW)           # not setraw: its TCSAFLUSH drops keys typed fast
                ch = os.read(fd, 1).decode(errors="ignore")
                if ch == "\x1b":                             # arrows arrive as ESC [ A / ESC O A
                    if select.select([fd], [], [], 0.05)[0]:
                        rest = os.read(fd, 2).decode(errors="ignore")
                        return {"[A": "up", "OA": "up", "[B": "down", "OB": "down"}.get(rest, "")
                    return "esc"
            finally:
                termios.tcsetattr(fd, termios.TCSANOW, old)
        return {"\r": "enter", "\n": "enter", "\x7f": "back", "\x08": "back", "\x03": "esc", "\x04": "esc",
                "\x1b": "esc", "\x10": "up", "\x0e": "down", "\x0b": "up", "\x0a": "enter"}.get(ch, ch)

    def choose(self, title: str, rows: list[tuple[str, str]], default: int = 0, *, free: bool = False):
        a, g = self.ui.ACCENT, self.ui.GREY
        query, sel, drawn = "", default, 0
        width = max(40, self.t.width - 1)
        name_w = min(30, max(self.ui.text_width(r[0]) for r in rows) + 2)
        while True:
            shown = [i for i, (n, h) in enumerate(rows) if query.lower() in f"{n} {h}".lower()]
            if sel not in shown:
                sel = shown[0] if shown else -1
            pos = shown.index(sel) if sel in shown else 0
            window = 9
            first = max(0, min(pos - window // 2, len(shown) - window))
            lines = ["", f"  {self.c(title, '1')}" + (f"   {self.c('filter:', g)} {query}" if query else "")]
            for i in shown[first:first + window]:
                name, hint = rows[i]
                pad = " " * max(1, name_w - self.ui.text_width(name))
                text = f"{name}{pad}{hint}"
                text = text if self.ui.text_width(text) <= width - 6 else text[:width - 7] + "…"
                lines.append(f"  {self.c('❯', a)} {self.c(text, '1;' + a)}" if i == sel else f"    {text}")
            if not shown:
                lines.append(self.c("    nothing matches" + (": enter keeps what you typed" if free else ""), g))
            more = len(shown) - first - window
            lines.append(self.c(("    … " + str(more) + " more\n" if more > 0 else "") +
                                "  ↑↓ move · enter pick · type to filter · esc cancel", g))
            if drawn:
                self.t.out.write(f"\033[{drawn}F\033[J")
            out = "\n".join(lines)
            self.t.write(out)
            drawn = out.count("\n") + 1
            try:
                k = self._key()
            except KeyboardInterrupt:
                k = "esc"
            if k == "esc":
                self.t.out.write(f"\033[{drawn}F\033[J")
                raise KeyboardInterrupt
            if k == "up" and shown:
                sel = shown[(pos - 1) % len(shown)]
            elif k == "down" and shown:
                sel = shown[(pos + 1) % len(shown)]
            elif k == "back":
                query = query[:-1]
            elif k == "enter":
                if sel >= 0:
                    self._settle(drawn, title, rows[sel][0])
                    return sel
                if free and query:
                    self._settle(drawn, title, query)
                    return query
            elif len(k) == 1 and k.isprintable():
                query += k

    def _settle(self, drawn: int, title: str, picked: str) -> None:
        """Replace the menu with one line saying what was picked."""
        self.t.out.write(f"\033[{drawn}F\033[J")
        self.t.write(f"  {self.c('✓', self.ui.GREEN)} {self.c(title + ':', self.ui.GREY)} {self.c(picked, '1')}")

    def happy(self, lines: list[str]) -> None:
        a = self.ui.ACCENT
        self.say()
        self.say(f"  {self.c(HAPPY, a)}  {self.c(lines[0], '1;' + a)}")
        for line in lines[1:]:
            self.say(f"         {line}")

    def sad(self, lines: list[str]) -> None:
        self.say()
        self.say(f"  {self.c(SAD, self.ui.YELLOW)}  {self.c(lines[0], '1')}")
        for line in lines[1:]:
            self.say(f"         {line}")


def _pick_model(io, models: list[str], current: str | None = None) -> str:
    if not models:
        return io.ask("model name", current or "")
    if len(models) == 1:
        io.say(f"  model: {models[0]}")
        return models[0]
    start = models.index(current) if current in models else 0
    got = io.choose("which model?", [(m, "") for m in models], start, free=True)
    return got if isinstance(got, str) else models[got]


def _key_for(io, preset: str, name: str) -> dict:
    """How the provider gets its key: an environment variable that's already set, the macOS Keychain, or the
    config file (readable only by you)."""
    envs = cfg.PRESETS[preset].get("api_key_env")
    envs = [envs] if isinstance(envs, str) else list(envs or [])
    for e in envs:
        if os.environ.get(e):
            io.say(f"  using your ${e}")
            return {}
    url = next((u for p, _, u in CLOUD if p == preset), "")
    io.say(f"  paste your API key{f' (get one at {url})' if url else ''}. It isn't shown as you type.")
    key = io.secret("key: ")
    if not key:
        io.say(f"  no key: boop will read ${envs[0]} when you set it" if envs else "  no key")
        return {}
    if sys.platform == "darwin" and shutil.which("security"):
        service = f"boop-{name}"
        r = subprocess.run(["security", "add-generic-password", "-U", "-a", "boop", "-s", service, "-w", key],
                           capture_output=True)
        if r.returncode == 0:
            io.say("  saved in your macOS Keychain")
            return {"api_key_cmd": f"security find-generic-password -a boop -s {service} -w"}
    return {"api_key": key}


def ask_choice(io=None) -> Choice | None:
    io = io or Plain()
    if io.fancy:
        io.hello()
    else:
        io.say("boop setup: which model should turn your words into commands?")
    local = io.sniff(find_local)
    if not local and not io.fancy:
        io.say("  none running (start Ollama, LM Studio, MTPLX… and run boop --setup again to use one)")
    entries: list[tuple[str, str, Choice | str]] = []
    for ch in local:
        n = len(ch.models)
        entries.append((f"● {ch.label}", f"on this machine · private · {n} model{'s' if n != 1 else ''}", ch))
    entries.append(("◆ boop's own model", "offline · about 1 GB download · needs boop-cli[local]",
                    Choice("local", "built-in", {"preset": "local"})))
    for preset, label, _ in CLOUD:
        entries.append((f"☁ {label}", "cloud · needs an API key", preset))
    entries.append(("↗ another server", "type its URL: vLLM, LiteLLM, a company gateway…", "url"))
    got = io.choose("pick a brain", [(n, h) for n, h, _ in entries], 0)
    picked = entries[got][2]

    if isinstance(picked, Choice):
        if picked.name == "local":
            return picked
        picked.table["model"] = _pick_model(io, picked.models)
        return picked
    if picked == "url":
        url = io.ask("base URL (usually ends in /v1)", "http://localhost:8000/v1").rstrip("/")
        name = ""
        while not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", name):
            name = io.ask("a short name for it (letters, digits, - _)", "mine")
        table, headers = {"preset": "openai", "base_url": url}, {}
        if cfg._is_remote(cfg.Provider(name=name, type="openai", base_url=url)):
            key = io.secret("API key (Enter for none): ")
            if key:
                table["api_key"], headers = key, {"Authorization": f"Bearer {key}"}
        models = list_models(url, headers, timeout=10)
        if models is None:
            io.say("  nothing answered at that URL yet; saving it anyway")
        table["model"] = _pick_model(io, models or [])
        return Choice(name, name, table)

    preset = picked
    table = {"preset": preset, **_key_for(io, preset, preset)}
    default = cfg.PRESETS[preset].get("model")
    models: list[str] = []
    base = cfg.PRESETS[preset].get("base_url")
    if base and not default:
        try:
            p = cfg.provider(preset, {"providers": {preset: table}})
            if p.api_key:
                models = list_models(base, {"Authorization": f"Bearer {p.api_key}"}, timeout=10) or []
        except cfg.ConfigError:
            pass
    model = _pick_model(io, models, default) if (models or not default) else io.ask("model", default)
    if model and model != default:
        table["model"] = model
    return Choice(preset, preset, table)


# ---- saving ---------------------------------------------------------------------------------------

def _toml(value) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(_toml(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False)             # a JSON string is a valid TOML basic string


def _without_table(text: str, header: str) -> str:
    out, skipping = [], False
    for line in text.splitlines(keepends=True):
        s = line.strip()
        if s.startswith("["):
            skipping = s.split("#")[0].strip() == header
        if not skipping:
            out.append(line)
    return "".join(out)


def save(choice: Choice, path=None):
    """Set `use` and [providers.NAME] in the config; everything else in it stays. Returns the path."""
    path = path or cfg.config_path()
    old = path.read_text(encoding="utf-8") if path.exists() else cfg.STARTER
    header = f"[providers.{choice.name}]"
    text = _without_table(old, header)
    text = re.sub(r'(?m)^use\s*=.*\n?', "", text)
    block = "\n".join([header] + [f"{k} = {_toml(v)}" for k, v in choice.table.items()]) + "\n"
    use = f'use = "{choice.name}"                 # chosen with boop --setup\n'
    lines = text.splitlines(keepends=True)
    top = 0                                                   # after the leading comment block
    while top < len(lines) and lines[top].lstrip().startswith("#"):
        top += 1
    text = "".join(lines[:top]) + ("\n" if top else "") + use + "".join(lines[top:]).rstrip("\n") + "\n\n" + block
    text = re.sub(r"\n{3,}", "\n\n", text)
    try:
        import tomllib
    except ImportError:                                       # pragma: no cover - older Pythons
        import tomli as tomllib
    cfg.validate(tomllib.loads(text))                         # never write a config boop can't read
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copyfile(path, path.with_name(path.name + ".bak"))
    path.write_text(text, encoding="utf-8")
    if "api_key" in choice.table:
        os.chmod(path, 0o600)
    return path


# ---- the whole thing ------------------------------------------------------------------------------

def _io():
    from .ui import Terminal, _color_ok
    if Terminal.available():
        term = Terminal()
        if term.fancy and _color_ok():
            return Boop(term)
        term.close()
    return Plain()


def run(test=None, io=None) -> int:
    """Ask, save, try. `test()` returns the command boop answers for a sample request (raises on failure)."""
    import time
    io = io or _io()
    while True:
        try:
            choice = ask_choice(io)
        except (EOFError, KeyboardInterrupt):
            io.say("\n  (•ᴥ•) no worries, nothing changed. boop --setup whenever you like.")
            return 130
        if choice is None:
            return 1
        path = save(choice)
        os.environ["BOOP_PROVIDER"] = choice.name
        where = home(path)
        if choice.name == "local":
            io.happy(["got it: my own little brain.",
                      "I'll fetch it (about 1 GB) the first time you ask, or now: boop --download",
                      f"saved to {where} · change it any time: boop --setup"])
            return 0
        if test is None:
            io.say(f"  saved to {where}")
            return 0
        start = time.time()
        try:
            command = io.thinking(test)
        except Exception as e:                                # NetError, ConfigError, anything from a server
            io.sad(["hmm, that didn't work.", str(e)])
            try:
                again = io.ask("pick something else? (y/n)", "y").lower().startswith("y")
            except (EOFError, KeyboardInterrupt):
                again = False
            if not again:
                io.say(f"  kept it in {where}. boop --doctor shows what's wrong; boop --setup to choose again.")
                return 1
            continue
        model = choice.table.get("model") or cfg.PRESETS.get(choice.table.get("preset", ""), {}).get("model", "")
        io.happy(["boop! it works.",
                  f"you said   “{TEST_REQUEST}”",
                  f"I'd run    {command}" + (f"   ({time.time() - start:.1f}s · {choice.label}"
                                           + (f" · {model}" if model else "") + ")" if io.fancy else ""),
                  f"saved to {where} · change it any time: boop --setup",
                  "",
                  "try:  boop find the 5 biggest files here"])
        return 0


def home(path) -> str:
    from .ui import home_path
    return home_path(str(path))


def first_run() -> bool:
    """No config yet, nobody chose a provider some other way, and someone is at the keyboard."""
    if cfg.config_path().exists() or os.environ.get("BOOP_NO_TTY"):
        return False
    if any(os.environ.get(k) for k in ("BOOP_PROVIDER", "BOOP_BACKEND", "BOOP_API_BASE", "BOOP_MODEL")):
        return False
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False
