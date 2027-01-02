import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, symlinkSync, writeSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import { assertKeywordMode, assertKeywordModeDropsLateLiteralResult, holdAuthorizedPassageResponse } from "./stage65_keyword_passage_acceptance.mjs";

const { chromium } = createRequire(new URL("../frontend/package.json", import.meta.url))("playwright-core");
const { port, ca, reviewer, password, citation, quote, file, passageMode, memberPassword, keywordFixture } = JSON.parse(readFileSync(0, "utf8"));
assert.ok(passageMode === undefined || ["owner", "docs-only", "recovery", "grant-recovery", "manual-actions", "keyword-owner", "keyword-mobile", "keyword-workspace"].includes(passageMode));
function tracePhase(label) {
  if (passageMode !== undefined) process.stdout.write(`OPSROVE_STAGE43_PHASE:${label}\n`);
}
let oldTerminalKind = "UNKNOWN";

function traceError(origin, error) {
  // Classify internally; do not forward messages, stacks, or page data.
  try {
    const name = typeof error?.name === "string" ? error.name : "";
    const message = typeof error?.message === "string" ? error.message : "";
    let category = "OTHER";
    if (name === "TargetClosedError" ||
        /target (?:page, context or browser has been closed|closed)|page has been closed|browser has been closed/i.test(message)) {
      category = "TARGET_CLOSED";
    } else if (/execution context (?:was destroyed|not found)|cannot find context|context destroyed/i.test(message)) {
      category = "CONTEXT_DESTROYED";
    } else if (name === "ReferenceError" || /\bReferenceError:/.test(message)) {
      category = "REFERENCE_ERROR";
    } else if (name === "TypeError" || /\bTypeError:/.test(message)) {
      category = "TYPE_ERROR";
    } else if (name === "TimeoutError" || /\bTimeoutError:/.test(message)) {
      category = "TIMEOUT";
    } else if (name === "AssertionError") {
      category = "ASSERTION";
    } else if (/protocol error/i.test(message)) {
      category = "PROTOCOL_ERROR";
    } else if (/route (?:is already handled|already handled)|request (?:is already handled|already handled)/i.test(message)) {
      category = "ROUTE_ERROR";
    }
    // A synchronous write keeps the fixed classification observable before a
    // fatal asynchronous rejection; no exception is swallowed by the monitor.
    writeSync(1, `OPSROVE_STAGE43_ERROR:${origin}:${category}:${oldTerminalKind}\n`);
  } catch {
    // A diagnostic failure must never change the original exception behavior.
  }
}

if (passageMode !== undefined) {
  process.on("uncaughtExceptionMonitor", (error, origin) => {
    traceError(origin === "unhandledRejection" ? "REJECTION" : "UNCAUGHT", error);
  });
}

const host = "preview.opsrove.test";
const origin = `https://${host}`;
assert.ok(Number.isInteger(port) && port > 1024 && port <= 65535);
assert.ok(Number.isSafeInteger(citation) && citation > 0);
const home = process.env.HOME;
assert.ok(home);
const nss = join(home, ".pki", "nssdb");
mkdirSync(nss, { recursive: true, mode: 0o700 });
mkdirSync(join(home, ".local", "share", "pki"), { recursive: true, mode: 0o700 });
symlinkSync(nss, join(home, ".local", "share", "pki", "nssdb"), "dir");
const certutil = (...args) => execFileSync("certutil", [...args, "-d", `sql:${nss}`], { stdio: "ignore" });
certutil("-N", "--empty-password");

async function withBrowser(acceptCredentials, task) {
  const browser = await chromium.launch({
    headless: true,
    args: [
      "--no-proxy-server", "--disable-quic", "--disable-background-networking", "--disable-component-update",
      `--host-resolver-rules=MAP ${host} 127.0.0.1:${port}, MAP * ~NOTFOUND`,
    ],
  });
  try {
    const context = await browser.newContext({
      serviceWorkers: "block",
      ignoreHTTPSErrors: false,
      ...(["docs-only", "recovery", "keyword-mobile"].includes(passageMode) ? { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true } : {}),
      ...(acceptCredentials ? { httpCredentials: { username: "reviewer", password: reviewer, origin } } : {}),
    });
    const blocked = [];
    await context.route("**/*", (route) => {
      const req = route.request();
      const url = new URL(req.url());
      const safe = url.origin === origin && (
        req.method() === "GET" && (
          ["/", "/api/limits", "/api/session", "/favicon.ico"].includes(url.pathname) ||
          /^\/assets\/[A-Za-z0-9_-]+\.(js|css)$/.test(url.pathname)
        ) ||
        req.method() === "POST" &&
          (/^\/api\/(?:login|Cedar\/(?:state|documents|suggestions|citation)|Delta\/state)$/.test(url.pathname) ||
            (passageMode !== undefined && /^\/api\/(?:Cedar\/(?:passage-search|document)|logout)$/.test(url.pathname)) ||
            (passageMode === "owner" && /^\/api\/Cedar\/(?:upload|remove)$/.test(url.pathname)) ||
            (passageMode === "recovery" && url.pathname === "/api/Cedar/ask") ||
            (["keyword-owner", "keyword-mobile"].includes(passageMode) && url.pathname === "/api/Cedar/passage-token-search") ||
            (passageMode === "keyword-workspace" && /^\/api\/(?:Cedar|Delta)\/(?:state|documents|document|suggestions|passage-search|passage-token-search)$/.test(url.pathname)) ||
            (passageMode === "grant-recovery" && /^\/api\/Cedar\/(?:ask|grant|membership)$/.test(url.pathname)) ||
            (passageMode === "manual-actions" && /^\/api\/(?:Cedar\/(?:ask|actions|people|save|action|drop)|Delta\/action)$/.test(url.pathname)))
      );
      if (safe) return route.continue();
      blocked.push(true);
      if (passageMode === "manual-actions") {
        const kind = url.protocol === "blob:" && url.origin === origin ? "SAME_ORIGIN_BLOB" : "OTHER";
        writeSync(1, `OPSROVE_STAGE56_BLOCKED_ROUTE:${kind}\n`);
      }
      return route.abort("blockedbyclient");
    });
    const page = await context.newPage();
    page.setDefaultTimeout(10_000);
    await task(page, context);
    tracePhase("ROUTE_ALLOWLIST");
    assert.equal(blocked.length, 0, "Unexpected browser request was blocked");
  } finally {
    await browser.close();
  }
}

async function verifyQuestionExamples(page, count) {
  const question = page.getByLabel("Question", { exact: true });
  await question.waitFor();
  const beforeText = await question.inputValue();
  const observed = ["ask", "passage-search", "citation", "save", "drop", "actions", "action", "upload", "remove"];
  const before = observed.map(count);
  const guide = page.locator('details[aria-label="Fictional question examples"]');
  await guide.waitFor();
  assert.equal(await guide.count(), 1);
  assert.equal(await guide.getAttribute("open"), null);
  const summary = guide.locator("summary");
  await summary.click();
  assert.notEqual(await guide.getAttribute("open"), null);
  await guide.getByText("These fictional examples illustrate supported wording, not facts or answers from your documents.", { exact: false }).waitFor();
  assert.equal(await guide.locator("li").count(), 4);
  for (const phrase of [
    "Which role is responsible for the parcel review?",
    "By what time is the label review due?",
    "How many boxes can the parcel shelf hold?",
    "How often should the paper tray be inspected?",
  ]) {
    await guide.getByText(phrase, { exact: true }).waitFor();
  }
  assert.equal(await guide.locator("a, input, button, form").count(), 0);
  assert.equal(await question.inputValue(), beforeText);
  assert.deepEqual(observed.map(count), before);
  await summary.click();
  assert.equal(await guide.getAttribute("open"), null);
  assert.equal(await question.inputValue(), beforeText);
  assert.deepEqual(observed.map(count), before);
}

tracePhase("TLS_UNTRUSTED");
await withBrowser(false, async (page) => {
  await assert.rejects(page.goto(origin), /ERR_CERT_AUTHORITY_INVALID/);
});
tracePhase("TLS_IMPORT");
certutil("-A", "-n", "OpsRove disposable reviewer CA", "-t", "C,,", "-i", ca);

tracePhase("TLS_NO_AUTH");
await withBrowser(false, async (page) => {
  assert.equal((await page.goto(origin)).status(), 401);
});

