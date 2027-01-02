"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, ExternalLink, FileText, Loader2, Sparkles } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { DocumentAnalysisDialog } from "@/components/DocumentAnalysisDialog";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { DeleteButton } from "@/components/ui/delete-button";
import { LoadMoreButton, usePagedList } from "@/components/ui/paged-list";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { api, ApiError, originalFile } from "@/lib/api";
import { isIndexing, type DocumentStatus } from "@/types/api";

const STATUS: Record<
  DocumentStatus,
  { label: string; className?: string; destructive?: boolean; spin?: boolean }
> = {
  pending: { label: "Oczekuje" },
  processing: { label: "Przetwarzanie", spin: true },
  indexed: { label: "Zaindeksowany", className: "bg-green-600 text-white hover:bg-green-600" },
  failed: { label: "Błąd", destructive: true },
};

function fmtDate(iso: string): string {
  return new Date(iso).toLocaleString("pl-PL", { dateStyle: "short", timeStyle: "short" });
}

export function DocumentList() {
  const queryClient = useQueryClient();
  const [analyzing, setAnalyzing] = useState<{ id: string; filename: string } | null>(null);

  // Not plain ["documents"]: the chat caches one plain page under that key.
  const list = usePagedList(["documents", "pages"], api.listDocumentsPage, {
    pollWhile: isIndexing,
  });
  const { data, isLoading, isError, error } = list;

  const remove = useMutation({
    mutationFn: (id: string) => api.deleteDocument(id),
    onSuccess: () => {
      toast.success("Usunięto dokument.");
      queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Nie udało się usunąć."),
  });

  if (isLoading) {
    return (
      <div className="space-y-2">
        {Array.from({ length: 3 }).map((_, i) => (
          <Skeleton key={i} className="h-12 w-full" />
        ))}
      </div>
    );
  }

  if (isError && !data) {
    return (
      <div className="flex items-center gap-2 rounded-md border border-destructive/50 p-4 text-sm text-destructive">
        <AlertCircle className="size-4" />
        Nie udało się pobrać dokumentów{error instanceof ApiError ? `: ${error.message}` : "."}
      </div>
    );
  }

  if (!data || data.length === 0) {
    return (
      <div className="flex flex-col items-center gap-2 rounded-md border border-dashed p-10 text-center text-muted-foreground">
        <FileText className="size-8" />
        <p>Nie masz jeszcze dokumentów. Wgraj pierwszy w zakładce Asystent.</p>
      </div>
    );
  }

  return (
    <>
      {analyzing && (
        <DocumentAnalysisDialog
          documentId={analyzing.id}
          filename={analyzing.filename}
          onClose={() => setAnalyzing(null)}
        />
      )}
      <Table>
        <TableHeader>
        <TableRow>
          <TableHead>Plik</TableHead>
          <TableHead>Status</TableHead>
          <TableHead className="hidden text-right sm:table-cell">Fragmenty</TableHead>
          <TableHead className="hidden sm:table-cell">Dodano</TableHead>
          <TableHead className="w-20" />
        </TableRow>
      </TableHeader>
      <TableBody>
        {data.map((doc) => {
          const cfg = STATUS[doc.status];
          const original = originalFile(doc.id, doc.filename);
          return (
            <TableRow key={doc.id}>
              <TableCell className="font-medium whitespace-normal wrap-anywhere">{doc.filename}</TableCell>
              <TableCell>
                <Badge
                  variant={cfg.destructive ? "destructive" : "secondary"}
                  className={cfg.className}
                >
                  {cfg.spin && <Loader2 className="mr-1 size-3 animate-spin" />}
                  {cfg.label}
                </Badge>
                {/* Visible text: a tooltip never reaches touch and keyboard users. */}
                {doc.error_message && (
                  <p className="mt-1 max-w-[16rem] text-xs whitespace-normal text-destructive">{doc.error_message}</p>
                )}
              </TableCell>
              <TableCell className="hidden text-right tabular-nums sm:table-cell">{doc.chunk_count ?? "-"}</TableCell>
              <TableCell className="hidden text-muted-foreground sm:table-cell">{fmtDate(doc.created_at)}</TableCell>
              <TableCell>
                <div className="flex items-center justify-end gap-1">
                  {doc.status === "indexed" && (
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={`Analizuj ${doc.filename}`}
                      title="Analiza dokumentu"
                      onClick={() => setAnalyzing({ id: doc.id, filename: doc.filename })}
                    >
                      <Sparkles className="size-4" />
                    </Button>
                  )}
                  <a
                    href={original.href}
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label={`${original.label} ${doc.filename}`}
                    title={original.label}
                    className={buttonVariants({ variant: "ghost", size: "icon" })}
                  >
                    <ExternalLink className="size-4" />
                  </a>
                  <DeleteButton
                    label={`Usuń ${doc.filename}`}
                    question={`Usunąć dokument „${doc.filename}”?`}
                    onConfirm={() => remove.mutate(doc.id)}
                  />
                </div>
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
      </Table>
      <LoadMoreButton {...list} />
    </>
  );
}
