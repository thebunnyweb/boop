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
# model names that think out loud before answering (Qwen3, DeepSeek-R1, QwQ, gpt-oss, Magistral, …)
THINKERS = re.compile(r"qwen3|qwq|deepseek-r|\br1\b|-r1|reason|think|gpt-oss|magistral|phi-4-reasoning", re.I)


def ask_thinking(io, model: str) -> dict:
    """A reasoning model: answer straight away (fast, right for shell commands) or think first."""
    if not THINKERS.search(model or ""):
        return {}
    got = io.choose(f"{model} thinks before it answers. For shell commands it should…",
                    [("answer straight away", "fast · recommended"),
                     ("think first", "slower · for tricky asks · more room to think")], 0,
                    label="mode")
    return {"thinking": got == 1}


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

    def choose(self, title: str, rows: list[tuple[str, str]], default: int = 0, *, free: bool = False,
               label: str = "", groups: list[str] | None = None):
        """Index of the pick. Typing text filters (one match picks it); with `free`, text that matches nothing
        comes back as typed (a model name the server didn't list)."""
        options = [f"{a} · {b}" if b else a for a, b in rows]
        shown = options
        while True:
            self.say(f"\n{title}")
            limit = 25
            last = None
            for i, o in enumerate(shown[:limit], 1):
                g = groups[options.index(o)] if groups else None
                if g and g != last:
                    self.say(f"  {g}")
                last = g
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

    def done(self, title: str, value: str) -> None:
        self.say(f"  {title}: {value}")

    def sad(self, lines: list[str]) -> None:
        self.say("\n".join(lines))

    def success(self, command: str, meta: str, where: str) -> None:
        self.happy(["boop! it works.", f"you said   “{TEST_REQUEST}”", f"I'd run    {command}",
                    f"saved to {where} · change it any time: boop --setup", "", "try:  boop find the 5 biggest files here"])


FACE, BLINK, HAPPY, SAD, SNIFF = "(•ᴥ•)", "(-ᴥ-)", "(ᵔᴥᵔ)", "(╥ᴥ╥)", "(•ᴥ•)づ"
WAVE, WAVE2, WINK = "(•ᴥ•)/", "\\(•ᴥ•)", "(-ᴥ•)/"
LOGO = ["█                  ",                          # b o o p, in half blocks: 5 rows, 19 columns
        "█▀▀▄ ▄▀▀▄ ▄▀▀▄ █▀▀▄",
        "█  █ █  █ █  █ █  █",
        "█▄▄▀ ▀▄▄▀ ▀▄▄▀ █▄▄▀",
        "               █   "]
LOGO_GRADIENT = ("#fab387", "#f5c2e7", "#cba6f7")          # peach → pink → mauve
SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
# the panel's palette (Catppuccin Mocha), with boop's warm orange for the face
PALETTE = {"text": "#cdd6f4", "note": "#9399b2", "faint": "#6c7086", "label": "#7f849c", "brand": "#fab387",
           "ok": "#a6e3a1", "warn": "#f38ba8", "accent": "#cba6f7", "band": "#313244"}
LABEL_W = 8                                     # the column the answers line up on: "✓ brain   MTPLX"


def _sgr(hex_: str, bg: bool = False) -> str:
    r, g, b = (int(hex_[i:i + 2], 16) for i in (1, 3, 5))
    if os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit"):
        return f"{48 if bg else 38};2;{r};{g};{b}"
    if max(r, g, b) - min(r, g, b) < 12:                     # a grey: the 256-colour grey ramp is finer
        n = 232 + max(0, min(23, round((r - 8) / 10)))
    else:
        n = 16 + 36 * round(r / 255 * 5) + 6 * round(g / 255 * 5) + round(b / 255 * 5)
    return f"{48 if bg else 38};5;{n}"


