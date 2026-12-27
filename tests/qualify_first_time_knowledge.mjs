import assert from "node:assert/strict";
import { readFileSync, writeFileSync, appendFileSync } from "node:fs";
import { createRequire } from "node:module";

const { chromium } = createRequire(
  new URL("../frontend/package.json", import.meta.url),
)("playwright-core");
const fixture = JSON.parse(readFileSync("docs/stage_19_scenario.json", "utf8"));
const receipt = "docs/stage_19_workflow.jsonl";
writeFileSync(receipt, "", { flag: "wx" });
function record(data) {
  const row = JSON.stringify(data);
  appendFileSync(receipt, row + "\n");
  console.log(row);
}
const browser = await chromium.launch({
  channel: "msedge",
  headless: true,
  args: ["--disable-background-networking"],
});

try {
  const page = await browser.newPage({
    viewport: { width: fixture.viewport_width, height: 840 },
  });
  page.setDefaultTimeout(9000);
  const button = (name) => page.getByRole("button", { name, exact: true });
  const draft = page.getByRole("textbox", { name: "Question" });
  const examples = page
    .locator(".suggested-questions")
    .filter({ hasText: "Example questions from this document" });
  const insufficient = page.getByRole("heading", {
    name: "Insufficient evidence",
  });
  const sourceButton = page.getByRole("button", { name: /Open source/ });
  const sourcePanel = page.getByRole("region", { name: "Source evidence" });
  const askPath = "/api/" + fixture.workspace + "/ask";
  let asks = 0;
  page.on("request", (request) => {
    if (request.url().endsWith(askPath)) asks++;
  });

  await page.goto("http://127.0.0.1:8765");
  await page.getByLabel("Local username").fill(fixture.account);
  await page.getByLabel("Password").fill(readFileSync(0, "utf8"));
  await button("Sign in").click();
  assert.equal(
    await page.getByLabel("Workspace").inputValue(),
    fixture.workspace,
  );
  await button("Activate free").waitFor();
  assert.equal(await page.getByRole("checkbox").isChecked(), false);
  await button("Activate free").click();
  assert.equal(await page.getByRole("checkbox").isChecked(), false);
  await button("Activate free").waitFor();
  await page.getByRole("checkbox").check();
  const activated = page.waitForResponse((response) =>
    response.url().endsWith("/api/" + fixture.workspace + "/activate"),
  );
  await button("Activate free").click();
  assert.equal((await activated).status(), 200);
  const upload = page.getByLabel("Upload .txt or .md");
  await upload.waitFor();

  const guide = page.locator("summary", {
    hasText: "Prepare a document for Knowledge",
  });
  await guide.click();
  await page
    .getByText(/successful upload does not guarantee an answer/)
    .waitFor();
  assert.equal(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
    true,
  );
  record({
    step: "onboarding",
    width: fixture.viewport_width,
    account: fixture.account,
    workspace: fixture.workspace,
    activation: "owner activated with explicit opt-in",
    guideReviewed: true,
  });

  for (const [kind, doc] of [
    ["structured", fixture.structured],
    ["narrative", fixture.narrative],
  ]) {
    assert.equal(doc.body.split("\n")[doc.source_line - 1], doc.quote);
    const uploaded = page.waitForResponse((response) =>
      response.url().includes("/api/" + fixture.workspace + "/upload?"),
    );
    await upload.setInputFiles({
      name: doc.filename,
      mimeType: doc.filename.endsWith(".md") ? "text/markdown" : "text/plain",
      buffer: Buffer.from(doc.body),
    });
    assert.equal((await uploaded).status(), 200);
    await button(doc.filename).click();
    await page
      .getByRole("heading", { name: doc.filename, exact: true })
      .waitFor();
    const empty = examples.getByText(
      "No verified example questions were found for this document.",
    );
    const listed = examples.getByRole("button");
    await listed.first().or(empty).waitFor();
    const questions = await listed.allTextContents();
    assert.equal(
      await page.locator("article pre").last().textContent(),
      doc.body,
    );
    record({
      step: "document",
      kind,
      filename: doc.filename,
      uploaded: true,
      examples: questions,
      intendedFact: doc.expected_fact,
    });
  }

  async function submit() {
    const pending = page.waitForResponse((response) =>
      response.url().endsWith(askPath),
    );
    const question = await draft.inputValue();
    await button("Find evidence").click();
    const response = await pending;
    assert.equal(response.status(), 200);
    const result = await response.json();
    if (result.answer === null) {
      await insufficient.waitFor();
      assert.equal(await sourceButton.count(), 0);
      return { question, outcome: "insufficient evidence", citation: null };
    }
    await sourceButton.first().click();
    await sourcePanel.locator("mark").first().waitFor();
    const title = await sourcePanel
      .getByRole("heading", { level: 4 })
      .allTextContents();
    const metadata = await sourcePanel
      .getByText(/Lines? \d+(?:-\d+)?$/)
      .first()
      .textContent();
    const line = metadata.match(/Lines? \d+(?:-\d+)?$/)?.[0];
    const quote = await sourcePanel.locator("mark").textContent();
    await button("Close evidence").click();
    return {
      question,
      outcome: "answered",
      answer: result.answer,
      citation: { title, line, quote },
    };
  }

  await button(fixture.structured.filename).click();
  const sample = examples.getByRole("button", { name: /robe warmer/i });
  const observedQuestion = (await sample.textContent()).trim();
  const before = asks;
  await sample.click();
  await draft.waitFor();
  assert.equal(await draft.inputValue(), observedQuestion);
  await draft.fill(observedQuestion.replace("preheat", "warm-up"));
  assert.notEqual(await draft.inputValue(), observedQuestion);
  assert.equal(asks, before);
  await draft.fill(observedQuestion);
  function exact(result, doc) {
    return (
      result.citation !== null &&
      result.citation.title.includes(doc.filename) &&
      result.citation.line === "Line " + doc.source_line &&
      result.citation.quote === doc.quote
    );
  }
  const discovery = await submit();
  record({
    step: "example ask",
    ...discovery,
    editedDraft: true,
    autoSubmissions: asks - before - 1,
    exact: exact(discovery, fixture.structured),
  });

  await draft.fill(fixture.structured.question);
  const natural = await submit();
  record({
    step: "natural structured ask",
    ...natural,
    exact: exact(natural, fixture.structured),
  });
  if (natural.outcome === "insufficient evidence") {
    const recovery = page
      .locator(".suggested-questions")
      .getByRole("button", { name: observedQuestion, exact: true });
    const beforeRecovery = asks;
    await recovery.click();
    assert.equal(await draft.inputValue(), observedQuestion);
    assert.equal(asks, beforeRecovery);
    const recovered = await submit();
    record({
      step: "one recovery",
      ...recovered,
      used: "same-objective verified suggestion",
      exact: exact(recovered, fixture.structured),
    });
  }

  await draft.fill(fixture.narrative.question);
  const narrative = await submit();
  record({
    step: "natural narrative ask",
    ...narrative,
    exact: exact(narrative, fixture.narrative),
  });

  await draft.fill(fixture.unsupported);
  record({ step: "unsupported ask", ...(await submit()) });
  record({ step: "finished", explicitSubmissions: asks });
} finally {
  await browser.close();
}
