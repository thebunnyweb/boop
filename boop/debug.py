"""Debug mode: `boop --debug …` or BOOP_DEBUG=1. Every model call is written to debug.log (next to the history)
with what was sent, what came back and how long it took; --debug also prints a summary when boop exits.
API keys are never logged: only the request body, never its headers."""
from __future__ import annotations

import json
import os
import sys
import time

_this_run: list[dict] = []


def on() -> bool:
    return bool(os.environ.get("BOOP_DEBUG"))


def log_file():
    from .picker import history_file
    return history_file().with_name("debug.log")


def record(provider, messages: list[dict], *, raw: str | None = None, error: str | None = None,
           seconds: float = 0.0, meta: dict | None = None) -> None:
    if not on():
        return
    entry = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "provider": getattr(provider, "name", "?"),
             "type": getattr(provider, "type", "?"), "model": getattr(provider, "model", None),
             "seconds": round(seconds, 2), "messages": messages, **(meta or {})}
    entry.update({"reply": raw} if error is None else {"error": error})
    _this_run.append(entry)
    try:
        path = log_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _clip(text: str, n: int = 600) -> str:
    text = text.strip()
    return text if len(text) <= n else text[:n] + f" … (+{len(text) - n} chars, full text in the log)"


def report(out=None) -> None:
    """The summary --debug prints at exit."""
    from .prompt import parse_answer
    from .ui import home_path
    out = out or sys.stderr
    w = lambda label, text: print(f"  {label:<8} {text}", file=out)      # noqa: E731
    print("── boop debug " + "─" * 50, file=out)
    if not _this_run:
        w("model", "not called this time (a shortcut, !command or past run needs no model)")
    for e in _this_run:
        w("provider", f"{e['provider']} ({e['type']}) · {e.get('model') or '-'}" + (f" · {e['url']}" if e.get("url") else ""))
        if e.get("sent"):
            w("sent", " · ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in e["sent"].items()))
        took = [f"{e['seconds']}s"]
        if e.get("finish_reason"):
            took.append(f"finish: {e['finish_reason']}" + ("  ← ran out of max_tokens" if e["finish_reason"] == "length" else ""))
        if e.get("thinking_chars"):
            took.append(f"thinking: {e['thinking_chars']:,} chars (a reasoning model)")
        w("took", " · ".join(took))
        if "error" in e:
            w("error", e["error"])
            continue
        sent_back = e.get("server_reply", e["reply"])
        w("reply", repr(sent_back) if not sent_back.strip() else _clip(sent_back))
        ans = parse_answer(e["reply"])
        w("parsed", ans.command if ans.command else f"no command: {ans.explanation}")
    w("log", home_path(str(log_file())))
