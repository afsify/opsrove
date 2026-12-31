import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { assertDeletedSelectionClears, assertLibraryDiscovery } from "./stage31_library_acceptance.mjs";
import {
  assertActionDraftDeletedSource,
  assertActionDraftFreshGrant,
  assertActionDraftWorkspaceReset,
  assertAuthorizedActionDraft,
} from "./stage32_action_draft_acceptance.mjs";
import { assertActionFiltersAndWorkspaceReset, assertActionStatusUsesExplicitSave } from "./stage33_action_list_acceptance.mjs";
import {
  assertChangedActionStopsExport,
  assertFilteredActionDownload,
  assertRevokedActionExport,
} from "./stage34_action_export_acceptance.mjs";
import { assertInactiveWalkthroughAbsent, assertReviewerWalkthrough } from "./stage35_walkthrough_acceptance.mjs";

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

async function asOwner(org = "Cedar") {
  assert.ok(org === "Cedar" || org === "Delta");
  const context = await browser.newContext();
  const response = await context.request.post(base + "/api/login", {
    headers: { Origin: base },
    data: { username: org === "Cedar" ? "Mira" : "Nila", password },
  });
  assert.equal(response.status(), 200);
  const { csrf } = await (
    await context.request.get(base + "/api/session")
  ).json();
  return async (op, data = {}, file) => {
    const headers = { Origin: base, "X-CSRF-Token": csrf };
    if (file) headers["Content-Type"] = "application/octet-stream";
    const res = await context.request.post(base + "/api/" + org + "/" + op, {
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
async function runPriorSmoke() {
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
}

async function withDraftPage(name, check) {
  const page = await signIn(name, 1240);
  try {
    await check(page);
  } finally {
    await page.close();
  }
}

async function assertDraftRecheckedBeforeSave(page, setActionsGrant) {
  const fixture = workflow(page);
  await fixture.button("Q&A").click();
  await fixture.input.fill(question);
  await fixture.button("Find evidence").click();
  await page.getByRole("button", { name: /Open source \[\d+\]/ }).click();
  await fixture.button("Create action draft").click();
  const draft = page.getByRole("heading", { name: "Action draft", exact: true });
  await draft.waitFor();
  await page.getByPlaceholder("Title", { exact: true }).fill("Fictional blocked follow-up");
  await page.getByPlaceholder("Describe the work").fill("This draft must not be saved.");
  let saves = 0;
  page.on("request", (request) => {
    if (new URL(request.url()).pathname === "/api/Cedar/save") saves++;
  });
  await setActionsGrant(1);
  try {
    const recheck = page.waitForResponse((response) =>
      new URL(response.url()).pathname === "/api/Cedar/state",
    );
    await fixture.button("Save action").click();
    const state = await recheck;
    assert.equal(state.status(), 200);
    assert.equal((await state.json()).levels.actions, 1);
    await page.getByRole("alert").filter({ hasText: "Action draft could not be verified." }).waitFor();
    await draft.waitFor({ state: "hidden" });
    assert.equal(saves, 0);
  } finally {
    await setActionsGrant(2);
  }
}

async function runActionDraftSmoke() {
  const owner = await asOwner();
  const rows = await owner("staff");
  for (const area of ["module", "docs", "qa", "actions"]) {
    const grant = rows.find((row) => row.person === "Tara" && row.area === area);
    assert.ok(grant && grant.role === "member" && grant.active && grant.level === 2);
  }
  const setActionsGrant = (level) => owner("grant", { target: "Tara", area: "actions", level });

  await withDraftPage("Mira", assertAuthorizedActionDraft);
  pass("ready evidence drafts retain the citation, discard cleanly, and save only on request");

  await withDraftPage("Tara", assertActionDraftWorkspaceReset);
  pass("switching to Delta discards the Cedar evidence draft");

  await withDraftPage("Tara", (page) =>
    assertActionDraftFreshGrant(page, () => setActionsGrant(1), () => setActionsGrant(2)),
  );
  await withDraftPage("Tara", (page) => assertDraftRecheckedBeforeSave(page, setActionsGrant));
  pass("revoked action access blocks handoff and is rechecked before Save");

  const source = (await owner("documents")).find((doc) => doc.name === filename);
  assert.ok(source && Number.isSafeInteger(source.id));
  await withDraftPage("Mira", (page) =>
    assertActionDraftDeletedSource(page, () => owner("remove", { id: source.id })),
  );
  pass("deleted citation cannot seed an action draft");
}

async function runActionListSmoke(citation) {
  assert.ok(Number.isSafeInteger(citation) && citation > 0);
  const cedarOwner = await asOwner();
  const deltaOwner = await asOwner("Delta");
  const seed = async (owner, fields) => {
    const payload = { assignee: null, citation: null, ...fields };
    const { id } = await owner("save", payload);
    assert.ok(Number.isSafeInteger(id));
    return { id, ...payload };
  };
  const open = await seed(cedarOwner, {
    title: "Fictional tray follow-up", description: "Check the simulated handover tray.",
    status: "open", assignee: "Tara", citation,
  });
  const done = await seed(cedarOwner, {
    title: "Fictional label review", description: "Check violet packing labels.",
    status: "done",
  });
  const delta = await seed(deltaOwner, {
    title: "Fictional Delta rack review", description: "Review the imagined rack checklist.",
    status: "open",
  });

  await withDraftPage("Tara", (page) => assertActionFiltersAndWorkspaceReset(page, open, done, delta));
  pass("combined action filters, reset on workspace change, and viewer controls");
  await withDraftPage("Tara", async (page) => {
    await assertActionStatusUsesExplicitSave(page, open);
    await page.getByRole("button", { name: "Clear action filters", exact: true }).click();
    await page.getByRole("searchbox", { name: "Search actions" }).fill("  TRAY FOLLOW-UP  ");
    await page.getByRole("heading", { name: open.title, exact: true }).waitFor();
    await page.getByRole("heading", { name: done.title, exact: true }).waitFor({ state: "hidden" });
  });
  pass("title search and explicit status Save preserve the existing citation");
}

async function assertExportNavigationAborts(page, title) {
  const button = page.getByRole("button", { name: "Download filtered actions CSV", exact: true });
  const search = page.getByRole("searchbox", { name: "Search actions" });
  await page.getByRole("button", { name: "actions", exact: true }).click();
  await page.getByRole("heading", { name: title, exact: true }).waitFor();
  await search.fill("no matching fictional action");
  await page.getByRole("status").filter({ hasText: "No actions match your filters." }).waitFor();
  assert.ok(await button.isDisabled());
  await page.getByRole("button", { name: "Clear action filters", exact: true }).click();

  let downloads = 0;
  page.on("download", () => downloads++);
  let ready, release, done;
  const intercepted = new Promise((resolve) => { ready = resolve; });
  const gate = new Promise((resolve) => { release = resolve; });
  const completed = new Promise((resolve) => { done = resolve; });
  await page.route("**/api/Cedar/actions", async (route) => {
    try {
      const response = await route.fetch();
      assert.equal(response.status(), 200);
      ready();
      await gate;
      await route.fulfill({ response }).catch(() => {});
    } catch (error) {
      ready(error);
    } finally {
      done();
    }
  }, { times: 1 });
  try {
    await button.click();
    const error = await intercepted;
    if (error) throw error;
    assert.ok(await search.isDisabled());
    assert.ok(await page.getByLabel("Workspace").isDisabled());
    await page.reload({ waitUntil: "domcontentloaded" });
  } finally {
    release();
  }
  await completed;
  await page.getByLabel("Workspace").selectOption("Delta");
  await page.getByRole("button", { name: "actions", exact: true }).click();
  await page.getByRole("heading", { name: "Fictional Delta rack review", exact: true }).waitFor();
  assert.equal(await search.inputValue(), "");
  assert.equal(downloads, 0);
}

async function runActionExportSmoke() {
  const owner = await asOwner();
  const title = '=Fictional café, "export"';
  const description = "Stage34 export line one\nStage34 export line two";
  const payload = { title, description, status: "open", assignee: "Tara", citation: null };
  const { id } = await owner("save", payload);
  assert.ok(Number.isSafeInteger(id));
  await owner("save", {
    title: "Fictional archived export", description: "Stage34 export hidden by status.",
    status: "done", assignee: null, citation: null,
  });
  const expected = '"Title","Description","Status","Assignee"\r\n' +
    `"'=Fictional café, ""export""","Stage34 export line one\nStage34 export line two","open","Tara"\r\n`;
  await withDraftPage("Tara", (page) =>
    assertFilteredActionDownload(page, "  STAGE34 EXPORT  ", expected, title, "Fictional Delta rack review"),
  );
  pass("filtered UTF-8 CSV has four fields, escapes formulas, and stays in the authorized workspace");

  const updated = "Fictional revised export";
  await withDraftPage("Tara", (page) =>
    assertChangedActionStopsExport(page, title, updated, () => owner("save", { ...payload, id, title: updated })),
  );
  await withDraftPage("Tara", (page) => assertExportNavigationAborts(page, updated));
  pass("changed list, empty filter, and interrupted navigation produce no download");

  const setActionsGrant = (level) => owner("grant", { target: "Tara", area: "actions", level });
  await withDraftPage("Tara", (page) =>
    assertRevokedActionExport(page, updated, () => setActionsGrant(0), () => setActionsGrant(2)),
  );
  pass("revoked action-list access produces no download");
}

async function runWalkthroughSmoke() {
  await withDraftPage("Tara", async (page) => {
    const session = await page.request.get(base + "/api/session");
    assert.equal(session.status(), 200);
    const { csrf } = await session.json();
    for (const [org, role, grant] of [["Cedar", "member", 2], ["Delta", "viewer", 1]]) {
      const response = await page.request.post(base + `/api/${org}/state`, {
        headers: { Origin: base, "X-CSRF-Token": csrf }, data: {},
      });
      assert.equal(response.status(), 200);
      const state = await response.json();
      assert.ok(state.live && state.subscribed && state.role === role);
      for (const area of ["module", "docs", "qa", "actions"]) assert.equal(state.levels[area], grant);
    }
    await assertReviewerWalkthrough(page);
  });
  await withDraftPage("Tara", async (page) => {
    await page.getByLabel("Workspace").selectOption("Walkthrough Inactive");
    await assertInactiveWalkthroughAbsent(page);
  });
  pass("review walkthrough keyboard navigation, viewer restrictions, reset and inactive workspace");
}

try {
  if (process.argv[2] === "--stage32-action-draft") await runActionDraftSmoke();
  else if (process.argv[2] === "--stage33-action-list") await runActionListSmoke(Number(process.argv[3]));
  else if (process.argv[2] === "--stage34-action-export") await runActionExportSmoke();
  else if (process.argv[2] === "--stage35-reviewer-walkthrough") await runWalkthroughSmoke();
  else await runPriorSmoke();
} finally {
  await browser.close();
}
