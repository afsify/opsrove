import assert from "node:assert/strict";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";

const { chromium } = createRequire(
  new URL("../frontend/package.json", import.meta.url),
)("playwright-core");
const password = readFileSync(0, "utf8");
const base = "http://127.0.0.1:8765";
const source = JSON.parse(
  readFileSync("docs/stage_19_scenario.json", "utf8"),
).structured;
const browser = await chromium.launch({
  channel: "msedge",
  headless: true,
  args: ["--disable-background-networking"],
});

try {
  const page = await browser.newPage({ viewport: { width: 390, height: 840 } });
  page.setDefaultTimeout(9000);
  const button = (name) => page.getByRole("button", { name, exact: true });
  const milestones = [];
  let asks = 0;
  page.on("request", (request) => {
    if (request.url().endsWith("/api/Cedar/ask")) asks++;
  });

  await page.goto(base);
  await page.getByLabel("Local username").waitFor();
  const start = performance.now();
  function mark(step) {
    milestones.push({
      step,
      elapsed_ms: Math.round(performance.now() - start),
    });
  }
  await page.getByLabel("Local username").fill("Mira");
  await page.getByLabel("Password").fill(password);
  await button("Sign in").click();
  assert.equal(await page.getByLabel("Workspace").inputValue(), "Cedar");
  const upload = page.getByLabel("Upload .txt or .md");
  await upload.waitFor();
  mark("Signed in to the active Cedar workspace");

  const uploaded = page.waitForResponse((r) =>
    r.url().includes("/api/Cedar/upload?"),
  );
  await upload.setInputFiles({
    name: source.filename,
    mimeType: "text/markdown",
    buffer: Buffer.from(source.body),
  });
  const reply = await uploaded;
  assert.equal(reply.status(), 200);
  const { id: documentId } = await reply.json();
  await button(source.filename).click();
  const preview = page.locator("article").filter({
    has: page.getByRole("heading", { name: source.filename, exact: true }),
  });
  await preview
    .getByRole("heading", { name: source.filename, exact: true })
    .waitFor();
  const previewText = await preview.locator("pre").textContent();
  assert.equal(previewText, source.body);
  mark("Uploaded and verified the document preview");

  const examples = preview.locator(".suggested-questions");
  const select = examples.getByRole("button", {
    name: /robe warmer preheat duration/i,
  });
  const displayedQuestion = (await select.textContent()).trim();
  const verifiedExamples = await examples.getByRole("button").allTextContents();
  await select.click();
  const draft = page.getByRole("textbox", { name: "Question" });
  await draft.waitFor();
  assert.equal(await draft.inputValue(), displayedQuestion);
  assert.equal(asks, 0);
  mark("Selected a verified question with no automatic submission");

  const firstAsk = page.waitForResponse((r) =>
    r.url().endsWith("/api/Cedar/ask"),
  );
  await button("Find evidence").click();
  const answered = await firstAsk;
  assert.equal(answered.status(), 200);
  const answer = await answered.json();
  assert.equal(answer.answer, source.quote + " [" + answer.citation + "]");
  mark("Explicitly submitted and received the supported answer");
  await page.getByRole("button", { name: /Open source/ }).click();
  const panel = page.getByRole("region", { name: "Source evidence" });
  await panel
    .getByRole("heading", { name: source.filename, exact: true })
    .waitFor();
  await panel.getByText(/Line 2$/).waitFor();
  const quoted = await panel.locator("mark").textContent();
  assert.equal(quoted, previewText.split("\n")[source.source_line - 1]);
  assert.equal(quoted, source.quote);
  mark("Opened exact source quotation and verified line 2");
  await button("Close evidence").click();

  const unsupported = "Does the hotel validate parking for spa guests?";
  await draft.fill(unsupported);
  const unsupportedAsk = page.waitForResponse((r) =>
    r.url().endsWith("/api/Cedar/ask"),
  );
  await button("Find evidence").click();
  const noAnswer = await unsupportedAsk;
  assert.equal(noAnswer.status(), 200);
  assert.equal((await noAnswer.json()).answer, null);
  await page.getByRole("heading", { name: "Insufficient evidence" }).waitFor();
  assert.equal(
    await page.getByRole("button", { name: /Open source/ }).count(),
    0,
  );
  await button("Edit question").waitFor();
  await button("Upload a document").waitFor();
  await button("Browse documents").click();
  await page.getByRole("heading", { name: /Library/ }).waitFor();
  assert.equal(asks, 2);
  assert.equal(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
    true,
  );
  mark(
    "Unsupported question abstained and Browse documents opened the library",
  );
  const staffElapsedMs = milestones.at(-1).elapsed_ms;

  const foreign = await browser.newContext();
  const login = await foreign.request.post(base + "/api/login", {
    headers: { Origin: base },
    data: { username: "Nila", password },
  });
  assert.equal(login.status(), 200);
  const profile = await (
    await foreign.request.get(base + "/api/session")
  ).json();
  assert.equal(profile.orgs.includes("Delta"), true);
  assert.equal(profile.orgs.includes("Cedar"), false);
  const isolation = [];
  for (const [org, operation, id, expected] of [
    ["Cedar", "document", documentId, 403],
    ["Cedar", "citation", answer.citation, 403],
    ["Delta", "document", documentId, 404],
    ["Delta", "citation", answer.citation, 404],
  ]) {
    const result = await foreign.request.post(
      base + "/api/" + org + "/" + operation,
      {
        headers: { Origin: base, "X-CSRF-Token": profile.csrf },
        data: {
          id,
          ...(operation === "citation" ? { include_context: true } : {}),
        },
      },
    );
    const payload = await result.json();
    assert.equal(result.status(), expected);
    assert.deepEqual(Object.keys(payload), ["detail"]);
    isolation.push({
      org,
      operation,
      status: result.status(),
      evidenceReturned: false,
    });
  }
  const overallElapsedMs = Math.round(performance.now() - start);
  const receipt = {
    viewport: 390,
    staff_elapsed_ms: staffElapsedMs,
    including_isolation_ms: overallElapsedMs,
    milestones,
    document: source.filename,
    verifiedExamples,
    question: displayedQuestion,
    exactCitation: {
      name: source.filename,
      line: source.source_line,
      quote: quoted,
    },
    unsupported: {
      question: unsupported,
      outcome: "insufficient evidence",
      citation: null,
      recovery: "Browse documents",
    },
    explicitSubmissions: asks,
    extraSubmissions: asks - 2,
    isolation,
  };
  writeFileSync(
    "docs/stage_21_staff_journey.json",
    JSON.stringify(receipt, null, 2) + "\n",
    { flag: "wx" },
  );
  console.log(JSON.stringify(receipt, null, 2));
} finally {
  await browser.close();
}
