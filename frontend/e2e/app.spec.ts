import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test, type Page, type Route } from "@playwright/test";

import type { ChatSSEEvent, ConversationRead, DocumentRead, Source } from "../types/api";

import { APP, json, openSite, siteDir, type Api } from "./site";

const NOW = "2026-01-15T10:00:00Z";
const document = (n: number): DocumentRead => ({
  id: `d${n}`,
  filename: `plik-${n}.pdf`,
  status: "indexed",
  chunk_count: 1,
  error_message: null,
  created_at: NOW,
  updated_at: NOW,
});
const conversation: ConversationRead = { id: "c1", title: "Pytanie o umowę", created_at: NOW, updated_at: NOW };

const stream = (events: ChatSSEEvent[]) => (route: Route) =>
  route.fulfill({
    contentType: "text/event-stream",
    body: events.map((e) => `event: ${e.event}\ndata: ${JSON.stringify(e.data)}\n\n`).join(""),
  });

async function ask(page: Page, text: string) {
  const question = page.getByRole("textbox", { name: "Pytanie o dokumenty" });
  await expect(question).toHaveAttribute("placeholder", /Zadaj pytanie/); // the documents are loaded
  await question.fill(text);
  await question.press("Enter");
}

test("a page script that loads late does not break hydration", async ({ context }) => {
  // Without the Suspense boundary in app/layout.tsx about one load in five failed on Next.js 15.
  // Next.js 16.5 passes without it too.
  test.slow(); // 24 pages at once take longer than the usual limit on two cores
  const pages = 24;
  // The names are hashes, so the script of app/error.tsx is found by its text.
  const chunks = join(siteDir("open"), "_next/static/chunks");
  const late = readdirSync(chunks).filter(
    (name) => name.endsWith(".js") && readFileSync(join(chunks, name), "utf8").includes("Ten widok przestał działać"),
  );
  let delayed = 0;
  const errors: string[] = [];
  await Promise.all(
    Array.from({ length: pages }, async () => {
      const page = await context.newPage();
      page.on("pageerror", (e) => errors.push(e.message));
      await openSite(page, "open");
      await page.route((url) => late.some((name) => url.pathname.endsWith(`/${name}`)), async (route) => {
        delayed++;
        await new Promise((resolve) => setTimeout(resolve, 250));
        await route.fallback();
      });
      await page.goto("/");
      await expect(page.getByRole("button", { name: "Wgraj plik" })).toBeVisible();
      await page.close();
    }),
  );
  expect(delayed).toBeGreaterThanOrEqual(pages); // the script was found and is still loaded
  expect(errors).toEqual([]);
});

test("a citation opens its source, and an image in an answer is never requested", async ({ page }) => {
  const source: Source = {
    document_id: "d1",
    filename: "umowa.pdf",
    page: 2,
    location: "s. 2",
    chunk_index: 0,
    score: 1,
    content: "Termin płatności wynosi 30 dni.",
  };
  const deleted: Source = { ...source, document_id: "d2", filename: "stara.pdf", content: "" };
  const events: ChatSSEEvent[] = [
    { event: "conversation", data: { id: "c1" } },
    { event: "delta", data: { content: "Masz 30 dni [umowa.pdf, s. 2]. ![x](https://evil.test/?q=30)" } },
    { event: "sources", data: [source, deleted] },
    { event: "done", data: { latency_ms: 5, message_id: "m1" } },
  ];
  const outside = await openSite(page, "open", {
    "GET /api/documents": json({ items: [document(1)], next_cursor: null }),
    "POST /api/chat": stream(events),
  });
  await page.goto("/");
  await ask(page, "Ile mam dni?");

  await page.getByRole("button", { name: "Źródło 1" }).click();
  await expect(page.getByText(source.content)).toBeVisible();
  const original = page.getByRole("link", { name: "Otwórz oryginał" });
  await expect(original).toHaveAttribute("href", `${APP}/api/documents/d1/file#page=2`);
  await expect(page.getByRole("button", { name: /stara\.pdf/ })).toHaveCount(0); // found, but not cited
  await page.getByRole("button", { name: "Pozostałe znalezione fragmenty (1)" }).click();
  await page.getByRole("button", { name: /stara\.pdf/ }).click();
  await expect(page.getByText("Dokument został usunięty.")).toBeVisible();
  await expect(original).toHaveCount(1); // still only the first one
  expect(outside).toEqual([]);
});

/** An answer streamed with the server's id m1, and the ratings the server was asked to save. */
async function openAnswer(page: Page, answerRating: (n: number, route: Route) => unknown) {
  const ratings: (string | null)[] = [];
  const events: ChatSSEEvent[] = [
    { event: "delta", data: { content: "Masz 30 dni." } },
    { event: "done", data: { latency_ms: 5, message_id: "m1" } },
  ];
  await openSite(page, "open", {
    "GET /api/documents": json({ items: [document(1)], next_cursor: null }),
    "POST /api/chat": stream(events),
    "PUT /api/chat/messages/m1/rating": (route) =>
      answerRating(ratings.push(route.request().postDataJSON().rating), route),
  });
  await page.goto("/");
  await ask(page, "Ile mam dni?");
  return {
    ratings,
    good: page.getByRole("button", { name: "Dobra odpowiedź" }),
    bad: page.getByRole("button", { name: "Zła odpowiedź" }),
  };
}

