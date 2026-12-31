# Frontend conventions

- `"use client"` only where a component needs hooks or events.
- API types live in `types/api.ts` and mirror the backend's Pydantic schemas. No `any`.
- Components call the backend through `lib/api.ts` (sign-in: `lib/auth.ts`) and React Query. The
  chat stream goes through `lib/useChatStream.ts`.
- Use the primitives from `components/ui/` and join Tailwind classes with `cn()` from `lib/utils.ts`.
- Lists need loading, empty and error states.
- The UI is in Polish.
