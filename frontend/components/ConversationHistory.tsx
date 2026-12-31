"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, MessageSquare, X } from "lucide-react";
import { toast } from "sonner";

import { DeleteButton } from "@/components/ui/delete-button";
import { Dialog, DialogClose, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { LoadMoreButton, usePagedList } from "@/components/ui/paged-list";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/utils";

interface ConversationHistoryProps {
  open: boolean;
  onClose: () => void;
  currentId: string | null;
  onSelect: (id: string) => void;
  onDeleted: (id: string) => void;
}

export function ConversationHistory({
  open,
  onClose,
  currentId,
  onSelect,
  onDeleted,
}: ConversationHistoryProps) {
  const queryClient = useQueryClient();

  // Fetched only while the drawer is open.
  const list = usePagedList(["conversations"], api.listConversations, { enabled: open });
  const { data: conversations, isLoading, isError, error } = list;

  const del = useMutation({
    mutationFn: (id: string) => api.deleteConversation(id),
    onSuccess: (_, id) => {
      queryClient.invalidateQueries({ queryKey: ["conversations"] });
      onDeleted(id);
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Nie udało się usunąć rozmowy."),
  });

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogContent className="inset-y-0 left-0 flex w-80 max-w-[85vw] flex-col border-r bg-card/95 backdrop-blur-xl transition-transform duration-200 data-ending-style:-translate-x-full data-starting-style:-translate-x-full">
        <div className="flex items-center justify-between border-b border-white/10 px-4 py-3">
          <DialogTitle className="text-sm font-semibold tracking-tight text-foreground">
            Historia rozmów
          </DialogTitle>
          <DialogClose
            aria-label="Zamknij historię"
            className="flex size-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-white/10 hover:text-foreground"
          >
            <X className="size-4" />
          </DialogClose>
        </div>

        <div className="flex-1 overflow-y-auto p-2">
          {isLoading ? (
            <div className="flex items-center justify-center gap-2 py-8 text-sm text-muted-foreground">
              <Loader2 className="size-4 animate-spin" /> Wczytywanie…
            </div>
          ) : isError && !conversations ? (
            <p className="px-3 py-8 text-center text-sm text-destructive">
              {error instanceof ApiError ? error.message : "Nie udało się pobrać rozmów."}
            </p>
          ) : !conversations || conversations.length === 0 ? (
            <p className="px-3 py-8 text-center text-sm text-muted-foreground">
              Brak zapisanych rozmów.
            </p>
          ) : (
            <>
              <ul className="space-y-1">
                {conversations.map((c) => (
                  <li key={c.id}>
                    <div
                      className={cn(
                        "flex items-center gap-2 rounded-lg px-3 py-2 text-sm transition-colors",
                        c.id === currentId
                          ? "bg-white/10 text-foreground"
                          : "text-muted-foreground hover:bg-white/5 hover:text-foreground",
                      )}
                    >
                      <button
                        type="button"
                        onClick={() => onSelect(c.id)}
                        className="flex min-w-0 flex-1 items-center gap-2 text-left"
                      >
                        <MessageSquare className="size-4 shrink-0" />
                        <span className="truncate">{c.title || "Bez tytułu"}</span>
                      </button>
                      <DeleteButton
                        label={`Usuń rozmowę: ${c.title || "Bez tytułu"}`}
                        question={`Usunąć rozmowę „${c.title || "Bez tytułu"}”?`}
                        onConfirm={() => del.mutate(c.id)}
                      />
                    </div>
                  </li>
                ))}
              </ul>
              <LoadMoreButton {...list} />
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
