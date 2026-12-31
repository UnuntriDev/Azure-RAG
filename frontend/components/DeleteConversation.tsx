"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { DeleteButton } from "@/components/ui/delete-button";
import { api, ApiError } from "@/lib/api";
import type { ConversationRead } from "@/types/api";

/** Call it in the list, not in a row: a row can unmount mid-delete and keep a stale `onDeleted`. */
export function useDeleteConversation(onDeleted?: (id: string) => void) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.deleteConversation(id),
    onSuccess: (_, id) => {
      queryClient.invalidateQueries({ queryKey: ["conversations"] });
      onDeleted?.(id);
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Nie udało się usunąć rozmowy."),
  });
}

interface DeleteConversationButtonProps {
  conversation: ConversationRead;
  onConfirm: (id: string) => void;
}

export function DeleteConversationButton({ conversation, onConfirm }: DeleteConversationButtonProps) {
  const title = conversation.title || "Bez tytułu";
  return (
    <DeleteButton
      label={`Usuń rozmowę: ${title}`}
      question={`Usunąć rozmowę „${title}”?`}
      onConfirm={() => onConfirm(conversation.id)}
    />
  );
}
