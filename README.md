# Azure RAG Knowledge Assistant

Upload documents (PDF, Word, Excel, CSV), ask questions, get answers grounded in your files
**with citations** (`[file.pdf, p. 7]`, `[data.xlsx, sheet Sales, rows 10-60]`, `[note.docx, section: Intro]`).
Answers stream token by token, and a LangGraph agent decides when to search, compare documents or
calculate. It runs locally with Docker Compose. The Azure hosting is described in Bicep but has not
been deployed.

**Stack:** FastAPI + Postgres 16 (metadata) · Azure AI Search (hybrid BM25+vector) · Azure OpenAI
(`gpt-4o-mini` or another chat deployment, `text-embedding-3-small` for embeddings) · Azure Blob ·
Next.js 15 + shadcn/ui.

## Preview

![Assistant - main dashboard](docs/screenshot-home.png)

![Chat with grounded answer](docs/screenshot-chat.png)

![Conversation history](docs/screenshot-historia.png)

## Architecture

```mermaid
flowchart TB
    UI["Next.js 15<br/>frontend"]:::client

    subgraph Backend["FastAPI backend"]
        direction TB
        Routers["routers<br/>documents · query · chat · auth"]
        Ingestion["ingestion<br/>parse → chunk → embed → index"]
        Retrieval["retrieval<br/>hybrid search"]
        Generation["generation<br/>prompt + answer"]
        Routers --> Ingestion
        Routers --> Retrieval
        Routers --> Generation
    end

    PG[("Postgres 16<br/>metadata, chats")]:::data
    Blob[("Azure Blob<br/>original files")]:::azure
    Search[("Azure AI Search<br/>hybrid BM25 + vector")]:::azure
    Emb["Azure OpenAI<br/>embeddings"]:::azure
    ChatLLM["Azure OpenAI<br/>chat - gpt-4o-mini"]:::azure

    UI ==>|HTTPS| Routers
    Routers --> PG
    Ingestion --> Blob
    Ingestion --> Emb
    Emb --> Search
    Retrieval --> Search
    Generation --> ChatLLM

    classDef client fill:#111827,stroke:#374151,color:#f9fafb
    classDef azure  fill:#0078d4,stroke:#0050a0,color:#ffffff
    classDef data   fill:#326690,stroke:#1f4060,color:#ffffff
```

- **Postgres** stores documents' metadata, conversations, query logs and traces. Saved answers keep
  the fragments they cite. The full text and its vectors live in Azure AI Search.
- Ingestion runs on a **Redis queue** consumed by a worker process (`python -m app.worker`);
  if Redis is unavailable it falls back to a FastAPI **BackgroundTask**. A job stays recorded in
  Redis until it is done, so a restarted worker finishes what it was doing. The document row
  drives state: `pending → processing → indexed | failed`.
- Delete removes a document from **all three** stores (Postgres row, Blob original, AI Search chunks).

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

> **Port conflict?** `BACKEND_PORT=8002 docker compose up --build` moves the backend and points the
> frontend at it.

### Frontend hot-reload (optional)

If you want live reload while editing the UI, run the frontend outside Docker:

