import { readFileSync } from "node:fs";
import { chromium } from "playwright-core";
import assert from "node:assert/strict";

const browser = await chromium.launch({
  channel: "msedge",
  headless: true,
  args: ["--disable-background-networking"],
});
function barrier() {
  let release;
  const until = new Promise((resolve) => {
    release = resolve;
  });
  return { until, release };
}
try {
  const page = await browser.newPage({
    viewport: { width: 1240, height: 820 },
  });
  page.setDefaultTimeout(7000);
  const button = (name) => page.getByRole("button", { name, exact: true });
  const text = (value) => page.getByText(value, { exact: true });
  const question = page.getByRole("textbox", { name: "Question" });
  const insufficient = page.getByRole("heading", {
    name: "Insufficient evidence",
  });
  const unsupported = "What is the parking duration?";
  const focus = (locator) =>
    locator.evaluate((e) => document.activeElement === e);
  let asks = 0;
  page.on("request", (request) => {
    if (/\/api\/[^/]+\/ask$/.test(request.url())) asks++;
  });

  await page.goto("http://127.0.0.1:8765");
  await page.getByLabel("Local username").fill("Sam");
  await page.getByLabel("Password").fill(readFileSync(0, "utf8"));
  await button("Sign in").click();
  await button("Q&A").click();
  await text("No supported suggestions are currently available.").waitFor();
  await question.fill(unsupported);

  const releaseFailure = barrier();
  await page.route(
    "**/api/Cedar/ask",
    async (route) => {
      await releaseFailure.until;
      await route.abort();
    },
    { times: 1 },
  );
  await button("Find evidence").click();
  await text("Searching your documents…").waitFor();
  assert.equal(await insufficient.count(), 0);
  releaseFailure.release();
  await page
    .getByRole("alert")
    .getByText("Could not search your documents. Your question is still here.")
    .waitFor();
  assert.equal(await insufficient.count(), 0);
  assert.equal(await question.inputValue(), unsupported);
  await button("Retry search").click();
  await insufficient.waitFor();
  await text(
    "OpsRove couldn't find enough supporting evidence in your organization's available documents.",
  ).waitFor();
  assert.equal(await question.inputValue(), unsupported);
  assert.equal(
    await page.getByRole("button", { name: /Open source/ }).count(),
    0,
  );
  assert.equal(asks, 2);

  await button("Edit question").press("Enter");
  assert(await focus(question));
  await question.fill(unsupported + " ");
  assert.equal(asks, 2);
  await button("Browse documents").click();
  const library = page.getByRole("heading", { name: /Library/ });
  await library.waitFor();
  await page.waitForFunction(() =>
    document.activeElement?.textContent?.startsWith("Library"),
  );
  await button("Q&A").click();
  assert.equal(await question.inputValue(), unsupported + " ");

  await button("Find evidence").click();
  await insufficient.waitFor();
  await button("Upload a document").press("Enter");
  const upload = page.locator('input[type="file"]');
  await upload.waitFor();
  await page.waitForFunction(() =>
    document.activeElement?.matches('input[type="file"]'),
  );
  await upload.setInputFiles({
    name: "Cedar Guide.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(
      "# Desk\nFirst check the log.\nCedar window: 3 hours.\n",
    ),
  });
  await button("Cedar Guide.md").waitFor();
  await button("Q&A").click();
  await button("Find evidence").click();
  await insufficient.waitFor();
  await text(
    "Try a different question that your documents can answer.",
  ).waitFor();
  const beforeSelection = asks;
  await button("What is the cedar window?").press("Enter");
  assert(await focus(question));
  assert.equal(await question.inputValue(), "What is the cedar window?");
  await question.fill("What is the cedar window? ");
  assert.equal(asks, beforeSelection);
  await button("Find evidence").click();
  const cite = page.getByRole("button", { name: /Open source/ });
  await cite.waitFor();
  assert.equal(asks, beforeSelection + 1);
  await cite.press("Enter");
  const source = page.getByRole("region", { name: /Source evidence/ });
  await source.getByRole("heading", { name: "Cedar Guide.md" }).waitFor();
  await source.getByText("Desk · v1 · Line 3").waitFor();
  await source
    .locator("mark")
    .getByText("Cedar window: 3 hours.", { exact: true })
    .waitFor();
  await button("Close evidence").press("Escape");
  await source.waitFor({ state: "detached" });
  assert(await focus(cite));
  console.log(
    "PASS desktop abstention, network failure and retry, permission-aware navigation, keyboard draft and explicit submit, exact source",
  );

  await page.setViewportSize({ width: 390, height: 844 });
  const captured = barrier(),
    delayed = barrier(),
    finished = barrier();
  await page.route(
    "**/api/Cedar/ask",
    async (route) => {
      try {
        const response = await route.fetch();
        assert.equal((await response.json()).answer, null);
        captured.release();
        await delayed.until;
        await route.fulfill({ response }).catch(() => {});
      } finally {
        finished.release();
      }
    },
    { times: 1 },
  );
  await question.fill(unsupported);
  await button("Find evidence").click();
  await Promise.race([
    captured.until,
    new Promise((_, reject) =>
      setTimeout(() => reject(Error("Delayed ask missing")), 5000),
    ),
  ]);
  await page.getByLabel("Workspace").selectOption("Delta");
  await library.waitFor();
  await button("Q&A").click();
  assert.notEqual(await question.inputValue(), unsupported);
  await text("No supported suggestions are currently available.").waitFor();
  delayed.release();
  await finished.until;
  assert.equal(await insufficient.count(), 0);
  assert.equal(await button("What is the cedar window?").count(), 0);
  await question.fill(unsupported);
  await button("Find evidence").click();
  await insufficient.waitFor();
  await text(
    "Ask your document administrator to add the relevant material.",
  ).waitFor();
  assert.equal(await button("Upload a document").count(), 0);
  assert(
    await page.evaluate(() => document.documentElement.scrollWidth <= 390),
  );

  await page.route(
    "**/api/Delta/ask",
    (route) => route.fulfill({ status: 403, json: { detail: "Forbidden" } }),
    { times: 1 },
  );
  await button("Find evidence").click();
  await text(
    "Knowledge search is unavailable with your current access.",
  ).waitFor();
  assert.equal(await insufficient.count(), 0);
  assert.equal(await button("Browse documents").count(), 0);
  console.log(
    "PASS 390px tenant switch with delayed real response, empty suggestions, read-only recovery, distinct denied state",
  );
} finally {
  await browser.close();
}
