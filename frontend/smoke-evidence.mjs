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
  page.setDefaultTimeout(6500);
  const button = (name) => page.getByRole("button", { name, exact: true });
  const text = (value) => page.getByText(value, { exact: true });
  const input = page.getByRole("textbox", { name: "Question" });
  const source = page.getByRole("region", { name: /Source evidence/ });
  const links = () => page.getByRole("button", { name: /Open source/ });
  async function ask(question) {
    await input.fill(question);
    await button("Find evidence").click();
    return links().first();
  }
  await page.goto("http://127.0.0.1:8765");
  await page.getByLabel("Local username").fill("Sam");
  await page.getByLabel("Password").fill(readFileSync(0, "utf8"));
  await button("Sign in").click();
  await page.locator('input[type="file"]').setInputFiles({
    name: "Cedar Evidence.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(
      "# Desk\nBefore the quote.\nCedar window: 3 hours.\n<script>plain text</script>\nBackup window: 5 hours.\n",
    ),
  });
  await button("Cedar Evidence.md").waitFor();
  await button("Q&A").click();
  const firstQuestion = "What is the cedar window?";
  const first = await ask(firstQuestion);
  await first.waitFor();
  const id = Number(
    (await first.getAttribute("aria-label")).match(/\[(\d+)\]/)[1],
  );
  const temporary = barrier();
  await page.route(
    "**/api/Cedar/citation",
    async (route) => {
      await temporary.until;
      await route.fulfill({
        status: 503,
        json: { detail: "Synthetic failure" },
      });
    },
    { times: 1 },
  );
  await first.focus();
  await first.press("Enter");
  await text("Loading source evidence…").waitFor();
  temporary.release();
  await text("Could not load source evidence.").waitFor();
  await button("Retry evidence").click();
  await source.getByRole("heading", { name: "Cedar Evidence.md" }).waitFor();
  await source.getByText("Desk · v1 · Line 3").waitFor();
  await source
    .locator("mark")
    .getByText("Cedar window: 3 hours.", { exact: true })
    .waitFor();
  await source
    .getByText("<script>plain text</script>", { exact: true })
    .waitFor();
  assert.equal(await source.locator("script").count(), 0);
  await button("Close evidence").press("Escape");
  await source.waitFor({ state: "detached" });
  assert(await first.evaluate((element) => document.activeElement === element));
  assert.equal(await input.inputValue(), firstQuestion);
  await page.getByRole("heading", { name: /Cedar window: 3 hours/ }).waitFor();
  console.log(
    "PASS desktop keyboard, answer preservation, exact context, text escaping, loading and retry",
  );

  const second = await ask("What is the backup window?");
  await second.waitFor();
  const otherId = Number(
    (await second.getAttribute("aria-label")).match(/\[(\d+)\]/)[1],
  );
  assert.notEqual(id, otherId);
  // Exercise multiple inline references with two genuine IDs. Today asks emit one ID.
  await page.route(
    "**/api/Cedar/ask",
    async (route) => {
      const response = await route.fetch();
      const answer = await response.json();
      await route.fulfill({
        response,
        json: {
          ...answer,
          answer: answer.answer + ` [${otherId}]`,
          citations: [id, otherId],
        },
      });
    },
    { times: 1 },
  );
  await ask(firstQuestion);
  await button(`Open source [${otherId}]`).click();
  await source
    .locator("mark")
    .getByText("Backup window: 5 hours.", { exact: true })
    .waitFor();
  await button("Close evidence").click();
  assert(
    await button(`Open source [${otherId}]`).evaluate(
      (element) => document.activeElement === element,
    ),
  );

  await page.setViewportSize({ width: 390, height: 844 });
  const delayed = barrier();
  const obtained = barrier();
  const finished = barrier();
  await page.route(
    "**/api/Cedar/citation",
    async (route) => {
      try {
        const response = await route.fetch();
        assert.equal((await response.json()).quote, "Cedar window: 3 hours.");
        obtained.release();
        await delayed.until;
        await route.fulfill({ response }).catch(() => {});
      } finally {
        finished.release();
      }
    },
    { times: 1 },
  );
  await button(`Open source [${id}]`).click();
  await Promise.race([
    obtained.until,
    new Promise((_, reject) =>
      setTimeout(() => reject(Error("Delayed source request missing")), 4500),
    ),
  ]);
  await page.getByLabel("Workspace").selectOption("Delta");
  await button("Delta.md").waitFor();
  delayed.release();
  await finished.until;
  assert.equal(await source.count(), 0);
  await button("Q&A").click();
  await (await ask("What is the delta window?")).click();
  await source.getByRole("heading", { name: "Delta.md" }).waitFor();
  assert(
    await page.evaluate(() => document.documentElement.scrollWidth <= 390),
  );
  await button("Close evidence").click();

  await page.getByLabel("Workspace").selectOption("Cedar");
  await button("Cedar Evidence.md").waitFor();
  page.once("dialog", (dialog) => dialog.accept());
  await button("Delete").click();
  await button("Cedar Evidence.md").waitFor({ state: "detached" });
  await button("Q&A").click();
  await page.getByPlaceholder("Citation number").fill(String(id));
  await button("View citation").click();
  await source.getByText(/Source unavailable/).waitFor();
  assert.equal(await source.locator("mark").count(), 0);
  console.log(
    "PASS mobile, two independent inline references, tenant-switch abort and unavailable after deletion",
  );
} finally {
  await browser.close();
}
