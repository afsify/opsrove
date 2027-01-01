import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, symlinkSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";

const { chromium } = createRequire(new URL("../frontend/package.json", import.meta.url))("playwright-core");
const { port, ca, reviewer, password, citation, quote, file, passageMode } = JSON.parse(readFileSync(0, "utf8"));
assert.ok(passageMode === undefined || ["owner", "docs-only"].includes(passageMode));
const host = "preview.opsrove.test";
const origin = `https://${host}`;
assert.ok(Number.isInteger(port) && port > 1024 && port <= 65535);
assert.ok(Number.isSafeInteger(citation) && citation > 0);
const home = process.env.HOME;
assert.ok(home);
const nss = join(home, ".pki", "nssdb");
mkdirSync(nss, { recursive: true, mode: 0o700 });
mkdirSync(join(home, ".local", "share", "pki"), { recursive: true, mode: 0o700 });
symlinkSync(nss, join(home, ".local", "share", "pki", "nssdb"), "dir");
const certutil = (...args) => execFileSync("certutil", [...args, "-d", `sql:${nss}`], { stdio: "ignore" });
certutil("-N", "--empty-password");

async function withBrowser(acceptCredentials, task) {
  const browser = await chromium.launch({
    headless: true,
    args: [
      "--no-proxy-server", "--disable-quic", "--disable-background-networking", "--disable-component-update",
      `--host-resolver-rules=MAP ${host} 127.0.0.1:${port}, MAP * ~NOTFOUND`,
    ],
  });
  try {
    const context = await browser.newContext({
      serviceWorkers: "block",
      ignoreHTTPSErrors: false,
      ...(acceptCredentials ? { httpCredentials: { username: "reviewer", password: reviewer, origin } } : {}),
    });
    const blocked = [];
    await context.route("**/*", (route) => {
      const req = route.request();
      const url = new URL(req.url());
      const safe = url.origin === origin && (
        req.method() === "GET" && (
          ["/", "/api/limits", "/api/session", "/favicon.ico"].includes(url.pathname) ||
          /^\/assets\/[A-Za-z0-9_-]+\.(js|css)$/.test(url.pathname)
        ) ||
        req.method() === "POST" &&
          (/^\/api\/(?:login|Cedar\/(?:state|documents|suggestions|citation)|Delta\/state)$/.test(url.pathname) ||
            (passageMode !== undefined && /^\/api\/(?:Cedar\/passage-search|logout)$/.test(url.pathname)) ||
            (passageMode === "owner" && /^\/api\/Cedar\/(?:upload|remove)$/.test(url.pathname)))
      );
      if (safe) return route.continue();
      blocked.push(true);
      return route.abort("blockedbyclient");
    });
    const page = await context.newPage();
    page.setDefaultTimeout(10_000);
    await task(page, context);
    assert.equal(blocked.length, 0, "Unexpected browser request was blocked");
  } finally {
    await browser.close();
  }
}

await withBrowser(false, async (page) => {
  await assert.rejects(page.goto(origin), /ERR_CERT_AUTHORITY_INVALID/);
});
certutil("-A", "-n", "OpsRove disposable reviewer CA", "-t", "C,,", "-i", ca);

await withBrowser(false, async (page) => {
  assert.equal((await page.goto(origin)).status(), 401);
});

