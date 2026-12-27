import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const { chromium } = createRequire(
  new URL("../frontend/package.json", import.meta.url),
)("playwright-core");
const password = readFileSync(0, "utf8");
const sop = JSON.parse(
  readFileSync("docs/stage_19_scenario.json", "utf8"),
).structured;
const base = "http://127.0.0.1:8765";
const question = "Can you tell me what the robe warmer preheat duration is?";
const browser = await chromium.launch({
  channel: "msedge",
  headless: true,
  args: ["--disable-background-networking"],
});

async function signIn(name, width) {
  const page = await browser.newPage({ viewport: { width, height: 840 } });
  page.setDefaultTimeout(8500);
  await page.goto(base);
  await page.getByLabel("Local username").fill(name);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("heading", { name: "Team workspace" }).waitFor();
  return page;
}

try {
  let documentId, citationId;
  for (const width of [1240, 390]) {
    const page = await signIn("Mira", width);
    const button = (name) => page.getByRole("button", { name, exact: true });
    const upload = page.getByLabel("Upload .txt or .md");
    if (width === 1240) {
      const reply = page.waitForResponse((r) =>
        r.url().includes("/api/Cedar/upload?"),
      );
      await upload.setInputFiles({
        name: sop.filename,
        mimeType: "text/markdown",
        buffer: Buffer.from(sop.body),
      });
      const response = await reply;
      assert.equal(response.status(), 200);
      ({ id: documentId } = await response.json());
    }
    await button("Q&A").click();
    const input = page.getByRole("textbox", { name: "Question" });
    const hint = page.locator("#sop-question-hint");
    await hint.waitFor();
    assert.equal(
      await input.getAttribute("aria-describedby"),
      "sop-question-hint",
    );
    assert.ok((await hint.textContent()).includes(question));
    assert.ok((await hint.textContent()).includes("unambiguous source line"));
    assert.equal(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
      true,
    );
    assert.equal(
      await hint.evaluate((p) => p.scrollWidth <= p.clientWidth),
      true,
    );
    let asks = 0;
    page.on("request", (r) => {
      if (r.url().endsWith("/api/Cedar/ask")) asks++;
    });

    async function ask(value, supported) {
      await input.fill(value);
      const before = asks;
      const pending = page.waitForResponse((r) =>
        r.url().endsWith("/api/Cedar/ask"),
      );
      await button("Find evidence").click();
      const response = await pending;
      assert.equal(response.status(), 200);
      const result = await response.json();
      assert.equal(asks, before + 1);
      if (!supported) {
        assert.equal(result.answer, null);
        assert.equal(result.citation, undefined);
        await page
          .getByRole("heading", { name: "Insufficient evidence" })
          .waitFor();
        await button("Browse documents").waitFor();
      }
      return result;
    }

    await input.fill("Draft I can change");
    assert.equal(await input.inputValue(), "Draft I can change");
    const reply = await ask(question, true);
    assert.equal(asks, 1);
    citationId = reply.citation;
    await page.getByRole("button", { name: /Open source/ }).click();
    const panel = page.getByRole("region", { name: /Source evidence/ });
    await panel
      .getByRole("heading", { name: sop.filename, exact: true })
      .waitFor();
    await panel
      .getByText(new RegExp("Line " + sop.source_line + "$"))
      .waitFor();
    assert.equal(await panel.locator("mark").textContent(), sop.quote);
    assert.equal(reply.answer, sop.quote + " [" + citationId + "]");
    console.log(
      "PASS readable accessible hint, editable draft, explicit submission and exact citation at " +
        width +
        "px",
    );
    if (width === 390) {
      await button("Close evidence").click();
      await ask("Can you tell me what the overnight parking fee is?", false);
      await button("Browse documents").click();
      await upload.setInputFiles({
        name: "Plover Reach Alternate.md",
        mimeType: "text/markdown",
        buffer: Buffer.from(
          "# Spa opening\nRobe warmer preheat duration: 50 minutes.\n",
        ),
      });
      await button("Plover Reach Alternate.md").waitFor();
      await button("Q&A").click();
      await ask(question, false);
      console.log(
        "PASS missing and conflicting evidence both abstained with recovery controls",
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
  await viewer.getByRole("button", { name: "Q&A", exact: true }).click();
  await viewer.getByRole("heading", { name: "Ask your documents" }).waitFor();
  assert.equal(await viewer.locator("#sop-question-hint").count(), 0);
  assert.equal(
    await viewer.getByRole("textbox", { name: "Question" }).count(),
    0,
  );
  console.log(
    "PASS Delta viewer can preview but sees no question composer or hint",
  );

  const foreign = await browser.newContext();
  const login = await foreign.request.post(base + "/api/login", {
    headers: { Origin: base },
    data: { username: "Nila", password },
  });
  assert.equal(login.status(), 200);
  const profile = await (
    await foreign.request.get(base + "/api/session")
  ).json();
  assert.equal(profile.orgs.includes("Cedar"), false);
  for (const [org, operation, data, expected] of [
    ["Cedar", "ask", { question }, 403],
    ["Cedar", "citation", { id: citationId }, 403],
    ["Delta", "citation", { id: citationId }, 404],
    ["Delta", "document", { id: documentId }, 404],
  ]) {
    const reply = await foreign.request.post(
      base + "/api/" + org + "/" + operation,
      {
        headers: { Origin: base, "X-CSRF-Token": profile.csrf },
        data,
      },
    );
    assert.equal(reply.status(), expected);
    assert.deepEqual(Object.keys(await reply.json()), ["detail"]);
  }
  console.log(
    "PASS four authenticated tenant-denial checks returned no source content",
  );
} finally {
  await browser.close();
}