test("a second click takes a rating back, and a refused one returns to the old state", async ({ page }) => {
  const { ratings, good, bad } = await openAnswer(page, (n, route) =>
    n === 4 ? json({ detail: "Nie zapisano." }, 500)(route) : route.fulfill({ status: 204 }),
  );
  await good.click();
  await expect(good).toHaveAttribute("aria-pressed", "true");
  await good.click();
  await expect(good).toHaveAttribute("aria-pressed", "false");

  await good.click();
  await bad.click(); // refused
  await expect(page.getByText("Nie zapisano.")).toBeVisible();
  await expect(good).toHaveAttribute("aria-pressed", "true");
  await expect(bad).toHaveAttribute("aria-pressed", "false");
  expect(ratings).toEqual(["up", null, "up", "down"]);
});

test("a rating shows at once, and the next one waits for it to be saved", async ({ page }) => {
  let save = () => {};
  const held = new Promise<void>((resolve) => (save = resolve));
  const { ratings, good, bad } = await openAnswer(page, async (n, route) => {
    if (n === 1) await held;
    return route.fulfill({ status: 204 });
  });
  await good.click();
  await expect(good).toHaveAttribute("aria-pressed", "true");
  await bad.click();
  await expect(bad).toHaveAttribute("aria-pressed", "true");
  await page.waitForTimeout(300); // time enough for a request that does not wait
  expect(ratings).toEqual(["up"]);

  save();
  await expect.poll(() => ratings).toEqual(["up", "down"]);
  await expect(bad).toHaveAttribute("aria-pressed", "true");
  await expect(good).toHaveAttribute("aria-pressed", "false");
});

test("deleting asks first, works from the keyboard and gives focus back", async ({ page }) => {
  let deleted = 0;
  await openSite(page, "open", {
    "GET /api/chat": (route) =>
      json({ items: deleted ? [] : [conversation], next_cursor: null })(route),
    "DELETE /api/chat/c1": (route) => {
      deleted++;
      return route.fulfill({ status: 204 });
    },
  });
  await page.goto("/historia");
  const bin = page.getByRole("button", { name: /^Usuń rozmowę/ });

  await bin.press("Enter");
  await expect(page.getByRole("alertdialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("alertdialog")).toBeHidden();
  await expect(bin).toBeFocused();
  expect(deleted).toBe(0);

  await bin.press("Enter");
  await page.getByRole("button", { name: "Usuń", exact: true }).press("Enter");
  await expect(page.getByText("Brak zapisanych rozmów")).toBeVisible();
  expect(deleted).toBe(1);
});

test("a file over the limit is refused before it is sent", async ({ page }) => {
  let uploads = 0;
  await openSite(page, "open", {
    "POST /api/documents/upload": (route) => {
      uploads++;
      return json({ detail: "nie" }, 500)(route);
    },
  });
  await page.goto("/");
  await page.locator('input[type="file"]').setInputFiles({
    name: "duzy.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.alloc(1024 * 1024 + 1), // the test build allows 1 MB
  });
  await expect(page.getByText("Maksymalny rozmiar to 1 MB.")).toBeVisible();
  expect(uploads).toBe(0);
});

test("a list longer than one page loads the rest", async ({ page }) => {
  const api: Api = {
    "GET /api/documents": (route) =>
      new URL(route.request().url()).searchParams.get("cursor") === "next"
        ? json({ items: [document(2)], next_cursor: null })(route)
        : json({ items: [document(1)], next_cursor: "next" })(route),
  };
  await openSite(page, "open", api);
  await page.goto("/documents");
  await page.getByRole("button", { name: "Pokaż więcej" }).click();
  await expect(page.getByText("plik-2.pdf")).toBeVisible();
  await expect(page.getByText("plik-1.pdf")).toBeVisible();
});

test("the default chat mode is kept, and reaches a tab that is already open", async ({ context }) => {
  const sent: boolean[] = [];
  const api: Api = {
    "GET /api/documents": json({ items: [document(1)], next_cursor: null }),
    "POST /api/chat": (route) => {
      sent.push(route.request().postDataJSON().agent);
      return json({ detail: "dość" }, 500)(route);
    },
  };
  const agentButton = (page: Page) => page.getByRole("button", { name: "Agent", exact: true });
  const chat = await context.newPage();
  const settings = await context.newPage();
  await openSite(chat, "open", api);
  await openSite(settings, "open", api);
  await chat.goto("/");
  await expect(agentButton(chat)).toHaveAttribute("aria-pressed", "true");

  await settings.goto("/settings/");
  await settings.getByRole("button", { name: /^Tryb RAG/ }).click();
  await expect(agentButton(chat)).toHaveAttribute("aria-pressed", "false");

  await chat.reload();
  await expect(agentButton(chat)).toHaveAttribute("aria-pressed", "false");
  const question = chat.getByRole("textbox", { name: "Pytanie o dokumenty" });
  await expect(question).toHaveAttribute("placeholder", /Zadaj pytanie/);
  await question.fill("Ile mam dni?");
  await question.press("Enter");
  await agentButton(chat).click(); // this chat only
  await question.fill("A teraz?");
  await expect(chat.getByRole("button", { name: "Wyślij", exact: true })).toBeEnabled();
  await question.press("Enter");
  await expect.poll(() => sent).toEqual([false, true]);
});

test("the menu opens a page and marks it, and a wrong address says so", async ({ page }) => {
  await openSite(page, "open");
  await page.goto("/");
  const documents = page.getByRole("link", { name: "Dokumenty" });
  await documents.click();
  await expect(page.getByRole("heading", { name: "Dokumenty" })).toBeVisible();
  await expect(documents).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("link", { name: "Asystent" })).not.toHaveAttribute("aria-current");

  await page.goto("/nie-ma");
  await expect(page.getByRole("heading", { name: "Nie ma takiej strony" })).toBeVisible();
});
