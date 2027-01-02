// .mjs, because Node needs the ".ts" extension in the import and tsc rejects it.
import assert from "node:assert/strict";
import { test } from "node:test";

import { citedIndex, citedSources, findSourceIndex, linkCitations } from "./citations.ts";

const sources = [
  { filename: "raport.pdf", location: "s. 12" },
  { filename: "raport.pdf", location: "s. 1" },
  { filename: "dane.xlsx", location: "arkusz Sprzedaż, w. 2–51" },
  { filename: "umowa.pdf", location: "s. 1" },
  { filename: "aneks[1].pdf", location: "s. 3" },
];

test("matches a label exactly", () => {
  assert.equal(findSourceIndex("raport.pdf, s. 12", sources), 0);
  assert.equal(findSourceIndex("dane.xlsx, arkusz Sprzedaż, w. 2–51", sources), 2);
});

test("s. 1 does not match s. 12", () => {
  assert.equal(findSourceIndex("raport.pdf, s. 1", sources), 1);
  assert.equal(findSourceIndex("raport.pdf, s. 1", [sources[0]]), -1);
});

test("the same label in two files points to the cited file", () => {
  assert.equal(findSourceIndex("umowa.pdf, s. 1", sources), 3);
});

test("ignores dash and spacing variants", () => {
  for (const range of ["w. 2-51", "w. 2 — 51", "w.2−51", "w.\u00a02–51"]) {
    assert.equal(findSourceIndex(`dane.xlsx,  arkusz Sprzedaż, ${range}`, sources), 2, range);
  }
});

test("links known citations and leaves invented ones as text", () => {
  assert.equal(
    linkCitations("A [raport.pdf, s. 1]. B [raport.pdf, s. 99]. C [raport.pdf].", sources),
    "A [2](#cite:1). B [raport.pdf, s. 99]. C [raport.pdf].",
  );
  assert.equal(linkCitations("[1, 9] [0]", sources), "[1](#cite:0) [9] [0]");
  assert.equal(linkCitations("[aneks[1].pdf, s. 3]", sources), "[5](#cite:4)");
});

test("cited sources: every fragment of a cited page, and nothing the answer does not cite", () => {
  const pages = [...sources, { filename: "raport.pdf", location: "s. 1" }];
  const cited = (text) => [...citedSources(text, pages)];
  assert.deepEqual(cited("B [umowa.pdf, s. 1]. A [raport.pdf, s. 1]."), [1, 3, 5]);
  assert.deepEqual(cited("[6]"), [5]);
  assert.deepEqual(cited("[raport.pdf, s. 99] `[1]` [7](#cite:0)"), []);
});

test("accepts only links that linkCitations could have made", () => {
  assert.equal(citedIndex("#cite:1", "2", 5), 1);
  assert.equal(citedIndex("#cite:1", "raport.pdf, s. 99", 5), null);
  assert.equal(citedIndex("#cite:7", "8", 5), null);
  assert.equal(citedIndex("https://example.com", "1", 5), null);
});

test("code is left alone", () => {
  assert.equal(linkCitations("`row[1]` i [1]", sources), "`row[1]` i [1](#cite:0)");
  const block = "```py\nx = row[1]\n```";
  assert.equal(linkCitations(block, sources), block);
  assert.equal(linkCitations("```py\nx = row[1]", sources), "```py\nx = row[1]"); // still streaming
});

test("several sources in one bracket are linked only if all are known", () => {
  assert.equal(
    linkCitations("[raport.pdf, s. 12; umowa.pdf, s. 1]", sources),
    "[1](#cite:0) [4](#cite:3)",
  );
  const invented = "[raport.pdf, s. 12; raport.pdf, s. 99]";
  assert.equal(linkCitations(invented, sources), invented);
});
