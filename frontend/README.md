# Frontend

Next.js 15 (App Router), TypeScript, Tailwind v4, shadcn/ui and React Query.
UI for the [Azure RAG Knowledge Assistant](../README.md).

## Run

```bash
npm install
npm run dev            # http://localhost:3000
```

Settings go in `frontend/.env.local`:

```bash
NEXT_PUBLIC_API_URL=http://localhost:8000
# Turns on Google sign-in. Must match the backend's GOOGLE_CLIENT_ID.
NEXT_PUBLIC_GOOGLE_CLIENT_ID=
# Shows the Traces tab.
NEXT_PUBLIC_SHOW_TRACES=false
# largest upload in MB the chat accepts; keep equal to the backend's MAX_UPLOAD_MB (default 50)
NEXT_PUBLIC_MAX_UPLOAD_MB=50
```

## Pages

| Route | Purpose |
|-------|---------|
| `/`          | Chat and file upload, in agent or classic RAG mode |
| `/documents` | Document status, analysis and deletion |
| `/historia`  | Conversation history |
| `/slady`     | Timeline of each chat answer, also one interrupted after some text was produced (menu link needs `NEXT_PUBLIC_SHOW_TRACES`) |
| `/settings`  | Default chat mode and account (linked from the user menu when sign-in is on) |

## Structure

- `app/`: pages and `providers.tsx` (React Query, session)
- `components/`: feature components, with shadcn primitives in `components/ui/`
- `lib/api.ts`: documents, chat and trace calls, including the chat stream
- `lib/auth.ts`: Google sign-in calls
- `lib/useChatStream.ts`: messages of the open conversation and the answer being streamed
- `types/api.ts`: types matching the backend's Pydantic schemas

## Checks

```bash
npm run lint
npm test               # citation matching and the answer stream, Node.js 24+
npm run build          # also type-checks
npm run test:e2e       # browser tests on the static build; once before: npx playwright install chromium
```
