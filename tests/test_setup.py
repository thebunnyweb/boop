"""boop --setup: finds local model servers, saves the choice without losing the rest of the config, tries it."""
import http.server
import json
import threading

import pytest

from boop import config as cfg
from boop import setup


class Server(http.server.BaseHTTPRequestHandler):
    """An MTPLX-like OpenAI-compatible server: /v1/models and /v1/chat/completions."""
    def do_GET(self):
        if self.path == "/v1/models":
            return self._send({"object": "list", "data": [{"id": "qwen3-coder-30b", "owned_by": "mtplx"},
                                                          {"id": "gemma-4-12b", "owned_by": "mtplx"}]})
        self.send_error(404)

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        answer = {"command": "ls -la", "explanation": "lists the files", "risky": False}
        self._send({"choices": [{"message": {"role": "assistant", "content": json.dumps(answer)}}]})

    def _send(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


@pytest.fixture(autouse=True)
def config_file(tmp_path, monkeypatch):
    path = tmp_path / "boop" / "config.toml"
    monkeypatch.setenv("BOOP_CONFIG", str(path))
    for k in ("BOOP_PROVIDER", "BOOP_BACKEND"):
        monkeypatch.delenv(k, raising=False)
    return path


def test_finds_a_running_server_and_names_it_from_its_models(server):
    found = setup.find_local(servers=[(server, f"server{server}", "server"), (1, "nothing", "nothing here")])
    assert len(found) == 1
    assert found[0].name == "mtplx" and found[0].label == "MTPLX"
    assert found[0].models == ["qwen3-coder-30b", "gemma-4-12b"]
    assert found[0].table == {"preset": "openai", "base_url": f"http://127.0.0.1:{server}/v1"}


def test_save_keeps_everything_else(config_file):
    config_file.parent.mkdir(parents=True)
    config_file.write_text('# mine\nuse = "local"\n\n[providers.mtplx]\npreset = "openai"\nmodel = "old"\n\n'
                           '[providers.work]\npreset = "groq"\nmodel = "m"\n\n[shortcuts]\ngs = "git status"\n')
    setup.save(setup.Choice("mtplx", "MTPLX", {"preset": "openai", "base_url": "http://127.0.0.1:8000/v1",
                                                "model": "qwen3-coder-30b"}))
    raw = cfg.load_file()
    assert raw["use"] == "mtplx"
    assert raw["providers"]["mtplx"] == {"preset": "openai", "base_url": "http://127.0.0.1:8000/v1",
                                         "model": "qwen3-coder-30b"}
    assert raw["providers"]["work"]["preset"] == "groq" and raw["shortcuts"] == {"gs": "git status"}
    assert config_file.read_text().startswith("# mine\n")
    assert "old" in config_file.with_name("config.toml.bak").read_text()
    assert cfg.active().model == "qwen3-coder-30b"


def test_first_save_starts_from_the_commented_starter(config_file):
    setup.save(setup.Choice("ollama", "Ollama", {"preset": "ollama", "model": "qwen2.5-coder:7b"}))
    text = config_file.read_text()
    assert "# [providers.claude]" in text and cfg.load_file()["use"] == "ollama"


def test_the_whole_setup_with_a_local_server(server, config_file, monkeypatch):
    monkeypatch.setattr(setup, "LOCAL_SERVERS", [(server, f"server{server}", "server")])
    replies = iter(["1", "gemma"])          # the first entry (the server), then filter the models by typing
    monkeypatch.setattr("builtins.input", lambda prompt="": next(replies))
    tried = []
    assert setup.run(test=lambda: tried.append(cfg.active().model) or "ls -la") == 0
    assert tried == ["gemma-4-12b"]
    raw = cfg.load_file()
    assert raw["use"] == "mtplx" and raw["providers"]["mtplx"]["model"] == "gemma-4-12b"


def test_a_failed_try_offers_another_pick(server, config_file, monkeypatch):
    monkeypatch.setattr(setup, "LOCAL_SERVERS", [(server, f"server{server}", "server")])
    replies = iter(["1", "1", "1", "n"])        # server, qwen3 model, "answer straight away", don't retry
    monkeypatch.setattr("builtins.input", lambda prompt="": next(replies))

    def broken():
        raise RuntimeError("model not loaded")
    assert setup.run(test=broken) == 1
    assert cfg.load_file()["use"] == "mtplx"          # kept, so --doctor can say what's wrong


def test_cancel_changes_nothing(config_file, monkeypatch):
    monkeypatch.setattr(setup, "LOCAL_SERVERS", [])

    def ctrl_c(prompt=""):
        raise KeyboardInterrupt
    monkeypatch.setattr("builtins.input", ctrl_c)
    assert setup.run() == 130 and not config_file.exists()


def test_cli_setup_end_to_end(server, config_file, monkeypatch, capsys):
    """boop --setup with the real answer pipeline against the server."""
    from boop import cli
    monkeypatch.setattr(setup, "LOCAL_SERVERS", [(server, f"server{server}", "server")])
    replies = iter(["1", "1", "2"])             # server, qwen3 model, "think first"
    monkeypatch.setattr("builtins.input", lambda prompt="": next(replies))
    assert cli.main(["--setup", "--shell", "bash"]) == 0
    assert cfg.load_file()["providers"]["mtplx"]["thinking"] is True
    out = capsys.readouterr().out
    assert "I'd run    ls -la" in out and "MTPLX" in out and "boop! it works." in out


def test_first_run_only_with_someone_at_the_keyboard(config_file, monkeypatch):
    assert not setup.first_run()                       # BOOP_NO_TTY in tests
    monkeypatch.delenv("BOOP_NO_TTY")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    config_file.parent.mkdir(parents=True)
    config_file.write_text('use = "local"\n')
    assert not setup.first_run()                       # already configured


def test_thinking_models_are_recognised():
    for name in ("qwen3.6-35b-a3b-mtplx", "deepseek-r1:14b", "QwQ-32B", "gpt-oss-20b"):
        assert setup.THINKERS.search(name), name
    for name in ("qwen2.5-coder:7b", "gemma-4-12b", "llama3.3"):
        assert not setup.THINKERS.search(name), name

