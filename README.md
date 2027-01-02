# Azure RAG Knowledge Assistant

Upload documents (PDF, Word, Excel, CSV), ask questions, get answers grounded in your files
**with citations** that point to the page, spreadsheet rows or section. The interface and the answers
are in Polish. Answers stream token by token, and a LangGraph agent decides when to search, compare
documents or calculate. It runs locally with Docker Compose. The Azure hosting is described in
Terraform but has not been deployed.

**Stack:** FastAPI + Postgres 16 (metadata) · Azure AI Search (hybrid BM25+vector) · Azure OpenAI
(`gpt-4o-mini` or another chat deployment, `text-embedding-3-small` for embeddings) · Azure Blob ·
Next.js 16 + shadcn/ui.

## Preview

[![One-minute demo of the assistant](docs/demo.webp)](docs/demo.mp4)

One minute, recorded on a local run with Azure (click for the sharper MP4). It uploads a PDF and opens
the page that the answer cites. The agent compares two contracts in a table and calculates the
penalties. The assistant says so when the documents hold no answer, and a trace shows the tools and
the time of every answer. The documents are made up, and the blue captions are not part of the app.

![Assistant - main dashboard](docs/screenshot-home.png)

![Chat with grounded answer](docs/screenshot-chat.png)

![Conversation history](docs/screenshot-historia.png)

## Architecture

```mermaid
flowchart TB
    UI["Next.js 16<br/>frontend"]:::client
    Worker["worker<br/>parse → chunk → embed → index"]

    subgraph Backend["FastAPI backend"]
        direction TB
        Routers["routers<br/>documents · query · chat · auth"]
        Agent["LangGraph agent<br/>search · compare · calculator"]
        Retrieval["retrieval<br/>hybrid search"]
        Generation["generation<br/>one search, one answer"]
        Routers --> Agent
        Routers --> Generation
        Agent --> Retrieval
        Generation --> Retrieval
    end

    Redis[("Redis<br/>queue, cache")]:::data
    PG[("Postgres 16<br/>metadata, chats")]:::data
    Blob[("Azure Blob<br/>original files")]:::azure
    Search[("Azure AI Search<br/>hybrid BM25 + vector")]:::azure
    Emb["Azure OpenAI<br/>embeddings"]:::azure
    ChatLLM["Azure OpenAI<br/>chat - gpt-4o-mini"]:::azure

    UI ==>|HTTP| Routers
    Routers --> PG
    Routers --> Blob
    Routers -->|jobs| Redis
    Redis --> Worker
    Worker --> Blob
    Worker --> PG
    Worker --> Emb
    Worker --> Search
    Retrieval --> Emb
    Retrieval --> Search
    Retrieval -->|cache| Redis
    Agent --> ChatLLM
    Generation --> ChatLLM

    classDef client fill:#111827,stroke:#374151,color:#f9fafb
    classDef azure  fill:#0078d4,stroke:#0050a0,color:#ffffff
    classDef data   fill:#326690,stroke:#1f4060,color:#ffffff
```

### Why these parts

