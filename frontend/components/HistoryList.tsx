"use client";

import { Loader2, MessageSquare } from "lucide-react";
import Link from "next/link";

import { DeleteConversationButton, useDeleteConversation } from "@/components/DeleteConversation";
import { ErrorBox } from "@/components/ui/error-box";
import { LoadMoreButton, usePagedList } from "@/components/ui/paged-list";
import { api, ApiError } from "@/lib/api";

export function HistoryList() {
  const list = usePagedList(["conversations"], api.listConversations);
  const { data: conversations, isLoading, isError, error } = list;

  const del = useDeleteConversation();

  if (isLoading) {
    return (
      <div className="flex items-center justify-center gap-2 py-16 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" /> Wczytywanie…
      </div>
    );
  }

  if (isError && !conversations) {
    return (
      <ErrorBox>
        {error instanceof ApiError ? error.message : "Nie udało się pobrać rozmów."}
      </ErrorBox>
    );
  }

  if (!conversations || conversations.length === 0) {
    return (
      <p className="py-16 text-center text-sm text-muted-foreground">
        Brak zapisanych rozmów. Zacznij pytać w zakładce{" "}
        <Link href="/" className="text-primary hover:underline">
          Asystent
        </Link>
        .
      </p>
    );
  }

  return (
    <>
      <ul className="space-y-2">
        {conversations.map((c) => (
          <li
            key={c.id}
            className="flex items-center gap-3 rounded-xl border border-white/10 bg-white/5 px-4 py-3 transition-colors hover:bg-white/10"
          >
            <MessageSquare className="size-4 shrink-0 text-muted-foreground" />
            <span className="min-w-0 flex-1 truncate text-sm text-foreground">
              {c.title || "Bez tytułu"}
            </span>
            <span className="shrink-0 text-xs text-muted-foreground">
              {new Date(c.updated_at).toLocaleDateString("pl-PL", {
                day: "numeric",
                month: "short",
                hour: "2-digit",
                minute: "2-digit",
              })}
            </span>
            <Link
              href={`/?conv=${c.id}`}
              className="shrink-0 rounded-lg border border-white/10 px-3 py-1 text-xs text-muted-foreground transition-colors hover:border-primary/40 hover:text-primary"
            >
              Otwórz
            </Link>
            <DeleteConversationButton conversation={c} onConfirm={del.mutate} />
          </li>
        ))}
      </ul>
      <LoadMoreButton {...list} />
    </>
  );
}
