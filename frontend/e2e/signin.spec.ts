import { expect, test, type Page } from "@playwright/test";

import type { UserInfo } from "../lib/auth";

import { json, openSite, type Api } from "./site";

const USER: UserInfo = { sub: "u1", name: "Ola Nowak", email: "ola@example.com", picture: "" };
const DEFAULT_ERROR = "Nie udało się zalogować. Spróbuj ponownie.";

/** The app on its sign-in screen, with a stand-in for the script behind Google's button. */
async function open(page: Page, api: Api) {
  await openSite(page, "signin", { "GET /api/auth/me": json({ detail: "Zaloguj się." }, 401), ...api });
  await page.route("https://accounts.google.com/gsi/client*", (route) =>
    route.fulfill({
      contentType: "text/javascript",
      body: `window.google = { accounts: { id: {
        initialize(options) { this.options = options; },
        renderButton(parent) {
          const button = document.createElement("button");
          button.textContent = "Zaloguj przez Google";
          button.onclick = () => this.options.callback({ credential: "google-token" });
          parent.replaceChildren(button);
        },
        prompt() {}, cancel() {}, disableAutoSelect() {},
      } } };`,
    }),
  );
  await page.goto("/");
}

const signIn = (page: Page) => page.getByRole("button", { name: "Zaloguj przez Google" }).click();

test("signing in opens the app, and an expired session leads back to the sign-in screen", async ({ page }) => {
  let sent: unknown;
  let expired = false;
  await open(page, {
    "POST /api/auth/login": (route) => {
      sent = route.request().postDataJSON();
      return json(USER)(route);
    },
    "GET /api/chat": (route) =>
      expired
        ? json({ detail: "Sesja wygasła." }, 401)(route)
        : json({ items: [], next_cursor: null })(route),
  });
  await signIn(page);
  await expect(page.getByRole("button", { name: "Menu użytkownika: Ola Nowak" })).toBeVisible();
  expect(sent).toEqual({ id_token: "google-token" });

  expired = true;
  await page.getByRole("link", { name: "Historia" }).click();
  await expect(page.getByText("Sesja wygasła. Zaloguj się ponownie.")).toBeVisible();
});

test("a refused account sees the server's reason", async ({ page }) => {
  const reason = "To konto nie ma dostępu do aplikacji.";
  await open(page, { "POST /api/auth/login": json({ detail: reason }, 403) });
  await signIn(page);
  await expect(page.getByText(reason)).toBeVisible();
});

test("a network failure shows our own text, not the browser's", async ({ page }) => {
  await open(page, { "POST /api/auth/login": (route) => route.abort() });
  await signIn(page);
  await expect(page.getByText(DEFAULT_ERROR)).toBeVisible();
});