class Boop(Plain):
    """boop's own voice: the face, a sniffing nose while it looks around, menus that filter as you type, all in
    the panel's quiet style: everything lines up on one column, the picked row gets a soft band, one line of keys.
    Everything goes to the terminal device, so it works inside the shell integration too."""
    fancy = True

    def __init__(self, term):
        from . import ui
        self.t, self.ui = term, ui
        self.calm = bool(os.environ.get("BOOP_NO_ANIM"))

    # -- colour ----------------------------------------------------------------------------------
    def k(self, text: str, name: str, bold: bool = False) -> str:
        return f"\033[{_sgr(PALETTE[name])}{';1' if bold else ''}m{text}\033[0m"

    def c(self, text: str, code: str) -> str:
        return self.ui.style(text, code)

    def band(self, segs, width: int, on: bool) -> str:
        """One row, padded to `width`; on the picked row the soft background runs edge to edge."""
        out, used = ["\033[" + _sgr(PALETTE["band"], bg=True) + "m" if on else "", " "], 1
        for text, name, bold in segs:
            room = width - used - 1
            if room <= 0:
                break
            if self.ui.text_width(text) > room:
                text = text[:max(0, room - 1)] + "…"
            out.append(f"\033[{_sgr(PALETTE[name])};{1 if bold else 22}m{text}")
            used += self.ui.text_width(text)
        out.append(" " * max(0, width - used))
        return "".join(out) + "\033[0m"

    def say(self, text: str = "") -> None:
        self.t.write(text)

    def typed(self, text: str, name: str = "text") -> None:
        """Types itself out, like someone's there."""
        import time
        if self.calm:
            return self.say(self.k(text, name))
        for ch in text:
            self.t.out.write(self.k(ch, name))
            self.t.out.flush()
            time.sleep(0.012)
        self.t.write()

    def hello(self) -> None:
        """The logo pops in letter by letter, boop waves, a shine runs across it. About a second; BOOP_NO_ANIM
        (or a narrow terminal) just draws the last frame."""
        import time
        if self.t.width < 64:
            self.say()
            self.say(f"  {self.k(WAVE, 'brand')}  {self.k('hi! I’m boop.', 'brand', True)}  "
                     f"{self.k('let’s find me a brain', 'note')}")
            self.say()
            return
        cols = len(LOGO[1])
        drawn = [0]

        def colour(c: int, shine: float | None) -> str:
            if shine is not None and abs(c - shine) < 1.5:
                return "#ffffff"
            t = c / (cols - 1)
            a, b, u = (LOGO_GRADIENT[0], LOGO_GRADIENT[1], t * 2) if t < 0.5 else (LOGO_GRADIENT[1], LOGO_GRADIENT[2], t * 2 - 1)
            return "#" + "".join(f"{round(int(a[i:i + 2], 16) * (1 - u) + int(b[i:i + 2], 16) * u):02x}" for i in (1, 3, 5))

        def frame(upto: int, side: list[str], shine: float | None = None, spark: int | None = None) -> None:
            out = []
            for r, row in enumerate(LOGO):
                art = "".join(f"\033[{_sgr(colour(c, shine))}m{ch}" if ch != " " else " "
                              for c, ch in enumerate(row[:upto])) + "\033[0m" + " " * (cols - min(upto, cols))
                if spark is not None and r == 0:
                    art += " " + (self.k("✦", "brand") if spark % 2 == 0 else self.k("·", "accent"))
                else:
                    art += "  "
                out.append("\033[K   " + art + "  " + (side[r] if r < len(side) else ""))
            if drawn[0]:
                self.t.out.write(f"\033[{drawn[0]}F")
            self.t.out.write("\n".join(out) + "\n")
            self.t.out.flush()
            drawn[0] = len(out)

        hi, line2, line3 = "hi! I’m boop.", "plain English in, shell commands out.", "let’s find me a brain. takes a minute."

        def side(face: str, typed: int = 0, more: int = 0) -> list[str]:
            return ["", f"{self.k(face, 'brand')}  {self.k(hi[:typed], 'brand', True)}",
                    " " * 8 + self.k(line2, "text") if more > 0 else "",
                    " " * 8 + self.k(line3, "note") if more > 1 else "", ""]

        self.say()
        self.t.out.write("\033[?25l")
        try:
            if not self.calm:
                for n in (5, 10, 15, cols):                     # b, o, o, p: pop, pop, pop, pop
                    frame(n, side(""), spark=n // 5)
                    time.sleep(0.08)
                for i, face in enumerate([FACE, WAVE, WAVE2, WAVE, WINK]):
                    frame(cols, side(face), shine=i * 1.2 - 2, spark=i)
                    time.sleep(0.09)
                for n in range(1, len(hi) + 1):                # types its hello while a shine runs across
                    frame(cols, side(WAVE, n), shine=2 + n * (cols / len(hi)), spark=n // 3)
                    time.sleep(0.03)
                frame(cols, side(WAVE, len(hi), 1), spark=1)
                time.sleep(0.12)
            frame(cols, side(FACE if self.calm else WAVE, len(hi), 2), spark=0)
        finally:
            self.t.out.write("\033[?25h")
            self.t.out.flush()
        self.say()

    def _animate(self, fn, frames, min_seconds: float = 0.0):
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
        self.t.out.write("\033[?25l")
        try:
            while not done.is_set() or time.time() - start < min_seconds:
                shown = frames(i, time.time() - start) if callable(frames) else frames[i % len(frames)]
                self.t.out.write("\r\033[K  " + shown)
                self.t.out.flush()
                i += 1
                done.wait(0.1)
                if self.calm and done.is_set():
                    break
        finally:
            self.t.out.write("\r\033[K\033[?25h")
            self.t.out.flush()
        if "e" in box:
            raise box["e"]
        return box.get("v")

    def line(self, mark: str, mark_style: str, label: str, value: str, note: str = "") -> None:
        """✓ label   value   note: the one shape every settled answer takes."""
        self.say(f"  {self.k(mark, mark_style)} {self.k(label.ljust(LABEL_W), 'label')}{self.k(value, 'text', True)}"
                 + (f"   {self.k(note, 'faint')}" if note else ""))

    def sniff(self, fn):
        sniffs = [f"{self.k(f, 'brand')} {self.k(w, 'note')}" for f, w in
                  [(FACE, "sniff"), (SNIFF, "sniff sniff"), (BLINK, "sniff sniff…"),
                   (FACE, "looking for models on this machine")]]
        found = self._animate(fn, sniffs, min_seconds=0.0 if self.calm else 1.1)
        for ch in found or []:
            n = len(ch.models)
            where = ch.table["base_url"].split("//")[1].split("/")[0]
            self.line("✓", "ok", "found", ch.label, f"{where} · {n} model{'s' if n != 1 else ''}")
        if not found:
            self.line("·", "faint", "found", "nothing running", "Ollama, LM Studio, MTPLX… start one and come back")
        return found

    def thinking(self, fn):
        def frame(i, seconds):
            face = BLINK if i % 18 in (0, 1) else FACE
            text = f"trying it: “{TEST_REQUEST}”"
            if seconds >= 8:                                 # say why, before anyone thinks it's stuck
                text += " · big models take a while the first time"
            return (f"{self.k(face, 'brand')} {self.k(SPIN[i % len(SPIN)], 'accent')} {self.k(text, 'note')}"
                    f"  {self.k(f'{seconds:.0f}s', 'faint')}")
        self.say()
        return self._animate(fn, frame)

    def ask(self, prompt: str, default: str = "") -> str:
        got = self.t.line(f"  {self.k('❯', 'accent', True)} {self.k(prompt, 'text')}"
                          + (self.k(f"  {default}", 'faint') if default else "") + "  ")
        if got is None:
            raise KeyboardInterrupt
        return got.strip() or default

    def secret(self, prompt: str) -> str:
        return getpass.getpass(f"  {self.k('❯', 'accent', True)} {prompt}").strip()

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

    def choose(self, title: str, rows: list[tuple[str, str]], default: int = 0, *, free: bool = False,
               label: str = "", groups: list[str] | None = None):
        tw = self.ui.text_width
        query, sel, drawn, top = "", default, 0, 0
        width = max(40, min(80, self.t.width - 1))
        name_w = min(30, max(tw(r[0]) for r in rows) + 3)
        room = 16                                            # rows of list before it scrolls
        self.t.out.write("\033[?25l")                       # the cursor is drawn, at the end of the filter
        try:
            while True:
                shown = [i for i, (n, h) in enumerate(rows) if query.lower() in f"{n} {h}".lower()]
                if sel not in shown:
                    sel = shown[0] if shown else -1
                body, last = [], None
                for i in shown:
                    g = groups[i] if groups else None
                    if g and g != last:
                        if body:
                            body.append((None, ""))
                        body.append((None, "  " + self.k(g, "label")))
                    last = g
                    name, hint = rows[i]
                    segs = [(name, "text", i == sel), (" " * max(1, name_w - tw(name)), "text", False), (hint, "note", False)]
                    body.append((i, " " + self.band(segs, width - 2, i == sel)))
                at = next((n for n, (i, _) in enumerate(body) if i == sel), 0)
                while at > 0 and body[at - 1][0] is None:
                    at -= 1                                  # keep the group's label (and the air above it) with it
                top = min(top, at)
                last_row = next((n for n, (i, _) in enumerate(body) if i == sel), 0)
                top = max(top, last_row - room + 1, 0)
                top = min(top, max(0, len(body) - room))
                filt = (self.k(query, "text") + self.k("▏", "accent") if query
                        else self.k("▏", "accent") + self.k("type to filter", "faint"))
                inner = width - 4                            # the filter sits in a box, like the panel's input
                typed_w = self.ui.text_width(query if query else "▏type to filter") + (1 if query else 0)
                edge = lambda l, r: " " + self.k(l + "─" * inner + r, "label")
                lines = ["", f"  {self.k(title, 'text', True)}", edge("╭", "╮"),
                         " " + self.k("│", "label") + f" {self.k('❯', 'accent', True)} {filt}"
                         + " " * max(0, inner - 3 - typed_w) + self.k("│", "label"), edge("╰", "╯")]
                lines += [b for _, b in body[top:top + room]]
                if not shown:
                    lines.append("  " + self.k("nothing matches" + (" · ⏎ keeps what you typed" if free else ""), "faint"))
                hidden = len(body) - top - room
                keys = [("↑↓", "move"), ("⏎", "pick"), ("esc", "cancel")]
                foot = "  " + "".join(self.k(a, "text", True) + self.k(f" {b}   ", "faint") for a, b in keys)
                if hidden > 0:
                    foot += self.k(f"{hidden} more ↓", "faint")
                lines += ["", foot]
                if drawn:
                    self.t.out.write(f"\033[{drawn}F\033[J")
                out = "\n".join(lines)
                self.t.write(out)
                drawn = out.count("\n") + 1
                try:
                    k = self._key()
                except KeyboardInterrupt:
                    k = "esc"
                pos = shown.index(sel) if sel in shown else 0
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
                        self._settle(drawn, label or title, rows[sel][0])
                        return sel
                    if free and query:
                        self._settle(drawn, label or title, query)
                        return query
                elif len(k) == 1 and k.isprintable():
                    query += k
        finally:
            self.t.out.write("\033[?25h")
            self.t.out.flush()

    def _settle(self, drawn: int, title: str, picked: str) -> None:
        """Replace the menu with one line saying what was picked."""
        self.t.out.write(f"\033[{drawn}F\033[J")
        self.done(title, picked)

    def done(self, title: str, value: str) -> None:
        self.line("✓", "ok", title.rstrip(":?"), value)

    def happy(self, lines: list[str]) -> None:
        self.say()
        self.say(f"  {self.k(HAPPY, 'brand')}  {self.k(lines[0], 'brand', True)}")
        for line in lines[1:]:
            self.say(f"         {self.k(line, 'note')}")

    def success(self, command: str, meta: str, where: str) -> None:
        self.say(f"  {self.k(HAPPY, 'brand')}  {self.k('boop! it works.', 'brand', True)}")
        self.say()
        pad = " " * 9
        self.say(f"{pad}{self.k('you said'.ljust(13), 'label')}{self.k(TEST_REQUEST, 'text')}")
        run_label = "I'd run".ljust(13)
        self.say(f"{pad}{self.k(run_label, 'label')}{self.k(command, 'text', True)}")
        self.say(f"{pad}{' ' * 13}{self.k(meta, 'faint')}")
        self.say(f"{pad}{self.k('saved to'.ljust(13), 'label')}{self.k(where, 'note')}")
        self.say()
        self.say(f"{pad}{self.k('try', 'label')}  {self.k('boop', 'accent', True)} {self.k('find the 5 biggest files here', 'text')}")
        self.say(f"{pad}{self.k('change it any time with', 'faint')} {self.k('boop --setup', 'note')}")

    def sad(self, lines: list[str]) -> None:
        self.say()
        self.say(f"  {self.k(SAD, 'warn')}  {self.k(lines[0], 'text', True)}")
        for line in lines[1:]:
            self.say(f"         {self.k(line, 'warn' if line is lines[1] else 'note')}")
        self.say()


def _pick_model(io, models: list[str], current: str | None = None) -> str:
    if not models:
        return io.ask("model name", current or "")
    if len(models) == 1:
        io.done("model", models[0])
        return models[0]
    start = models.index(current) if current in models else 0
    got = io.choose("Which model?", [(m, "") for m in models], start, free=True, label="model")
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
    entries: list[tuple[str, str, str, Choice | str]] = []       # group, name, hint, what it is
    for ch in local:
        n = len(ch.models)
        entries.append(("on this machine", ch.label, f"private · {n} model{'s' if n != 1 else ''}", ch))
    entries.append(("offline", "boop's own model", "about 1 GB, downloaded once · needs boop-cli[local]",
                    Choice("local", "built-in", {"preset": "local"})))
    for preset, label, _ in CLOUD:
        name, _, note = label.partition(" (")
        entries.append(("cloud", name, (note.rstrip(")") + " · " if note else "") + "needs an API key", preset))
    entries.append(("anything else", "another server", "type its URL: vLLM, LiteLLM, a company gateway…", "url"))
    got = io.choose("Which brain should I think with?", [(n, h) for _, n, h, _ in entries], 0,
                    label="brain", groups=[g for g, *_ in entries])
    picked = entries[got][3]

    if isinstance(picked, Choice):
        if picked.name == "local":
            return picked
        picked.table["model"] = _pick_model(io, picked.models)
        picked.table.update(ask_thinking(io, picked.table["model"]))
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
        table.update(ask_thinking(io, table["model"]))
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
    if isinstance(value, bool):
        return "true" if value else "false"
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
            io.sad(["hmm, that didn't work.", str(e),
                    "boop --debug list files   shows exactly what the model sent back"])
            try:
                again = io.ask("pick something else? (y/n)", "y").lower().startswith("y")
            except (EOFError, KeyboardInterrupt):
                again = False
            if not again:
                io.say(f"  kept it in {where}. boop --doctor shows what's wrong; boop --setup to choose again.")
                return 1
            continue
        model = choice.table.get("model") or cfg.PRESETS.get(choice.table.get("preset", ""), {}).get("model", "")
        io.success(command, f"{time.time() - start:.1f}s · {choice.label}" + (f" · {model}" if model else ""), where)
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
