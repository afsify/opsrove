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

async function signIn(name, width) {
  const page = await browser.newPage({ viewport: { width, height: 840 } });
  page.setDefaultTimeout(8000);
  await page.goto("http://127.0.0.1:8765");
  await page.getByLabel("Local username").fill(name);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("heading", { name: "Team workspace" }).waitFor();
  return page;
}

try {
  const cases = [
    {
      width: 1240,
      question: "What is the breakfast service start time?",
      quote: "Breakfast service start time: 06:45.",
      line: 2,
    },
    {
      width: 390,
      question: "What is the breakfast setup lead time?",
      quote: "Breakfast setup lead time: 30 minutes.",
      line: 3,
    },
  ];
  for (const { width, question, quote, line } of cases) {
    const page = await signIn("Mira", width);
    const button = (name) => page.getByRole("button", { name, exact: true });
    const upload = page.getByLabel("Upload .txt or .md");
    const disclosure = page.locator("summary", {
      hasText: "Prepare a document for Knowledge",
    });
    const sample = page.locator(
      'pre[aria-label="Fictional hotel SOP example"]',
    );
    const examples = page
      .locator(".suggested-questions")
      .filter({ hasText: "Example questions from this document" });
    let asks = 0;
    page.on("request", (request) => {
      if (/\/api\/[^/]+\/ask$/.test(request.url())) asks++;
    });

    await upload.waitFor();
    assert.equal(await sample.isVisible(), false);
    await disclosure.focus();
    await disclosure.press("Space");
    await sample.waitFor();
    const help = disclosure.locator("..");
    await help.getByText(/UTF-8 plain text/).waitFor();
    await help
      .getByText(/successful upload does not guarantee an answer/)
      .waitFor();
    await help
      .getByText(
        /Tables and facts split across lines may yield no verified questions/,
      )
      .waitFor();
    assert.equal(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
      true,
    );
    assert.equal(
      await sample.evaluate(
        (element) => element.scrollWidth <= element.clientWidth,
      ),
      true,
    );

    const text = await sample.textContent();
    assert.equal(text.split("\n")[line - 1], quote);
    const filename = "Lantern Cove Preparation " + width + ".md";
    await upload.setInputFiles({
      name: filename,
      mimeType: "text/markdown",
      buffer: Buffer.from(text),
    });
    await button(filename).click();
    await examples
      .getByRole("button", {
        name: "What is the breakfast service start time?",
        exact: true,
      })
      .waitFor();
    await examples
      .getByRole("button", {
        name: "What is the breakfast setup lead time?",
        exact: true,
      })
      .waitFor();
    await examples.getByRole("button", { name: question, exact: true }).click();
    const draft = page.getByRole("textbox", { name: "Question" });
    await draft.waitFor();
    assert.equal(await draft.inputValue(), question);
    assert.equal(asks, 0);
    await button("Find evidence").click();
    await page.getByRole("button", { name: /Open source/ }).click();
    const panel = page.getByRole("region", { name: "Source evidence" });
    await panel.getByRole("heading", { name: filename, exact: true }).waitFor();
    await panel.getByText(new RegExp("Line " + line + "$")).waitFor();
    assert.equal(await panel.locator("mark").textContent(), quote);
    assert.equal(asks, 1);
    console.log(
      "PASS keyboard help, upload of displayed SOP, two verified examples, no auto-submit and exact citation at " +
        width +
        "px",
    );

    // Keep the two runs independent. Reuploading the same labels would conflict.
    await button("Close evidence").click();
    await button("documents").click();
    page.once("dialog", (dialog) => dialog.accept());
    await page
      .locator(".row")
      .filter({ has: button(filename) })
      .getByRole("button", { name: "Delete" })
      .click();
    await button(filename).waitFor({ state: "hidden" });

    if (width === 390) {
      const table =
        "# Pool checks\n\n| Field | Value |\n| --- | --- |\n| Swim test interval | 20 minutes |";
      const tableName = "Lantern Cove Table.txt";
      await upload.setInputFiles({
        name: tableName,
        mimeType: "text/plain",
        buffer: Buffer.from(table),
      });
      await button(tableName).click();
      await examples
        .getByText(
          "No verified example questions were found for this document.",
        )
        .waitFor();
      console.log(
        "PASS valid table upload can yield zero verified example questions",
      );
    }
    await page.close();
  }
  const viewer = await signIn("Tara", 390);
  await viewer.getByLabel("Workspace").selectOption("Delta");
  await viewer.getByRole("button", { name: "Delta.txt", exact: true }).click();
  await viewer
    .getByRole("heading", { name: "Delta.txt", exact: true })
    .waitFor();
  assert.equal(await viewer.getByLabel("Upload .txt or .md").count(), 0);
  assert.equal(
    await viewer
      .locator("summary", { hasText: "Prepare a document for Knowledge" })
      .count(),
    0,
  );
  console.log("PASS viewer preview remains available without upload controls");
} finally {
  await browser.close();
}
