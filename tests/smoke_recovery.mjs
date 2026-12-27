import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const { chromium } = createRequire(
  new URL("../frontend/package.json", import.meta.url),
)("playwright-core");
const base = "http://127.0.0.1:8765";
const password = readFileSync(0, "utf8");
const question =
  "If a guest leaves a scarf behind, when can we stop storing it?";
const browser = await chromium.launch({
  channel: "msedge",
  headless: true,
  args: ["--disable-background-networking"],
});
const pass = (check) => console.log("PASS " + check);

async function signIn(page, name) {
  await page.getByLabel("Local username").fill(name);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("heading", { name: "Team workspace" }).waitFor();
}

async function open(name, width) {
  const page = await browser.newPage({ viewport: { width, height: 840 } });
  await page.goto(base);
  await signIn(page, name);
  return page;
}

async function asAccount(name) {
  const context = await browser.newContext();
  const res = await context.request.post(base + "/api/login", {
    data: { username: name, password },
    headers: { Origin: base },
  });
  assert.equal(res.status(), 200);
  const session = await context.request.get(base + "/api/session");
  const { csrf } = await session.json();
  return async (path, data, file) => {
    const headers = { Origin: base, "X-CSRF-Token": csrf };
    if (file) headers["Content-Type"] = "application/octet-stream";
    const res = await context.request.post(base + "/api/" + path, {
      data: file ?? data,
      headers,
    });
    assert.equal(res.status(), 200, path);
    return res.json();
  };
}

function knowledge(page) {
  const button = (name) => page.getByRole("button", { name, exact: true });
  const input = page.getByRole("textbox", { name: "Question" });
  const abstained = page.getByRole("heading", {
    name: "Insufficient evidence",
  });
  const docs = () => button("documents").click();
  const qa = () => button("Q&A").click();
  let asks = 0;
  page.on("request", (request) => {
    if (/\/api\/[^/]+\/ask$/.test(request.url())) asks++;
  });
  async function submit(value = question) {
    await input.fill(value);
    await button("Find evidence").click();
  }
  async function abstain() {
    await submit();
    await abstained.waitFor();
  }
  async function noRecovery() {
    await page.getByRole("heading", { name: "Ask your documents" }).waitFor();
    assert.equal(await abstained.count(), 0);
    assert.equal(await button("Edit question").count(), 0);
  }
  return {
    page,
    button,
    input,
    docs,
    qa,
    abstain,
    abstained,
    submit,
    noRecovery,
    asks: () => asks,
  };
}

