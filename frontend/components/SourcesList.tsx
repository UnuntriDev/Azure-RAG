"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, ExternalLink, FileText } from "lucide-react";

import { buttonVariants } from "@/components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { originalFile } from "@/lib/api";
import { citedSources } from "@/lib/citations";
import { cn } from "@/lib/utils";
import type { Source } from "@/types/api";

interface Props {
  sources: Source[];
  /** The text of the answer: the sources it cites come first. */
  answer: string;
  /** A new object for every click on a citation, so the same source can be opened again. */
  highlighted?: { index: number } | null;
}

export function SourcesList({ sources, answer, highlighted }: Props) {
  const highlightedIndex = highlighted?.index ?? null;
  const [outerOpen, setOuterOpen] = useState(false);
  const [openItems, setOpenItems] = useState<Set<number>>(new Set());
  const itemRefs = useRef<Map<number, HTMLDivElement>>(new Map());

  const [seen, setSeen] = useState<Props["highlighted"]>(null);
  if (highlighted !== seen) {
    setSeen(highlighted);
    if (highlightedIndex != null) {
      setOuterOpen(true);
      setOpenItems((prev) => new Set([...prev, highlightedIndex]));
    }
  }

  useEffect(() => {
    if (highlightedIndex == null) return;
    requestAnimationFrame(() => {
      setTimeout(() => {
        itemRefs.current.get(highlightedIndex)?.scrollIntoView({ behavior: "smooth", block: "center" });
      }, 150);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the object changes on every click
  }, [highlighted]);

  const cited = useMemo(() => citedSources(answer, sources), [answer, sources]);

  if (sources.length === 0) return null;

  function toggleItem(idx: number) {
    setOpenItems((prev) => {
      const next = new Set(prev);
      if (next.has(idx)) next.delete(idx);
      else next.add(idx);
      return next;
    });
  }

  // Numbers stay as they are in the answer, so they may skip some.
  const items = (wanted: (i: number) => boolean) =>
    sources.map((s, i) => {
      if (!wanted(i)) return null;
      const isHighlighted = highlightedIndex === i;
      const original = originalFile(s.document_id, s.filename, s.page);
      return (
        <Collapsible
          key={`${s.document_id}-${s.chunk_index}`}
          open={openItems.has(i)}
          onOpenChange={() => toggleItem(i)}
          className={
            "rounded-md border transition-colors duration-500" +
            (isHighlighted ? " border-primary/60 bg-primary/10 ring-1 ring-primary/30" : "")
          }
        >
          <div
            ref={(el) => {
              if (el) itemRefs.current.set(i, el);
              else itemRefs.current.delete(i);
            }}
          >
            <CollapsibleTrigger className="group flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-sm hover:bg-muted/50">
              <span className="flex min-w-0 items-center gap-2">
                <FileText className="size-4 shrink-0 text-muted-foreground" />
                <span className="truncate">
                  [{i + 1}] {s.filename}, {s.location}
                </span>
              </span>
              <ChevronDown className="size-4 shrink-0 transition-transform group-data-[panel-open]:rotate-180" />
            </CollapsibleTrigger>
          </div>
          <CollapsibleContent className="whitespace-pre-wrap border-t px-3 py-2 text-sm text-muted-foreground">
            {s.content && (
              <a
                href={original.href}
                target="_blank"
                rel="noopener noreferrer"
                className={cn(buttonVariants({ variant: "ghost" }), "mb-1 -ml-3 flex w-fit text-primary")}
              >
                <ExternalLink />
                {original.label}
              </a>
            )}
            {s.content || "Dokument został usunięty."}
          </CollapsibleContent>
        </Collapsible>
      );
    });

  return (
    <Collapsible open={outerOpen} onOpenChange={setOuterOpen} className="rounded-md border">
      <CollapsibleTrigger className="group flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-sm font-medium text-muted-foreground hover:bg-muted/50">
        <span>{cited.size ? `Źródła (${cited.size})` : `Znalezione fragmenty (${sources.length})`}</span>
        <ChevronDown className="size-4 transition-transform group-data-[panel-open]:rotate-180" />
      </CollapsibleTrigger>
      <CollapsibleContent className="space-y-2 px-3 pb-3">
        {items((i) => cited.size === 0 || cited.has(i))}
        {cited.size > 0 && cited.size < sources.length && (
          <Collapsible>
            <CollapsibleTrigger className="group flex w-full items-center justify-between gap-2 rounded-md px-3 py-2 text-left text-sm text-muted-foreground hover:bg-muted/50">
              <span>Pozostałe znalezione fragmenty ({sources.length - cited.size})</span>
              <ChevronDown className="size-4 transition-transform group-data-[panel-open]:rotate-180" />
            </CollapsibleTrigger>
            <CollapsibleContent className="space-y-2 pt-2">{items((i) => !cited.has(i))}</CollapsibleContent>
          </Collapsible>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}
