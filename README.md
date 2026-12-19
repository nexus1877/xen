# Xen 2.0

An agent harness that writes code, runs it, reads the output, and fixes what
breaks. It runs on Render's free tier because the model lives on Cloudflare
Workers AI and the box only runs the harness.

| Chat (mobile) | Run report |
| --- | --- |
| ![chat](docs/chat-mobile.png) | ![report](docs/report.png) |

Replies follow the user's language; code, commands and file names stay English.

## What it actually does

```
you: "write a search CLI over data.csv, test it, fix what breaks"
  → plans in one line
  → load_skill(["python", "debugging"])
  → write_file data.csv
  → write_file search.py
  → run_shell python3 search.py --query "roblox script"   → exit 1, KeyError
  → edit_file  Title → title
  → run_shell (same command)                              → exit 0
  → write_file test_search.py
  → run_shell python3 test_search.py                      → exit 0
  → finish(summary, tests_run, open_issues)
  → run report: every file diffed, every command with its exit code
```

The report is built from the execution record, not from the model's memory. If
the model says a test passed, the record shows the command and its exit code, or
the report flags the claim as unproven.

## What came from Strix

[usestrix/strix](https://github.com/usestrix/strix) (Apache-2.0) is the model for
the architecture. The patterns taken:

| Strix pattern | In Xen |
| --- | --- |
| `SKILL.md` knowledge packs loaded on demand | `xen2/skills.py` + `xen2/skills/*/SKILL.md`, `load_skill` tool |
| Skill index in the prompt, bodies pulled in later | `prompt.py`, `system_prompt.jinja` |
| Jinja system prompt assembled per run | `xen2/prompts/system_prompt.jinja` |
| Agent factory / tool wiring in one place | `xen2/app.py` builds provider + registry + skills once |
| Sandbox with resource limits | `xen2/tools/sandbox.py` (RLIMIT_AS, RLIMIT_CPU, process group kill) |
| Browser + proxy inspection + terminal as tools | `browse`, `http_request`, `proxy_log/view/replay`, `run_shell` |
| Structured report of what the run did | `xen2/report.py` |
| Coverage/closure discipline | `Agent.verify()` turns unproven claims into open issues |

No Strix code was copied. Its dependencies (`openai-agents`, `litellm`, Docker
sandboxing, a Go TUI) do not fit a 512 MB instance, so the equivalents are
written fresh against plain `httpx` and the standard library.

## Multi-model thinking (planner / executor / critic)

`XEN_MODE=multi` (the default) runs three roles:

| Role | Model (config, not hardcoded) | Job |
| --- | --- | --- |
| Planner | `XEN_PLANNER_MODEL` = `@cf/zai-org/glm-5.3` | writes the plan: files, order, how to verify, traps |
| Executor | `XEN_EXECUTOR_MODEL` = `@cf/zai-org/glm-5.3` | drives the tools and writes the code |
| Critic | `XEN_CRITIC_MODEL` = `@cf/openai/gpt-oss-120b` | no tools, no code: reviews the diffs, the commands and the exit codes, and returns JSON defects or an approval |

The loop: executor works -> critic reviews -> executor repairs the named defects
-> critic reviews again, up to `XEN_CRITIC_ROUNDS` (default 3). Every round, every
verdict and every defect is in the report, and each defect names the file and the
required change.

`XEN_MODE=single` runs one model. It is a real switch, not a label: the three-model
mode spends the Workers AI daily neuron allowance roughly three times faster. If
the allowance runs out mid-run the team degrades to one model, keeps the work that
was already done, and says so in the UI (a notice in the transcript) and at the
top of the report.

The mode can also be chosen per run from the composer: `3 models` / `1 model`.

## The UI

One HTML file, no build step:

- App shell with a sidebar of past runs (task, status dot, rounds, time). Click one
  to replay its transcript from the saved event stream and open its report. On
  mobile the sidebar is a drawer.
- Run header: status, model mode, turns, elapsed time, report link.
- Streaming transcript with separate visual states: thinking text (muted), tool
  cards (running / ok / failed, expanding to the real input and output), plan
  card, round dividers, critic verdict cards, and the final summary.
- Report page: typography, colourised diffs, commands with exit codes, the
  critic's verdicts per round, open issues.
- PWA: manifest, icons, service worker that caches the shell and never a run.
  `visualViewport` handling keeps the composer above the iOS keyboard.

## Layout

```
xen2/
  app.py            FastAPI: chat UI, SSE stream, run reports
  agent.py          plan → act → observe → verify loop
  config.py         all settings from the environment
  skills.py         skill discovery, index, on-demand loading
  prompt.py         jinja system prompt assembly
  prompts/          system_prompt.jinja
  skills/           7 skill packs (luau-roblox, obfuscated-code, python,
                    web-apps, git, debugging, ai-apps)
  providers/
    base.py         Message / ToolCall / StreamEvent, the only vocabulary
    cloudflare.py   Workers AI (OpenAI-compatible endpoint, function calling)
    openai_compat.py OpenAI, OpenRouter, Groq, vLLM, llama.cpp server
    local_gguf.py   llama-cpp-python, offline fallback
    openai_stream.py one SSE reader for all of the above
    stub.py         scripted provider: the harness with no model at all
  tools/
    sandbox.py      run_shell, run_python (capped, scrubbed, killed on timeout)
    files.py        read/write/edit/apply_patch/glob/grep
    web.py          http_request, browse, proxy_log/view/replay
    kb.py           SQLite FTS5 knowledge base
    core.py         load_skill, note, list_notes, finish
  report.py         markdown report + HTML
  runrecord.py      the record every tool writes to
static/index.html   the whole UI: one file, no build step
tests/test_xen.py   end-to-end proof with the stub provider
Dockerfile, render.yaml, requirements.txt
```

## Run it locally

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

# 1) no key at all: the stub provider proves the harness works
XEN_PROVIDER=stub uvicorn xen2.app:app --port 8000

# 2) with Workers AI
export CLOUDFLARE_ACCOUNT_ID=...
export CLOUDFLARE_API_TOKEN=...
uvicorn xen2.app:app --port 8000
```

Open http://127.0.0.1:8000. Check http://127.0.0.1:8000/api/health for the live
provider, model, skill count and tool list.

Run the tests:

```bash
python3 -m pytest -q tests/
```

A real report from the stub run is in `docs/sample-run-report.md`, and the run
itself is reproducible: the stub provider's tool calls are executed for real in
a temporary workspace.

## Environment

| Variable | Default | Meaning |
| --- | --- | --- |
| `XEN_PROVIDER` | `auto` | `auto`, `cloudflare`, `openai`, `local`, `stub` |
| `CLOUDFLARE_ACCOUNT_ID` | – | Cloudflare account id |
| `CLOUDFLARE_API_TOKEN` | – | token with Workers AI permission |
| `XEN_CF_MODEL` | `@cf/meta/llama-3.3-70b-instruct-fp8-fast` | Workers AI model |
| `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `XEN_OPENAI_MODEL` | – | any OpenAI-compatible endpoint |
| `XEN_LOCAL_MODEL` | – | path to a `.gguf` for offline use |
| `XEN_MAX_STEPS` | `24` | model turns before the run stops |
| `XEN_MEMORY_LIMIT_MB` | `320` | address-space cap per sandboxed command |
| `XEN_TOOL_TIMEOUT` | `90` | seconds per command |
| `XEN_BROWSER_BACKEND` | `http` | `http` (fast) or `chrome` (JavaScript pages) |
| `XEN_WORKSPACE` / `XEN_DATA_DIR` | `/tmp/...` | files the agent writes / runs + reports |
| `XEN_APP_TOKEN` | – | if set, every API call needs `?token=` or `x-xen-token` |
| `XEN_MODE` | `multi` | `multi` (planner/executor/critic) or `single` |
| `XEN_PLANNER_MODEL` / `XEN_EXECUTOR_MODEL` | `@cf/zai-org/glm-5.3` | planner and executor model ids |
| `XEN_CRITIC_MODEL` | `@cf/openai/gpt-oss-120b` | critic model id |
| `XEN_CRITIC_ROUNDS` | `3` | max review rounds before the run stops with an open issue |

`auto` picks Cloudflare when the account id and token are present, then a local
GGUF, then an OpenAI-compatible key, and falls back to the stub. The UI shows
which one is live.

## Deploy to Render

1. Push this repo to GitHub.
2. Render → New → Blueprint → pick the repo. `render.yaml` does the rest.
   (Or New → Web Service → Docker, health check `/api/health`, plan Free.)
3. In the service's Environment tab set `CLOUDFLARE_ACCOUNT_ID` and
   `CLOUDFLARE_API_TOKEN`. `render.yaml` marks them `sync: false`, so they are
   never in the file.
4. Deploy. First boot takes a minute; free instances sleep after idle and cold
   start in about 30 seconds.
5. Open the URL, then `/api/health`. `provider` must say `cloudflare`, not
   `stub`.

### Getting the Cloudflare token

1. dash.cloudflare.com → My Profile → API Tokens → Create Token.
2. Custom token, permission **Account → Workers AI → Read**.
3. Account resources: your account. No IP filtering (it breaks calls from
   Render).
4. Copy it once into Render's env var. Do not commit it, do not paste it in chat.
5. Prove it: open `/api/provider/check`. That makes one tiny real completion and
   returns the model's reply.

## Honest limits

- **Free tier**: 512 MB RAM, one instance, sleeps when idle. The Dockerfile is
  ~200 MB and the process idles around 90-120 MB, so there is headroom for a
  command at 280 MB but not for a local model.
- **Browser**: the default backend is HTTP + HTML parsing. `chrome` needs a
  Chrome binary in the image (~300 MB more and ~200 MB RAM per page), so it is
  off by default on the free plan.
- **Local GGUF**: works, but a model that fits in 512 MB does not reason well.
  The honest answer from measurement: 0.5B quantized models produce broken
  Arabic. Use Workers AI for real work.
- **Proxy**: `proxy_log/view/replay` records and replays every request the agent
  makes. It is not a MITM proxy with a CA certificate; that needs a client
  configured to trust it, which a remote sandbox cannot be.
- **Sandbox**: process-level isolation with rlimits, not a container per command.
  Good enough for the agent's own code; not a multi-tenant security boundary.

## License

Apache-2.0. The Strix project is Apache-2.0 as well; the patterns are borrowed,
the code is not.