```bash
cd frontend && npm install && npm run dev   # http://localhost:3000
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
| GET    | `/api/query/logs`            | recent queries (paginated) |
| POST   | `/api/chat`                  | streaming chat (SSE): `conversation`/`tool`/`delta`/`sources`/`done`/`error` |
| GET    | `/api/chat`                  | list conversations (paginated) |
| GET    | `/api/chat/{id}`             | conversation with messages |
| DELETE | `/api/chat/{id}`             | delete a conversation |
| GET    | `/api/prompts`               | available prompt versions (answer styles) |
| GET    | `/api/traces`                | agent/RAG traces (paginated) · `/{id}` for one |
| POST   | `/api/auth/login`            | exchange Google ID token → HttpOnly session cookie |
| POST   | `/api/auth/logout`           | clear the session cookie |
| GET    | `/api/auth/me`               | current user (from cookie) |
| GET    | `/api/health` · `/api/ready` | liveness · readiness |

When `GOOGLE_CLIENT_ID` is set, every `/api/*` route (except auth + health) requires a valid
session - sent as an HttpOnly cookie (browser) or `Authorization: Bearer <id_token>` (curl/Postman).

## Environment variables

`.env.example` describes every variable. Summary:

| Group        | Keys |
|--------------|------|
| Postgres     | `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `DATABASE_URL`, `DB_SSL_REQUIRE` |
| Azure OpenAI | `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_API_VERSION`, `AZURE_OPENAI_CHAT_DEPLOYMENT`, `AZURE_OPENAI_EMBEDDING_DEPLOYMENT` |
| AI Search    | `AZURE_SEARCH_ENDPOINT`, `AZURE_SEARCH_API_KEY`, `AZURE_SEARCH_INDEX_NAME`, `AZURE_SEARCH_SEMANTIC_CONFIG` (optional) |
| Blob         | `AZURE_STORAGE_CONNECTION_STRING`, `AZURE_STORAGE_ACCOUNT_URL`, `AZURE_STORAGE_CONTAINER` |
| Auth (Google)| `GOOGLE_CLIENT_ID` - empty disables auth (all endpoints public) |
| Session cookie| `COOKIE_SECURE`, `COOKIE_SAMESITE`, `COOKIE_DOMAIN` - for cross-site prod use `none` + `true` |
| Redis        | `REDIS_URL` - empty disables caching + the queue (worker falls back to BackgroundTask) |
| Telemetry    | `APPLICATIONINSIGHTS_CONNECTION_STRING` (optional) |
| App          | `CORS_ORIGINS` (exact origins, no `*`), `LOG_LEVEL`, `MAX_UPLOAD_MB`, `HTTPS_REDIRECT` |
| Frontend     | `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_GOOGLE_CLIENT_ID`, `NEXT_PUBLIC_SHOW_TRACES` |

> `.env` is gitignored. Never commit real keys; rotate them if they ever leak.

### Authentication

Optional, off by default. Set `GOOGLE_CLIENT_ID` (backend) + `NEXT_PUBLIC_GOOGLE_CLIENT_ID`
(frontend, same value) to require Google sign-in. The session is a verified Google ID token
stored in an **HttpOnly cookie** (`SameSite`/`Secure` configurable) - JS never reads it, which
blocks token theft via XSS. Because auth uses cookies, `CORS_ORIGINS` must list exact frontend
origins (`*` is rejected by browsers with credentials), and a cross-domain frontend/API needs
`COOKIE_SAMESITE=none` + `COOKIE_SECURE=true`.

With sign-in on, every search is limited to the caller's own documents. Files indexed before this
rule existed, or while sign-in was off, have no owner in the search index: upload them again.

## Adding your first document

Supported formats: **PDF, Word (.docx), Excel (.xlsx), CSV**. Legacy binary `.doc`/`.xls` are
rejected with a clear message (save as `.docx`/`.xlsx`).

1. Open http://localhost:3000
2. Upload a file - the row appears with status `pending`; polling flips it `processing → indexed`.
3. Ask a question - the answer cites sources by a format-specific location: PDF `[file.pdf, p. X]`,
   Excel `[data.xlsx, sheet Sales, rows 10-60]`, CSV `[data.csv, rows 10-60]`, Word
   `[note.docx, section: Intro]` - each expandable with its scored fragment.
   Questions outside the documents return *"I couldn't find this information in the documents."*
   (The shipped UI is Polish: *"Nie znalazłem tej informacji w dokumentach."*)

## Project structure

```
azure-rag/
├── backend/            # FastAPI: routers, services (ingestion/retrieval/generation/agent/storage),
│                       #   auth, worker (Redis queue), db, alembic, tests
├── frontend/           # Next.js 15 App Router: app/, components/, lib/api.ts, types/api.ts
├── infra/              # Bicep IaC (Container App, Postgres, Static Web App, Key Vault) - see infra/README.md
├── .github/workflows/  # CI (ruff, black, pytest, eslint, build) and Azure deploy workflows
├── docs/azure-setup.md # az CLI steps to provision the Azure resources
└── docker-compose.yml  # Postgres + Redis + backend + worker + frontend
```

## Code quality

- Backend (`backend/`): `uv run ruff check .` + `uv run black .`
- Frontend (`frontend/`): `npm run lint`

**Pre-commit hooks** run all of the above automatically on `git commit`:

```bash
uv run --directory backend pre-commit install      # once, after cloning
uv run --directory backend pre-commit run --all-files   # run on the whole repo
```

## Answer quality

`backend/app/eval` scores answers with an LLM judge on four RAG metrics: faithfulness, answer
relevancy, context precision and context recall. It can also compare two prompt versions:

```bash
cd backend
uv run python -m app.eval.runner --compare v1 v2
```

Treat it as a smoke test. The set has four questions about one demo PDF, which is not in the
repository, and it scores the classic RAG path rather than the agent. Differences between runs are
often larger than differences between prompts.

## Status

Works locally:

- Ingestion of PDF, Word, Excel and CSV, and hybrid search with citations.
- Streaming chat with saved conversations, optionally limited to attached files.
- Agent with `search_documents`, `compare_documents` and `calculator`.
- Google sign-in, per-IP rate limits, Redis cache and ingestion queue, request timeline.

Not done yet:

- The Bicep templates have never been deployed, and they do not set up sign-in, Redis, the worker or
  telemetry. See `infra/README.md`.
- Conversations and documents past the first 50 are only reachable through the API.
- The frontend has no automated tests.
