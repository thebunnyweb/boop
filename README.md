# boop 🐶 — nudge your shell

Say what you want in plain English. boop shows you the command. Press Enter to run it.

**Docs & demo: [thebunnyweb.github.io/boop](https://thebunnyweb.github.io/boop)**

![boop in a terminal](https://raw.githubusercontent.com/thebunnyweb/boop/main/docs/boop.gif)

```console
$ boop find pdfs over 10mb in downloads
╭──────────────────────────────────────────────────────────────────────────╮
│ ❯ find pdfs over 10mb in downloads                                       │
╰──────────────────────────────────────────────────────────────────────────╯
  ⏎ run   ⇥ edit   ^Y copy   esc quit                           ~/code/site

  ✦ find ~/Downloads -type f -name '*.pdf' -size +10M
    PDFs bigger than 10 MB in Downloads
    qwen2.5-coder · 0.8s

  from your history
  ↺ find . -name '*.pdf'                                  list pdfs in here
  ↺ du -sh ~/Downloads/*.pdf                            how big are my pdfs
```

The panel opens under your prompt and disappears when you're done, leaving one line: `❯ the command`.
As you type, it fuzzy-searches what you ran before (instant, no model); Enter on **✦ ask boop** asks the
model. Risky commands (deletes, overwrites, force-push, sudo) show a red warning and need you to type `yes`.

- **Runs on your machine.** A small open model (Qwen2.5-Coder 1.5B) via llama.cpp: no account, no API key, nothing leaves your computer. About 1.9 GB, downloaded once.
- **Nothing runs without you.** Enter runs a safe command; anything that deletes, overwrites, force-pushes or needs admin needs you to type `yes`. Those checks are plain rules, not the model, so they don't get creative.
- **Every shell.** zsh, bash, fish and PowerShell on macOS, Linux and Windows (cmd.exe works too, with fewer tricks).

## Four ways in

```bash
boop find big log files                    # 1. one request
boop                                       # 2. English mode: a new panel after each command, esc to leave
cat server.log | boop count errors per hour   # 3. pipe data in
show disk usage sorted   ⌃G                # 4. hotkey: type English at your prompt, press Ctrl+G
```

English mode opens a fresh panel after each command until you press esc. It remembers the last few steps,
so "now zip them" works.

### Keys (on a Mac too: it's always **Control**, never ⌘)

Terminals keep ⌘ for themselves (⌘C copies text in the window), so boop uses Control. Type `?` in the panel to see these.

| Key | Does |
|---|---|
| `⏎` | ask boop, or run the selected command |
| `↑` `↓` (or `ctrl P` `ctrl N`) | move through answers and past runs |
| `tab` | edit the selected command before it runs |
| `ctrl Y` | copy the selected command |
| `ctrl X` | forget the selected past run (`boop --clear-history` forgets them all) |
| `ctrl C` | clear what you typed; on an empty line, leave |
| `esc` | back one step, or leave boop |
| `ctrl G` | **at your normal prompt:** turn the English you typed into a command (the hotkey) |

### Skip the model: `!` and shortcuts

`!` runs anything exactly as typed (`!pwd`, `!git push`): handy inside English mode. Shortcuts are your own words
for commands you type a lot, in `~/.config/boop/config.toml`:

```toml
[shortcuts]
gs = "git status --short"
kp = "lsof -ti tcp:{} | xargs kill"     # kp 3000  →  lsof -ti tcp:3000 | xargs kill
serve = "python3 -m http.server"        # serve 9000 → … http.server 9000 (extra words go at the end)
```

Type the name in the panel, or `boop gs` from anywhere. Neither `!` nor shortcuts ask the model, and both still go
through the safety checks, so `kp 3000` still asks for `yes`.

`BOOP_PLAIN=1` swaps the panel for plain line-by-line prompts. In a pipe, boop shows the model only the first few lines; the whole input goes to the command.

Other handy flags: `boop -p …` prints just the command (for scripts, or `| sh`), `boop -y …` runs safe commands without asking, `boop -x 'tar -xzvf a.tgz'` explains a command.

## It knows your folders

"get all pdfs named naruto from my anime folder" works even when that folder is `~/Media/Anime`. boop keeps a
small index of your folder **names** (never file names or contents), refreshed in the background once a day,
and tells the model only about the folders a request mentions:

```text
Known folders: anime → ~/Media/Anime
```

If one name matches several folders, the panel offers the command for each. The index covers your home folder,
skips hidden folders, caches, `node_modules`, `Library` and the like, and lives in `~/.local/state/boop/`
(`%LOCALAPPDATA%\boop` on Windows). `boop --reindex` rebuilds it now; `BOOP_INDEX_ROOTS` picks other roots;
`BOOP_NO_INDEX=1` turns it off.

## Install

```bash
pipx install "boop-cli[local]"     # with boop's own model, runs on your machine (recommended)
pipx install boop-cli              # without it: use Ollama, a company gateway or any cloud provider
pipx install "boop-cli[all]"       # local model + the Anthropic SDK
```

The base install is pure Python and installs anywhere. The `[local]` extra adds llama.cpp, which compiles
when there's no prebuilt wheel for your platform: on macOS that needs the Xcode command line tools
(`xcode-select --install`); on Windows, use the prebuilt CPU wheel:
`pip install llama-cpp-python --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu`.
No compiler at all? Install plain `boop-cli` and point it at Ollama or a provider (below).

Then choose the model. The first time you run boop it asks; run it again any time with:

![boop setup finding a local MTPLX server, picking a model, then answering in the panel](https://raw.githubusercontent.com/thebunnyweb/boop/main/docs/setup.gif)


```bash
boop --setup
```

It finds model servers already running on your machine (Ollama, LM Studio, MTPLX, vLLM, llama.cpp, Jan),
lists their models, and also offers boop's own offline model and the cloud providers (Gemini's free tier, OpenAI,
Claude, OpenRouter, Groq). It tries your pick on a real request and saves it; the rest of your config is kept.
API keys you paste go into the macOS Keychain (elsewhere: the config file, readable only by you).

```
pick one
   1  MTPLX · http://127.0.0.1:8000/v1 · 2 models
   2  boop's own small model · offline, about 1 GB download, needs boop-cli[local]
   3  Gemini (free tier) · needs an API key
   …
```

Then add the shell integration. It lets `cd`, `export` and history work, and adds the hotkey:

| Shell | Add this line to | Line |
|---|---|---|
| zsh | `~/.zshrc` | `eval "$(boop --init zsh)"` |
| bash | `~/.bashrc` | `eval "$(boop --init bash)"` |
| fish | `~/.config/fish/config.fish` | `boop --init fish \| source` |
| PowerShell | `$PROFILE` | `Invoke-Expression (& boop --init powershell \| Out-String)` |

Hotkey: **Ctrl+G** in every shell, no terminal settings needed. zsh, bash 4+ and fish also take **Alt/Option+Enter**,
but on macOS that only works after turning on "Use Option as Meta key" (Terminal: Settings → Profiles → Keyboard;
iTerm2: Profiles → Keys → Left Option key: Esc+).

Without the integration boop still works, but it runs the command itself, so a `cd` won't stick.


## Offline

With the default local model boop needs no network at all once the model is on disk: the model, the folder
index, your history and the safety checks all run on your machine.

```bash
boop --download        # fetch the model while online (once); after that it works on a plane
boop --doctor          # ✓ model … on disk, works offline
```

For a machine that is never online, copy the `.gguf` file over and point boop at it:
`BOOP_MODEL=/path/to/boop-360m.Q4_K_M.gguf` (or `model = "…"` under `[providers.local]`). Ollama, LM Studio and
llama-server work offline too (`boop --use ollama`); cloud providers of course need the internet.

## Use a different model (any provider)

`boop --setup` handles the common cases. To set things up by hand, run `boop --init-config` and edit
`~/.config/boop/config.toml` (`%APPDATA%\boop\config.toml` on Windows):

```toml
use = "claude"

[providers.claude]
preset = "anthropic"            # pip install "boop-cli[anthropic]"
model = "claude-opus-5-5"
api_key_env = "ANTHROPIC_API_KEY"

[providers.home]
preset = "ollama"
model = "qwen2.5-coder:7b"

[providers.gemini]              # free tier: key from aistudio.google.com → Get API key
preset = "gemini"               # model defaults to gemini-3.5-flash-lite (37/37 on our eval)
api_key_cmd = "security find-generic-password -s boop-gemini -w"   # or api_key_env / api_key

[providers.work]
preset = "openai"               # any OpenAI-compatible API; set base_url for a gateway, vLLM, LiteLLM…
model = "…"
api_key_cmd = "security find-generic-password -s boop-openai -w"    # keys from Keychain, 1Password, pass…
```

**Gemini's free tier** works well for boop (one request per command), with two limits worth knowing:
about 5 requests a minute per model, and Google may use free-tier prompts to improve its products. boop's prompt
holds your request, the current folder's path and the names in it, never file contents.

Presets: `local`, `ollama`, `lmstudio`, `llama-server`, `openai`, `anthropic`, `gemini`, `openrouter`, `groq`,
`mistral`, `deepseek`, `together`, `azure`. `boop --providers` lists them, `boop --use home …` switches for one
run, `BOOP_PROVIDER=home` for a shell.

**Corporate networks.** boop trusts the operating system's certificate store (so CAs your IT department
installed just work), honours `HTTPS_PROXY` / `NO_PROXY`, and takes extras in the config:

```toml
[network]
ca_bundle = "~/certs/corp-root.pem"    # added to the public CAs, not instead of them
proxy = "http://proxy.corp:8080"       # with credentials: http://user:pass@proxy.corp:8080
no_proxy = "localhost,.corp"

[providers.gateway]                    # a company LLM gateway: Azure APIM, Kong, Apigee, LiteLLM, vLLM…
preset = "openai"
base_url = "https://llm.corp.example/v1"
model = "…"
api_key_env = "CORP_LLM_KEY"
api_key_header = "x-api-key"           # when it doesn't take Authorization: Bearer …
headers = { "X-Team" = "platform" }    # any extra headers it wants
network = { client_cert = "~/certs/me.pem", client_key = "~/certs/me.key" }   # when it wants mutual TLS
```

`boop --doctor` checks the key, the proxy, the TLS handshake (and who issued the certificate) and makes one
real request, and says what to change when something fails.

![providers, a corporate CA and boop --doctor](https://raw.githubusercontent.com/thebunnyweb/boop/main/docs/providers.gif)

### Reasoning models (Qwen3, DeepSeek-R1, QwQ, gpt-oss…)

They think out loud before answering: slow, and the thinking can use up the reply before any command comes out.
On a local server boop asks them not to (`enable_thinking: false`, which vLLM, MTPLX, mlx-lm and llama.cpp
understand) and gives them 4096 tokens. `boop --setup` spots a thinking model and asks. By hand:

```toml
[providers.mtplx]
preset = "openai"
base_url = "http://127.0.0.1:8000/v1"
model = "qwen3.6-35b-a3b"
thinking = false                              # answer straight away (the default on local servers)
# thinking = true                             # let it think: 8192 tokens of room
# max_tokens = 16384                          # or set the room yourself
# extra_body = { reasoning_effort = "low" }   # anything else your server takes, sent with every request
```

### When an answer looks wrong: `--debug`

```bash
boop --debug -p check my commits from yesterday
```
```
── boop debug ──────────────────────────────────────────────────
  provider mtplx (openai) · qwen3.6-35b-a3b · http://127.0.0.1:8000/v1/chat/completions
  sent     temperature=0 · max_tokens=4096 · response_format={"type": "json_object"} · chat_template_kwargs=…
  took     41.2s · finish: length  ← ran out of max_tokens · thinking: 14,210 chars (a reasoning model)
  reply    ''
  parsed   no command: the model was still thinking when it hit its limit …
  log      ~/.local/state/boop/debug.log
```

Every exchange (the prompt, the settings sent, the raw reply, timing) also goes to `debug.log`; `BOOP_DEBUG=1` keeps
it on, panel included. Keys are never logged.

## How good is it?

`eval/run_eval.py` runs 34 everyday tasks: files, text, archives, git, and risky deletes. Each one runs the model's command in a throwaway folder and checks the result, so any correct command passes, not one exact string.

```bash
python eval/run_eval.py
```

## Train your own small model

boop ships with a general model, but it's built to run its own fine-tune: SmolLM2-360M, about 270–390 MB, which answers instantly on any CPU.
Everything runs for free on Kaggle:

1. `data/kaggle_data.ipynb` builds the data. tldr-pages examples are rephrased into casual requests by a teacher model, then combined with
   synthetic everyday tasks that are **executed in a sandbox and kept only if they work** (`data/synth.py`).
2. `training/kaggle_train.ipynb` fine-tunes with Unsloth, exports GGUF (Q8_0 and Q4_K_M), pushes to Hugging Face, and scores
   each file on `eval/`.

Then: `export BOOP_MODEL=bunnyweb/boop-360m-gguf BOOP_MODEL_FILE=<file>.gguf`. boop skips the few-shot examples for
fine-tuned models automatically (`BOOP_FEWSHOT=0/1` to force it).

## Develop

```bash
pip install -e ".[dev]" && pytest
BOOP_BACKEND=fake BOOP_FAKE='{"pdf": "find . -name *.pdf"}' boop find pdfs   # UI without a model
```

MIT licence. The default model, Qwen2.5-Coder-1.5B-Instruct, is Apache-2.0.
