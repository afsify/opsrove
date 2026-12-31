import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, symlinkSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";

const { chromium } = createRequire(new URL("../frontend/package.json", import.meta.url))("playwright-core");
const { port, ca, reviewer, password, citation, quote, file } = JSON.parse(readFileSync(0, "utf8"));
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
          /^\/api\/(?:login|Cedar\/(?:state|documents|suggestions|citation)|Delta\/state)$/.test(url.pathname)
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
