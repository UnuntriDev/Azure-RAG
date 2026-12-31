import type { Source } from "../types/api";

type CitedSource = Pick<Source, "filename" | "location">;

const CITE_HREF = "#cite:";

// Any [...] group, with one nested level for names like "umowa[1].pdf". The lookup decides what is a citation.
const BRACKETS_RE = /\[((?:[^[\]]|\[[^[\]]*\])*)\]/g;

/** Same label, whatever dash or spacing the model used: "w. 2 - 51" equals "w. 2–51". */
function normalizeLabel(label: string): string {
  return label
    .normalize("NFC")
    .replace(/[\u2010-\u2015\u2212]/g, "-")
    .replace(/\s+/g, " ")
    .replace(/ ?([-.,:]) ?/g, "$1")
    .trim();
}

/** Index of the source labelled exactly "<filename>, <location>", or -1. */
export function findSourceIndex(label: string, sources: CitedSource[]): number {
  const wanted = normalizeLabel(label);
  return sources.findIndex((s) => normalizeLabel(`${s.filename}, ${s.location}`) === wanted);
}

/** Turn citations of known sources into "[n](#cite:i)" links. Everything else stays plain text. */
export function linkCitations(text: string, sources: CitedSource[]): string {
  const link = (i: number) => `[${i + 1}](${CITE_HREF}${i})`;

  return text.replace(BRACKETS_RE, (match, inner: string) => {
    // Numeric: [1], [2, 3]
    if (/^\d+(?:,\s*\d+)*$/.test(inner)) {
      return inner
        .split(",")
        .map(Number)
        .map((n) => (n >= 1 && n <= sources.length ? link(n - 1) : `[${n}]`))
        .join(" ");
    }
    // File-based: [report.pdf, s. 3] → [1]
    const i = findSourceIndex(inner, sources);
    return i >= 0 ? link(i) : match;
  });
}

/**
 * Source index of a link made by linkCitations, or null. The link text has to match too, so a
 * "[raport.pdf, s. 99](#cite:0)" written by the model does not pass for a citation.
 */
export function citedIndex(href: string | undefined, linkText: unknown, sourceCount: number): number | null {
  if (!href?.startsWith(CITE_HREF)) return null;
  const i = Number(href.slice(CITE_HREF.length));
  return Number.isInteger(i) && i >= 0 && i < sourceCount && linkText === String(i + 1) ? i : null;
}
