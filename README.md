# RAG Assistant

Ask questions about your own PDF, Word, Excel and CSV files. Answers **cite their sources**, and from a
citation you can open the original file, a PDF at the cited page. The interface and answers are in Polish.

[![One-minute demo of the assistant](docs/demo.webp)](docs/demo.mp4)

<sub>A local run with Azure and made-up documents. Click for the sharper MP4.</sub>

## What it does

- **Hybrid search** (keywords + vectors) in Azure AI Search, with answers streamed token by token.
- **LangGraph agent** that searches, compares documents and calculates. A classic mode does one search.
- **Says "I don't know"** when the documents hold no answer.
- **Keeps users apart:** Google sign-in, and an owner check on every document, conversation and search.
- **Survives failures:** a Redis queue and a worker that retries after Azure errors and restarts.
- **Learns what is wrong:** users rate answers, and rated ones can become evaluation questions.

## Measured, not promised

| | |
|---|---|
| Correct answers to questions the documents can answer | **32 of 32** |
| Honest "not in the documents" | **8 of 8** |
| Faithfulness to the sources (LLM judge) | **0.98** |
| Median agent answer, 20 people at once on one 0.5 CPU replica | **3.8 s**, fastest possible 2.75 s |

The test set is small (40 questions, six files), quality was measured in classic mode, and the load test
replaces Azure with fixed delays. [Method, full results and caveats](docs/measurements.md).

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

**Stack:** FastAPI, Postgres 16, Redis, LangGraph, Azure OpenAI, AI Search and Blob Storage, Next.js 16,
Terraform, GitHub Actions. [Why each part is there](docs/reference.md#why-these-parts).

## Run it

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) and three Azure services:
OpenAI, AI Search and Blob Storage. [Create them with `az`](docs/azure-setup.md).

```bash
git clone https://github.com/UnuntriDev/rag-assistant.git
cd rag-assistant
cp .env.example .env         # fill in the Azure endpoints and keys
docker compose up --build    # http://localhost:3000
```

Ports taken? Set `FRONTEND_PORT` or `BACKEND_PORT` in `.env`. Sign-in is off until you set
`GOOGLE_CLIENT_ID`, so [set it up](docs/reference.md#sign-in) before anyone else can reach the app.

## Develop

Needs [uv](https://docs.astral.sh/uv/) and Node.js 26 or newer.

```bash
# Live reload: the API in Docker, the frontend in a second terminal (port 3000 has to be free)
docker compose up --build backend worker
cd frontend && npm install && npm run dev

# Checks, in frontend/ (once before: npx playwright install chromium)
npm run lint && npm test && npm run test:e2e

# Checks, in backend/ (pre-commit runs the linters on every commit)
uv run pytest && uv run ruff check . && uv run ruff format --check .
uv run pre-commit install
```

CI runs the same checks, the migrations on a real Postgres and `terraform test`.

## Not done yet

- The Azure hosting is written in [Terraform](infra/README.md) but has never been deployed.
- Nobody has signed in with a real Google account in a test.
- The agent's answers have not been measured, only classic mode.
- Scanned PDFs fail, because there is no OCR.

[All known limits](docs/reference.md#known-limits)

## More

[Reference: behaviour, API, sign-in, limits](docs/reference.md) |
[Measurements](docs/measurements.md) |
[Azure setup](docs/azure-setup.md) |
[Hosting](infra/README.md) |
[Frontend](frontend/README.md) |
[Security](SECURITY.md)
