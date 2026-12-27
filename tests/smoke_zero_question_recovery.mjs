import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const { chromium } = createRequire(
  new URL("../frontend/package.json", import.meta.url),
)("playwright-core");
const password = readFileSync(0, "utf8");
const browser = await chromium.launch({
  channel: "msedge",
  headless: true,
  args: ["--disable-background-networking"],
});
const filename = "Saltmere Evening Walks.txt";
const body = "Guides collect spare water at the desk before the evening walk.";
const guideTitle = "Prepare a document for Knowledge";
const action = "Open document preparation guide";
const status =
  "This document uploaded successfully. No verified example questions were found for this document.";

async function signIn(name, width, configure) {
  const page = await browser.newPage({ viewport: { width, height: 840 } });
  page.setDefaultTimeout(8000);
  if (configure) await configure(page);
  await page.goto("http://127.0.0.1:8765");
  await page.getByLabel("Local username").fill(name);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("heading", { name: "Team workspace" }).waitFor();
  return page;
}

async function openPreview(page, name) {
  await page.getByRole("button", { name, exact: true }).click();
  await page.getByRole("heading", { name, exact: true }).waitFor();
}

try {
  for (const width of [1240, 390]) {
    const page = await signIn("Mira", width);
    if (width === 1240) {
      await page.getByLabel("Upload .txt or .md").setInputFiles({
        name: filename,
        mimeType: "text/plain",
        buffer: Buffer.from(body),
      });
    }
    await openPreview(page, filename);
    await page.getByRole("status").filter({ hasText: status }).waitFor();
    const guide = page.locator("summary", { hasText: guideTitle });
    assert.equal(
      await guide.evaluate((summary) => summary.parentElement.open),
      false,
    );
    let mutations = 0;
    page.on("request", (request) => {
      if (/\/api\/[^/]+\/(?:ask|remove|upload)(?:\?|$)/.test(request.url()))
        mutations++;
    });

    const next = page.getByRole("button", { name: action, exact: true });
    await next.focus();
    await next.press("Enter");
    assert.equal(
      await guide.evaluate((summary) => summary.parentElement.open),
      true,
    );
    assert.equal(
      await guide.evaluate((summary) => summary === document.activeElement),
      true,
    );
    assert.equal(
      await guide.evaluate((summary) => {
        const rect = summary.getBoundingClientRect();
        return rect.top >= 0 && rect.bottom <= innerHeight;
      }),
      true,
    );
    const panel = page
      .locator("article")
      .filter({
        has: page.getByRole("heading", { name: filename, exact: true }),
      });
    assert.equal(await panel.locator("pre").textContent(), body);
    assert.equal(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
      true,
    );
    assert.equal(mutations, 0);
    console.log(
      "PASS zero-question message, keyboard action, guide focus, unchanged preview and no writes at " +
        width +
        "px",
    );

    await openPreview(page, "Cedar.md");
    await page
      .getByRole("button", {
        name: "What is the dispatch deadline?",
        exact: true,
      })
      .waitFor();
    assert.equal(await next.count(), 0);
    console.log(
      "PASS answerable source retains existing example without recovery action at " +
        width +
        "px",
    );
    await page.close();
  }

  // Exercise the mixed-grant display without modifying any stored permissions.
  const reader = await signIn("Tara", 390, (page) =>
    page.route(
      "**/api/Cedar/state",
      async (route) => {
        const response = await route.fetch();
        const state = await response.json();
        assert.ok(state.levels.qa >= 2);
        state.levels.docs = 1;
        await route.fulfill({ response, json: state });
      },
      { times: 1 },
    ),
  );
  await openPreview(reader, filename);
  await reader.getByRole("status").filter({ hasText: status }).waitFor();
  await reader
    .getByText(
      "Ask your document administrator to review how the facts are written.",
    )
    .waitFor();
  assert.equal(
    await reader.getByRole("button", { name: action, exact: true }).count(),
    0,
  );
  assert.equal(
    await reader.locator("summary", { hasText: guideTitle }).count(),
    0,
  );
  assert.equal(await reader.getByLabel("Upload .txt or .md").count(), 0);
  console.log(
    "PASS read-only document display with Q&A shows informational guidance only",
  );

  await reader.getByLabel("Workspace").selectOption("Delta");
  await openPreview(reader, "Delta.txt");
  assert.equal(
    await reader
      .getByRole("heading", { name: "Example questions from this document" })
      .count(),
    0,
  );
  assert.equal(
    await reader.getByRole("button", { name: action, exact: true }).count(),
    0,
  );
  assert.equal(await reader.getByLabel("Upload .txt or .md").count(), 0);
  console.log(
    "PASS actual Delta viewer retains unrestricted preview access within existing read grant, without upload or question examples",
  );
} finally {
  await browser.close();
}