if (passageMode !== undefined) {
  await withBrowser(true, async (page, context) => {
    const operations = [];
    page.on("request", (request) => {
      const url = new URL(request.url());
      if (request.method() === "POST" && url.pathname.startsWith("/api/"))
        operations.push(url.pathname);
    });
    assert.equal((await page.goto(origin)).status(), 200);
    await page.getByLabel("Local username").fill("Mira");
    await page.getByLabel("Password").fill(password);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.getByRole("heading", { name: "Team workspace", exact: true }).waitFor();
    const cookie = (await context.cookies(origin + "/api/session")).find((item) => item.name === "opsrove_sid");
    assert.ok(cookie?.secure && cookie.httpOnly && cookie.sameSite === "Strict");

    const form = page.getByRole("form", { name: "Passage search" });
    const field = form.getByLabel("Passage text");
    const submit = form.getByRole("button", { name: "Find passages", exact: true });
    const ready = page.getByRole("heading", { name: "Matching passages", exact: true });
    const noMatches = page.getByText("No passages match this text.", { exact: true });
    const literalName = "Fictional Browser Literal.md";
    const literal = "  Check BROWSER_50% [tray].";
    const phrase = "browser_50% [TRAY].";
    const capName = "Fictional Browser Cap.md";
    const cap = "Fictional stage43 cap marker";
    const count = () => operations.filter((path) => path === "/api/Cedar/passage-search").length;
    const search = async (term) => {
      const before = count();
      await field.fill(term);
      await submit.click();
      await ready.waitFor();
      assert.equal(count(), before + 1, "Expected exactly one explicitly submitted request");
    };

    await field.waitFor();
    assert.equal(count(), 0, "Passage search must not run on mount");
    await field.fill(phrase);
    assert.equal(count(), 0, "Typing must not auto-submit");
    await submit.click();
    await ready.waitFor();
    assert.equal(count(), 1);
    const result = page.getByRole("listitem").filter({ hasText: literalName });
    assert.equal(await result.count(), 1);
    assert.match(await result.textContent(), /Version 1.*Line 2/s);
    assert.equal(await result.locator("pre").textContent(), literal);
    if (passageMode === "docs-only") {
      // Actual synthetic viewer role with docs=1, qa=0 before this login.
      await page.getByText("KNOWLEDGE / viewer", { exact: true }).waitFor();
      assert.equal(await page.getByLabel("Upload .txt or .md").count(), 0);
      await page.getByRole("button", { name: "Q&A", exact: true }).click();
      await page.getByText("Access is disabled for this area.", { exact: true }).waitFor();
      await page.getByRole("button", { name: "documents", exact: true }).click();
      await field.waitFor();
      assert.equal(await ready.count(), 0);
      assert.equal(count(), 1);
    } else {
      await search("no such fictional Stage43 phrase");
      await noMatches.waitFor();
      await search(cap);
      const capped = page.getByRole("listitem").filter({ hasText: capName });
      assert.equal(await capped.count(), 20);
      assert.equal(await capped.first().locator("pre").textContent(), cap + " 01.");
      assert.equal(await capped.last().locator("pre").textContent(), cap + " 20.");
      await page.getByText("Showing the first 20 matches. Refine the search to narrow the list.", { exact: true }).waitFor();

      // Hold an actual first request, edit, complete a newer search, then release
      // the old route. The application must abort or ignore old data.
      const pattern = "**/api/Cedar/passage-search";
      let releaseOld;
      const oldGate = new Promise((resolve) => { releaseOld = resolve; });
      let markOld;
      const seenOld = new Promise((resolve) => { markOld = resolve; });
      let finishOld;
      const handledOld = new Promise((resolve) => { finishOld = resolve; });
      const holdOld = async (route) => {
        const request = route.request();
        if (request.method() === "POST" && request.postDataJSON().target === phrase) {
          markOld();
          await oldGate;
          // An aborted fetch may already have disposed of this interception.
          try { await route.fallback(); } catch {} finally { finishOld(); }
        } else {
          await route.fallback();
        }
      };
      await page.route(pattern, holdOld);
      try {
        await field.fill(phrase);
        await submit.click();
        await Promise.race([seenOld, new Promise((_, reject) => setTimeout(() => reject(new Error("Delayed request did not arrive")), 10000))]);
        await field.fill("no such fictional Stage43 phrase");
        assert.equal(await ready.count(), 0);
        await submit.click();
        await noMatches.waitFor();
        releaseOld();
        await handledOld;
        await page.unroute(pattern, holdOld);
        assert.equal(await result.count(), 0);
        await noMatches.waitFor();
      } finally {
        releaseOld();
        await page.unroute(pattern, holdOld);
      }

      // Error shapes are explicit test-only interceptions, not a substitute for
      // any successful real API case above.
      await search(phrase);
      await page.route(pattern, (route) => route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({ matches: [{ passage: 1 }], truncated: false }),
      }), { times: 1 });
      await submit.click();
      await page.getByText("Could not load matching passages.", { exact: true }).waitFor();
      assert.equal(await result.count(), 0);
      await search(phrase);
      await page.route(pattern, (route) => route.fallback({
        headers: { ...route.request().headers(), "x-csrf-token": "" },
      }), { times: 1 });
      await submit.click();
      await page.getByText("Passage search is unavailable with your current access.", { exact: true }).waitFor();
      assert.equal(await result.count(), 0);
      await search(phrase);
      const beforeFocus = count();
      await page.evaluate(() => window.dispatchEvent(new Event("focus")));
      await ready.waitFor({ state: "detached" });
      assert.equal(count(), beforeFocus);
      await search(phrase);
      const beforeVisibility = count();
      await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
      await ready.waitFor({ state: "detached" });
      assert.equal(count(), beforeVisibility);

      // Actual UI upload and removal of one separate fictional document.
      await search(phrase);
      const ephemeralName = "Fictional Search Lifecycle.md";
      const ephemeralQuote = "Fictional browser lifecycle marker.";
      await page.getByLabel("Upload .txt or .md").setInputFiles({
        name: ephemeralName, mimeType: "text/markdown",
        buffer: Buffer.from("# Current\n" + ephemeralQuote + "\n"),
      });
      const uploaded = page.getByRole("button", { name: ephemeralName, exact: true });
      await uploaded.waitFor();
      await ready.waitFor({ state: "detached" });
      await search(ephemeralQuote);
      assert.equal(await page.getByRole("listitem").filter({ hasText: ephemeralName }).locator("pre").textContent(), ephemeralQuote);
      page.once("dialog", (dialog) => dialog.accept());
      await uploaded.locator("..").getByRole("button", { name: "Delete", exact: true }).click();
      await uploaded.waitFor({ state: "detached" });
      await ready.waitFor({ state: "detached" });
      await search(ephemeralQuote);
      await noMatches.waitFor();
      await search(phrase);
      const beforeTab = count();
      await page.getByRole("button", { name: "Q&A", exact: true }).click();
      await page.getByRole("heading", { name: "Ask your documents", exact: true }).waitFor();
      await page.getByRole("button", { name: "documents", exact: true }).click();
      await field.waitFor();
      assert.equal(await ready.count(), 0);
      assert.equal(count(), beforeTab);
      await search(phrase);
    }
    await page.getByRole("button", { name: "Log out", exact: true }).click();
    await page.getByRole("button", { name: "Sign in", exact: true }).waitFor();
    assert.equal(await ready.count(), 0);
    assert.ok(!operations.some((path) => /\/api\/Cedar\/(?:ask|citation|save|actions|action|drop)$/.test(path)),
      "Passage discovery caused a Q&A, citation or action request");
  });
} else {
await withBrowser(true, async (page, context) => {
  assert.equal((await page.goto(origin)).status(), 200);
  assert.equal(new URL(page.url()).origin, origin);
  await page.getByLabel("Local username").fill("Mira");
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("heading", { name: "Team workspace", exact: true }).waitFor();
  const cookie = (await context.cookies(origin + "/api/session")).find((item) => item.name === "opsrove_sid");
  assert.ok(cookie?.secure && cookie.httpOnly && cookie.sameSite === "Strict");

  await page.getByText("Review walkthrough", { exact: true }).click();
  await page.getByRole("button", { name: "Open Q&A", exact: true }).click();
  await page.getByPlaceholder("Citation number", { exact: true }).fill(String(citation));
  await page.getByRole("button", { name: "View citation", exact: true }).click();
  const evidence = page.getByRole("region", { name: /Source evidence/ });
  await evidence.getByRole("heading", { name: file, exact: true }).waitFor();
  assert.equal(await evidence.getByLabel("Exact quotation").textContent(), quote);
  await evidence.getByText(/Line 2$/).waitFor();

  const denied = await page.evaluate(async () => {
    const session = await (await fetch("/api/session")).json();
    const check = (org, token) => fetch(`/api/${org}/state`, {
      method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": token }, body: "{}",
    }).then((response) => response.status);
    return [await check("Cedar", ""), await check("Delta", session.csrf)];
  });
  assert.deepEqual(denied, [403, 403]);
});
}
