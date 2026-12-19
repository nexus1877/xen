# Xen on Render

A phone-friendly chat app for Xen, the 1.25M parameter checkpoint, running on a free Render web service. No hosted model, no API key. The model, the backend and the page all live in this folder.

UI reference: **Agent Chat by 21st** — https://21st.dev/@21st/components/agent-chat (the message list + composer shell, rebuilt as plain HTML/CSS/JS so there is no Node build step on a free instance).

## What is in here

```
app.py                     FastAPI app: static page, SSE chat stream, knowledge base endpoint
xen_model.py               numpy loader + sampler for the .npz checkpoint (no torch, no GPU)
db.py                      Supabase/Postgres full text search, with schema introspection
models/xen-mix-5281595e.npz   the checkpoint: 1,245,696 params, char level, vocab 138, context 160
static/index.html          the chat page
static/styles.css          dark, mobile first
static/app.js              streaming, history in localStorage, clear, stop
static/manifest.webmanifest, static/icon.svg   add-to-home-screen icon and manifest
requirements.txt, Dockerfile, render.yaml      deployment
```

## Run it locally

```bash
pip install -r requirements.txt
export DATABASE_URL="postgresql://..."      # optional, the chat works without it
python3 -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. `GET /api/health` reports the loaded model or the exact load error.

## Deploy on Render (free)

1. Push this folder to a GitHub repo (the checkpoint is 4.9 MB, under GitHub's file limit).
2. Render dashboard → **New** → **Web Service** → connect that repo.
3. Name it `xen`. Language: **Docker** (Render picks up the `Dockerfile` automatically). Region: **Frankfurt** (closest free region to the Supabase project in eu-west-1). Instance type: **Free**.
4. Health check path: `/api/health`.
5. Environment variables:
   | key | value |
   | --- | --- |
   | `DATABASE_URL` | your Supabase **pooler** connection string, `postgresql://postgres.<ref>:<password>@aws-0-eu-west-1.pooler.supabase.com:6543/postgres?sslmode=require` |
   | `XEN_MAX_TOKENS` | `160` (raise it for longer replies, costs time) |
   | `XEN_TEMPERATURE` | `0.7` |
   | `XEN_TOP_P` | `0.95` |
6. **Create Web Service**. First build is about 2 minutes (pip install). When the log says `Application startup complete`, open the URL.

`render.yaml` in this folder does the same thing as a Blueprint: Render → **New** → **Blueprint** → pick the repo. It leaves `DATABASE_URL` blank on purpose (`sync: false`), so you fill it in the dashboard once and it is never in git.

On the phone: open the URL in Chrome or Safari, then **Share → Add to Home Screen**. It opens full screen with the dark theme.

## What is slow, honestly

Measured in my sandbox on one core: model load 11 ms, and 36 generated characters in 0.10 s (about 360 chars/s). Render's free instance gets 0.1 CPU, so expect roughly **10 to 30 times slower**, i.e. a 160 character reply lands in about **5 to 15 seconds**, streamed a character at a time so you see it working. Two other free-tier facts:

- The service sleeps after 15 minutes idle. The next request takes about 50 seconds to wake it. The page shows the typing dots while that happens.
- One generation at a time. A second message while Xen is answering gets a clear "still answering" error instead of a frozen page. That is deliberate on a single tenth of a core.

RAM: the checkpoint is 4.9 MB of float32 and the whole process measured 79 MB resident, so it fits in the 512 MB free limit with room to spare.

## The model

`models/xen-mix-5281595e.npz` is his Xen 1.1 checkpoint: 6 layers, 4 heads, d=128, MLP 512, char level with 138 symbols (Latin, digits, punctuation and Arabic), 160 character context, step 820, last training loss 0.949, trained on the mixed Luau + dialogue corpus.

It is a 1.25M parameter char model. It produces short, rough, sometimes wrong text. It is not a chat assistant and it will not write you a working obfuscator. What it does prove is the whole path: a real checkpoint, loaded once at startup, generating token by token into a page on his phone.

The prompt format is Xen's own, from `xen-d043276a.py`: `### SYSTEM` / `### USER` / `### ASSISTANT` blocks. Because the checkpoint context is 160 characters (under Xen's 600 character threshold), the app sends Xen's one-line system prompt — `You are Xen, a coding agent on your machine.` — not the full agent prompt. That is his logic, not mine.

To swap in a bigger checkpoint, drop a `.npz` with the same `meta` record next to it and set `XEN_MODEL_PATH`. The loader reads `V, T, d, H, L, F` from `meta`, so any model trained with the same script works. A bigger context makes multi-turn history useful; at 160 characters the app is effectively answering one message at a time.

## The knowledge base

`POST /api/kb` with `{"q": "luau generic function", "limit": 4}` queries the Supabase database he already loaded (1,552 documents, 37,052 chunks). It does not assume a schema: on the first call it reads `information_schema` for `public.chunks` and `public.documents`, finds the text column, the `tsvector` column if there is one, the foreign key to `documents`, and the url/title columns. Then it runs

```sql
select d.url, d.title, left(c.content, 900), ts_rank_cd(c.fts, websearch_to_tsquery('english', %(q)s))
from chunks c left join documents d on d.id = c.document_id
where c.fts @@ websearch_to_tsquery('english', %(q)s)
order by rank desc limit %(limit)s
```

If the indexed `tsvector` returns nothing it recomputes `to_tsvector('english', content)` on the fly, and if that also returns nothing it falls back to a substring match on the longest word. Errors come back as JSON, never as a hang, so the page can say "knowledge base not connected" instead of pretending.

The page calls this after every reply and shows the top 3 passages under the answer in a collapsible block. Toggle the **KB** button in the header to turn it off.

## API

| method | path | body | returns |
| --- | --- | --- | --- |
| GET | `/` | | the chat page |
| GET | `/api/health` | | `{ok, model:{...}, model_error, load_ms, kb_configured}` |
| GET | `/api/kb/status` | | chunk and document counts, detected schema |
| POST | `/api/kb` | `{q, limit}` | `{ok, mode, took_ms, results:[{url,title,content,rank}]}` |
| POST | `/api/chat` | `{message, history:[{role,text}]}` | `text/event-stream`: `meta`, `token`, `done` (`{text,tokens,seconds}`), or `error` |

## Known limits

- History is stored in the browser only (`localStorage`), so a different device starts empty. Nothing is written to the database.
- The 160 character context means the model does not really follow a conversation. The UI keeps the transcript; the model sees the last ~160 characters of it.
- `numpy` does the forward pass. There is no batching across users and no KV cache on disk; each request re-primes from the prompt.
- The free instance has no persistent disk. The checkpoint ships inside the image, which is why it is in the repo.
