import assert from "node:assert/strict";
import { readFileSync, appendFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";

const { chromium } = createRequire(
  new URL("../frontend/package.json", import.meta.url),
)("playwright-core");
const scenarios = JSON.parse(
  readFileSync("docs/stage_12_scenarios.json", "utf8"),
);
const password = readFileSync(0, "utf8");
const output = "docs/stage_12_browser_receipt.jsonl";
writeFileSync(output, "", { flag: "wx" });
const record = (event) => {
  const row = JSON.stringify(event);
  appendFileSync(output, row + "\n");
  console.log(row);
};
const browser = await chromium.launch({
  channel: "msedge",
  headless: true,
  args: ["--disable-background-networking"],
});

async function signIn(name, width) {
  const page = await browser.newPage({ viewport: { width, height: 840 } });
  page.setDefaultTimeout(6500);
  await page.goto("http://127.0.0.1:8765");
  await page.getByLabel("Local username").fill(name);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("button", { name: "Q&A", exact: true }).click();
  return page;
}

function walkthrough(page) {
  const button = (name) => page.getByRole("button", { name, exact: true });
  const input = page.getByRole("textbox", { name: "Question" });
  const abstained = page.getByRole("heading", {
    name: "Insufficient evidence",
  });
  const cite = page.getByRole("button", { name: /Open source/ });
  const panel = page.getByRole("region", { name: /Source evidence/ });
  let asks = 0;
  page.on("request", (request) => {
    if (/\/api\/[^/]+\/ask$/.test(request.url())) asks++;
  });
  async function submit(question) {
    if (question !== undefined) await input.fill(question);
    await button("Find evidence").click();
    await cite.or(abstained).first().waitFor();
    return (await abstained.count())
      ? "insufficient evidence"
      : "supported answer";
  }
  async function verify(scenario) {
    const aria = await cite.first().getAttribute("aria-label");
    const id = Number(aria.match(/\[(\d+)\]/)[1]);
    await cite.first().click();
    await panel
      .getByRole("heading", { name: scenario.source, exact: true })
      .waitFor();
    await panel.getByText(new RegExp(`Line ${scenario.line}$`)).waitFor();
    const line = await panel.locator("mark").textContent();
    assert.equal(line, scenario.quote);
    await button("Close evidence").click();
    return { id, document: scenario.source, line: scenario.line, quote: line };
  }
  return {
    page,
    button,
    input,
    abstained,
    cite,
    panel,
    submit,
    verify,
    asks: () => asks,
  };
}

try {
  const w = walkthrough(await signIn("Mira", 1240));
  const c1 = scenarios[0];
  let before = w.asks();
  let initial = await w.submit(c1.question);
  assert.equal(initial, "supported answer");
  record({
    scenario: 1,
    initial,
    action: "Opened source reference",
    additionalSubmissions: w.asks() - before - 1,
    classification: "Completed with verified evidence",
    citation: await w.verify(c1),
  });

  const c2 = scenarios[1];
  before = w.asks();
  initial = await w.submit(c2.question);
  assert.equal(initial, "insufficient evidence");
  await w.button("Browse documents").click();
  await w.button("Guest SOP.md").click();
  const preview = w.page.locator("pre");
  await preview.getByText(/Lost-property retention: 30 days/).waitFor();
  assert.equal((await preview.textContent()).split(/\r?\n/)[3], c2.quote);
  await w.button("Q&A").click();
  assert.equal(await w.input.inputValue(), c2.question);
  const final = await w.submit("What is the lost-property retention?");
  assert.equal(final, "supported answer");
  record({
    scenario: 2,
    initial,
    action:
      "Browsed SOP, returned to the preserved draft, edited the input and submitted using the policy field name",
    additionalSubmissions: w.asks() - before - 1,
    classification: "Completed with verified evidence",
    citation: await w.verify(c2),
    friction:
      "Browse and back preserved wording, but cleared the result and Edit question control.",
  });

  const c3 = scenarios[2];
  before = w.asks();
  initial = await w.submit(c3.question);
  assert.equal(initial, "insufficient evidence");
  const question = "What is the dispatch deadline?";
  await w.button(question).click();
  assert.equal(await w.input.inputValue(), question);
  const selectionSubmissions = w.asks() - before - 1;
  assert.equal(selectionSubmissions, 0);
  await w.submit();
  record({
    scenario: 3,
    initial,
    action:
      "Selected the dispatch-deadline suggestion, then explicitly submitted it",
    selectionSubmissions,
    additionalSubmissions: w.asks() - before - 1,
    classification: "Completed with verified evidence",
    citation: await w.verify(c3),
  });

  const c4 = scenarios[3];
  before = w.asks();
  initial = await w.submit(c4.question);
  assert.equal(initial, "insufficient evidence");
  assert.equal(await w.cite.count(), 0);
  const suggestions = await w.page
    .locator(".suggested-questions li button")
    .allTextContents();
  assert(suggestions.length > 0);
  assert(suggestions.every((q) => !q.toLowerCase().includes("parking")));
  await w.page
    .getByText("Try a different question that your documents can answer.", {
      exact: true,
    })
    .waitFor();
  record({
    scenario: 4,
    initial,
    action:
      "Reviewed suggestions and declined to substitute an unrelated question",
    suggestions,
    additionalSubmissions: w.asks() - before - 1,
    classification: "Correctly abstained",
    citation: null,
  });

  await w.page.route(
    "**/api/Cedar/ask",
    (route) =>
      route.fulfill({ status: 503, json: { detail: "Simulated outage" } }),
    { times: 1 },
  );
  await w.button("Find evidence").click();
  await w.page
    .getByRole("alert")
    .getByText("Could not search your documents. Your question is still here.")
    .waitFor();
  assert.equal(await w.abstained.count(), 0);
  assert.equal(await w.input.inputValue(), c4.question);
  await w.button("Retry search").waitFor();
  record({
    diagnostic: "Injected 503 outside the five scenarios",
    result:
      "Error alert and retry shown, question preserved, no abstention or citation",
  });
  await w.page.close();

  const c5 = scenarios[4];
  const t = walkthrough(await signIn("Tara", 390));
  before = t.asks();
  initial = await t.submit(c5.question);
  assert.equal(initial, "supported answer");
  const cedar = await t.verify(c5);
  await t.page.getByLabel("Workspace").selectOption("Delta");
  await t.button("Delta.txt").waitFor();
  assert.equal(await t.page.getByText(/16:00 IST/).count(), 0);
  assert.equal(await t.page.locator('input[type="file"]').count(), 0);
  await t.button("Q&A").click();
  assert.equal(await t.button("Find evidence").count(), 0);
  assert.equal(await t.button("Upload a document").count(), 0);
  assert.equal(await t.page.locator(".suggested-questions").count(), 0);
  await t.page.getByPlaceholder("Citation number").fill(String(cedar.id));
  const denial = t.page.waitForResponse((r) =>
    r.url().endsWith("/api/Delta/citation"),
  );
  await t.button("View citation").click();
  assert.equal((await denial).status(), 404);
  await t.panel.getByText(/Source unavailable/).waitFor();
  assert.equal(await t.panel.locator("mark").count(), 0);
  await t.button("Close evidence").click();
  await t.button("documents").click();
  await t.button("Delta.txt").click();
  const delta = t.page.locator("pre");
  await delta.getByText(c5.comparison.quote, { exact: true }).waitFor();
  assert.equal(
    (await delta.textContent()).split(/\r?\n/)[0],
    c5.comparison.quote,
  );
  assert(
    await t.page.evaluate(() => document.documentElement.scrollWidth <= 390),
  );
  record({
    scenario: 5,
    initial,
    action:
      "Opened Cedar citation, switched to Delta, verified old citation is unavailable, then opened the authorized Delta document preview",
    additionalSubmissions: t.asks() - before - 1,
    classification: "Completed with verified evidence",
    citation: cedar,
    comparison: { ...c5.comparison, mode: "document preview; no Q&A citation" },
    friction:
      "Viewer cannot ask or upload in Delta; comparison requires the library preview.",
  });
} finally {
  await browser.close();
}