try {
  const owner = await asAccount("Mira");
  const operator = await asAccount("Control");
  for (const width of [1240, 390]) {
    const w = knowledge(await open("Mira", width));
    await w.qa();
    await w.abstain();
    const askCount = w.asks();
    await w.button("Browse documents").click();
    await w.button("Guest SOP.md").click();
    await w.page
      .locator("pre")
      .getByText(/Lost-property retention: 30 days/)
      .waitFor();
    assert.match(
      await w.page.locator("pre").textContent(),
      /Lost-property retention: 30 days/,
    );
    await w.qa();
    await w.page
      .getByText(
        "Your previous search found insufficient evidence. No new search was run.",
      )
      .waitFor();
    assert.equal(await w.input.inputValue(), question);
    assert.equal(w.asks(), askCount);
    await w.button("What is the lost-property retention?").waitFor();
    await w.button("Upload a document").waitFor();
    await w.button("Edit question").click();
    assert.equal(
      await w.input.evaluate((input) => input === document.activeElement),
      true,
    );
    assert.equal(
      await w.page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
      true,
    );
    pass(
      "same-workspace restoration and recovery controls, zero resubmissions at " +
        width +
        "px",
    );

    await w.input.fill("Different question?");
    await w.input.fill(question);
    await w.docs();
    await w.qa();
    await w.noRecovery();
    assert.equal(w.asks(), askCount);
    pass("editing, including changing back, invalidates at " + width + "px");

    await w.submit("What is the dispatch deadline?");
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
    pass("supported answer and exact citation at " + width + "px");
    await w.page.close();
  }

  const t = knowledge(await open("Tara", 390));
  const scope = t.page.getByLabel("Workspace");
  await t.qa();
  await t.abstain();
  await t.docs();
  await scope.selectOption("Delta");
  await t.qa();
  await t.noRecovery();
  assert.equal(await t.input.count(), 0);
  await scope.selectOption("Cedar");
  await t.qa();
  await t.noRecovery();
  assert.notEqual(await t.input.inputValue(), question);
  pass("workspace switch and return discard the previous snapshot");

  let unblock;
  let seen;
  const gate = new Promise((resolve) => {
    unblock = resolve;
  });
  const received = new Promise((resolve) => {
    seen = resolve;
  });
  const delayed = async (route) => {
    try {
      const response = await route.fetch();
      assert.equal(response.status(), 200);
      seen();
      await gate;
      await route.fulfill({ response }).catch(() => {});
    } catch (error) {
      seen(error);
    }
  };
  await t.page.route("**/api/Cedar/ask", delayed);
  await t.submit("What is the dispatch deadline?");
  const fetchResult = await received;
  if (fetchResult) throw fetchResult;
  await scope.selectOption("Delta");
  unblock();
  await t.page.unroute("**/api/Cedar/ask", delayed, { behavior: "wait" });
  await t.qa();
  await t.noRecovery();
  assert.equal(await t.page.getByText(/16:00 IST/).count(), 0);
  pass("delayed Cedar answer cannot populate Delta");
  await scope.selectOption("Cedar");
  await t.qa();

  await t.abstain();
  await t.docs();
  await owner("Cedar/grant", { target: "Tara", area: "actions", level: 1 });
  await t.qa();
  await t.noRecovery();
  pass("changed grant clears the snapshot while Q&A stays authorized");

  await t.abstain();
  await t.docs();
  await owner("Cedar/membership", {
    target: "Tara",
    role: "member",
    active: false,
  });
  await t.qa();
  await t.page
    .getByRole("alert")
    .filter({ hasText: "Access denied" })
    .waitFor();
  assert.equal(await t.abstained.count(), 0);
  pass("revoked membership prevents restoration");
  await owner("Cedar/membership", {
    target: "Tara",
    role: "member",
    active: true,
  });
  await t.page.reload();
  await t.qa();
  await t.noRecovery();

  await t.abstain();
  await t.docs();
  await operator("_/subscriptions", { target: "Cedar", active: false });
  await t.qa();
  await t.page.getByRole("heading", { name: "Access suspended" }).waitFor();
  assert.equal(await t.abstained.count(), 0);
  pass("disabling effective entitlement prevents restoration");
  await operator("_/subscriptions", { target: "Cedar", active: true });
  await t.page.close();

  const w = knowledge(await open("Mira", 1240));
  await w.qa();
  await w.abstain();
  await w.button("Browse documents").click();
  await w.page.locator("input[type=file]").setInputFiles({
    name: "Stage13.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Check-out time: 12:00 IST."),
  });
  await w.button("Stage13.txt").waitFor();
  await w.qa();
  await w.noRecovery();
  pass("same-page upload clears the snapshot");

  await w.abstain();
  await w.docs();
  const docs = await owner("Cedar/documents", {});
  const added = docs.find((doc) => doc.name === "Stage13.txt");
  assert.ok(added);
  await owner("Cedar/remove", { id: added.id });
  await w.qa();
  await w.noRecovery();
  pass(
    "out-of-band deletion changes the document checkpoint and prevents restoration",
  );

  await w.abstain();
  await w.docs();
  const failCheckpoint = (route) =>
    route.fulfill({ status: 503, json: { detail: "Diagnostic unavailable" } });
  await w.page.route("**/api/Cedar/state", failCheckpoint, { times: 1 });
  await w.qa();
  await w.noRecovery();
  pass("an unavailable checkpoint fails closed");

  await w.page.route("**/api/Cedar/ask", failCheckpoint, { times: 1 });
  await w.submit();
  await w.button("Retry search").waitFor();
  assert.equal(await w.abstained.count(), 0);
  await w.docs();
  await w.qa();
  await w.noRecovery();
  assert.equal(await w.button("Retry search").count(), 0);
  pass("request error remains distinct and is never snapshotted");

  await w.abstain();
  await w.docs();
  await w.page.reload();
  await w.qa();
  await w.noRecovery();
  pass("reload clears the previous result");

  await w.abstain();
  await w.docs();
  await w.button("Log out").click();
  await w.page.getByRole("button", { name: "Sign in", exact: true }).waitFor();
  await signIn(w.page, "Nila");
  await w.qa();
  await w.noRecovery();
  assert.notEqual(await w.input.inputValue(), question);
  pass("logout and another account start without prior context");
  await w.page.close();

  const replaced = knowledge(await open("Mira", 390));
  await replaced.qa();
  await replaced.abstain();
  await replaced.docs();
  const changed = await replaced.page.request.post(base + "/api/login", {
    data: { username: "Mira", password },
    headers: { Origin: base },
  });
  assert.equal(changed.status(), 200);
  await replaced.qa();
  await replaced.page
    .getByRole("alert")
    .filter({ hasText: "Refresh this page" })
    .waitFor();
  assert.equal(await replaced.abstained.count(), 0);
  pass(
    "replacing the cookie with a new session for the same account fails closed",
  );
  await replaced.page.close();
} finally {
  await browser.close();
}
