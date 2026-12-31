"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, Loader2, MessageSquare } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";

import { DeleteButton } from "@/components/ui/delete-button";
import { LoadMoreButton, usePagedList } from "@/components/ui/paged-list";
import { api, ApiError } from "@/lib/api";

export function HistoryList() {
  const queryClient = useQueryClient();

  const list = usePagedList(["conversations"], api.listConversations);
  const { data: conversations, isLoading, isError, error } = list;

  const del = useMutation({
    mutationFn: (id: string) => api.deleteConversation(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["conversations"] }),
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Nie udało się usunąć rozmowy."),
  });

  if (isLoading) {
    return (
      <div className="flex items-center justify-center gap-2 py-16 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" /> Wczytywanie…
      </div>
    );
  }

  if (isError && !conversations) {
    return (
      <div className="flex items-center gap-2 rounded-lg border border-destructive/40 p-4 text-sm text-destructive">
        <AlertCircle className="size-4" />
        {error instanceof ApiError ? error.message : "Nie udało się pobrać rozmów."}
      </div>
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
            <DeleteButton
              label={`Usuń rozmowę: ${c.title || "Bez tytułu"}`}
              question={`Usunąć rozmowę „${c.title || "Bez tytułu"}”?`}
              onConfirm={() => del.mutate(c.id)}
            />
          </li>
        ))}
      </ul>
      <LoadMoreButton {...list} />
    </>
  );
}
