"""The panel: opens under your prompt, takes only the rows it needs, and goes away when you're done.

╭──────────────────────────────────────────────────────────────────────────╮
│ ❯ my commits from yesterday                                              │
╰──────────────────────────────────────────────────────────────────────────╯
  ⏎ run   ⇥ edit   ^Y copy   esc quit                              ~/code/site

  ✦ git log --since=yesterday.midnight --until=today.midnight
        --author="$(git config user.name)" --oneline
    your commits from yesterday, one per line
    qwen3.6 · 1.2s

  from your history
  ↺ git log --since=yesterday --oneline          list my commits from yesterday

Typing filters what you ran before (fuzzy, instant, no model). Enter on the first row asks the model.
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .highlight import tokens
from .shortcuts import direct, suggestions
from .ui import IS_WINDOWS, Terminal, home_path, text_width

SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
BODY_MAX = 12               # rows under the prompt before the list scrolls
MAX_WIDTH = 100             # columns; a wide terminal gets a panel, not a banner
MAX_HISTORY = 500

# Catppuccin Mocha-ish: soft pastels on a dark terminal. prompt_toolkit maps these down to 256 or 16 colours
# when the terminal can't do true colour (Apple Terminal), so they stay readable everywhere.
THEME = {
    "text": "#cdd6f4", "box": "#7f849c", "note": "#9399b2", "faint": "#6c7086", "label": "#7f849c bold", "key": "#bac2de bold",
    "accent": "#cba6f7", "answer": "#a6e3a1 bold", "prompt": "#cba6f7 bold", "placeholder": "#585b70 italic",
    "sel": "bg:#313244", "hit": "#fab387 bold", "warn": "#f38ba8", "quote": "#bac2de italic",
    "sh.cmd": "#89b4fa bold", "sh.flag": "#f9e2af", "sh.string": "#a6e3a1", "sh.path": "#94e2d5",
    "sh.op": "#f38ba8 bold", "sh.var": "#eba0ac", "sh.num": "#fab387", "sh.arg": "#cdd6f4",
}


# ---- what you ran before ----------------------------------------------------------------------

def history_file() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or (os.environ.get("LOCALAPPDATA") if IS_WINDOWS else None) \
        or str(Path.home() / ".local" / "state")
    return Path(base) / "boop" / "history.jsonl"


def load_runs() -> list[dict]:
    """Newest first, one row per command."""
    try:
        lines = history_file().read_text(encoding="utf-8").splitlines()[-MAX_HISTORY:]
    except OSError:
        return []
    seen, out = set(), []
    for line in reversed(lines):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("command") and r["command"] not in seen:
            seen.add(r["command"])
            out.append(r)
    return out


def record_run(request: str, command: str) -> None:
    try:
        history_file().parent.mkdir(parents=True, exist_ok=True)
        with history_file().open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"request": request, "command": command, "cwd": os.getcwd(),
                                 "ts": int(time.time())}) + "\n")
    except OSError:
        pass


def forget_run(command: str) -> None:
    """Drop every past run of this command (a wrong answer shouldn't keep coming back)."""
    try:
        lines = history_file().read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    keep = []
    for line in lines:
        try:
            if json.loads(line).get("command") == command:
                continue
        except ValueError:
            pass
        keep.append(line)
    history_file().write_text("".join(l + "\n" for l in keep), encoding="utf-8")


def fuzzy(query: str, text: str) -> tuple[int, list[int]] | None:
    """fzf-ish: every query character in order. Higher score for runs and word starts; None if no match."""
    q, t = query.lower().replace(" ", ""), text.lower()
    if not q:
        return 0, []
    pos, score, last = [], 0, -2
    i = 0
    for ch in q:
        i = t.find(ch, i)
        if i < 0:
            return None
        score += 3 if i == last + 1 else 1
        score += 2 if i == 0 or not t[i - 1].isalnum() else 0
        pos.append(i)
        last, i = i, i + 1
    return score - (pos[-1] - pos[0]) // 4, pos


# ---- the panel ----------------------------------------------------------------------------------

@dataclass
class Item:
    kind: str                       # "ask" | "answer" | "past" | "direct" (no model) | "fill" (needs words)
    command: str = ""
    request: str = ""
    explanation: str = ""
    hits: list[int] = field(default_factory=list)   # matched positions in `request`


@dataclass
class Result:
    action: str                     # "run" | "copy"
    command: str
    request: str


# Every key is Control, never ⌘: terminals keep Cmd for themselves (Cmd+C copies text in the terminal window).
HELP = [("⏎ · ↑ ↓", "ask boop or run the selected command · move through the list"),
        ("tab", "edit the selected command before running it"),
        ("ctrl Y · ctrl X", "copy the selected command · forget a past run"),
        ("ctrl C", "clear what you typed (on an empty line: leave)"),
        ("!pwd", "run anything exactly as typed: no model"),
        ("esc", "back, or leave boop")]


def pick(term: Terminal, *, ask, warnings_for, cwd: str, shell: str, model: str,
         query: str = "", auto_ask: bool = False, preload=None, shortcuts: dict | None = None) -> Result | None:
    """Open the panel. `ask(request) -> Answer`, `warnings_for(command) -> [str]`. None means esc/Ctrl-D."""
    from prompt_toolkit.application import Application, get_app
    from prompt_toolkit.buffer import Buffer
    from prompt_toolkit.document import Document
    from prompt_toolkit.input import create_input
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import HSplit, Layout, VSplit, Window
    from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
    from prompt_toolkit.output import create_output
    from prompt_toolkit.styles import Style

    runs = load_runs()
    shortcuts = shortcuts or {}
    st = dict(items=[], sel=0, mode="search", busy=None, error="", answer=None, took=None, asked_for=None)
    #  mode: search (typing a request) | edit (changing a command) | confirm (risky: type yes)

    if preload:
        threading.Thread(target=preload, daemon=True).start()     # load the model while you type

    def width() -> int:
        try:
            return min(MAX_WIDTH, get_app().output.get_size().columns)
        except Exception:
            return 80

    def refresh_items() -> None:
        q = buf.text.strip()
        st["help"] = q == "?"
        items = []
        d = direct(q, shortcuts)
        if d:                                            # !cmd or a shortcut: runs without the model
            items.append(Item("direct", d[0], q, d[1]))
        for name, template in suggestions(q, shortcuts):
            items.append(Item("fill", template, name, f"your shortcut “{name}”"))
        if st["answer"] is not None and st["asked_for"] == q:
            items.append(st["answer"])
            items += st.get("alts", [])
        elif q and not q.startswith("!") and not st["help"]:
            items.append(Item("ask", request=q))
        scored = []
        for r in runs:
            m = fuzzy(q, r.get("request", "")) if q else (0, [])
            m2 = fuzzy(q, r["command"]) if q and m is None else None
            if m is None and m2 is None:
                continue
            score, hits = m if m is not None else (m2[0] - 1, [])
            scored.append((-score, len(scored), Item("past", r["command"], r.get("request", ""), hits=hits)))
        items += [it for *_, it in sorted(scored)[:40]] if q else [it for *_, it in scored[:40]]
        st["items"], st["sel"] = items, 0

    def selected() -> Item | None:
        return st["items"][st["sel"]] if st["items"] else None

    def start_ask() -> None:
        q = buf.text.strip()
        if not q or st["busy"]:
            return
        st["busy"], st["error"] = time.monotonic(), ""

        def work():
            try:
                ans = ask(q)
                if ans.command:
                    st["answer"] = Item("answer", ans.command, q, ans.explanation)
                    st["alts"] = [Item("answer", c, q, note) for c, note in getattr(ans, "alternatives", [])]
                    st["asked_for"] = q
                else:
                    st["error"] = ans.explanation or "no command for that, try rewording it"
            except Exception as e:                      # keep the panel alive whatever the model does
                st["error"] = str(e) if type(e).__name__ in ("NetError", "SystemExit") else f"{type(e).__name__}: {e}"
            st["took"] = time.monotonic() - st["busy"]
            st["busy"] = None
            if buf.text.strip() == q:
                refresh_items()
            app.invalidate()

        threading.Thread(target=work, daemon=True).start()

    def choose(it: Item, app_) -> None:
        if it.kind == "fill":                            # a shortcut that wants words after it, or a longer name
            text = it.request + (" " if "{}" in it.command else "")
            buf.document = Document(text, len(text))
            if "{}" not in it.command:
                choose(Item("direct", it.command, it.request, it.explanation), app_)
            return
        if it.kind == "ask" and it.request.lower() in ("exit", "quit", "q", ":q"):
            app_.exit(result=None)
            return
        if it.kind == "ask":
            start_ask()
            return
        if warnings_for(it.command):
            st["mode"], st["pending"] = "confirm", it
            buf.document = Document("", 0)
            return
        app_.exit(result=Result("run", it.command, it.request or buf.text.strip()))

    buf = Buffer(document=Document(query, len(query)), multiline=False,
                 on_text_changed=lambda _: refresh_items() if st["mode"] == "search" else None)
    keys = KeyBindings()

    @keys.add("enter")
    def _(e):
        if st["mode"] == "confirm":
            it = st["pending"]
            if buf.text.strip().lower() == "yes":
                e.app.exit(result=Result("run", it.command, it.request))
            else:
                back_to_search()
            return
        if st["mode"] == "edit":
            cmd = buf.text.strip()
            if cmd:
                it = Item("answer", cmd, st["edit_of"].request, "edited by you")
                st["mode"] = "search"
                choose(it, e.app)
            return
        it = selected()
        if it:
            choose(it, e.app)

    @keys.add("tab")
    def _(e):
        it = selected()
        if st["mode"] == "search" and it and it.kind != "ask":
            st["mode"], st["edit_of"] = "edit", it
            buf.document = Document(it.command, len(it.command))

    @keys.add("c-x")
    def _(e):
        it = selected()
        if it and it.kind == "past" and st["mode"] == "search":
            forget_run(it.command)
            runs[:] = [r for r in runs if r["command"] != it.command]
            refresh_items()

    @keys.add("c-y")
    def _(e):
        it = selected()
        if it and it.kind != "ask" and st["mode"] == "search":
            e.app.exit(result=Result("copy", it.command, it.request))

    for k in ("up", "c-p", "c-k"):
        @keys.add(k)
        def _(e):
            if st["items"]:
                st["sel"] = max(0, st["sel"] - 1)

    for k in ("down", "c-n", "c-j"):
        @keys.add(k)
        def _(e):
            if st["items"]:
                st["sel"] = min(len(st["items"]) - 1, st["sel"] + 1)

    def back_to_search():
        q = st.get("asked_for") or ""
        st["mode"] = "search"
        buf.document = Document(q, len(q))
        refresh_items()

    @keys.add("escape", eager=True)
    def _(e):
        if st["mode"] != "search":
            back_to_search()
        else:
            e.app.exit(result=None)

    @keys.add("c-c")
    @keys.add("c-d")
    def _(e):
        if st["mode"] != "search":
            back_to_search()
        elif buf.text:
            buf.reset()
        else:
            e.app.exit(result=None)

    # ---- drawing ----------------------------------------------------------------------------------
    # No box. A prompt line, then only the rows there is something to say on, then one quiet line of keys.
    # Every content row is ` ` + band + ` `; the selected item's band gets a soft background, edge to edge,
    # and the text inside a band lines up with the prompt and the keys (column 2).

    warn_cache: dict[str, list[str]] = {}

    def warns(cmd: str) -> list[str]:
        if cmd not in warn_cache:
            warn_cache[cmd] = warnings_for(cmd) if cmd.strip() else []
        return warn_cache[cmd]

    def rows_left() -> int:
        try:
            r = get_app().output.get_size().rows
        except Exception:
            r = 24
        return max(3, min(BODY_MAX, r - 6))

    def clip(frags, w):
        """Cut fragments to w columns, ending in … when something was cut. Returns (frags, width used)."""
        out, used = [], 0
        for style_, text in frags:
            for ch in text:
                cw = text_width(ch)
                if used + cw > w:
                    while out and used > w - 1:               # room for the …
                        used -= text_width(out[-1][1])
                        out.pop()
                    return out + [("class:faint", "…")], used + 1
                out.append((style_, ch))
                used += cw
        return out, used

    def spread(left, right, w):
        """Left-aligned fragments with a note pushed to the right edge, dropped when there isn't room."""
        lw = sum(text_width(t) for _, t in left)
        rw = sum(text_width(t) for _, t in right)
        if right and lw + 3 + rw <= w:
            return left + [("", " " * (w - lw - rw))] + right
        return clip(left, w)[0]

    def cmd_frags(command, on):
        return [(f"{s} bold", t) for s, t in tokens(command)] if on else tokens(command)

    def request_frags(it, room):
        req = it.request if text_width(it.request) <= room else it.request[:max(1, room - 1)] + "…"
        return [("class:hit" if k in it.hits else "class:note", ch) for k, ch in enumerate(req)]

    def label(text, note=""):
        return (None, lambda w, on: [("class:label", text)] + ([("class:faint", f"  {note}")] if note else []))

    def gap():
        return (None, lambda w, on: [])

    def answer_lines(k, it):
        """boop's answer: the command (wrapped, never cut), what it does, then who answered and how fast."""
        out = []
        parts = _wrap_command(it.command, width() - 10)
        if len(parts) > 4:
            parts = parts[:3] + [parts[3] + " …"]
        for n, part in enumerate(parts):
            out.append((k, (lambda part, n: lambda w, on:
                            ([("class:answer", "✦ ")] if n == 0 else [("", "    ")]) + cmd_frags(part, True))(part, n)))
        for line in _wrap(it.explanation, width() - 10)[:2]:
            out.append((k, (lambda line: lambda w, on: [("", "  "), ("class:text", line)])(line)))
        for warning in warns(it.command):
            out.append((k, (lambda x: lambda w, on: [("", "  "), ("class:warn", f"⚠ {x}")])(warning)))
        if not it.explanation.startswith("edited"):
            took = f" · {st['took']:.1f}s" if st.get("took") is not None else ""
            out.append((k, lambda w, on: [("", "  "), ("class:faint", f"{model}{took}")]))
        return out

    def one_line(k, it):
        def draw(w, on):
            if it.kind == "ask":
                if st["busy"]:
                    ch = SPIN[int(time.monotonic() * 12) % len(SPIN)]
                    secs = time.monotonic() - st["busy"]
                    return spread([("class:answer", f"{ch} "), ("class:text", "asking "), ("class:accent", model),
                                   ("class:faint", " …")], [("class:faint", f"{secs:.1f}s")], w)
                return spread([("class:answer", "✦ "), ("class:text bold" if on else "class:text", "Ask boop  "),
                               ("class:quote", f"“{it.request}”")], [("class:faint", "⏎")], w)
            if it.kind in ("direct", "fill"):
                note = it.explanation + (" · type what goes in {}" if it.kind == "fill" and "{}" in it.command else "")
                return spread([("class:accent", "» ")] + cmd_frags(it.command, on), [("class:note", note)], w)
            if it.kind == "answer":                            # the same answer, for another folder
                where = it.explanation[len("same, "):] if it.explanation.startswith("same, ") else it.explanation
                return spread([("class:faint", "↳ ")] + cmd_frags(it.command, on), [("class:note", where)], w)
            left = [("class:faint", "↺ ")] + cmd_frags(it.command, on)
            room = w - sum(text_width(t) for _, t in left) - 3
            if it.request and room >= 8:
                return spread(left, request_frags(it, min(room, w // 2)), w)
            return clip(left, w)[0]
        return (k, draw)

    def body():
        """[(item index or None, draw(w, on))] for everything under the prompt."""
        if st.get("help"):
            out = [(None, (lambda k, what: lambda w, on: [("class:key", f"{k:<17}"), ("class:note", what)])(k, what))
                   for k, what in HELP]
            out.append(gap())
            out.append((None, lambda w, on: [("class:faint", "your shortcuts: "), ("class:text", ", ".join(sorted(shortcuts)))]
                        if shortcuts else [("class:faint", "add your own under [shortcuts] in ~/.config/boop/config.toml")]))
            out.append((None, lambda w, on: [("class:faint", "at your normal prompt: type English, press "),
                                             ("class:key", "ctrl G")]))
            return out
        if st["mode"] == "confirm":
            it = st["pending"]
            out = [(None, (lambda part, n: lambda w, on: ([("class:warn", "⚠ ")] if n == 0 else [("", "    ")]) +
                           cmd_frags(part, True))(part, n)) for n, part in enumerate(_wrap_command(it.command, width() - 10))]
            out += [(None, (lambda x: lambda w, on: [("", "  "), ("class:warn", x)])(x)) for x in warns(it.command)]
            out += [gap(), (None, lambda w, on: [("class:faint", "type "), ("class:key", "yes"),
                                                 ("class:faint", " and ⏎ to run it anyway, esc to go back")])]
            return out
        if st["mode"] == "edit":
            out = [(None, lambda w, on: [("class:note", "editing · ⏎ runs your version · esc goes back")])]
            out += [(None, (lambda x: lambda w, on: [("", "  "), ("class:warn", f"⚠ {x}")])(x)) for x in warns(buf.text)]
            return out

        out, last = [], None
        items = st["items"]
        n_past = sum(1 for it in items if it.kind == "past")
        for k, it in enumerate(items):
            g = {"direct": "now", "fill": "now", "ask": "answer"}.get(it.kind, it.kind)
            if it.kind == "answer" and k and items[k - 1].kind == "answer":
                g = "alts"
            if g != last:
                if out:
                    out.append(gap())
                if g == "alts":
                    out.append(label("other folders"))
                elif g == "past":
                    out.append(label("recent" if not buf.text.strip() else "from your history",
                                     f"{n_past}" if n_past > 3 and buf.text.strip() else ""))
                elif g == "now" and len(items) > 1:
                    out.append(label("no model needed"))
                last = g
            if g == "answer" and it.kind == "answer":
                out += answer_lines(k, it)
            else:
                out.append(one_line(k, it))
                if it.kind == "ask" and st["busy"] and time.monotonic() - st["busy"] > 8:
                    out.append((k, lambda w, on: [("", "  "), ("class:faint", "big models take a while the first time")]))
            if it.kind == "ask" and st["error"] and not st["busy"]:
                for line in _wrap(st["error"], width() - 10)[:3]:
                    out.append((None, (lambda line: lambda w, on: [("", "  "), ("class:warn", line)])(line)))
        if not items and st["error"]:
            out += [(None, (lambda line: lambda w, on: [("class:warn", line)])(line)) for line in _wrap(st["error"], width() - 8)[:3]]
        return out

    def visible():
        """The slice of body() that fits, scrolled so the selected item (and its label) is all on screen."""
        lines, room = body(), rows_left()
        if len(lines) <= room:
            st["top"] = 0
            return lines
        mine = [n for n, (k, _) in enumerate(lines) if k is not None and k == st["sel"]] or [0]
        first = mine[0]
        while first and lines[first - 1][0] is None:           # keep its label (and the gap before it) with it
            first -= 1
        top_ = st.get("top", 0)
        top_ = min(top_, first)
        if mine[-1] >= top_ + room:
            top_ = mine[-1] - room + 1
        st["top"] = max(0, min(top_, len(lines) - room))
        return lines[st["top"]:st["top"] + room]

    def render_body():
        w = width()
        band = w - 2                                          # 1 column of margin on each side
        out = []
        for k, draw in visible():
            on = k is not None and k == st["sel"] and st["mode"] == "search"
            frags, used = clip(draw(band - 2, on), band - 2)
            line = [("", " ")] + frags + [("", " " * (band - 2 - used + 1))]
            if on:
                line = [(f"{s} class:sel".strip(), t) for s, t in line]
            out += [("", " ")] + line + [("", "\n")]
        return out[:-1] if out else []

    def render_keys():
        w = width()
        if st["mode"] == "confirm":
            keys_ = [("yes ⏎", "run"), ("esc", "back")]
        elif st["mode"] == "edit":
            keys_ = [("⏎", "run"), ("esc", "back")]
        elif st.get("help"):
            keys_ = [("⌫", "back"), ("esc", "quit")]
        else:
            it = selected()
            keys_ = [("⏎", "ask" if it is None or it.kind == "ask" else "run")]
            if it and it.kind != "ask":
                keys_ += [("⇥", "edit"), ("^Y", "copy")]
            if it and it.kind == "past":
                keys_ += [("^X", "forget")]
            keys_ += ([("?", "keys")] if not buf.text.strip() else []) + [("esc", "quit")]
        for drop in ("? keys", "^X forget", "^Y copy", "⇥ edit"):       # narrow terminal: the least needed go first
            if sum(text_width(f"{k} {what}   ") for k, what in keys_) + 2 <= w:
                break
            keys_ = [kw for kw in keys_ if f"{kw[0]} {kw[1]}" != drop]
        left, used = [("", "  ")], 2
        for k, what in keys_:
            left += [("class:key", k), ("class:faint", f" {what}   ")]
            used += text_width(f"{k} {what}   ")
        room = min(w // 3, w - used - 2)
        if room >= 12:
            where = _short_path(home_path(cwd), room)
            left += [("", " " * (w - used - text_width(where) - 2)), ("class:faint", where)]
        return left

    # Where you type is a box, like a chat input: you always know where your words go. Its border takes the
    # mode's colour: quiet while you type, mauve while you edit a command, red while it waits for "yes".
    def box_style():
        return {"search": "class:box", "edit": "class:accent", "confirm": "class:warn"}[st["mode"]]

    def prompt_frags():
        sign, style_ = {"search": ("❯ ", "class:prompt"), "edit": ("✎ ", "class:accent"),
                        "confirm": ("yes? ", "class:warn")}[st["mode"]]
        return [(box_style(), "│ "), (style_, sign)]

    def box_edge(left, right):
        return lambda: [(box_style(), left + "─" * max(0, width() - 2) + right)]

    from prompt_toolkit.filters import Condition
    from prompt_toolkit.layout.dimension import Dimension
    from prompt_toolkit.layout.processors import AfterInput, ConditionalProcessor

    hint = ConditionalProcessor(AfterInput("describe a command in plain English", style="class:placeholder"),
                                Condition(lambda: not buf.text and st["mode"] == "search"))
    rows = [Window(FormattedTextControl(box_edge("╭", "╮")), height=1),
            VSplit([Window(FormattedTextControl(prompt_frags), dont_extend_width=True, height=1),
                    Window(BufferControl(buf, input_processors=[hint]), height=1),
                    Window(FormattedTextControl(lambda: [(box_style(), " │")]), width=2, height=1)]),
            Window(FormattedTextControl(box_edge("╰", "╯")), height=1),
            Window(FormattedTextControl(render_keys), height=1),                 # the keys, right under the box
            Window(height=lambda: Dimension.exact(1 if visible() else 0)),
            Window(FormattedTextControl(render_body), height=lambda: Dimension.exact(len(visible())),
                   dont_extend_height=True)]

    from prompt_toolkit.output.color_depth import ColorDepth

    panel = VSplit([HSplit(rows, width=lambda: Dimension.exact(width())), Window()])
    true_colour = os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit")   # exact colours, not the nearest of 256
    app = Application(color_depth=ColorDepth.TRUE_COLOR if true_colour else None,
        layout=Layout(panel, focused_element=buf), key_bindings=keys, full_screen=False,
        erase_when_done=True, refresh_interval=0.1, mouse_support=False,
        input=create_input(stdin=term.inp), output=create_output(stdout=term.out),
        style=Style.from_dict(THEME))
    refresh_items()
    if auto_ask and query.strip():
        app.pre_run_callables.append(start_ask)
    return app.run()




def _short_path(path: str, room: int) -> str:
    """~/code/projects/site/api → …/site/api when it doesn't fit."""
    if text_width(path) <= room:
        return path
    parts = path.split(os.sep)
    while len(parts) > 1 and text_width("…" + os.sep + os.sep.join(parts)) > room:
        parts.pop(0)
    short = "…" + os.sep + os.sep.join(parts)
    return short if text_width(short) <= room else "…" + path[-(room - 1):]


def _wrap(text: str, w: int) -> list[str]:
    out, line = [], ""
    for word in (text or "").split():
        if line and text_width(line) + 1 + text_width(word) > w:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}" if line else word
    return out + ([line] if line else [])


def _wrap_command(cmd: str, w: int) -> list[str]:
    """A long command over several lines, broken at spaces where it can be (never changes the command)."""
    out, rest = [], cmd
    while text_width(rest) > w > 10:
        nice = max(rest.rfind(sep, 0, w) for sep in (" -", " | ", " && ", " || ", " ; "))   # before a flag or a pipe
        cut = nice if nice > w // 2 else rest.rfind(" ", 0, w)
        cut = cut if cut > w // 3 else w
        out.append(rest[:cut])
        rest = rest[cut:].lstrip(" ") if rest[cut:cut + 1] == " " else rest[cut:]
    return out + [rest]

