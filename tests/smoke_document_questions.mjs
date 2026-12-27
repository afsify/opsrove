import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const { chromium } = createRequire(
  new URL("../frontend/package.json", import.meta.url),
)("playwright-core");
const base = "http://127.0.0.1:8765";
const password = readFileSync(0, "utf8");
const question = "What is the dispatch deadline?";
const browser = await chromium.launch({
  channel: "msedge",
  headless: true,
  args: ["--disable-background-networking"],
});
const pass = (check) => console.log("PASS " + check);

async function signIn(name, width) {
  const page = await browser.newPage({ viewport: { width, height: 840 } });
  page.setDefaultTimeout(8000);
  await page.goto(base);
  await page.getByLabel("Local username").fill(name);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("heading", { name: "Team workspace" }).waitFor();
  return page;
}

async function asOwner() {
  const context = await browser.newContext();
  const response = await context.request.post(base + "/api/login", {
    headers: { Origin: base },
    data: { username: "Mira", password },
  });
  assert.equal(response.status(), 200);
  const { csrf } = await (
    await context.request.get(base + "/api/session")
  ).json();
  return async (op, data = {}, file) => {
    const headers = { Origin: base, "X-CSRF-Token": csrf };
    if (file) headers["Content-Type"] = "application/octet-stream";
    const res = await context.request.post(base + "/api/Cedar/" + op, {
      headers,
      data: file ?? data,
    });
    assert.equal(res.status(), 200);
    return res.json();
  };
}

function workflow(page) {
  const button = (name) => page.getByRole("button", { name, exact: true });
  const examples = page
    .locator(".suggested-questions")
    .filter({ hasText: "Example questions from this document" });
  const example = examples.getByRole("button", { name: question, exact: true });
  const input = page.getByRole("textbox", { name: "Question" });
  let asks = 0;
  page.on("request", (request) => {
    if (/\/api\/[^/]+\/ask$/.test(request.url())) asks++;
  });
  return { page, button, examples, example, input, asks: () => asks };
}

async function holdCedarExamples(page) {
  let ready, release, done;
  const requested = new Promise((resolve) => {
    ready = resolve;
  });
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  const finished = new Promise((resolve) => {
    done = resolve;
  });
  await page.route(
    "**/api/Cedar/suggestions",
    async (route) => {
      try {
        assert.ok(route.request().postDataJSON().id);
        const response = await route.fetch();
        assert.equal(response.status(), 200);
        assert.deepEqual(await response.json(), [question]);
        ready();
        await gate;
        await route.fulfill({ response }).catch(() => {});
      } catch (error) {
        ready(error);
      } finally {
        done();
      }
    },
    { times: 1 },
  );
  return {
    async wait() {
      const error = await requested;
      if (error) throw error;
    },
    async release() {
      release();
      await finished;
    },
  };
}

try {
  for (const width of [1240, 390]) {
    const w = workflow(await signIn("Mira", width));
    const held = await holdCedarExamples(w.page);
    await w.button("Cedar.md").click();
    await held.wait();
    await w.examples.getByText("Checking example questions.").waitFor();
    await held.release();
    await w.example.click();
    await w.input.waitFor();
    assert.equal(await w.input.inputValue(), question);
    assert.equal(
      await w.input.evaluate((input) => input === document.activeElement),
      true,
    );
    await w.input.fill("What is the dispatch cutoff?");
    assert.equal(await w.asks(), 0);
    await w.input.fill(question);
    await w.button("Find evidence").click();
    await w.page.getByRole("button", { name: /Open source/ }).click();
    const panel = w.page.getByRole("region", { name: "Source evidence" });
    await panel
      .getByRole("heading", { name: "Cedar.md", exact: true })
      .waitFor();
    await panel.getByText(/Line 2$/).waitFor();
    assert.equal(
      await panel.locator("mark").textContent(),
      "Dispatch deadline: 16:00 IST.",
    );
    assert.equal(w.asks(), 1);
    assert.equal(
      await w.page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
      true,
    );
    pass(
      "loading, editable draft, zero auto-submit, explicit exact citation at " +
        width +
        "px",
    );
    await w.page.close();
  }

  const owner = await asOwner();
  const w = workflow(await signIn("Mira", 1240));
  await w.page.route(
    "**/api/Cedar/suggestions",
    (route) =>
      route.fulfill({
        status: 503,
        json: { detail: "Browser diagnostic" },
      }),
    { times: 1 },
  );
  await w.button("Cedar.md").click();
  await w.examples.getByText("Could not load suggested questions.").waitFor();
  await w.examples.getByRole("button", { name: "Retry suggestions" }).click();
  await w.example.waitFor();
  pass("document example error and retry");

  const doc = (await owner("documents")).find(
    ({ name }) => name === "Cedar.md",
  );
  assert.ok(doc);
  await owner("remove", { id: doc.id });
  await owner(
    "upload?name=Cedar.md",
    {},
    Buffer.from("# Welcome\nAsk reception for help."),
  );
  await w.example.click();
  await w.examples.getByText("This document is no longer available.").waitFor();
  assert.equal(await w.input.count(), 0);
  assert.equal(w.asks(), 0);
  await w.button("Q&A").click();
  await w.button("documents").click();
  await w.button("Cedar.md").click();
  await w.examples
    .getByText("No verified example questions were found for this document.")
    .waitFor();
  pass(
    "remote deletion blocks stale selection and same-name replacement shows honest empty state",
  );
  await w.page.close();

  await owner(
    "upload?name=Dispatch%20Probe.md",
    {},
    Buffer.from("# Dispatch\nDispatch deadline: 16:00 IST."),
  );
  const t = workflow(await signIn("Tara", 390));
  const scope = t.page.getByLabel("Workspace");
  const delayed = await holdCedarExamples(t.page);
  await t.button("Dispatch Probe.md").click();
  await delayed.wait();
  await scope.selectOption("Delta");
  await t.button("Delta.txt").waitFor();
  await delayed.release();
  await t.button("Delta.txt").click();
  await t.page
    .getByRole("heading", { name: "Delta.txt", exact: true })
    .waitFor();
  assert.equal(await t.examples.count(), 0);
  pass(
    "delayed source list is discarded on workspace change and viewer sees no examples",
  );

  await scope.selectOption("Cedar");
  await t.button("Dispatch Probe.md").click();
  await t.example.waitFor();
  const delayedSelection = await holdCedarExamples(t.page);
  await t.example.click();
  await delayedSelection.wait();
  await scope.selectOption("Delta");
  await delayedSelection.release();
  assert.equal(
    await t.button("documents").getAttribute("aria-pressed"),
    "true",
  );
  await scope.selectOption("Cedar");
  await t.button("Q&A").click();
  await t.input.waitFor();
  assert.equal(
    await t.page
      .getByRole("heading", { name: "Example questions from this document" })
      .count(),
    0,
  );
  assert.equal(t.asks(), 0);
  pass("delayed selection cannot navigate or submit after a workspace switch");

  await t.button("documents").click();
  await t.button("Dispatch Probe.md").click();
  await t.example.waitFor();
  await owner("grant", { target: "Tara", area: "qa", level: 0 });
  await t.example.click();
  await t.examples
    .getByText("Suggestions are unavailable with your current access.")
    .waitFor();
  assert.equal(await t.input.count(), 0);
  assert.equal(t.asks(), 0);
  pass("revoked Q&A access blocks selection");
  await t.page.close();
} finally {
  await browser.close();
}
