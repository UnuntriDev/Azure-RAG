# Reference

How the app behaves in detail. Start with the [README](../README.md).

- [Why these parts](#why-these-parts)
- [How it works](#how-it-works)
- [Files and citations](#files-and-citations)
- [API](#api)
- [Sign-in](#sign-in)
- [Known limits](#known-limits)

Settings are described one by one in [`.env.example`](../.env.example).

## Why these parts

| Part | Why it is there | Without it |
|---|---|---|
| Worker | Reading a file can take minutes of CPU and hundreds of MB. In the API that would slow every answer being streamed (see [Load](measurements.md#load)). It also retries after Azure failures and deletes old logs. | Leave `REDIS_URL` empty too, and files are processed inside the API, without retries and log clean-up. With Redis set, uploads wait for a worker |
| Redis | The queue survives a restart, and replicas share rate limits, the search cache and the list of signed-out sessions. | Works with one replica (leave `REDIS_URL` empty) |
| Agent and classic mode | The agent can search several times, compare and calculate. Classic mode is one search and one answer: fewer model calls, and measured in [Answer quality](measurements.md#answer-quality). | Classic mode alone answers most questions |
| Private network for Postgres | The database holds conversations and fragments of private files. | A public address behind a firewall rule |
| Terraform | The hosting can be reviewed, tested and removed as one piece. | Manual steps in the portal |

For a handful of users one replica without Redis and without a worker is enough, and cheaper.

## How it works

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

The agent has `search_documents`, `compare_documents` (two searches side by side) and `calculator`. It
gets at most five rounds of tool calls per question, and like classic answers its reply is capped at
2048 tokens. `/api/chat` accepts at most 50 `document_ids`. `NEXT_PUBLIC_SHOW_TRACES=true` adds a menu
link to the timeline of each saved answer.

## Files and citations

Supported formats: **PDF, Word (.docx), Excel (.xlsx), CSV**. Legacy binary `.doc`/`.xls` are
rejected with a clear message (save as `.docx`/`.xlsx`). A file above `MAX_UPLOAD_MB` (50 MB) or
with a name longer than 255 characters is refused at once, with a message in the chat, and no
document is created. A file that is accepted
can still fail while it is indexed, with the reason shown on the Dokumenty page: above 100 MB
unpacked, 20 MB of XML in a Word file, 2000 PDF pages, 20 million spreadsheet cells, 200,000 cells
or a 63-column span in a Word table, 10 million characters of text or 5000 fragments, or when a PDF
takes more than 5 minutes to read. CSV may be UTF-8 or Windows-1250. Every other request body is
limited to 1 MB.

The API returns citations as text, with a Polish label that depends on the format:

| Format | Citation |
|--------|----------|
| PDF    | `[file.pdf, s. 7]` (page) |
| Excel  | `[data.xlsx, arkusz Sales, w. 2–51]` (sheet, rows) |
| CSV    | `[data.csv, wiersze 2–51]` (rows) |
| Word   | `[note.docx, sekcja: Intro]` or `[note.docx, tabela 1]` (section, table) |

## API

List endpoints (`/api/documents`, `/api/query/logs`, `/api/chat`, `/api/traces`) are
cursor-paginated: `{items: [...], next_cursor}` (pass `?cursor=` for the next page).

| Method | Path | |
|--------|------|--|
| POST   | `/api/documents/upload`      | upload PDF/Word/Excel/CSV (multipart) → `{id, filename, status, duplicate_of}`; `duplicate_of` names a file of yours with the same content |
| GET    | `/api/documents`             | list documents (paginated) |
| GET    | `/api/documents/{id}`        | one document |
| GET    | `/api/documents/{id}/file`   | the original file: a PDF opens in the browser, other types are downloaded |
| DELETE | `/api/documents/{id}`        | remove from Postgres + Blob + AI Search |
| POST   | `/api/documents/{id}/analyze`| summary, key points, entities, suggested questions |
| POST   | `/api/query`                 | `{question}` → `{answer, sources, latency_ms}` (classic RAG) |
| GET    | `/api/query/logs`            | recent `/api/query` questions (paginated); chat is not logged here |
| POST   | `/api/chat`                  | streaming chat (SSE): `conversation`/`tool`/`delta`/`sources`/`done`/`error` |
| GET    | `/api/chat`                  | list conversations (paginated) |
| GET    | `/api/chat/{id}`             | conversation with messages |
| DELETE | `/api/chat/{id}`             | delete a conversation |
| PUT    | `/api/chat/messages/{id}/rating` | rate an answer: `{rating}` is `up`, `down` or `null` to take it back |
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

## Sign-in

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

## Known limits

- The Terraform configuration has never been applied to a real subscription and the deploy
  workflows have never run. See [`infra/README.md`](../infra/README.md).
- Sign-in fails in Safari until the app runs on your own domain: Terraform takes `app_domain` and
  `api_domain`, but the DNS records and one certificate command are manual ([`infra/README.md`](../infra/README.md),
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
