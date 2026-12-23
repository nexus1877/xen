# Xen 2.1 architecture notes

Xen is a harness, not a model. The model is a provider behind one interface;
everything that makes it useful is the harness around it: the plan, the tools, the
loop, the context budget and the record.

## The loop

Plan, act, observe, verify. The executor opens with a `todo` list, then works one
step at a time. Each model turn either produces tool calls or text. Tool calls run
for real in a sandboxed workspace. A failing command produces a repair
instruction with the real output, and the run cannot finish cleanly while a
command it ran is still failing or a plan step is still open.

Read-only tools (`read_file`, `list_dir`, `glob_files`, `grep_files`, `browse`,
`web_search`, `kb_search`) in the same turn run together, because they cannot
conflict. Writes and commands stay ordered, and the transcript keeps the order the
model asked for.

## Why the context window is managed

A run that reads ten files and runs fifteen commands will not fit in any prompt.
`xen2/context.py` measures the conversation in tokens, keeps the system prompt and
the task, keeps the most recent turns whole, and shortens older tool output. What
it drops is summarized into a ledger inside the system prompt, so the model still
knows what it did. The run record keeps everything; the chat does not.

## Why skills are files

A skill is a markdown file with frontmatter: name, description, when_to_use. The
prompt carries a compact index, not the bodies. The body arrives through
`load_skill`, and `find_skill` searches the bodies when the index does not name the
right pack. That keeps 31 skills at about 2.2k characters of prompt instead of 6k,
and it makes a skill something a person can write and review, not a code change.

## Why the report is generated from the record

Models misreport their own work. The record is written by the tools as they run:
each command with its exit code and output, each file with a before and after,
each plan step with its state. The report renders that. `verify_record` then
cross-checks the summary against the record: a claimed test with no successful
matching command becomes an open issue, and so does a plan step that was never
finished.

## The four roles

The planner writes the plan. The executor writes the code and runs it. The critic
sees the files, the commands and the plan state, and returns JSON defects or an
approval; it cannot edit anything, so it has nothing to defend. The verifier runs
only after an approval and asks a different question: is every claim in the
summary actually in the record. One send-back is allowed, then the unverified
claims become open issues.

## Providers

One interface, real backends plus a stub:

- Cloudflare Workers AI through the OpenAI-compatible endpoint. The default
  because it needs no local memory.
- Any OpenAI-compatible endpoint, for OpenAI, OpenRouter, Groq, vLLM or a
  llama.cpp server.
- Local GGUF through llama-cpp-python, offline, text tool protocol when the
  model cannot call tools natively.
- Stub, which scripts the model's words so the harness can be tested end to end
  with no key and no network.

Every provider is wrapped twice: a retry wrapper for transient errors (5xx,
timeouts, dropped streams) with exponential backoff, and an optional fallback
model that takes over when the primary refuses. Quota and auth errors are not
retried blindly; they degrade the run to one model and say so.

## Runs

`xen2/app.py` keeps a run manager. Each run has its own cancel event, its own
subscriber list and its own transcript on disk. A browser that closes does not
kill the run; a run that dies with the process is reported as interrupted, not as
still running. The SSE stream sends a heartbeat so proxies do not drop an idle
connection during a long command.

## Limits

512 MB is the whole process on the free plan. That rules out a local model and
headless Chrome by default, and it is why the model is remote.
