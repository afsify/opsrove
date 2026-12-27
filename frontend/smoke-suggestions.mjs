import { readFileSync } from "node:fs";
import { chromium } from "playwright-core";
import assert from "node:assert/strict";

const browser = await chromium.launch({
  channel: "msedge",
  headless: true,
  args: ["--disable-background-networking"],
});
try {
  const page = await browser.newPage({
    viewport: { width: 1240, height: 820 },
  });
  page.setDefaultTimeout(7000);
  let asks = 0;
  page.on("request", (req) => {
    if (/\/api\/[^/]+\/ask$/.test(req.url())) asks++;
  });
  const button = (name) => page.getByRole("button", { name, exact: true });
  const text = (value) => page.getByText(value, { exact: true });
  const question = page.getByRole("textbox", { name: "Question" });
  function barrier() {
    let release;
    const until = new Promise((resolve) => {
      release = resolve;
    });
    return { until, release };
  }
  await page.goto("http://127.0.0.1:8765");
  await page.getByLabel("Local username").fill("Sam");
  await page.getByLabel("Password").fill(readFileSync(0, "utf8"));
  await button("Sign in").click();
  const failed = barrier();
  await page.route(
    "**/api/Cedar/suggestions",
    async (route) => {
      await failed.until;
      await route.fulfill({
        status: 503,
        json: { detail: "Synthetic request failure" },
      });
    },
    { times: 1 },
  );
  await button("Q&A").click();
  await text("Loading suggested questions…").waitFor();
  assert(await question.isEnabled());
  failed.release();
  await text("Could not load suggested questions.").waitFor();
  await button("Retry suggestions").click();
  await text("No supported suggestions are currently available.").waitFor();
  await button("documents").click();
  await page.locator('input[type="file"]').setInputFiles({
    name: "Cedar.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("- Cedar window: 3 hours.\n"),
  });
  await button("Cedar.md").waitFor();
  await button("Q&A").click();
  await button("What is the cedar window?").click();
  assert.equal(await question.inputValue(), "What is the cedar window?");
  assert(
    await question.evaluate((element) => document.activeElement === element),
  );
  assert.equal(asks, 0);
  await question.fill("What is the cedar window? ");
  await button("Find evidence").click();
  await page
    .getByText(/Cedar window: 3 hours/)
    .first()
    .waitFor();
  assert.equal(asks, 1);
  console.log(
    "PASS desktop loading, error, retry, empty, selection, editing and explicit submit",
  );

  await page.setViewportSize({ width: 390, height: 844 });
  await button("documents").click();
  const delayed = barrier();
  const obtained = barrier();
  const completed = barrier();
  await page.route(
    "**/api/Cedar/suggestions",
    async (route) => {
      try {
        const response = await route.fetch();
        assert.deepEqual(await response.json(), ["What is the cedar window?"]);
        obtained.release();
        await delayed.until;
        await route.fulfill({ response }).catch(() => {});
      } finally {
        completed.release();
      }
    },
    { times: 1 },
  );
  await button("Q&A").click();
  await Promise.race([
    obtained.until,
    new Promise((_, reject) =>
      setTimeout(() => reject(Error("Delayed route missing")), 5000),
    ),
  ]);
  await page.getByLabel("Workspace").selectOption("Delta");
  await button("Delta.md").waitFor();
  await button("Q&A").click();
  await button("What is the delta window?").waitFor();
  delayed.release();
  await completed.until;
  assert.equal(await button("What is the cedar window?").count(), 0);
  assert(
    await page.evaluate(() => document.documentElement.scrollWidth <= 390),
  );
  await page.getByLabel("Workspace").selectOption("Cedar");
  await button("Cedar.md").waitFor();
  page.once("dialog", (dialog) => dialog.accept());
  await button("Delete").click();
  await button("Cedar.md").waitFor({ state: "detached" });
  await button("Q&A").click();
  await text("No supported suggestions are currently available.").waitFor();
  assert.equal(asks, 1);
  console.log(
    "PASS 390px organization switch, stale response rejection and delete refresh",
  );
} finally {
  await browser.close();
}