| Part | Why it is there | Without it |
|---|---|---|
| Worker | Reading a file can take minutes of CPU and hundreds of MB. In the API that would slow every answer being streamed (see [Load](#load)). It also retries after Azure failures and deletes old logs. | Leave `REDIS_URL` empty too, and files are processed inside the API, without retries and log clean-up. With Redis set, uploads wait for a worker |
| Redis | The queue survives a restart, and replicas share rate limits, the search cache and the list of signed-out sessions. | Works with one replica (leave `REDIS_URL` empty) |
| Agent and classic mode | The agent can search several times, compare and calculate. Classic mode is one search and one answer: fewer model calls, and measured in [Answer quality](#answer-quality). | Classic mode alone answers most questions |
| Private network for Postgres | The database holds conversations and fragments of private files. | A public address behind a firewall rule |
| Terraform | The hosting can be reviewed, tested and removed as one piece. | Manual steps in the portal |

For a handful of users one replica without Redis and without a worker is enough, and cheaper.

### How it works

- **Postgres** stores documents' metadata, conversations, query logs and traces. Saved answers keep
  the fragments they were based on. The full text and its vectors live in Azure AI Search.
- Ingestion runs on a **Redis queue** consumed by a worker process (`python -m app.worker`);
  if Redis is unavailable it falls back to a FastAPI **BackgroundTask**. A job stays recorded in
  Redis until it is done, so a restarted worker finishes what it was doing, and each running job
  holds a lease, so a second worker does not redo it. The worker tries again after a temporary
  Azure failure (throttling, a timeout) and queues again a job that Redis has lost. Asked to stop
  (a deploy, scaling in), it finishes the file in hand first. The document row drives state:
  `pending → processing → indexed | failed`.
- An upload goes to Blob Storage in 4 MB blocks, so a large file is never held whole in the API's
  memory. The worker still loads a file whole to parse it, one file at a time.
- A follow-up question ("and in contract B?") is first rewritten by the model into a question that
  stands alone, and that is what gets searched: one short extra model call per follow-up in
  classic mode. The agent writes its own search queries.
- Delete removes the document row, the Blob original and its AI Search chunks, and blanks the
  text of its fragments in saved answers and query logs. The file name and location stay as a
  label, and so does the answer the model wrote. Deleting a conversation removes its messages
  and the traces of its questions. Query logs hold only questions sent to `/api/query`, not chat.
  Query logs and traces are deleted by the worker once they are older than `LOG_RETENTION_DAYS`.

## Getting started

### Step 1 - Install prerequisites

| Tool | Purpose | Install |
|------|---------|---------|
| [Docker Desktop](https://www.docker.com/products/docker-desktop/) | runs the full stack | docker.com |
| [Git](https://git-scm.com/) | clone the repo | git-scm.com |
| Azure account | OpenAI · AI Search · Blob | [portal.azure.com](https://portal.azure.com) |

### Step 2 - Provision Azure services

Follow [`docs/azure-setup.md`](docs/azure-setup.md) to create:

1. **Azure OpenAI** - deploy `gpt-4o-mini` (chat) and `text-embedding-3-small` (embeddings)
2. **Azure AI Search** - Basic SKU, note the endpoint and API key
3. **Azure Blob Storage** - create a container called `documents`

You will get a set of keys and endpoints - you need them in the next step.

### Step 3 - Clone and configure

```bash
git clone https://github.com/UnuntriDev/Azure-RAG.git
cd Azure-RAG
cp .env.example .env
```

Open `.env` and fill in the values from Step 2:

```env
AZURE_OPENAI_ENDPOINT=https://<your-resource>.openai.azure.com/
AZURE_OPENAI_API_KEY=...
AZURE_OPENAI_CHAT_DEPLOYMENT=gpt-4o-mini
AZURE_OPENAI_EMBEDDING_DEPLOYMENT=text-embedding-3-small
AZURE_SEARCH_ENDPOINT=https://<your-resource>.search.windows.net
AZURE_SEARCH_API_KEY=...
AZURE_STORAGE_CONNECTION_STRING=DefaultEndpointsProtocol=https;...
```

Everything else in `.env` has working defaults for local development.

### Step 4 - Run

```bash
docker compose up --build
```

- Frontend → http://localhost:3000
- Backend health check → http://localhost:8000/api/health

Migrations run on start. Upload a document and ask a question.

> **Port conflict?** Set `BACKEND_PORT` or `FRONTEND_PORT` in `.env`. The allowed origin follows
> `FRONTEND_PORT`, unless `.env` sets its own `CORS_ORIGINS`. Postgres (5432) and Redis (6379) use
> fixed ports, open to this machine only.

### Frontend hot-reload (optional)

If you want live reload while editing the UI, start only the backend in Docker and run the frontend
with Node.js 26 or newer. Port 3000 has to be free, because the backend accepts requests from that
origin only.

```bash
docker compose up --build backend worker
cd frontend && npm install && npm run dev   # in a second terminal, http://localhost:3000
```

## API

List endpoints (`/api/documents`, `/api/query/logs`, `/api/chat`, `/api/traces`) are
cursor-paginated: `{items: [...], next_cursor}` (pass `?cursor=` for the next page).

| Method | Path | |
|--------|------|--|
| POST   | `/api/documents/upload`      | upload PDF/Word/Excel/CSV (multipart) → `{id, filename, status}` |
| GET    | `/api/documents`             | list documents (paginated) |
| GET    | `/api/documents/{id}`        | one document |
| DELETE | `/api/documents/{id}`        | remove from Postgres + Blob + AI Search |
| POST   | `/api/documents/{id}/analyze`| summary, key points, entities, suggested questions |
| POST   | `/api/query`                 | `{question}` → `{answer, sources, latency_ms}` (classic RAG) |
| GET    | `/api/query/logs`            | recent `/api/query` questions (paginated); chat is not logged here |
| POST   | `/api/chat`                  | streaming chat (SSE): `conversation`/`tool`/`delta`/`sources`/`done`/`error` |
| GET    | `/api/chat`                  | list conversations (paginated) |
| GET    | `/api/chat/{id}`             | conversation with messages |
| DELETE | `/api/chat/{id}`             | delete a conversation |
| GET    | `/api/prompts`               | available prompt versions (answer styles) |
| GET    | `/api/traces`                | agent/RAG traces (paginated) · `/{id}` for one |
| POST   | `/api/auth/login`            | exchange Google ID token → HttpOnly session cookie |
| POST   | `/api/auth/logout`           | clear the session cookie and refuse its token from then on |
| GET    | `/api/auth/me`               | current user (from cookie) |
| GET    | `/api/health` · `/api/ready` | liveness · readiness (503 while Postgres is unreachable or an Azure endpoint is not set) |

When `GOOGLE_CLIENT_ID` is set, every `/api/*` route (except `/api/auth/*`, `/api/health` and
`/api/ready`) requires a valid session - sent as an HttpOnly cookie (browser) or
`Authorization: Bearer <id_token>` (curl/Postman). The interactive API docs at
http://localhost:8000/docs are public.

With sign-in on, a request that changes data (POST, PUT, PATCH, DELETE) is refused with 403 when
its `Origin` header is not listed in `CORS_ORIGINS`. That includes "Try it out" in `/docs`, unless
the API's own origin is listed. Requests without an `Origin` header (curl) pass.

## Environment variables

`.env.example` describes every variable. Summary:

| Group        | Keys |
|--------------|------|
| Postgres     | `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `DATABASE_URL`, `DB_SSL_REQUIRE` |
| Azure OpenAI | `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_API_VERSION`, `AZURE_OPENAI_CHAT_DEPLOYMENT`, `AZURE_OPENAI_EMBEDDING_DEPLOYMENT` |
| AI Search    | `AZURE_SEARCH_ENDPOINT`, `AZURE_SEARCH_API_KEY`, `AZURE_SEARCH_INDEX_NAME`, `AZURE_SEARCH_SEMANTIC_CONFIG` (optional) |
| Blob         | `AZURE_STORAGE_CONNECTION_STRING`, `AZURE_STORAGE_ACCOUNT_URL`, `AZURE_STORAGE_CONTAINER` |
| Auth (Google)| `GOOGLE_CLIENT_ID` - empty disables auth (all endpoints public); `ALLOWED_EMAILS` - who may sign in; `SESSION_SECRET` - signs the session cookie |
| Session cookie| `COOKIE_SECURE`, `COOKIE_SAMESITE`, `COOKIE_DOMAIN` - for cross-site prod use `none` + `true` |
| Redis        | `REDIS_URL` - empty disables caching + the queue (the backend then indexes files itself); Docker Compose always sets it |
| Telemetry    | `APPLICATIONINSIGHTS_CONNECTION_STRING` (optional) |
| App          | `CORS_ORIGINS` (exact origins, no `*`), `LOG_LEVEL`, `MAX_UPLOAD_MB`, `HTTPS_REDIRECT`, `LOG_RETENTION_DAYS` (query logs and traces older than this are deleted, default 90) |
| Frontend     | `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_GOOGLE_CLIENT_ID`, `NEXT_PUBLIC_SHOW_TRACES`, `NEXT_PUBLIC_MAX_UPLOAD_MB` (keep equal to `MAX_UPLOAD_MB`; Docker Compose does) |
| Docker Compose | `BACKEND_PORT`, `FRONTEND_PORT` |

> `.env` is gitignored. Never commit real keys; rotate them if they ever leak.

### Authentication

Optional, off by default. Set `GOOGLE_CLIENT_ID` (backend) + `NEXT_PUBLIC_GOOGLE_CLIENT_ID`
(frontend, same value) to require Google sign-in. Google's ID token is verified once, at sign-in,
and exchanged for the app's own signed session token, stored in an **HttpOnly cookie**
(`SameSite`/`Secure` configurable), so scripts cannot read it. The session lasts 12 hours, then
the app returns to the sign-in screen. Signing out ends it at once on every replica when Redis is
configured.

Set `ALLOWED_EMAILS` to a comma-separated list of addresses or whole domains
(`anna@example.com,@example.org`) to decide who gets in. Left empty, **any Google account can sign
in** and use your Azure quota. The list is checked on every request, so removing someone takes
effect at once. Set `SESSION_SECRET` to a long random value shared by all replicas: without it each
process invents its own, and everyone is signed out on every restart or deploy.

`CORS_ORIGINS` must list exact frontend origins. Never use `*`: the server would then accept
credentialed requests from any website. A frontend and API on different sites need
`COOKIE_SAMESITE=none` + `COOKIE_SECURE=true`, and browsers that block third-party cookies (Safari)
still drop that cookie. Host both under one domain (`app.example.com`, `api.example.com`) to avoid it.

With sign-in on, every search is limited to the caller's own documents. Files indexed before this
rule existed, or while sign-in was off, have no owner in the search index: upload them again.
Documents, conversations and traces created while sign-in was off have no owner either, and are
hidden from every signed-in user.

## Adding your first document

Supported formats: **PDF, Word (.docx), Excel (.xlsx), CSV**. Legacy binary `.doc`/`.xls` are
rejected with a clear message (save as `.docx`/`.xlsx`). A file above `MAX_UPLOAD_MB` (50 MB) or
with a name longer than 255 characters is refused at once, with a message in the chat, and no
document is created. A file that is accepted
can still fail while it is indexed, with the reason shown on the Dokumenty page: above 100 MB
unpacked, 20 MB of XML in a Word file, 2000 PDF pages, 20 million spreadsheet cells, 200,000 cells
or a 63-column span in a Word table, 10 million characters of text or 5000 fragments, or when a PDF
takes more than 5 minutes to read. CSV may be UTF-8 or Windows-1250. Every other request body is
limited to 1 MB.

1. Open http://localhost:3000
2. Attach a file with the `+` button. The Dokumenty page shows its status: *Oczekuje*,
   *Przetwarzanie*, *Zaindeksowany*.
3. Ask a question. The chat shows citations as numbers that open the source fragment with its score.
   The model is instructed to answer *"Nie znalazłem tej informacji w dokumentach."* ("I couldn't
   find this information in the documents") when the documents do not contain the answer.

The API returns citations as text, with a Polish label that depends on the format:

| Format | Citation |
|--------|----------|
| PDF    | `[file.pdf, s. 7]` (page) |
| Excel  | `[data.xlsx, arkusz Sales, w. 2–51]` (sheet, rows) |
| CSV    | `[data.csv, wiersze 2–51]` (rows) |
| Word   | `[note.docx, sekcja: Intro]` or `[note.docx, tabela 1]` (section, table) |

## Project structure

```
azure-rag/
├── backend/            # FastAPI: routers, services (ingestion/retrieval/generation/agent/storage),
│                       #   auth, worker (Redis queue), db, alembic, tests
├── frontend/           # Next.js 16 App Router: app/, components/, lib/api.ts, types/api.ts
├── infra/              # Terraform (Container Apps, Postgres, Redis, Key Vault, Static Web App) - see infra/README.md
├── .github/workflows/  # CI (lint, tests, migrations on Postgres, build, terraform); deploys run after CI passes
├── docs/azure-setup.md # az CLI steps to provision the Azure resources
└── docker-compose.yml  # Postgres + Redis + backend + worker + frontend
```

## Code quality

These commands need [uv](https://docs.astral.sh/uv/) and Node.js 26 or newer.

- Backend (`backend/`): `uv run ruff check .` + `uv run ruff format .`
- Tests (`backend/`): `uv run pytest`
- Frontend (`frontend/`): `npm run lint` + `npm test` (citation matching, answer stream)
- Browser tests (`frontend/`): `npm run test:e2e`, after `npx playwright install chromium` (the static
  build with a fake API: sign-in, chat, deleting, upload limit, hydration)
- Infrastructure (`infra/`): `terraform validate` + `terraform test`

**Pre-commit hooks** run the linters and formatters, but not the tests, on `git commit`. ESLint needs
`npm install` in `frontend/` first:

```bash
uv run --directory backend pre-commit install      # once, after cloning
uv run --directory backend pre-commit run --all-files   # run on the whole repo
```

## Answer quality

`backend/app/eval` asks 40 questions about six fictional documents (`corpus/`: two Word contracts
with the same sections and different values, work rules, a price list, 120 orders, a PDF manual).
The company is invented, so the model cannot know the answers. 32 questions have an answer in the
files; 8 sound as if they had one, and the app has to say that it does not know.

Result of one run on 31 December 2026, classic mode, `gpt-4o-mini`, no semantic ranker:

| Metric | Score | How it is scored |
|---|---|---|
| Fragments with the whole answer were found | 32 of 32 | fixed phrases |
| Answer has every expected value | 32 of 32 | fixed patterns |
| Admits that the documents do not say | 8 of 8 | exact sentence |
| Faithfulness | 0.98 | LLM judge |
| Context recall | 0.97 | LLM judge |
| Context precision | 0.81 | LLM judge |
| Answer relevancy | 0.79 | LLM judge |

Read it with care:

- The six files make only 50 fragments. Vector search looks at all of them and the model gets 8, so
  this says little about a library of thousands of fragments.
- The search settings were chosen on these same questions. The earlier ones (5 results, 5 vector
  neighbours) found the answer for 28 of 32.
- The patterns check values, not whole sentences. An answer with the right values and a wrong claim
  next to them, or with "not" before them, still counts. A right answer in other words ("5 years"
  for 60 months) does not. So read every answer that scores 0 before you blame a prompt.
- It covers neither the agent nor scanned or messy files.

```bash
cd backend
uv run python -m app.eval.runner                  # about 230 chat calls
uv run python -m app.eval.runner --compare v1 v2  # two prompt versions
```

Every run creates a search index of its own, `<your index>-eval-<8 characters>`, and deletes it at
the end. A run that is killed leaves it behind.

## Load

`backend/loadtest` measures one backend replica with the 0.5 CPU and 1 GiB it gets in `infra/`.
Postgres, Redis, sign-in and streaming are real; the model and the search are stand-ins with a fixed
delay, so the numbers show what the app adds. Everybody asks three questions in one conversation.
With these delays the fastest possible answer takes 2.75 s. Median answer, on one laptop:

| People chatting at once | Agent (the default) | Classic mode |
|---|---|---|
| 10 | 2.8 - 3.0 s | 2.8 s |
| 20 | 3.5 s | 2.8 s |
| 40 | 6.9 - 7.7 s | 3.6 - 3.8 s |
| 80 (one run) | 13.8 s | 7.5 s |

No answer and no request for the document list failed. The ranges come from three runs on one day;
on other days classic mode took up to almost three times as long.

The limit is the CPU: roughly 100 ms per 100-token answer with the agent and 55 ms in classic mode,
counting everything the replica does meanwhile.
Terraform adds a replica at 20 requests at once, up to three. That number was set before this test,
and it fits: with the agent, 20 people wait 0.8 s longer than the fastest possible and 40 people
4 to 5 s. Here the agent searches once per question; more searches cost more. Azure's own limits
(tokens per minute) are not part of this test.

```bash
docker compose -f backend/loadtest/compose.yml run --build --rm people            # the agent
docker compose -f backend/loadtest/compose.yml run --build --rm people --classic
docker compose -f backend/loadtest/compose.yml down -v
```

## Status

Works locally:

- Ingestion of PDF, Word, Excel and CSV, and hybrid search with citations.
- Streaming chat with saved conversations, optionally limited to attached files.
- Agent with `search_documents`, `compare_documents` (two searches side by side) and `calculator`.
  It gets at most five rounds of tool calls per question, and like classic answers its reply is
  capped at 2048 tokens. `/api/chat` accepts at most 50 `document_ids`.
- Google sign-in, per-user rate limits, Redis cache and ingestion queue.
- Request timeline of each saved chat answer, also one interrupted after it had produced some
  text. Its menu link is hidden until
  `NEXT_PUBLIC_SHOW_TRACES=true`.

Not done yet:

- The Terraform configuration has never been applied to a real subscription and the deploy
  workflows have never run. See `infra/README.md`.
- Sign-in fails in Safari until the app runs on your own domain: Terraform takes `app_domain` and
  `api_domain`, but the DNS records and one certificate command are manual (`infra/README.md`,
  section 4).
- The apps sign in to Postgres as its admin user and to Azure OpenAI, AI Search and Blob with
  keys, not with their managed identity. The connection to Postgres is encrypted, but the
  server's certificate is not verified.
- The API reference at `/docs` is public, also with sign-in on.
- Document analysis reads the first 30 fragments, so it covers only the start of a long file.
- Nobody has signed in with a real Google account in an automated test: the token check runs
  Google's own code with a test key, and the browser tests replace Google's button.
- Migrations run when a new backend revision starts, while the old one still serves. `0008` drops
  columns the previous version still reads: when upgrading a live database, stop the old backend
  and worker first, or they fail (documents, saving answers) until the rollout ends and the old
  worker can mark files it was indexing as failed. `0008` also deletes the query-log rows that
  chat used to write (the questions and answers stay in the conversations); a downgrade does not
  bring them back.
- Worker replicas follow the larger of queued and running jobs, not their sum: with one file
  being indexed, a second one waits until two are queued.
- Rate limits are shared between replicas only when Redis is configured. A caller who is not
  signed in is counted by the last `X-Forwarded-For` entry, which is right behind exactly one proxy.
- Search stems Polish words only in an index created by this version: for an older one, set a new
  `AZURE_SEARCH_INDEX_NAME` and upload the documents again.
- Scanned PDFs fail, because there is no OCR. The first row of an Excel or CSV file is always
  treated as the header.
- Citations are written by the model. One that matches no source is shown as plain text, but a
  real source cited for something it does not say is not detected.
