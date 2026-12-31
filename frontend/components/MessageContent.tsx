"use client";

import dynamic from "next/dynamic";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { citedIndex, linkCitations } from "@/lib/citations";
import type { Source } from "@/types/api";
import { memo, type ComponentPropsWithoutRef } from "react";

// The highlighter is most of a megabyte and few answers contain code, so it loads on first use.
const CodeBlock = dynamic(() => import("@/components/CodeBlock"), {
  ssr: false,
  loading: () => <pre className="my-3 overflow-x-auto rounded-lg bg-white/5 p-3 text-xs" />,
});

interface Props {
  content: string;
  sources?: Source[] | null;
  streaming?: boolean;
  messageId: string;
  /** Has to keep its identity between renders, or every message is parsed again on each token. */
  onCiteClick?: (messageId: string, sourceIndex: number) => void;
}

export const MessageContent = memo(function MessageContent({
  content,
  sources,
  streaming,
  messageId,
  onCiteClick,
}: Props) {
  const processed = sources?.length ? linkCitations(content, sources) : content;

  return (
    <div className="leading-relaxed text-foreground">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a({ href, children, ...rest }: ComponentPropsWithoutRef<"a">) {
            const idx = citedIndex(href, children, sources?.length ?? 0);
            if (idx !== null) {
              return (
                <button
                  type="button"
                  aria-label={`Źródło ${idx + 1}`}
                  onClick={() => onCiteClick?.(messageId, idx)}
                  className="mx-0.5 inline-flex items-center rounded border border-primary/30 bg-primary/10 px-1.5 py-0.5 text-xs font-medium text-primary transition-colors hover:bg-primary/20"
                >
                  {children}
                </button>
              );
            }
            if (!href || !/^https?:\/\//i.test(href)) return <>{children}</>;
            return (
              <a {...rest} href={href} target="_blank" rel="noopener noreferrer" className="text-primary underline">
                {children}
              </a>
            );
          },
          // Answers are shaped by uploaded files, and loading an image would send data to its host.
          img({ alt }) {
            return <>{alt}</>;
          },
          code({ className, children, ...rest }) {
            const match = /language-(\w+)/.exec(className || "");
            const code = String(children).replace(/\n$/, "");
            if (match) return <CodeBlock language={match[1]} code={code} />;
            return (
              <code className="rounded bg-white/10 px-1.5 py-0.5 text-xs" {...rest}>
                {children}
              </code>
            );
          },
          table({ children }) {
            return (
              <div className="my-3 overflow-x-auto rounded-lg border border-white/10">
                <table className="min-w-full text-sm">{children}</table>
              </div>
            );
          },
          th({ children }) {
            return <th className="border-b border-white/10 bg-white/5 px-3 py-2 text-left font-medium">{children}</th>;
          },
          td({ children }) {
            return <td className="border-b border-white/5 px-3 py-2">{children}</td>;
          },
          ul({ children }) {
            return <ul className="my-2 list-disc space-y-1 pl-5">{children}</ul>;
          },
          ol({ children }) {
            return <ol className="my-2 list-decimal space-y-1 pl-5">{children}</ol>;
          },
          p({ children }) {
            return <p className="my-2 first:mt-0 last:mb-0">{children}</p>;
          },
          blockquote({ children }) {
            return <blockquote className="my-2 border-l-2 border-primary/50 pl-3 italic text-muted-foreground">{children}</blockquote>;
          },
        }}
      >
        {processed}
      </ReactMarkdown>
      {streaming && (
        <span className="ml-1 inline-block size-2 animate-pulse rounded-full bg-primary" />
      )}
    </div>
  );
});
