import { statSync } from "node:fs";
import { join } from "node:path";

import type { Page, Route } from "@playwright/test";

export type Variant = "open" | "signin";

export const APP = "https://app.test";
export const siteDir = (variant: Variant) => join(__dirname, ".site", variant);

export type Api = Record<string, (route: Route) => unknown>;

export const json = (body: unknown, status = 200) => (route: Route) =>
  route.fulfill({ status, json: body });

// A page is a folder with an index.html, so the folder itself does not count.
const isFile = (path: string) => statSync(path, { throwIfNoEntry: false })?.isFile();

const EMPTY = { items: [], next_cursor: null };
const DEFAULTS: Api = {
  "GET /api/documents": json(EMPTY),
  "GET /api/chat": json(EMPTY),
  "GET /api/traces": json(EMPTY),
  "GET /api/prompts": json([]),
};

/** Serve the static export and a fake API on one origin. Nothing leaves the computer: returns the
 * addresses on other origins that the page asked for. */
export async function openSite(page: Page, variant: Variant, api: Api = {}): Promise<string[]> {
  const outside: string[] = [];
  const handlers = { ...DEFAULTS, ...api };
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== APP) {
      outside.push(url.href);
      return route.abort();
    }
    if (url.pathname.startsWith("/api/")) {
      const handler = handlers[`${route.request().method()} ${url.pathname}`];
      return handler ? handler(route) : route.fulfill({ status: 404, json: { detail: "brak" } });
    }
    const path = [url.pathname, `${url.pathname}/index.html`].map((n) => join(siteDir(variant), n)).find(isFile);
    return route.fulfill(path ? { path } : { status: 404, path: join(siteDir(variant), "404.html") });
  });
  return outside;
}
