"use client";

import { useMutation } from "@tanstack/react-query";
import { ThumbsDown, ThumbsUp } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { Rating } from "@/types/api";

const CHOICES = [
  { value: "up", label: "Dobra odpowiedź", icon: ThumbsUp },
  { value: "down", label: "Zła odpowiedź", icon: ThumbsDown },
] as const;

interface Props {
  /** The server's id of the answer. */
  messageId: string;
  initialRating: Rating | null;
}

export function RateAnswer({ messageId, initialRating }: Props) {
  const [saved, setSaved] = useState(initialRating); // what the server has
  const rate = useMutation({
    // One request at a time, so the last click is also the last one the server gets.
    scope: { id: `rating-${messageId}` },
    mutationFn: (rating: Rating | null) => api.rateMessage(messageId, rating),
    onSuccess: (_, rating) => setSaved(rating),
  });
  const shown = rate.isPending ? rate.variables : saved;

  function choose(rating: Rating) {
    rate.mutate(shown === rating ? null : rating, {
      // Here and not in useMutation: a failed click that a newer one replaced needs no message.
      onError: (e) =>
        toast.error(e instanceof ApiError ? e.message : "Nie udało się zapisać oceny."),
    });
  }

  return (
    <div className="flex items-center gap-1">
      {CHOICES.map(({ value, label, icon: Icon }) => (
        <Button
          key={value}
          variant="ghost"
          size="icon"
          aria-label={label}
          aria-pressed={shown === value}
          title={label}
          onClick={() => choose(value)}
          className="text-muted-foreground aria-pressed:text-primary"
        >
          <Icon className={cn("size-4", shown === value && "fill-current")} />
        </Button>
      ))}
    </div>
  );
}
