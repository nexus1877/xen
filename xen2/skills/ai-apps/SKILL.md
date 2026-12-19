---
name: ai-apps
description: What an LLM app actually is, and how to make one that is useful instead of a demo that breaks.
when_to_use: Building an AI feature, a chat app, an agent, a RAG search, or choosing a model.
tags: [llm, agents, rag, prompt, workers-ai]
---

# Building an AI app

An LLM app is four things, and the model is only one of them:

1. **Knowledge** - what the model is allowed to know: a prompt, retrieved
   documents, tool results.
2. **Model** - the thing that generates text and decides on actions.
3. **Tools** - what it can actually do: run code, read a file, call an API.
4. **Loop** - how it goes from a request to a checked result.

Most "the AI is dumb" problems are a missing 1, 3 or 4, not a weak model.

## Prompt structure that holds up

```
You are <role>. <one sentence of purpose>.

## Rules
- <hard constraint, e.g. "never claim a command passed without its output">
- <output shape>

## Context
<the facts, retrieved passages, file contents>

## Task
<the actual request, last>
```

Put the stable part first (cacheable) and the changing part last. Keep the
rules short and testable: a rule the model cannot violate detectably is
decoration.

## Context budget

Every model has a context window: tokens in + tokens out must fit. Rules:

- Count before you send. Rough estimate: 1 token ≈ 4 characters of English, and
  Arabic costs more per word than English.
- Never paste a whole repository. Retrieve the relevant file, then read the part
  you need.
- Truncate tool output in the middle, not at the end: the first lines carry the
  command, the last lines carry the error.
- Keep the conversation history short: the last few turns plus a summary.

## Retrieval (RAG) in one page

1. **Chunk** documents into 500-2000 character pieces on paragraph boundaries.
2. **Index** them: SQLite FTS5 is enough for thousands of pages and needs no
   model at all. Embeddings help when the query words do not appear in the text.
3. **Search** at request time, take the top 3-8 chunks.
4. **Answer** with the chunks in context, and require citations.

```python
import sqlite3

db = sqlite3.connect("kb.sqlite")
db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5(title, body)")
db.execute("INSERT INTO docs VALUES (?, ?)", ("page 1", text))
rows = db.execute(
    "SELECT title, snippet(docs, 1, '[', ']', ' ... ', 20) FROM docs WHERE docs MATCH ? ORDER BY rank LIMIT 5",
    (query,),
).fetchall()
```

FTS5 matches words, not meaning. That is a feature: it is fast, explainable, and
it does not hallucinate.

## Tool calling

Give the model a JSON schema per tool, run the tool yourself, feed the result
back. Two rules keep this from lying:

- The model's claim that it ran something is not evidence. Only your execution
  record is.
- If a tool fails, tell the model the exact output. Do not summarise it into
  "it failed".

Small local models often cannot emit valid tool calls. Either use a model with
native function calling, or define a text protocol (a fenced JSON block per
turn) and parse it. Test the parser with the model's real output, not with a
perfect example you wrote.

## Choosing a model

| Constraint | Choice |
| --- | --- |
| No GPU, small RAM | a hosted API: Workers AI, OpenAI, OpenRouter |
| Offline, 512 MB | a 0.5-1B GGUF, quantized to Q4, and accept weaker reasoning |
| Best quality per dollar | a mid-size hosted model with function calling |
| Arabic well | models trained on Arabic-heavy data; test before trusting |

Quantization trade: Q4_K_M keeps most quality at ~4 bits per weight; Q2 is much
smaller and noticeably dumber. Measure: same prompt, same test set, compare.

## Failure modes to design against

- **Hallucinated tool results** - the model says "done" without a tool call.
  Fix: verify in code, not in the prompt.
- **Looping** - same failing action forever. Fix: a step budget and a repair
  instruction with the real error.
- **Context overflow** - the request grows until it fails. Fix: truncate and
  summarise.
- **Silent degradation** - the provider starts returning errors mid-stream.
  Fix: surface the error in the UI, never a fake success.
- **Cost surprise** - a retry loop that calls a paid model 200 times. Fix: cap
  steps, log tokens, show the total.

## Shipping checklist

- [ ] A health endpoint that says which provider and model is live.
- [ ] A one-call probe that proves the key works, separate from chat.
- [ ] Streaming, with errors visible to the user.
- [ ] A step cap and a timeout on every tool.
- [ ] The run recorded: model, tokens, tools called, result.
- [ ] A fallback path when the provider is down or unconfigured.