tracePhase("AUTH_BROWSER");
if (["keyword-owner", "keyword-mobile"].includes(passageMode)) {
  await withBrowser(true, async (page, context) => {
    const f = keywordFixture?.cedar;
    assert.ok(Number.isSafeInteger(f?.docId) && typeof f.quote === "string");
    const searches = [];
    const operations = [];
    page.on("request", request => {
      const path = new URL(request.url()).pathname;
      if (request.method() !== "POST" || !path.startsWith("/api/")) return;
      operations.push(path);
      if (["/api/Cedar/passage-search", "/api/Cedar/passage-token-search"].includes(path)) {
        searches.push({ path, body: request.postDataJSON() });
      }
    });
    tracePhase("AUTH_NAVIGATION");
    assert.equal((await page.goto(origin)).status(), 200);
    tracePhase("LOGIN");
    await page.getByLabel("Local username").fill("Mira");
    await page.getByLabel("Password").fill(password);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.getByRole("heading", { name: "Team workspace", exact: true }).waitFor();
    const cookie = (await context.cookies(origin + "/api/session")).find(item => item.name === "opsrove_sid");
    assert.ok(cookie?.secure && cookie.httpOnly && cookie.sameSite === "Strict");
    await page.getByText(passageMode === "keyword-mobile" ? "KNOWLEDGE / viewer" : "KNOWLEDGE / owner", { exact: true }).waitFor();
    await page.getByRole("button", { name: "documents", exact: true }).click();
    const form = page.getByRole("form", { name: "Passage search" });
    await form.waitFor();
    tracePhase("KEYWORD_EXPLICIT");
    await assertKeywordMode(page, f);
    tracePhase("KEYWORD_INVALID");
    const modeForInvalid = form.getByRole("combobox", { name: "Search mode" });
    await modeForInvalid.selectOption("keywords");
    const invalid = form.getByRole("searchbox", { name: "Keywords" });
    await invalid.fill("tray NOT label");
    assert.equal(await invalid.getAttribute("aria-invalid"), "true");
    assert.ok(await invalid.getAttribute("aria-describedby"));
    await form.getByText("Operators such as AND, OR and NOT are unsupported.", { exact: false }).waitFor();
    assert.equal(await form.getByRole("button", { name: "Find passages", exact: true }).isDisabled(), true);
    assert.equal(searches.length, 1);
    await modeForInvalid.selectOption("literal");
    assert.equal(searches.length, 1);
    tracePhase("KEYWORD_LATE_LITERAL");
    await assertKeywordModeDropsLateLiteralResult(page, { ...f, literal: f.quote.trim() });
    const keywords = form.getByRole("searchbox", { name: "Keywords" });
    const scope = form.getByRole("combobox", { name: "Search within" });
    const ready = page.getByRole("heading", { name: "Matching passages", exact: true });
    const source = page.getByRole("region", { name: "Verified passage source", exact: true });
    const result = page.getByRole("listitem").filter({ hasText: f.name });
    assert.equal(searches.length, 3);
    tracePhase("KEYWORD_SCOPE_LIMIT");
    await scope.selectOption("");
    await keywords.fill(f.term);
    assert.equal(searches.length, 3);
    const [limited] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === "/api/Cedar/passage-token-search"
        && response.request().method() === "POST"),
      keywords.press("Enter"),
    ]);
    assert.equal(limited.status(), 422);
    await page.getByText("Could not search this scope by keywords. Choose a document to narrow the search.", { exact: true }).waitFor();
    assert.equal(await ready.count(), 0);
    assert.equal(await source.count(), 0);
    assert.equal(searches.length, 4);
    tracePhase("KEYWORD_SCOPE_RECOVER");
    await scope.selectOption(String(f.docId));
    assert.equal(searches.length, 4);
    await keywords.press("Enter");
    await ready.waitFor();
    assert.equal(await result.count(), 1);
    assert.equal(await result.locator("pre").textContent(), f.quote);
    assert.match(await result.textContent(), /Version 1.*Line 2/s);
    await result.getByRole("button", { name: "Open source", exact: true }).click();
    await source.waitFor();
    assert.equal(await source.getByLabel("Verified exact quotation").textContent(), f.quote);
    assert.deepEqual(searches, [
      { path: "/api/Cedar/passage-token-search", body: { target: f.term, id: f.docId } },
      { path: "/api/Cedar/passage-search", body: { target: f.quote.trim(), id: f.docId } },
      { path: "/api/Cedar/passage-token-search", body: { target: "nomatch65", id: f.docId } },
      { path: "/api/Cedar/passage-token-search", body: { target: f.term } },
      { path: "/api/Cedar/passage-token-search", body: { target: f.term, id: f.docId } },
    ]);
    assert.equal(operations.filter(path => path === "/api/Cedar/document").length, 2);
    tracePhase("KEYWORD_TAB_CLEAR");
    await page.getByRole("button", { name: "Q&A", exact: true }).click();
    if (passageMode === "keyword-mobile") {
      await page.getByText("Access is disabled for this area.", { exact: true }).waitFor();
    } else {
      await page.getByRole("heading", { name: "Ask your documents", exact: true }).waitFor();
    }
    assert.equal(await source.count(), 0);
    await page.getByRole("button", { name: "documents", exact: true }).click();
    await form.waitFor();
    assert.equal(await form.getByRole("combobox", { name: "Search mode" }).inputValue(), "literal");
    assert.equal(await form.getByRole("searchbox", { name: "Passage text" }).inputValue(), "");
    assert.equal(await ready.count(), 0);
    assert.equal(searches.length, 5);
    assert.ok(!operations.some(path => /\/api\/Cedar\/(?:ask|citation|save|drop|actions|action|upload|remove)$/.test(path)));
    tracePhase("LOGOUT_CLEAR");
    await page.getByRole("button", { name: "Log out", exact: true }).click();
    await page.getByRole("button", { name: "Sign in", exact: true }).waitFor();
  });
} else if (passageMode === "keyword-workspace") {
  assert.ok(typeof memberPassword === "string" && memberPassword.length >= 12 && memberPassword !== password);
  await withBrowser(true, async (page, context) => {
    const cedar = keywordFixture?.cedar, delta = keywordFixture?.delta;
    assert.ok(Number.isSafeInteger(cedar?.docId) && Number.isSafeInteger(delta?.docId));
    const operations = [];
    const searches = [];
    page.on("request", request => {
      const path = new URL(request.url()).pathname;
      if (request.method() !== "POST" || !path.startsWith("/api/")) return;
      operations.push(path);
      if (/\/api\/(?:Cedar|Delta)\/passage-(?:token-)?search$/.test(path)) {
        searches.push({ path, body: request.postDataJSON() });
      }
    });
    tracePhase("KEYWORD_WORKSPACE_LOGIN");
    assert.equal((await page.goto(origin)).status(), 200);
    await page.getByLabel("Local username").fill("Sam");
    await page.getByLabel("Password").fill(memberPassword);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.getByRole("heading", { name: "Team workspace", exact: true }).waitFor();
    const cookie = (await context.cookies(origin + "/api/session")).find(item => item.name === "opsrove_sid");
    assert.ok(cookie?.secure && cookie.httpOnly && cookie.sameSite === "Strict");
    const workspace = page.getByLabel("Workspace", { exact: true });
    await workspace.waitFor();
    assert.deepEqual((await workspace.locator("option").allTextContents()).sort(), ["Cedar", "Delta"]);
    if (await workspace.inputValue() !== "Cedar") await workspace.selectOption("Cedar");
    await page.getByText("KNOWLEDGE / admin", { exact: true }).waitFor();
    await page.getByRole("button", { name: "documents", exact: true }).click();
    const form = page.getByRole("form", { name: "Passage search" });
    const scope = form.getByRole("combobox", { name: "Search within" });
    const mode = form.getByRole("combobox", { name: "Search mode" });
    const source = page.getByRole("region", { name: "Verified passage source", exact: true });
    const ready = page.getByRole("heading", { name: "Matching passages", exact: true });
    await form.waitFor();
    await scope.selectOption(String(cedar.docId));
    await mode.selectOption("keywords");
    const keywords = form.getByRole("searchbox", { name: "Keywords" });
    await keywords.fill(cedar.term);
    assert.equal(searches.length, 0);
    const gate = await holdAuthorizedPassageResponse(page, {
      path: "/api/Cedar/passage-token-search", target: cedar.term,
      docId: cedar.docId, name: cedar.name, quote: cedar.quote,
    });
    try {
      tracePhase("KEYWORD_WORKSPACE_HOLD");
      await keywords.press("Enter");
      await gate.waitPositive();
      assert.equal(searches.length, 1);
      tracePhase("KEYWORD_WORKSPACE_SWITCH");
      await workspace.selectOption("Delta");
      await page.getByText("KNOWLEDGE / member", { exact: true }).waitFor();
      await page.getByRole("button", { name: "documents", exact: true }).click();
      await form.waitFor();
      assert.equal(await mode.inputValue(), "literal");
      assert.equal(await form.getByRole("searchbox", { name: "Passage text" }).inputValue(), "");
      assert.equal(await ready.count(), 0);
      assert.equal(await source.count(), 0);
      await gate.waitAborted();
      assert.equal(searches.length, 1);
      tracePhase("KEYWORD_WORKSPACE_NEW");
      await scope.selectOption(String(delta.docId));
      await mode.selectOption("keywords");
      await keywords.fill(delta.term);
      await keywords.press("Enter");
      await ready.waitFor();
      const row = page.getByRole("listitem").filter({ hasText: delta.name });
      assert.equal(await row.count(), 1);
      assert.equal(await row.locator("pre").textContent(), delta.quote);
      tracePhase("KEYWORD_WORKSPACE_RELEASE");
      await gate.releaseAndSettle();
      assert.equal(await page.getByRole("listitem").filter({ hasText: cedar.name }).count(), 0);
      await ready.waitFor();
      assert.equal(await row.locator("pre").textContent(), delta.quote);
      await row.getByRole("button", { name: "Open source", exact: true }).click();
      await source.waitFor();
      assert.equal(await source.getByLabel("Verified exact quotation").textContent(), delta.quote);
      assert.deepEqual(searches, [
        { path: "/api/Cedar/passage-token-search", body: { target: cedar.term, id: cedar.docId } },
        { path: "/api/Delta/passage-token-search", body: { target: delta.term, id: delta.docId } },
      ]);
      assert.equal(operations.filter(path => path === "/api/Delta/document").length, 1);
      assert.equal(operations.filter(path => path === "/api/Cedar/document").length, 0);
      assert.ok(!operations.some(path => /\/api\/(?:Cedar|Delta)\/(?:ask|citation|save|drop|actions|action|upload|remove)$/.test(path)));
    } finally {
      await gate.restore();
    }
    tracePhase("LOGOUT_CLEAR");
    await page.getByRole("button", { name: "Log out", exact: true }).click();
    await page.getByRole("button", { name: "Sign in", exact: true }).waitFor();
    assert.equal(await source.count(), 0);
  });
} else if (passageMode === "manual-actions") {
  await withBrowser(true, async (page, context) => {
    const operations = [];
    const saves = [];
    const drops = [];
    page.on("request", request => {
      const url = new URL(request.url());
      if (request.method() !== "POST" || !url.pathname.startsWith("/api/")) return;
      operations.push(url.pathname);
      if (url.pathname === "/api/Cedar/save") saves.push(request.postDataJSON());
      if (url.pathname === "/api/Cedar/drop") drops.push(request.postDataJSON());
    });
    const count = op => operations.filter(path => path === "/api/Cedar/" + op).length;
    const invoke = (orgName, op, payload) => page.evaluate(async ({ orgName, op, payload }) => {
      const session = await fetch("/api/session", { cache: "no-store" });
      if (session.status !== 200) throw Error("Session unavailable");
      const { csrf } = await session.json();
      const response = await fetch("/api/" + orgName + "/" + op, {
        method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      return { status: response.status, value: await response.json() };
    }, { orgName, op, payload });
    tracePhase("AUTH_NAVIGATION");
    assert.equal((await page.goto(origin)).status(), 200);
    tracePhase("LOGIN");
    await page.getByLabel("Local username").fill("Mira");
    await page.getByLabel("Password").fill(password);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.getByRole("heading", { name: "Team workspace", exact: true }).waitFor();
    const cookie = (await context.cookies(origin + "/api/session")).find(item => item.name === "opsrove_sid");
    assert.ok(cookie?.secure && cookie.httpOnly && cookie.sameSite === "Strict");
    tracePhase("QUESTION_EXAMPLES");
    await page.getByRole("button", { name: "Q&A", exact: true }).click();
    await verifyQuestionExamples(page, count);
    const question = "What is the dock inventory deadline?";
    const fromAnswer = async () => {
      await page.getByRole("button", { name: "Q&A", exact: true }).click();
      await page.getByLabel("Question", { exact: true }).fill(question);
      await page.getByRole("button", { name: "Find evidence", exact: true }).click();
      const inline = page.getByRole("button", { name: "Open source [" + citation + "]", exact: true });
      await inline.waitFor();
      assert.match(await inline.locator("..").textContent(), /The dock inventory deadline is 18:40/);
      await inline.click();
      const evidence = page.getByRole("region", { name: "Source evidence [" + citation + "]", exact: true });
      await evidence.getByRole("heading", { name: file, exact: true }).waitFor();
      assert.equal(await evidence.getByLabel("Exact quotation").textContent(), quote);
      await evidence.getByRole("button", { name: "Create action draft", exact: true }).click();
      await page.getByRole("heading", { name: "Action draft", exact: true }).waitFor();
      await page.getByText("From verified source [" + citation + "]. Fill in the work and save when ready.", { exact: true }).waitFor();
      assert.equal(await page.getByPlaceholder("Title", { exact: true }).inputValue(), "");
      assert.equal(await page.getByPlaceholder("Describe the work", { exact: true }).inputValue(), "");
      const source = page.getByLabel("Source citation", { exact: true });
      assert.equal(await source.inputValue(), String(citation));
      assert.equal(await source.evaluate(el => el.readOnly), true);
    };
    tracePhase("ACTION_DRAFT_DISCARD");
    await fromAnswer();
    await page.getByRole("heading", { name: "Manual actions · 0", exact: true }).waitFor();
    await page.getByText("No actions in this workspace.", { exact: true }).waitFor();
    assert.equal(count("save"), 0);
    await page.getByRole("button", { name: "Discard draft", exact: true }).click();
    await page.getByRole("heading", { name: "New action", exact: true }).waitFor();
    assert.equal(count("save"), 0);

    tracePhase("ACTION_DRAFT_SAVE");
    await fromAnswer();
    const title = "Fictional manual action 56";
    const description = '=Fictional task, "review"';
    const titleInput = page.getByPlaceholder("Title", { exact: true });
    const descriptionInput = page.getByPlaceholder("Describe the work", { exact: true });
    await titleInput.fill(title);
    await descriptionInput.fill(description);
    await page.getByLabel("Action status", { exact: true }).selectOption("open");
    await page.locator('select[name="assignee"]').selectOption("Mira");
    assert.equal(count("save"), 0);
    await page.getByRole("button", { name: "Save action", exact: true }).click();
    const heading = page.getByRole("heading", { name: title, exact: true });
    await heading.waitFor();
    await page.getByRole("heading", { name: "New action", exact: true }).waitFor();
    const row = heading.locator("..");
    await row.getByText("Open / Mira", { exact: true }).waitFor();
    assert.equal(await row.getByText(description, { exact: true }).count(), 1);
    assert.deepEqual(saves, [{ title, description, status: "open", assignee: "Mira", citation, id: 0 }]);
    const actions = await invoke("Cedar", "actions", {});
    assert.equal(actions.status, 200);
    assert.equal(actions.value.length, 1);
    const id = actions.value[0].id;
    assert.ok(Number.isSafeInteger(id) && id > 0);
    const read = await invoke("Cedar", "action", { id });
    assert.equal(read.status, 200);
    assert.deepEqual(read.value, {id, org:"Cedar", title, description, status:"open", assignee:"Mira", citation});
    assert.equal((await invoke("Delta", "action", { id })).status, 403);

    tracePhase("ACTION_EDIT_STATUS");
    await row.getByRole("button", { name: "Change status for " + title, exact: true }).click();
    await page.getByRole("heading", { name: "Edit action", exact: true }).waitFor();
    assert.equal(await titleInput.inputValue(), title);
    assert.equal(await descriptionInput.inputValue(), description);
    await page.getByLabel("Action status", { exact: true }).selectOption("done");
    assert.equal(count("save"), 1);
    await page.getByRole("button", { name: "Save action", exact: true }).click();
    await row.getByText("Done / Mira", { exact: true }).waitFor();
    assert.equal(count("save"), 2);
    assert.deepEqual(saves[1], { title, description, status:"done", assignee:"Mira", citation, id });
    const updated = await invoke("Cedar", "action", { id });
    assert.deepEqual(updated, {status:200,value:{id,org:"Cedar",title,description,status:"done",assignee:"Mira",citation}});

    tracePhase("ACTION_FILTER_EXPORT");
    // The wrapping label contains the status options, so an exact getByLabel
    // match can include their text. Resolve the unique selector in this panel.
    const actionsPanel = page.locator("article").filter({ has: page.getByRole("heading", { name: /^Manual actions · \d+$/ }) });
    await actionsPanel.waitFor();
    assert.equal(await actionsPanel.count(), 1);
    const statusFilter = actionsPanel.getByRole("combobox");
    const search = page.getByLabel("Search actions", { exact: true });
    tracePhase("ACTION_FILTER_SEARCH");
    await search.fill("manual action 56");
    tracePhase("ACTION_FILTER_OPEN_SELECT");
    await statusFilter.waitFor();
    assert.equal(await statusFilter.count(), 1);
    assert.deepEqual(await statusFilter.locator("option").evaluateAll(options => options.map(option => option.value)),
      ["all", "open", "doing", "done"]);
    await statusFilter.selectOption("open");
    tracePhase("ACTION_FILTER_OPEN_EMPTY");
    await page.getByText("No actions match your filters.", { exact: true }).waitFor();
    tracePhase("ACTION_FILTER_EMPTY_ASSERT");
    assert.equal(await heading.count(), 0);
    assert.equal(await page.getByRole("button", { name: "Download filtered actions CSV", exact: true }).isDisabled(), true);
    tracePhase("ACTION_FILTER_DONE_SELECT");
    await statusFilter.selectOption("done");
    tracePhase("ACTION_FILTER_DONE_VISIBLE");
    await heading.waitFor();
    tracePhase("ACTION_EXPORT_CLICK");
    const downloadPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: "Download filtered actions CSV", exact: true }).click();
    tracePhase("ACTION_EXPORT_EVENT");
    const download = await downloadPromise;
    try {
      tracePhase("ACTION_EXPORT_FILENAME");
      assert.equal(download.suggestedFilename(), "opsrove-actions.csv");
      tracePhase("ACTION_EXPORT_STREAM");
      const stream = await download.createReadStream();
      assert.ok(stream);
      const chunks = [];
      for await (const chunk of stream) chunks.push(Buffer.from(chunk));
      const expected = '"Title","Description","Status","Assignee"\r\n' +
        '"Fictional manual action 56","\'=Fictional task, ""review""","done","Mira"\r\n';
      tracePhase("ACTION_EXPORT_BYTES");
      assert.equal(Buffer.concat(chunks).toString("utf8"), expected);
      tracePhase("ACTION_EXPORT_STATUS");
      await page.getByText("Download started for 1 action.", { exact: true }).waitFor();
      tracePhase("ACTION_EXPORT_RECEIPT");
    } finally {
      await download.delete();
    }
    assert.equal(count("save"), 2);
    assert.equal(count("drop"), 0);
    tracePhase("ACTION_DELETE");
    await page.getByRole("button", { name: "Clear action filters", exact: true }).click();
    page.once("dialog", dialog => dialog.accept());
    await row.getByRole("button", { name: "Delete", exact: true }).click();
    await page.getByText("No actions in this workspace.", { exact: true }).waitFor();
    assert.deepEqual(drops, [{id}]);
    assert.equal((await invoke("Cedar", "action", {id})).status, 404);
    assert.equal(count("ask"), 2);
    assert.equal(count("save"), 2);
    assert.equal(count("drop"), 1);
    assert.ok(!operations.some(path => /\/api\/Cedar\/(?:upload|remove)$/.test(path)));
    tracePhase("LOGOUT_CLEAR");
    await page.getByRole("button", { name: "Log out", exact: true }).click();
    await page.getByRole("button", { name: "Sign in", exact: true }).waitFor();
  });
} else if (passageMode === "grant-recovery") {
  assert.ok(typeof memberPassword === "string" && memberPassword.length >= 12 && memberPassword !== password);
  const login = async (page, username, pass) => {
    assert.equal((await page.goto(origin)).status(), 200);
    await page.getByLabel("Local username").fill(username);
    await page.getByLabel("Password").fill(pass);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.getByRole("heading", { name: "Team workspace", exact: true }).waitFor();
  };
  const profile = page => page.evaluate(async () => {
    const response = await fetch("/api/session", { cache: "no-store" });
    if (response.status !== 200) throw Error("Session unavailable");
    const value = await response.json();
    return { name: value.name, orgs: value.orgs };
  });
  const invoke = (page, orgName, op, payload = {}) => page.evaluate(async ({ orgName, op, payload }) => {
    const session = await fetch("/api/session", { cache: "no-store" });
    if (session.status !== 200) throw Error("Session unavailable");
    const { csrf } = await session.json();
    const response = await fetch("/api/" + orgName + "/" + op, {
      method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return { status: response.status, value: await response.json() };
  }, { orgName, op, payload });
  const logout = async page => {
    await page.getByRole("button", { name: "Log out", exact: true }).click();
    await page.getByRole("button", { name: "Sign in", exact: true }).waitFor();
  };
  tracePhase("GRANT_OWNER_LOGIN");
  await withBrowser(true, async (owner) => {
    await login(owner, "Mira", password);
    assert.deepEqual(await profile(owner), { name: "Mira", orgs: ["Cedar"] });
    tracePhase("GRANT_MEMBER_LOGIN");
    await withBrowser(true, async (member, context) => {
      await login(member, "Sam", memberPassword);
      assert.deepEqual(await profile(member), { name: "Sam", orgs: ["Cedar", "Delta"] });
      const cookie = (await context.cookies(origin + "/api/session")).find(item => item.name === "opsrove_sid");
      assert.ok(cookie?.secure && cookie.httpOnly && cookie.sameSite === "Strict");
      const baseline = await invoke(member, "Cedar", "state");
      const delta = await invoke(member, "Delta", "state");
      assert.equal(baseline.status, 200);
      assert.equal(baseline.value.role, "admin");
      assert.equal(baseline.value.levels.docs, 3);
      assert.equal(delta.status, 200);
      const priorCitation = await invoke(member, "Cedar", "citation", { id: citation });
      assert.equal(priorCitation.status, 200);
      assert.equal(priorCitation.value.quote, quote);

      const form = member.getByRole("form", { name: "Passage search" });
      const field = form.getByLabel("Passage text");
      const submit = form.getByRole("button", { name: "Find passages", exact: true });
      const source = member.getByRole("region", { name: "Verified passage source", exact: true });
      const item = member.getByRole("listitem").filter({ hasText: "Fictional Grant Lifecycle.md" });
      const literal = "The amber shelf deadline is 06:35.";
      const term = "amber shelf deadline";
      const ops = [];
      member.on("request", request => {
        const url = new URL(request.url());
        if (request.method() === "POST" && url.pathname.startsWith("/api/"))
          ops.push(url.pathname);
      });
      const discover = async () => {
        await field.fill(term);
        await submit.click();
        await member.getByRole("heading", { name: "Matching passages", exact: true }).waitFor();
        assert.equal(await item.count(), 1);
        assert.equal(await item.locator("pre").textContent(), literal);
        await item.getByRole("button", { name: "Open source", exact: true }).click();
        await source.waitFor();
        assert.equal(await source.getByLabel("Verified exact quotation").textContent(), literal);
      };
      tracePhase("GRANT_INITIAL_SOURCE");
      await discover();
      const docs = await invoke(member, "Cedar", "documents");
      assert.equal(docs.status, 200);
      const row = docs.value.find(d => d.name === "Fictional Grant Lifecycle.md");
      assert.ok(Number.isSafeInteger(row?.id) && row.id > 0);
      const grant = level => invoke(owner, "Cedar", "grant", { target: "Sam", area: "docs", level });
      const membership = active => invoke(owner, "Cedar", "membership", { target: "Sam", role: "admin", active });
      tracePhase("GRANT_REVOKE");
      const revoke = await grant(0);
      assert.deepEqual(revoke, { status: 200, value: true });
      const state = await invoke(member, "Cedar", "state");
      assert.equal(state.status, 200);
      assert.equal(state.value.levels.docs, 0);
      tracePhase("GRANT_STALE_SOURCE");
      // Existing source is bounded by expiry/focus; a deliberate fresh
      // open after actual grant revocation must clear the stale source/match.
      await item.getByRole("button", { name: "Open source", exact: true }).click();
      await member.getByText("Source could not be verified. Search again for current passages.", { exact: true }).waitFor();
      assert.equal(await source.count(), 0);
      assert.equal(await item.count(), 0);
      tracePhase("GRANT_DENY_READS");
      for (const [op, payload] of [
        ["documents", {}], ["document", { id: row.id }],
        ["passage-search", { target: term, id: row.id }],
        ["suggestions", { id: row.id }], ["ask", { question: "What is the amber shelf deadline?" }],
        ["citation", { id: citation }],
      ]) assert.equal((await invoke(member, "Cedar", op, payload)).status, 403);
      assert.deepEqual(await invoke(member, "Delta", "state"), delta);
      tracePhase("GRANT_MEMBERSHIP_DISABLE");
      assert.deepEqual(await membership(false), { status: 200, value: true });
      assert.deepEqual(await profile(member), { name: "Sam", orgs: ["Delta"] });
      assert.equal((await invoke(member, "Cedar", "state")).status, 403);
      assert.equal((await invoke(member, "Cedar", "document", { id: row.id })).status, 403);
      assert.deepEqual(await invoke(member, "Delta", "state"), delta);
      tracePhase("GRANT_MEMBERSHIP_RESTORE");
      assert.deepEqual(await membership(true), { status: 200, value: true });
      assert.deepEqual(await grant(3), { status: 200, value: true });
      assert.deepEqual(await profile(member), { name: "Sam", orgs: ["Cedar", "Delta"] });
      assert.deepEqual(await invoke(member, "Cedar", "state"), baseline);
      assert.equal(await source.count(), 0);
      assert.equal(await item.count(), 0);
      await discover();
      assert.equal(ops.filter(path => path === "/api/Cedar/passage-search").length, 3);
      assert.equal(ops.filter(path => path === "/api/Cedar/ask").length, 1);
      assert.ok(!ops.some(path => /\/api\/Cedar\/(?:save|actions|action|drop)$/.test(path)));
      tracePhase("LOGOUT_CLEAR");
      await logout(member);
      assert.equal(await source.count(), 0);
    });
    await logout(owner);
  });
} else if (passageMode === "recovery") {
  await withBrowser(true, async (page, context) => {
    const operations = [];
    const askPayloads = [];
    const searchPayloads = [];
    page.on("request", request => {
      const url = new URL(request.url());
      if (request.method() !== "POST" || !url.pathname.startsWith("/api/")) return;
      operations.push(url.pathname);
      if (url.pathname === "/api/Cedar/ask") askPayloads.push(request.postDataJSON());
      if (url.pathname === "/api/Cedar/passage-search") searchPayloads.push(request.postDataJSON());
    });
    const count = op => operations.filter(path => path === "/api/Cedar/" + op).length;
    tracePhase("AUTH_NAVIGATION");
    assert.equal((await page.goto(origin)).status(), 200);
    tracePhase("LOGIN");
    await page.getByLabel("Local username").fill("Mira");
    await page.getByLabel("Password").fill(password);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.getByRole("heading", { name: "Team workspace", exact: true }).waitFor();
    tracePhase("COOKIE");
    const cookie = (await context.cookies(origin + "/api/session")).find(item => item.name === "opsrove_sid");
    assert.ok(cookie?.secure && cookie.httpOnly && cookie.sameSite === "Strict");
    tracePhase("QUESTION_EXAMPLES");
    await page.getByRole("button", { name: "Q&A", exact: true }).click();
    await verifyQuestionExamples(page, count);
    tracePhase("RECOVERY_ASK");
    const question = "Where should we put the amber parcel tray?";
    await page.getByLabel("Question", { exact: true }).fill(question);
    const recoveryButton = page.getByRole("button", { name: "Find matching passages", exact: true });
    assert.equal(await recoveryButton.count(), 0);
    await page.getByRole("button", { name: "Find evidence", exact: true }).click();
    await page.getByRole("heading", { name: "Insufficient evidence", exact: true }).waitFor();
    assert.deepEqual(askPayloads, [{ question }]);
    assert.equal(count("passage-search"), 0);
    assert.equal(count("citation"), 0);
    tracePhase("QUESTION_EXAMPLES_ABSTENTION");
    await verifyQuestionExamples(page, count);
    assert.deepEqual(askPayloads, [{ question }]);
    await page.getByRole("heading", { name: "Insufficient evidence", exact: true }).waitFor();
    assert.equal(await recoveryButton.isVisible(), true);
    tracePhase("RECOVERY_NAVIGATE");
    const form = page.getByRole("form", { name: "Passage search" });
    const field = form.getByLabel("Passage text");
    const submit = form.getByRole("button", { name: "Find passages", exact: true });
    // Hold only the genuine document-list response while the explicit
    // recovery navigation leaves the application fieldset disabled.
    await page.evaluate(() => {
      const key = "__opsroveRecoveryFocusGate", nativeFetch = window.fetch;
      if (Object.prototype.hasOwnProperty.call(window, key)) throw Error("Gate already installed");
      let release;
      const held = new Promise(resolve => { release = resolve; });
      const probe = { started: false, positive: false, invalid: false, failed: false,
        returned: false, release, restore() {
          release();
          if (window.fetch !== wrapped) throw Error("Fetch identity changed");
          window.fetch = nativeFetch;
          delete window[key];
        } };
      function wrapped(...args) {
        const [input, init] = args;
        if (probe.started || input !== "/api/Cedar/documents" || init?.method !== "POST")
          return Reflect.apply(nativeFetch, this, args);
        probe.started = true;
        return (async () => {
          try {
            const response = await Reflect.apply(nativeFetch, this, args);
            const rows = await response.clone().json();
            probe.positive = response.status === 200 && Array.isArray(rows) &&
              rows.some(row => row.name === "Fictional Amber Recovery.md" && row.version === 1);
            probe.invalid = !probe.positive;
            await held;
            probe.returned = true;
            return response;
          } catch (error) { probe.failed = true; throw error; }
        })();
      }
      window[key] = probe;
      window.fetch = wrapped;
    });
    try {
      await recoveryButton.click();
      tracePhase("RECOVERY_BUSY_GATE");
      await page.waitForFunction(() => {
        const gate = window.__opsroveRecoveryFocusGate;
        return gate?.positive || gate?.invalid || gate?.failed;
      });
      assert.deepEqual(await page.evaluate(() => {
        const { started, positive, invalid, failed, returned } = window.__opsroveRecoveryFocusGate;
        return { started, positive, invalid, failed, returned };
      }), { started: true, positive: true, invalid: false, failed: false, returned: false });
      await field.waitFor();
      assert.equal(await field.isDisabled(), true);
      assert.equal(await field.evaluate(el => document.activeElement === el), false);
      assert.equal(await field.inputValue(), "");
      assert.equal(count("passage-search"), 0);
      await page.evaluate(() => window.__opsroveRecoveryFocusGate.release());
      tracePhase("RECOVERY_ENABLED");
      await page.waitForFunction(() => {
        const gate = window.__opsroveRecoveryFocusGate;
        const input = document.querySelector('form[aria-label="Passage search"] input[type="search"]');
        return gate?.returned && input && !input.matches(":disabled");
      });
      await page.getByText("Enter a word or exact phrase you want to find. Your earlier question has not been searched again. Matches are not generated answers.", { exact: true }).waitFor();
      tracePhase("RECOVERY_FOCUS");
      await page.waitForFunction(() => {
        const input = document.querySelector('form[aria-label="Passage search"] input[type="search"]');
        return input !== null && document.activeElement === input;
      });
      assert.equal(await field.inputValue(), "");
      assert.equal(count("passage-search"), 0);
      assert.equal(count("ask"), 1);
    } finally {
      await page.evaluate(() => window.__opsroveRecoveryFocusGate?.restore());
    }
    tracePhase("RECOVERY_LITERAL");
    const phrase = "amber parcel tray";
    await field.fill(phrase);
    assert.equal(count("passage-search"), 0);
    await form.getByLabel("Search within").selectOption({ label: "Fictional Amber Recovery.md · Version 1" });
    assert.equal(count("passage-search"), 0);
    await submit.click();
    await page.getByRole("heading", { name: "Matching passages", exact: true }).waitFor();
    const row = page.getByRole("listitem").filter({ hasText: "Fictional Amber Recovery.md" });
    assert.equal(await row.count(), 1);
    const literal = "Place the amber parcel tray on the low shelf.";
    assert.equal(await row.locator("pre").textContent(), literal);
    assert.match(await row.textContent(), /Version 1.*Line 2/s);
    assert.equal(searchPayloads.length, 1);
    assert.equal(searchPayloads[0].target, phrase);
    assert.ok(Number.isSafeInteger(searchPayloads[0].id) && searchPayloads[0].id > 0);
    tracePhase("RECOVERY_SOURCE");
    await row.getByRole("button", { name: "Open source", exact: true }).click();
    const source = page.getByRole("region", { name: "Verified passage source", exact: true });
    await source.waitFor();
    assert.equal(await source.getByLabel("Verified exact quotation").textContent(), literal);
    assert.equal(await source.getByLabel("Original document text").textContent(), "# Current\n" + literal + "\n");
    tracePhase("RECOVERY_RETURN");
    await page.getByRole("button", { name: "Q&A", exact: true }).click();
    await page.getByText("Your previous search found insufficient evidence. No new search was run.", { exact: true }).waitFor();
    assert.equal(await page.getByLabel("Question", { exact: true }).inputValue(), question);
    assert.equal(await source.count(), 0);
    assert.deepEqual(askPayloads, [{ question }]);
    assert.equal(count("passage-search"), 1);
    assert.equal(count("document"), 1);
    assert.ok(!operations.some(path => /\/api\/Cedar\/(?:citation|save|actions|action|drop)$/.test(path)));
    tracePhase("LOGOUT_CLEAR");
    await page.getByRole("button", { name: "Log out", exact: true }).click();
    await page.getByRole("button", { name: "Sign in", exact: true }).waitFor();
    assert.equal(await recoveryButton.count(), 0);
  });
} else if (passageMode !== undefined) {
  await withBrowser(true, async (page, context) => {
    const operations = [];
    page.on("request", (request) => {
      const url = new URL(request.url());
      if (request.method() === "POST" && url.pathname.startsWith("/api/"))
        operations.push(url.pathname);
    });
    tracePhase("AUTH_NAVIGATION");
    assert.equal((await page.goto(origin)).status(), 200);
    tracePhase("LOGIN");
    await page.getByLabel("Local username").fill("Mira");
    await page.getByLabel("Password").fill(password);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.getByRole("heading", { name: "Team workspace", exact: true }).waitFor();
    tracePhase("COOKIE");
    const cookie = (await context.cookies(origin + "/api/session")).find((item) => item.name === "opsrove_sid");
    assert.ok(cookie?.secure && cookie.httpOnly && cookie.sameSite === "Strict");

    const form = page.getByRole("form", { name: "Passage search" });
    const field = form.getByLabel("Passage text");
    const submit = form.getByRole("button", { name: "Find passages", exact: true });
    const ready = page.getByRole("heading", { name: "Matching passages", exact: true });
    const noMatches = page.getByText("No passages match this text.", { exact: true });
    const literalName = "Fictional Browser Literal.md";
    const literal = "  Check BROWSER_50% [tray].";
    const phrase = "browser_50% [TRAY].";
    const capName = "Fictional Browser Cap.md";
    const cap = "Fictional stage43 cap marker";
    const count = () => operations.filter((path) => path === "/api/Cedar/passage-search").length;
    const search = async (term) => {
      const before = count();
      await field.fill(term);
      await submit.click();
      await ready.waitFor();
      assert.equal(count(), before + 1, "Expected exactly one explicitly submitted request");
    };

    tracePhase("FORM_MOUNT");
    await field.waitFor();
    assert.equal(count(), 0, "Passage search must not run on mount");
    tracePhase("TYPE_NO_AUTO");
    await field.fill(phrase);
    assert.equal(count(), 0, "Typing must not auto-submit");
    tracePhase("FIRST_SUBMIT");
    await submit.click();
    await ready.waitFor();
    assert.equal(count(), 1);
    tracePhase("FIRST_RESULT_COUNT");
    const result = page.getByRole("listitem").filter({ hasText: literalName });
    assert.equal(await result.count(), 1);
    tracePhase("FIRST_RESULT_METADATA");
    assert.match(await result.textContent(), /Version 1.*Line 2/s);
    tracePhase("FIRST_RESULT_QUOTE");
    assert.equal(await result.locator("pre").textContent(), literal);
    tracePhase("SOURCE_EXPLICIT");
    const source = page.getByRole("region", { name: "Verified passage source", exact: true });
    const sourceOpen = result.getByRole("button", { name: "Open source", exact: true });
    const documentCount = () => operations.filter((path) => path === "/api/Cedar/document").length;
    assert.equal(documentCount(), 0);
    assert.equal(await source.count(), 0);
    const open = async () => {
      const before = documentCount();
      await sourceOpen.click();
      await source.waitFor();
      assert.equal(documentCount(), before + 1);
      assert.equal(await source.getByLabel("Verified exact quotation").textContent(), literal);
      assert.equal(await source.getByLabel("Original document text").textContent(),
        "# Current\n" + literal + "\nCheck BROWSERx50a [tray].\n");
      assert.match(await source.textContent(), /Version 1.*Line 2/s);
    };
    await open();
    tracePhase("SOURCE_CLOSE");
    await source.getByRole("button", { name: "Close source" }).click();
    await source.waitFor({ state: "detached" });
    assert.equal(await result.locator("pre").textContent(), literal);
    if (passageMode === "docs-only") {
      await open();
      // Actual synthetic viewer role with docs=1, qa=0 before this login.
      tracePhase("VIEWER_ROLE");
      await page.getByText("KNOWLEDGE / viewer", { exact: true }).waitFor();
      assert.equal(await page.getByLabel("Upload .txt or .md").count(), 0);
      tracePhase("VIEWER_QA_DENIED");
      await page.getByRole("button", { name: "Q&A", exact: true }).click();
      await page.getByText("Access is disabled for this area.", { exact: true }).waitFor();
      assert.equal(await source.count(), 0);
      assert.equal(await page.locator('details[aria-label="Fictional question examples"]').count(), 0);
      tracePhase("VIEWER_RETURN");
      await page.getByRole("button", { name: "documents", exact: true }).click();
      await field.waitFor();
      assert.equal(await ready.count(), 0);
      assert.equal(count(), 1);
    } else {
      tracePhase("SOURCE_LATE");
      // Preserve actual native fetch/AbortSignal. Hold only delivery after a
      // genuine document response has been checked, then edit the search.
      await page.evaluate(({ literalName, literal }) => {
        const key = "__opsroveSource45Gate", nativeFetch = window.fetch;
        let release;
        const held = new Promise(resolve => { release = resolve; });
        const probe = { started: false, positive: false, aborted: false, returned: false,
          failed: false, release, restore() {
            release();
            if (window.fetch !== wrapped) throw Error("Fetch identity changed");
            window.fetch = nativeFetch;
            delete window[key];
          } };
        function wrapped(...args) {
          const [input, init] = args;
          if (probe.started || input !== "/api/Cedar/document" || init?.method !== "POST")
            return Reflect.apply(nativeFetch, this, args);
          probe.started = true;
          if (!(init.signal instanceof AbortSignal)) throw Error("Missing source signal");
          init.signal.addEventListener("abort", () => { probe.aborted = true; }, { once: true });
          return (async () => {
            try {
              const response = await Reflect.apply(nativeFetch, this, args);
              const value = await response.clone().json();
              probe.positive = response.status === 200 && value.org === "Cedar" &&
                value.name === literalName && value.version === 1 &&
                value.body === "# Current\n" + literal + "\nCheck BROWSERx50a [tray].\n";
              await held;
              probe.returned = true;
              return response;
            } catch (error) { probe.failed = true; throw error; }
          })();
        }
        window[key] = probe;
        window.fetch = wrapped;
      }, { literalName, literal });
      try {
        await sourceOpen.click();
        await page.waitForFunction(() => window.__opsroveSource45Gate?.positive || window.__opsroveSource45Gate?.failed);
        assert.equal(await page.evaluate(() => window.__opsroveSource45Gate.positive), true);
        await field.fill("no such fictional Stage43 phrase");
        await page.waitForFunction(() => window.__opsroveSource45Gate?.aborted === true);
        await submit.click();
        await noMatches.waitFor();
        await page.evaluate(() => window.__opsroveSource45Gate.release());
        await page.waitForFunction(() => window.__opsroveSource45Gate?.returned || window.__opsroveSource45Gate?.failed);
        assert.equal(await page.evaluate(() => window.__opsroveSource45Gate.returned), true);
        await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        assert.equal(await source.count(), 0);
        assert.equal(await result.count(), 0);
        await noMatches.waitFor();
      } finally {
        await page.evaluate(() => window.__opsroveSource45Gate?.restore());
      }
      tracePhase("SOURCE_DENIAL");
      await search(phrase);
      // Real 403 via unchanged native request except deliberately empty CSRF.
      await page.evaluate(() => {
        const key = "__opsroveSource45Denial", nativeFetch = window.fetch;
        const probe = { status: null, used: false, restore() {
          if (window.fetch !== wrapped) throw Error("Fetch identity changed");
          window.fetch = nativeFetch; delete window[key];
        } };
        function wrapped(...args) {
          const [input, init] = args;
          if (probe.used || input !== "/api/Cedar/document" || init?.method !== "POST")
            return Reflect.apply(nativeFetch, this, args);
          probe.used = true;
          const headers = new Headers(init.headers);
          if (!headers.get("X-CSRF-Token") || !(init.signal instanceof AbortSignal))
            throw Error("Missing document auth or signal");
          headers.set("X-CSRF-Token", "");
          return Reflect.apply(nativeFetch, this, [input, {...init, headers}, ...args.slice(2)])
            .then(response => { probe.status = response.status; return response; });
        }
        window[key] = probe; window.fetch = wrapped;
      });
      const sourceError = page.getByText("Source could not be verified. Search again for current passages.", { exact: true });
      try {
        await sourceOpen.click();
        await sourceError.waitFor();
        assert.equal(await page.evaluate(() => window.__opsroveSource45Denial.status), 403);
        assert.equal(await source.count(), 0);
        assert.equal(await result.count(), 0);
      } finally {
        await page.evaluate(() => window.__opsroveSource45Denial?.restore());
      }
      tracePhase("SOURCE_MISMATCH");
      await search(phrase);
      // Explicit malformed/mismatched response fixture; no successful mock.
      await page.route("**/api/Cedar/document", route => route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({ org: "Delta", name: literalName, id: 1,
          version: 2, body: "Fictional unverified source must not display." }),
      }), { times: 1 });
      await sourceOpen.click();
      await sourceError.waitFor();
      assert.equal(await source.count(), 0);
      assert.equal(await result.count(), 0);
      assert.equal(await page.getByText("Fictional unverified source must not display.", { exact: true }).count(), 0);
      tracePhase("EMPTY_RESULT");
      await search("no such fictional Stage43 phrase");
      await noMatches.waitFor();
      tracePhase("CAP_SEARCH");
      await search(cap);
      tracePhase("CAP_RESULTS");
      const capped = page.getByRole("listitem").filter({ hasText: capName });
      assert.equal(await capped.count(), 20);
      assert.equal(await capped.first().locator("pre").textContent(), cap + " 01.");
      assert.equal(await capped.last().locator("pre").textContent(), cap + " 20.");
      await page.getByText("Showing the first 20 matches. Refine the search to narrow the list.", { exact: true }).waitFor();

      // Hold only delivery of the actual old native-fetch response. The
      // previous canceled Playwright route could fail asynchronously as
      // already handled even after route.fallback returned. Keep every real
      // HTTP request and its original RequestInit/AbortSignal; never
      // manufacture a successful response or intercept the newer request.
      tracePhase("LATE_ROUTE_SETUP");
      const pattern = "**/api/Cedar/passage-search"; // used by later error cases
      const beforeLate = count();
      await page.evaluate(({ phrase, literalName, literal }) => {
        const key = "__opsroveStage43LateGate";
        if (Object.prototype.hasOwnProperty.call(window, key)) throw new Error("Late gate already installed");
        const nativeFetch = window.fetch;
        let openGate;
        const held = new Promise((resolve) => { openGate = resolve; });
        const probe = {
          started: false, positive: false, invalid: false, failed: false,
          signalPresent: false, aborted: false, returned: false,
          release: () => openGate(),
          restore: () => {
            openGate();
            if (window.fetch !== gatedFetch) throw new Error("Late gate fetch identity changed");
            window.fetch = nativeFetch;
            delete window[key];
          },
        };
        function gatedFetch(...args) {
          const [input, init] = args;
          let old = false;
          // This is the specific relative string fetch used by main.tsx. Leave
          // every other request untouched, even if its body is not JSON.
          if (!probe.started && input === "/api/Cedar/passage-search" &&
              init?.method === "POST" && typeof init.body === "string") {
            try { old = JSON.parse(init.body)?.target === phrase; } catch {}
          }
          if (!old) return Reflect.apply(nativeFetch, this, args);
          probe.started = true;
          const signal = init.signal;
          probe.signalPresent = signal instanceof AbortSignal;
          if (probe.signalPresent) {
            probe.aborted = signal.aborted;
            signal.addEventListener("abort", () => { probe.aborted = true; }, { once: true });
          } else {
            probe.invalid = true;
          }
          return (async () => {
            try {
              const response = await Reflect.apply(nativeFetch, this, args);
              // Verify the genuine server response before delaying delivery.
              // Read a clone only; the original Response belongs to the app.
              const value = await response.clone().json();
              const row = Array.isArray(value?.matches) && value.matches.length === 1
                ? value.matches[0] : null;
              probe.positive = response.status === 200 && value?.truncated === false &&
                row?.name === literalName && row?.quote === literal &&
                row?.version === 1 && row?.first_line === 2 && row?.last_line === 2;
              if (!probe.positive) probe.invalid = true;
              await held;
              probe.returned = true;
              return response;
            } catch (error) {
              probe.failed = true;
              throw error;
            }
          })();
        }
        window[key] = probe;
        window.fetch = gatedFetch;
      }, { phrase, literalName, literal });

      let settled = false;
      try {
        tracePhase("LATE_REQUEST");
        await field.fill(phrase);
        await submit.click();
        await page.waitForFunction(() => {
          const gate = window.__opsroveStage43LateGate;
          return gate?.positive || gate?.invalid || gate?.failed;
        });
        assert.deepEqual(await page.evaluate(() => {
          const { started, positive, signalPresent, aborted, returned, failed, invalid } =
            window.__opsroveStage43LateGate;
          return { started, positive, signalPresent, aborted, returned, failed, invalid };
        }), {
          started: true, positive: true, signalPresent: true, aborted: false,
          returned: false, failed: false, invalid: false,
        });
        assert.equal(count(), beforeLate + 1);
        tracePhase("LATE_EDIT");
        await field.fill("no such fictional Stage43 phrase");
        assert.equal(await ready.count(), 0);
        await page.waitForFunction(() => window.__opsroveStage43LateGate?.aborted === true);
        tracePhase("LATE_NEW_RESULT");
        await submit.click();
        await noMatches.waitFor();
        assert.equal(count(), beforeLate + 2);
        assert.equal(await page.evaluate(() => window.__opsroveStage43LateGate.returned), false);
        tracePhase("LATE_RELEASE");
        await page.evaluate(() => window.__opsroveStage43LateGate.release());
        tracePhase("LATE_TERMINAL");
        await page.waitForFunction(() => {
          const gate = window.__opsroveStage43LateGate;
          return gate?.returned || gate?.failed;
        });
        assert.deepEqual(await page.evaluate(() => {
          const { positive, aborted, returned, failed } = window.__opsroveStage43LateGate;
          return { positive, aborted, returned, failed };
        }), { positive: true, aborted: true, returned: true, failed: false });
        oldTerminalKind = "FINISHED";
        // Retain the existing renderer barrier and both stale-result assertions.
        tracePhase("LATE_SETTLED");
        try {
          await page.evaluate(() => new Promise((resolve) =>
            requestAnimationFrame(() => requestAnimationFrame(resolve))));
        } catch (error) {
          traceError("EVAL", error);
          throw error;
        }
        tracePhase("LATE_ASSERT_STALE_ABSENT");
        assert.equal(await result.count(), 0);
        tracePhase("LATE_ASSERT_EMPTY_RETAINED");
        await noMatches.waitFor();
        settled = true;
      } finally {
        // Retain the legacy teardown marker for diagnostic continuity; this
        // restores native fetch and does not call any Playwright route handler.
        if (settled) tracePhase("LATE_UNROUTE");
        await page.evaluate(() => window.__opsroveStage43LateGate?.restore());
      }

      // Error shapes are explicit test-only interceptions, not a substitute for
      // any successful real API case above.
      tracePhase("MALFORMED_SETUP");
      await search(phrase);
      await page.route(pattern, (route) => route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({ matches: [{ passage: 1 }], truncated: false }),
      }), { times: 1 });
      tracePhase("MALFORMED_ASSERT");
      await submit.click();
      await page.getByText("Could not load matching passages.", { exact: true }).waitFor();
      assert.equal(await result.count(), 0);
      tracePhase("CSRF_SETUP");
      await search(phrase);
      const beforeCsrf = count();
      // Exercise the real server rejection without a one-shot Playwright
      // fallback that can incur an asynchronous already-handled route error.
      await page.evaluate((phrase) => {
        const key = "__opsroveStage43CsrfProbe";
        if (Object.prototype.hasOwnProperty.call(window, key)) throw new Error("CSRF probe already installed");
        const nativeFetch = window.fetch;
        const probe = {
          used: false, existingHeader: false, signalPreserved: false,
          status: null, failed: false,
          restore: () => {
            if (window.fetch !== deniedFetch) throw new Error("CSRF probe fetch identity changed");
            window.fetch = nativeFetch;
            delete window[key];
          },
        };
        function deniedFetch(...args) {
          const [input, init] = args;
          let selected = false;
          if (!probe.used && input === "/api/Cedar/passage-search" &&
              init?.method === "POST" && typeof init.body === "string") {
            try { selected = JSON.parse(init.body)?.target === phrase; } catch {}
          }
          if (!selected) return Reflect.apply(nativeFetch, this, args);
          probe.used = true;
          const headers = new Headers(init.headers);
          probe.existingHeader = Boolean(headers.get("X-CSRF-Token"));
          headers.set("X-CSRF-Token", "");
          const forwarded = { ...init, headers };
          probe.signalPreserved = init.signal instanceof AbortSignal && forwarded.signal === init.signal;
          // All other request options and original fetch behavior are retained.
          // Return the actual server response; errors propagate unchanged.
          return Reflect.apply(nativeFetch, this, [input, forwarded, ...args.slice(2)]).then(
            (response) => { probe.status = response.status; return response; },
            (error) => { probe.failed = true; throw error; },
          );
        }
        window[key] = probe;
        window.fetch = deniedFetch;
      }, phrase);
      try {
        tracePhase("CSRF_ASSERT");
        await submit.click();
        await page.getByText("Passage search is unavailable with your current access.", { exact: true }).waitFor();
        assert.deepEqual(await page.evaluate(() => {
          const { used, existingHeader, signalPreserved, status, failed } = window.__opsroveStage43CsrfProbe;
          return { used, existingHeader, signalPreserved, status, failed };
        }), { used: true, existingHeader: true, signalPreserved: true, status: 403, failed: false });
        assert.equal(count(), beforeCsrf + 1);
        assert.equal(await result.count(), 0);
      } finally {
        await page.evaluate(() => window.__opsroveStage43CsrfProbe?.restore());
      }
      tracePhase("FOCUS_CLEAR");
      await search(phrase);
      const beforeFocus = count();
      await page.evaluate(() => window.dispatchEvent(new Event("focus")));
      await ready.waitFor({ state: "detached" });
      assert.equal(count(), beforeFocus);
      tracePhase("VISIBILITY_CLEAR");
      await search(phrase);
      const beforeVisibility = count();
      await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
      await ready.waitFor({ state: "detached" });
      assert.equal(count(), beforeVisibility);

      // Actual UI upload and removal of one separate fictional document.
      tracePhase("UPLOAD_START");
      await search(phrase);
      const ephemeralName = "Fictional Search Lifecycle.md";
      const ephemeralQuote = "Fictional browser lifecycle marker.";
      await page.getByLabel("Upload .txt or .md").setInputFiles({
        name: ephemeralName, mimeType: "text/markdown",
        buffer: Buffer.from("# Current\n" + ephemeralQuote + "\n"),
      });
      const uploaded = page.getByRole("button", { name: ephemeralName, exact: true });
      tracePhase("UPLOAD_INVALIDATION");
      await uploaded.waitFor();
      await ready.waitFor({ state: "detached" });
      tracePhase("UPLOAD_RESULT");
      await search(ephemeralQuote);
      assert.equal(await page.getByRole("listitem").filter({ hasText: ephemeralName }).locator("pre").textContent(), ephemeralQuote);
      tracePhase("SOURCE_MUTATION_CLEAR");
      await page.getByRole("listitem").filter({ hasText: ephemeralName })
        .getByRole("button", { name: "Open source", exact: true }).click();
      await source.waitFor();
      tracePhase("DELETE_START");
      page.once("dialog", (dialog) => dialog.accept());
      await uploaded.locator("..").getByRole("button", { name: "Delete", exact: true }).click();
      tracePhase("DELETE_INVALIDATION");
      await uploaded.waitFor({ state: "detached" });
      assert.equal(await source.count(), 0);
      await ready.waitFor({ state: "detached" });
      tracePhase("DELETE_EMPTY");
      await search(ephemeralQuote);
      await noMatches.waitFor();
      tracePhase("TAB_CLEAR");
      await search(phrase);
      await open();
      const beforeTab = count();
      await page.getByRole("button", { name: "Q&A", exact: true }).click();
      await page.getByRole("heading", { name: "Ask your documents", exact: true }).waitFor();
      await page.getByRole("button", { name: "documents", exact: true }).click();
      await field.waitFor();
      assert.equal(await ready.count(), 0);
      assert.equal(count(), beforeTab);
      assert.equal(await source.count(), 0);
      tracePhase("TAB_FINAL_SEARCH");
      await search(phrase);
      await open();
    }
    tracePhase("SCOPE_SELECT");
    const scope = form.getByLabel("Search within");
    await scope.waitFor();
    const beforeScope = count();
    await scope.selectOption({ label: literalName + " · Version 1" });
    assert.equal(count(), beforeScope, "Changing scope must not auto-search");
    assert.equal(await source.count(), 0);
    assert.equal(await ready.count(), 0);
    tracePhase("SCOPE_EMPTY");
    await search(cap);
    await noMatches.waitFor();
    assert.equal(await page.getByRole("listitem").filter({ hasText: capName }).count(), 0);
    tracePhase("SCOPE_FILTERED");
    await search(phrase);
    assert.equal(await result.count(), 1);
    assert.equal(await result.locator("pre").textContent(), literal);
    await open();
    const beforeChange = count();
    await scope.selectOption({ label: capName + " · Version 1" });
    assert.equal(count(), beforeChange);
    assert.equal(await source.count(), 0);
    assert.equal(await ready.count(), 0);
    await search(cap);
    assert.equal(await page.getByRole("listitem").filter({ hasText: capName }).count(), 20);
    assert.equal(await result.count(), 0);
    tracePhase("SCOPE_CLEAR");
    const beforeAll = count();
    await scope.selectOption({ label: "All documents" });
    assert.equal(count(), beforeAll);
    assert.equal(await ready.count(), 0);
    await search(phrase);
    assert.equal(await result.count(), 1);
    tracePhase("MULTI_LITERAL");
    const also = form.getByLabel("Also contains (optional)", { exact: true });
    await also.waitFor();
    assert.equal(await also.inputValue(), "");
    const beforeMulti = count();
    await scope.selectOption({ label: literalName + " · Version 1" });
    await field.fill("[tray].");
    await also.fill("BROWSER_50%");
    assert.equal(count(), beforeMulti);
    assert.equal(await ready.count(), 0);
    await submit.click();
    await ready.waitFor();
    assert.equal(count(), beforeMulti + 1);
    assert.equal(await result.count(), 1);
    assert.equal(await result.locator("pre").textContent(), literal);
    await open();
    tracePhase("MULTI_LITERAL_EMPTY");
    await field.fill("BROWSER_50%");
    await also.fill("BROWSERx50a");
    assert.equal(count(), beforeMulti + 1);
    assert.equal(await source.count(), 0);
    assert.equal(await ready.count(), 0);
    await submit.click();
    await noMatches.waitFor();
    assert.equal(count(), beforeMulti + 2);
    assert.equal(await result.count(), 0);
    tracePhase("MULTI_LITERAL_CLEAR");
    await also.fill("");
    assert.equal(count(), beforeMulti + 2);
    assert.equal(await ready.count(), 0);
    await submit.click();
    await ready.waitFor();
    assert.equal(count(), beforeMulti + 3);
    assert.equal(await result.count(), 1);
    assert.equal(await result.locator("pre").textContent(), literal);
    tracePhase("LITERAL_ALTERNATIVE");
    await open();
    const anyPhrase = form.getByRole("checkbox", { name: "Match either phrase", exact: true });
    assert.equal(await anyPhrase.isChecked(), false);
    assert.equal(await anyPhrase.isDisabled(), true);
    await also.fill("BROWSERx50a");
    assert.equal(await source.count(), 0);
    const beforeAny = count();
    assert.equal(await ready.count(), 0);
    assert.equal(await anyPhrase.isDisabled(), false);
    await anyPhrase.check();
    assert.equal(count(), beforeAny);
    await submit.click();
    await ready.waitFor();
    assert.equal(count(), beforeAny + 1);
    assert.equal(await result.count(), 2);
    assert.deepEqual(await result.locator("pre").allTextContents(), [literal, "Check BROWSERx50a [tray]."]);
    assert.match(await result.first().textContent(), /Version 1.*Line 2/s);
    assert.match(await result.last().textContent(), /Version 1.*Line 3/s);
    tracePhase("LITERAL_ALTERNATIVE_SOURCE");
    const beforeDocument = documentCount();
    await result.last().getByRole("button", { name: "Open source", exact: true }).click();
    await source.waitFor();
    assert.equal(documentCount(), beforeDocument + 1);
    assert.equal(await source.getByLabel("Verified exact quotation").textContent(), "Check BROWSERx50a [tray].");
    tracePhase("LITERAL_ALTERNATIVE_RESET");
    await form.getByLabel("Alternative phrase", { exact: true }).fill("");
    assert.equal(count(), beforeAny + 1);
    assert.equal(await source.count(), 0);
    assert.equal(await ready.count(), 0);
    assert.equal(await anyPhrase.isChecked(), false);
    assert.equal(await anyPhrase.isDisabled(), true);
    await submit.click();
    await ready.waitFor();
    assert.equal(count(), beforeAny + 2);
    assert.equal(await result.count(), 1);
    assert.equal(await result.locator("pre").textContent(), literal);
    tracePhase("LOGOUT_CLEAR");
    await page.getByRole("button", { name: "Log out", exact: true }).click();
    await page.getByRole("button", { name: "Sign in", exact: true }).waitFor();
    assert.equal(await ready.count(), 0);
    assert.equal(await source.count(), 0);
    tracePhase("NO_SIDE_EFFECT_REQUESTS");
    assert.ok(!operations.some((path) => /\/api\/Cedar\/(?:ask|citation|save|actions|action|drop)$/.test(path)),
      "Passage discovery caused a Q&A, citation or action request");
  });
} else {
await withBrowser(true, async (page, context) => {
  assert.equal((await page.goto(origin)).status(), 200);
  assert.equal(new URL(page.url()).origin, origin);
  await page.getByLabel("Local username").fill("Mira");
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("heading", { name: "Team workspace", exact: true }).waitFor();
  const cookie = (await context.cookies(origin + "/api/session")).find((item) => item.name === "opsrove_sid");
  assert.ok(cookie?.secure && cookie.httpOnly && cookie.sameSite === "Strict");

  await page.getByText("Review walkthrough", { exact: true }).click();
  await page.getByRole("button", { name: "Open Q&A", exact: true }).click();
  await page.getByPlaceholder("Citation number", { exact: true }).fill(String(citation));
  await page.getByRole("button", { name: "View citation", exact: true }).click();
  const evidence = page.getByRole("region", { name: /Source evidence/ });
  await evidence.getByRole("heading", { name: file, exact: true }).waitFor();
  assert.equal(await evidence.getByLabel("Exact quotation").textContent(), quote);
  await evidence.getByText(/Line 2$/).waitFor();

  const denied = await page.evaluate(async () => {
    const session = await (await fetch("/api/session")).json();
    const check = (org, token) => fetch(`/api/${org}/state`, {
      method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": token }, body: "{}",
    }).then((response) => response.status);
    return [await check("Cedar", ""), await check("Delta", session.csrf)];
  });
  assert.deepEqual(denied, [403, 403]);
});
}
