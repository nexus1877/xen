# Xen 2.0 architecture notes

Xen is a harness, not a model. The model is a provider behind one interface;
everything that makes it useful is the harness around it: skills, tools, the
loop, and the record.

## The loop

Plan, act, observe, verify. Each model turn either produces tool calls or text.
Tool calls run for real in a sandboxed workspace. A failing command produces a
repair instruction with the real output, and the run cannot finish cleanly while
a command it ran is still failing.

## Why skills are files

A skill is a markdown file with frontmatter: name, description, when_to_use.
The prompt carries only the index. The body arrives through `load_skill` when
the agent needs it. That keeps a large library cheap and makes a skill something
a person can write and review, not a code change.

## Why the report is generated from the record

Models misreport their own work. The record is written by the tools as they run:
each command with its exit code and output, each file with a before and after.
The report renders that. `Agent.verify()` then cross-checks the summary against
the record: a claimed test with no successful matching command becomes an open
issue.

## Providers

One interface, three real backends plus a stub:

- Cloudflare Workers AI through the OpenAI-compatible endpoint, with function
  calling. The default because it needs no local memory.
- Any OpenAI-compatible endpoint, for OpenAI, OpenRouter, Groq, vLLM or a
  llama.cpp server.
- Local GGUF through llama-cpp-python, offline, text tool protocol when the
  model cannot call tools natively.
- Stub, which scripts the model's words so the harness can be tested end to end
  with no key and no network.

## Limits

512 MB is the whole process on the free plan. That rules out a local model and
headless Chrome by default, and it is why the model is remote.
