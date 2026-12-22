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
```

## Pages

| Route | Purpose |
|-------|---------|
| `/`          | Chat and file upload, in agent or classic RAG mode |
| `/documents` | Document status, analysis and deletion |
| `/historia`  | Conversation history |
| `/slady`     | Timeline of each request (needs `NEXT_PUBLIC_SHOW_TRACES`) |
| `/settings`  | Default chat mode |

## Structure

- `app/`: pages and `providers.tsx` (React Query, session)
- `components/`: feature components, with shadcn primitives in `components/ui/`
- `lib/api.ts`: all calls to the backend, including the chat stream
- `lib/useChatStream.ts`: messages of the open conversation and the answer being streamed
- `types/api.ts`: types matching the backend's Pydantic schemas

## Checks

```bash
npm run lint
npm run build          # also type-checks
```
