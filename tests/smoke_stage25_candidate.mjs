import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { assertDeletedSelectionClears, assertLibraryDiscovery } from "./stage31_library_acceptance.mjs";

const { chromium } = createRequire(
  new URL("../frontend/package.json", import.meta.url),
)("playwright-core");
const base = "http://127.0.0.1:8765";
const password = readFileSync(0, "utf8");
const question = "What is the room inspection deadline?";
const browser = await chromium.launch({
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

const filename = "Inspection Probe.md";
const quote = "1. **Room inspection deadline**: 17:00";
try {
  const owner = await asOwner();
  await owner("upload?name=Inspection%20Probe.md", {}, Buffer.from("# Current\n" + quote));
  const w = workflow(await signIn("Mira", 1240));
  await w.button(filename).click();
  await w.example.waitFor();
  const pending = await holdCedarExamples(w.page);
  await w.example.click();
  await pending.wait();
  try {
    await w.page.evaluate(() => window.dispatchEvent(new Event("focus")));
  } finally {
    await pending.release();
  }
  await w.input.waitFor();
  assert.equal(await w.input.inputValue(), question);
  assert.equal(w.asks(), 0);
  await w.button("Find evidence").click();
  await w.page.getByRole("button", { name: /Open source/ }).click();
  const panel = w.page.getByRole("region", { name: "Source evidence" });
  await panel.getByRole("heading", { name: filename, exact: true }).waitFor();
  await panel.getByText(/Line 2$/).waitFor();
  assert.equal(await panel.locator("mark").textContent(), quote);
  assert.equal(w.asks(), 1);
  await w.page.close();

  const t = workflow(await signIn("Tara", 390));
  await t.button(filename).click();
  await t.example.waitFor();
  const delayed = await holdCedarExamples(t.page);
  await t.example.click();
  await delayed.wait();
  try {
    await t.page.getByLabel("Workspace").selectOption("Delta");
    await t.button("Delta.txt").waitFor();
  } finally {
    await delayed.release();
  }
  await t.button("Delta.txt").click();
  await t.page.getByRole("heading", { name: "Delta.txt", exact: true }).waitFor();
  assert.equal(await t.examples.count(), 0);
  assert.equal(await t.input.count(), 0);
  assert.equal(t.asks(), 0);
  await t.page.close();
  pass("focus-safe selection, explicit exact citation, cross-workspace cancellation");

  const library = workflow(await signIn("Tara", 1240));
  await assertLibraryDiscovery(library.page);
  assert.equal(library.asks(), 0);
  await library.page.close();
  pass("name-only library filter, clear, retained selection, and workspace reset");

  const removal = workflow(await signIn("Mira", 1240));
  const summary = removal.page.getByText("Prepare a document for Knowledge", { exact: true });
  await summary.click();
  const guide = removal.page.locator("details").filter({ has: summary });
  const examples = guide.locator("pre");
  await examples.waitFor();
  const prepared = await examples.textContent();
  for (const example of [
    "The reception shift start time is 08:00.",
    "The equipment inspection interval is 7 days.",
    "The visitor badge limit is 12 badges.",
  ]) {
    assert.ok(prepared.includes(example));
  }
  await assertDeletedSelectionClears(removal.page);
  await removal.button("Q&A").click();
  await removal.page.getByText(/explicit clock time, duration, or count limit/).waitFor();
  assert.equal(removal.asks(), 0);
  await removal.page.close();
  pass("authorized upload and deletion clear selection; updated guidance is visible");
} finally {
  await browser.close();
}
