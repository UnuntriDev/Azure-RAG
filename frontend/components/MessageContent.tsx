"use client";

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Prism as SyntaxHighlighter } from "react-syntax-highlighter";
import { oneDark } from "react-syntax-highlighter/dist/esm/styles/prism";
import { citedIndex, linkCitations } from "@/lib/citations";
import type { Source } from "@/types/api";
import type { ComponentPropsWithoutRef } from "react";

interface Props {
  content: string;
  sources?: Source[] | null;
  streaming?: boolean;
  onCiteClick?: (sourceIndex: number) => void;
}

export function MessageContent({ content, sources, streaming, onCiteClick }: Props) {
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
                  onClick={() => onCiteClick?.(idx)}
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
            if (match) {
              return (
                <SyntaxHighlighter
                  style={oneDark}
                  language={match[1]}
                  PreTag="div"
                  customStyle={{ margin: "0.75rem 0", borderRadius: "0.5rem", fontSize: "0.8rem" }}
                >
                  {code}
                </SyntaxHighlighter>
              );
            }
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
}
