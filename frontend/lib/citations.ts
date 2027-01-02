import type { Source } from "../types/api";

type CitedSource = Pick<Source, "filename" | "location">;

const CITE_HREF = "#cite:";

// Any [...] group, with one nested level for names like "umowa[1].pdf". The lookup decides what is a citation.
const BRACKETS_RE = /\[((?:[^[\]]|\[[^[\]]*\])*)\]/g;
// Fenced blocks and inline code: "row[1]" in code is an index, not a citation.
const CODE_RE = /(```[\s\S]*?(?:```|$)|`[^`\n]*`)/;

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

  const linkProse = (prose: string) =>
    prose.replace(BRACKETS_RE, (match, inner: string) => {
      // Numeric: [1], [2, 3]
      if (/^\d+(?:,\s*\d+)*$/.test(inner)) {
        return inner
          .split(",")
          .map(Number)
          .map((n) => (n >= 1 && n <= sources.length ? link(n - 1) : `[${n}]`))
          .join(" ");
      }
      // File-based: [report.pdf, s. 3] → [1], or several joined with ";". All of them have to be
      // known: half a citation linked would make the invented half look checked.
      const found = inner.split(";").map((label) => findSourceIndex(label, sources));
      return found.every((i) => i >= 0) ? found.map(link).join(" ") : match;
    });

  // Odd parts are the code the split captured.
  return text
    .split(CODE_RE)
    .map((part, n) => (n % 2 ? part : linkProse(part)))
    .join("");
}

/**
 * Indexes of the sources the answer cites. Fragments of one page share a label, so a citation
 * of that label covers all of them.
 */
export function citedSources(text: string, sources: CitedSource[]): Set<number> {
  const linked = new Set<number>();
  for (const [, label, i] of linkCitations(text, sources).matchAll(/\[(\d+)\]\(#cite:(\d+)\)/g)) {
    const index = citedIndex(CITE_HREF + i, label, sources.length);
    if (index !== null) linked.add(index);
  }
  const first = (s: CitedSource) => findSourceIndex(`${s.filename}, ${s.location}`, sources);
  return new Set([...sources.keys()].filter((i) => linked.has(i) || linked.has(first(sources[i]))));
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
