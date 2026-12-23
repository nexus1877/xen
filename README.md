# Xen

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
  → todo ["write data.csv", "write search.py", "run it", "test it"]
  → load_skill(["python", "debugging"])
  → write_file data.csv
  → write_file search.py
  → run_shell python3 search.py --query "roblox script"   → exit 1, KeyError
  → edit_file  Title → title
  → run_shell (same command)                              → exit 0
  → write_file test_search.py
  → run_shell python3 test_search.py                      → exit 0
  → finish(summary, tests_run, open_issues)
  → run report: the plan and its state, every file diffed, every command with
    its exit code, the critic's verdicts, the verifier's claims
```

The report is built from the execution record, not from the model's memory. If
the model says a test passed, the record shows the command and its exit code, or
the report flags the claim as unproven.

## What is new in this release

Everything below is in the code, not in the prose.

| Change | Why it matters |
| --- | --- |
| **A plan the run has to keep** (`todo`, `todo_update`) | The steps are visible in the chat and in the report. Open steps become open issues when the run calls `finish`, so a half-finished job cannot look finished. |
| **Context window management** (`xen2/context.py`) | Long runs used to grow until the model got a truncated prompt or a 400. Tool output is now compacted on a token budget, with a ledger of what was dropped kept in the system prompt. |
| **Parallel read-only tools** | `read_file`, `list_dir`, `glob_files`, `grep_files`, `web_search`, `browse`, `kb_search` in one turn run together; writes stay ordered. Fewer turns, same record. |
| **Provider retries and a fallback model** | A 503 or a dropped stream no longer kills a run: transient errors are retried with backoff, and `XEN_FALLBACK_MODEL` takes over when the primary model refuses. Auth and quota errors are never retried blindly. |
| **Real cancellation** | `POST /api/runs/{id}/cancel` stops the loop between steps, kills the running process group, and writes the report with status `cancelled`. The UI has a stop button. |
| **Runs survive the browser** | The transcript is written to disk as it streams, and the run keeps going if the tab closes. Reopen it from the sidebar. A run that died with the process shows as `interrupted` instead of pretending to be live. |
| **SSE heartbeats** | Idle connections during a long command are no longer dropped by proxies: the stream sends a `ping` every 15 seconds. |
| **SSRF hardening** (`xen2/tools/web.py`) | Hostnames are resolved and checked on every redirect hop, not just the first URL, so a public name pointing at `169.254.169.254` is refused. |
| **Better text tool protocol** | Nested JSON inside a tool call, several blocks in one turn, and bare JSON objects are all parsed; the old regex broke on any `{` inside an argument. |
| **Tool argument coercion** | `"limit": "10"` and `"replace_all": "true"` reach the handler as an int and a bool instead of failing. |
| **`web_search`** | The agent can find a page when it does not have the URL. `XEN_SEARCH_BACKEND=none` turns it off. |
| **A cheaper skill index** | 31 skill packs in about 2.2k characters instead of 6k, plus `find_skill` to search the bodies. That is roughly 950 tokens saved on every turn. |
| **The critic sees the code** | Small files are passed whole to the critic and the verifier, not just their diffs, so "this function does not handle the empty case" is a finding it can actually make. |
| **Repair rounds keep their memory** | A repair round continues the previous attempt's conversation instead of starting over, so the executor does not re-read files it already read. |
| **A real step budget** | `XEN_MAX_TOTAL_STEPS` caps the whole run, including every critic round, instead of each round getting a fresh budget. |
| **One run at a time per session** | Different sessions no longer block each other; `XEN_MAX_CONCURRENT_RUNS` decides how many runs share the box. |
| **No comments anywhere** | Every docstring, code comment and comment banner is gone from the project, and new code is written without them. |

## Products

Six products run on the same harness, each with its own job, its own tool set,
its own prompt and its own checked deliverable. They are not modes of one chat:
each one produces a specific artifact and the code checks that artifact before it
calls the run delivered.

| Product | Job | Deliverable | The check |
| --- | --- | --- | --- |
| **Xen Code Builder** | build a working project from a spec | files, the command that runs them, exit codes | files exist, something ran green |
| **Xen Auto Debugger** | reproduce a failure, find the cause, fix it | root cause, patch, before/after exit codes, regression test | the failing command later exits 0, `root_cause` is written, a test ran |
| **Xen Code Reviewer** | review code without touching it | `review.json`: severity, file, line, why, fix | the JSON parses, every finding has all five fields, no source file was edited |
| **Xen Test Engineer** | write tests that can fail | test files, a green run, a mutation check | a test file exists, the suite is green, and one test was seen going red on a deliberate break |
| **Xen Project Planner** | turn a goal into milestones | `plan.json`: milestones, tasks, estimates, verify, risks | every milestone has tasks and a way to verify it |
| **Xen Web Researcher** | answer a question from the live web | `brief.md` plus `sources.json` | at least two sources from two domains, and the brief cites them |

Each product has a restricted tool set. The reviewer cannot edit code; the planner
cannot run a shell. The product's prompt states the artifact it must write and the
evidence it must produce, and the runner re-reads the workspace afterwards to
check it, so a confident summary cannot stand in for the artifact.

Status is one of `delivered`, `delivered_with_gaps` (the gaps are listed, with the
reason) or `failed`.

### From the terminal

```bash
python3 -m xen2.products list
python3 -m xen2.products run code-reviewer --request "review app.py"
python3 -m xen2.products run auto-debugger --request-file bug.txt --json --out report.md
```

Exit codes: `0` delivered, `2` delivered with gaps, `1` failed. Progress goes to
stderr, the deliverable and the run report go to stdout.

### From the API and the UI

`GET /api/products` lists them; `POST /api/products/{slug}` with
`{"request": "..."}` streams the same SSE events as a chat run, plus a
`deliverable` event at the end. In the UI, pick a product on the empty screen, or
open `/?product=code-reviewer`.

## Multi-model thinking (planner / executor / critic / verifier)

`XEN_MODE=multi` (the default) runs four roles:

| Role | Model (config, not hardcoded) | Job |
| --- | --- | --- |
| Planner | `XEN_PLANNER_MODEL` = `@cf/zai-org/glm-5.3` | writes the plan: files, order, how to verify, traps |
| Executor | `XEN_EXECUTOR_MODEL` = `@cf/zai-org/glm-5.3` | drives the tools and writes the code |
| Critic | `XEN_CRITIC_MODEL` = `@cf/openai/gpt-oss-120b` | no tools, no code: reviews the files, the commands and the exit codes, and returns JSON defects or an approval |
| Verifier | `XEN_VERIFIER_MODEL` = `@cf/mistralai/mistral-small-3.1-24b-instruct` | runs after an approval: checks each claim in the summary against the record, and sends the run back once if a claim has nothing behind it |

The loop: executor works, critic reviews, executor repairs the named defects,
critic reviews again, up to `XEN_CRITIC_ROUNDS` (default 3). Every round, every
verdict and every defect is in the report, and each defect names the file and the
required change.

`XEN_MODE=single` runs one model. It is a real switch: the multi-model mode
spends the Workers AI daily neuron allowance roughly three times faster. If the
allowance runs out mid-run the team degrades to one model, keeps the work that
was already done, and says so in the UI and at the top of the report.

The mode can also be chosen per run from the composer: `3 models` / `1 model`.

## Tools

| Tool | What it does |
| --- | --- |
| `todo`, `todo_update` | the plan for this run, and its state |
| `run_shell`, `run_python` | sandboxed execution: rlimits, scrubbed env, process-group kill, timeout |
| `read_file`, `write_file`, `edit_file`, `apply_patch` | the file layer; `edit_file` tolerates whitespace drift and names the closest line when a match fails |
| `list_dir`, `glob_files`, `grep_files` | orientation and search, with optional context lines |
| `web_search`, `browse`, `http_request` | the web, guarded against private addresses on every hop |
| `proxy_log`, `proxy_view`, `proxy_replay` | inspect and replay every request the run made |
| `kb_search`, `kb_add` | SQLite FTS5 knowledge base over `knowledge/` |
| `load_skill`, `find_skill`, `note`, `list_notes` | working memory and skill loading |
| `finish` | ends the run, and turns open plan steps into open issues |

Tools tagged read-only run in parallel within a turn. Everything else runs in
order, and every call is recorded.

## The UI

One HTML file, no build step:

- Sidebar of past runs with a filter, status dot, rounds and time. Live runs are
  marked and can be reopened while they are still going.
- Run header: status, mode, models, turns, elapsed time, tokens, a Stop button
  and the report link.
- Streaming transcript with separate visual states: thinking text (muted), a plan
  checklist that updates as steps finish, tool cards (running / ok / failed,
  expanding to the real input and output), round dividers, critic and verifier
  cards, compaction notices, and the final summary.
- Report page: typography, colourised diffs, commands with exit codes, the plan,
  the critic's verdicts per round, the verifier's claims, open issues.
- PWA: manifest, icons, a service worker that caches the shell and never a run.
  `visualViewport` handling keeps the composer above the iOS keyboard.

## Layout

```
xen2/
  app.py            FastAPI: chat UI, SSE stream, run manager, reports
  agent.py          plan, act, observe, verify loop
  team.py           planner, executor, critic, verifier
  context.py        token budget and conversation compaction
  budget.py         step and token budget shared across rounds
  config.py         every setting, from the environment
  skills.py         skill discovery, index, search, on-demand loading
  prompt.py         jinja system prompt assembly
  prompts/          system, planner, critic and verifier prompts
  skills/           31 skill packs (luau, obfuscated code, python, web,
                    debugging, security, sql, docker, ...)
  providers/
    base.py         Message / ToolCall / StreamEvent, the only vocabulary
    cloudflare.py   Workers AI (OpenAI-compatible endpoint)
    gemini.py       Google AI Studio free tier (OpenAI-compatible endpoint)
    openai_compat.py OpenAI, OpenRouter, Groq, vLLM, llama.cpp server
    local_gguf.py   llama-cpp-python, offline fallback
    openai_stream.py one SSE reader for all of the above
    retry.py        retries, a fallback model and a fallback provider
    stub.py         scripted provider: the harness with no model at all
  tools/
    base.py         schema, coercion, registry, read-only flag
    sandbox.py      run_shell, run_python (capped, scrubbed, killable)
    files.py        read/write/edit/patch/list/glob/grep
    web.py          search, browse, http, proxy inspector, SSRF guard
    kb.py           SQLite FTS5 knowledge base
    core.py         todo, skills, notes, finish
  products/
    base.py         Product, ProductRunner, the deliverable contract
    definitions.py  the six products: tools, prompt, check, extraction
    prompts/        one prompt per product
    cli.py          python3 -m xen2.products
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

XEN_PROVIDER=stub uvicorn xen2.app:app --port 8000
```

That runs the whole harness with no key and no network: the stub provider supplies
the words, every tool call executes for real in a temporary workspace.

With Workers AI:

```bash
export CLOUDFLARE_ACCOUNT_ID=...
export CLOUDFLARE_API_TOKEN=...
uvicorn xen2.app:app --port 8000
```

Open http://127.0.0.1:8000. `/api/health` shows the live provider, the models per
role, the skill count, the tools and any running run. `/api/provider/check?role=critic`
makes one tiny real call to that role's model, which is the fastest way to catch a
model id that no longer exists.

Run the tests:

```bash
python3 -m pytest -q tests/
```

A real report from the stub run is in `docs/sample-run-report.md`, and the run
itself is reproducible: the stub provider's tool calls are executed for real in a
temporary workspace.

## Environment

| Variable | Default | Meaning |
| --- | --- | --- |
| `XEN_PROVIDER` | `auto` | `auto`, `cloudflare`, `gemini`, `openai`, `local`, `stub` |
| `CLOUDFLARE_ACCOUNT_ID` | - | Cloudflare account id |
| `CLOUDFLARE_API_TOKEN` | - | token with Workers AI permission |
| `XEN_CF_MODEL` | `@cf/meta/llama-3.3-70b-instruct-fp8-fast` | Workers AI model for single-model runs |
| `XEN_FALLBACK_MODEL` | - | second model id used when the primary refuses |
| `XEN_FALLBACK_PROVIDER` | - | second provider used when the primary errors, refuses or runs out of quota: `gemini`, `openai`, `cloudflare` |
| `GEMINI_API_KEY` | - | free key from https://aistudio.google.com/apikey |
| `XEN_GEMINI_MODEL` | `gemini-helium` | Gemini model for every role; `gemini-3.8-flash` and `gemini-3.5-flash-lite` are also on the free tier |
| `XEN_GEMINI_BASE_URL` | `https://generativelanguage.googleapis.com/v1beta/openai` | Gemini's OpenAI-compatible base |
| `XEN_GEMINI_PLANNER_MODEL` / `..._EXECUTOR_MODEL` / `..._CRITIC_MODEL` / `..._VERIFIER_MODEL` | - | per-role Gemini overrides |
| `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `XEN_OPENAI_MODEL` | - | any OpenAI-compatible endpoint |
| `XEN_LOCAL_MODEL` | - | path to a `.gguf` for offline use |
| `XEN_MAX_STEPS` | `24` | model turns in one round |
| `XEN_MAX_TOTAL_STEPS` | `0` | turns for the whole run, all rounds included; 0 means no cap |
| `XEN_MAX_TOTAL_TOKENS` | `0` | token cap for the whole run; 0 means no cap |
| `XEN_CONTEXT_TOKENS` | `14000` | prompt budget before old tool output is compacted |
| `XEN_CONTEXT_KEEP_RECENT` | `6` | recent messages never compacted |
| `XEN_COMPACT_TOOL_CHARS` | `600` | size a compacted tool output is cut to |
| `XEN_PROVIDER_RETRIES` | `2` | retries for transient provider errors |
| `XEN_RETRY_BASE_DELAY` | `0.8` | first backoff, doubled per attempt |
| `XEN_RUN_TIMEOUT` | `1800` | seconds before a run is stopped |
| `XEN_MAX_CONCURRENT_RUNS` | `1` | runs allowed to execute at once |
| `XEN_HEARTBEAT_SECONDS` | `15` | SSE ping interval |
| `XEN_MEMORY_LIMIT_MB` | `320` | address-space cap per sandboxed command |
| `XEN_TOOL_TIMEOUT` | `90` | seconds per command |
| `XEN_MAX_WRITE_BYTES` | `2000000` | largest single `write_file` |
| `XEN_WEB_TIMEOUT` / `XEN_WEB_MAX_BYTES` | `30` / `2000000` | web fetch limits |
| `XEN_SEARCH_BACKEND` | `duckduckgo` | `duckduckgo` or `none` |
| `XEN_BROWSER_BACKEND` | `http` | `http` (fast) or `chrome` (JavaScript pages) |
| `XEN_WORKSPACE` / `XEN_DATA_DIR` | `/tmp/...` | files the agent writes / runs + reports |
| `XEN_APP_TOKEN` | - | if set, every API call needs `?token=` or `x-xen-token` |
| `XEN_MODE` | `multi` | `multi` (planner/executor/critic/verifier) or `single` |
| `XEN_PLANNER_MODEL` / `XEN_EXECUTOR_MODEL` | `@cf/zai-org/glm-5.3` | planner and executor model ids |
| `XEN_CRITIC_MODEL` / `XEN_VERIFIER_MODEL` | `@cf/openai/gpt-oss-120b` / `@cf/mistralai/mistral-small-3.1-24b-instruct` | reviewer model ids |
| `XEN_CRITIC_ROUNDS` | `3` | review rounds before the run stops with an open issue |

`auto` picks Cloudflare when the account id and token are present, then Gemini,
then a local GGUF, then an OpenAI-compatible key, and falls back to the stub. The
UI shows which one is live and which provider stands behind it.

Set `XEN_FALLBACK_PROVIDER=gemini` with a `GEMINI_API_KEY` and a Workers AI failure
(quota, 5xx, a dropped stream, a model that refuses) continues on Gemini in the
same run instead of ending it. The run report marks that run as degraded.

## API

| Route | What it does |
| --- | --- |
| `POST /api/chat` | run a task, streamed as SSE: `start`, `plan`, `todos`, `round`, `text`, `tool_start`, `tool_result`, `critic`, `verifier`, `notice`, `compact`, `meta`, `report`, `done`, `ping` |
| `POST /api/runs/{id}/cancel` | stop a live run |
| `GET /api/products` / `POST /api/products/{slug}` | the six products, and one product run streamed as SSE |
| `GET /api/runs` | run index, live runs included |
| `GET /api/runs/{id}` / `/events` / `/markdown` | one run: record, transcript, report |
| `GET /report/{id}` | the rendered report page |
| `GET /api/health`, `/api/config`, `/api/skills`, `/api/provider/check` | state and diagnostics |

## Deploy to Render

1. Push this repo to GitHub.
2. Render, New, Blueprint, pick the repo. `render.yaml` does the rest.
3. In the service's Environment tab set `CLOUDFLARE_ACCOUNT_ID` and
   `CLOUDFLARE_API_TOKEN`. They are marked `sync: false`, so they are never in the file.
4. Deploy. First boot takes a minute; free instances sleep after idle and cold
   start in about 30 seconds.
5. Open the URL, then `/api/health`. `provider` must say `cloudflare`, not `stub`.

### Getting the Cloudflare token

1. dash.cloudflare.com, My Profile, API Tokens, Create Token.
2. Custom token, permission Account, Workers AI, Read.
3. Account resources: your account. No IP filtering (it breaks calls from Render).
4. Copy it once into Render's env var. Do not commit it, do not paste it in chat.
5. Prove it: open `/api/provider/check`. That makes one tiny real completion and
   returns the model's reply.

## Honest limits

- **Free tier**: 512 MB RAM, one instance, sleeps when idle. The Dockerfile is
  about 200 MB and the process idles around 90 to 120 MB, so there is headroom for
  a command at 280 MB but not for a local model.
- **Compaction is lossy.** Old tool output is shortened to stay inside the
  context window. The files and the record keep everything; the conversation does
  not. A run that needs an output from 30 turns ago should have written it down.
- **Browser**: the default backend is HTTP plus HTML parsing. `chrome` needs a
  Chrome binary in the image (about 300 MB more and 200 MB RAM per page), so it is
  off by default on the free plan.
- **Local GGUF**: works, but a model that fits in 512 MB does not reason well. The
  honest answer from measurement: 0.5B quantized models produce broken Arabic. Use
  Workers AI for real work.
- **Proxy**: `proxy_log` / `proxy_view` / `proxy_replay` record and replay every
  request the agent makes. It is not a MITM proxy with a CA certificate; that
  needs a client configured to trust it, which a remote sandbox cannot be.
- **Sandbox**: process-level isolation with rlimits, not a container per command.
  Good enough for the agent's own code; not a multi-tenant security boundary.
- **`web_search`** scrapes DuckDuckGo's HTML endpoint. It breaks when they change
  the page, and it is off if you set `XEN_SEARCH_BACKEND=none`.

## License

Apache-2.0. The Strix project is Apache-2.0 as well; the patterns are borrowed,
the code is not.
