import assert from "node:assert/strict";

// Run on an already authenticated fictional Cedar Documents page with a
// dedicated document containing the expected mixed-case keyword excerpt.
export async function assertKeywordMode(page, { docId, quote, term }) {
  const form = page.getByRole("form", { name: "Passage search" });
  const mode = form.getByRole("combobox", { name: "Search mode" });
  const scope = form.getByRole("combobox", { name: "Search within" });
  const find = form.getByRole("button", { name: "Find passages", exact: true });
  const searches = [];
  const writes = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (["/api/Cedar/passage-search", "/api/Cedar/passage-token-search"].includes(path)) {
      searches.push({ path, body: request.postDataJSON() });
    }
    if (/\/api\/Cedar\/(ask|citation|save|upload|remove|drop)$/.test(path)) writes.push(path);
  });

  assert.equal(await mode.inputValue(), "literal");
  await scope.selectOption(String(docId));
  await form.getByRole("searchbox", { name: "Passage text" }).fill(term);
  await form.getByRole("textbox", { name: "Also contains (optional)" }).fill("fictional");
  await form.getByRole("checkbox", { name: "Match either phrase" }).check();
  await mode.selectOption("keywords");
  assert.equal(await scope.inputValue(), String(docId));
  assert.equal(await form.getByRole("checkbox", { name: "Match either phrase" }).count(), 0);
  assert.equal(searches.length, 0);

  const keywords = form.getByRole("searchbox", { name: "Keywords" });
  await keywords.fill("tray NOT label");
  assert.ok(await find.isDisabled());
  await keywords.fill(term);
  await find.click();
  await page.getByRole("heading", { name: "Matching passages" }).waitFor();
  const row = page.getByRole("listitem").filter({ hasText: quote.trim() });
  assert.equal(await row.locator("pre").textContent(), quote);
  await row.getByRole("button", { name: "Open source" }).click();
  const source = page.getByRole("region", { name: "Verified passage source" });
  await source.waitFor();
  assert.equal(await source.getByLabel("Verified exact quotation").textContent(), quote);
  assert.deepEqual(searches, [{ path: "/api/Cedar/passage-token-search", body: { target: term, id: docId } }]);

  await mode.selectOption("literal");
  assert.equal(await scope.inputValue(), String(docId));
  assert.equal(await form.getByRole("textbox", { name: "Also contains (optional)" }).inputValue(), "");
  assert.equal(await form.getByRole("checkbox", { name: "Match either phrase" }).isChecked(), false);
  await source.waitFor({ state: "hidden" });
  await page.getByRole("heading", { name: "Matching passages" }).waitFor({ state: "hidden" });
  assert.equal(searches.length, 1);
  assert.deepEqual(writes, []);
}

// Hold delivery only after a genuine authenticated response has been checked.
// Preserve original fetch arguments, headers and AbortSignal; do not replace
// or fulfill a route or swallow errors from a cancelled Playwright request.
export async function holdAuthorizedPassageResponse(page, expected) {
  await page.evaluate(expected => {
    const key = "__opsroveStage65PassageGate";
    if (Object.prototype.hasOwnProperty.call(window, key)) throw Error("Gate already installed");
    const nativeFetch = window.fetch;
    let release;
    const held = new Promise(resolve => { release = resolve; });
    const probe = {
      started: false, positive: false, invalid: false, failed: false,
      signalPresent: false, aborted: false, returned: false,
      release,
      restore() {
        release();
        if (window.fetch !== wrapped) throw Error("Fetch identity changed");
        window.fetch = nativeFetch;
        delete window[key];
      },
    };
    function wrapped(...args) {
      const [input, init] = args;
      let match = false;
      if (!probe.started && input === expected.path &&
          init?.method === "POST" && typeof init.body === "string") {
        try {
          const body = JSON.parse(init.body);
          match = body.target === expected.target && body.id === expected.docId;
        } catch {}
      }
      if (!match) return Reflect.apply(nativeFetch, this, args);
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
          const value = await response.clone().json();
          const row = Array.isArray(value?.matches) && value.matches.length === 1
            ? value.matches[0] : null;
          probe.positive = response.status === 200 && value?.truncated === false &&
            row?.doc === expected.docId && row?.name === expected.name &&
            row?.quote === expected.quote && row?.version === 1 &&
            row?.first_line === 2 && row?.last_line === 2;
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
    window.fetch = wrapped;
  }, expected);

  return {
    async waitPositive() {
      await page.waitForFunction(() => {
        const gate = window.__opsroveStage65PassageGate;
        return gate?.positive || gate?.invalid || gate?.failed;
      });
      assert.deepEqual(await page.evaluate(() => {
        const { started, positive, signalPresent, aborted, returned, failed, invalid } = window.__opsroveStage65PassageGate;
        return { started, positive, signalPresent, aborted, returned, failed, invalid };
      }), { started: true, positive: true, signalPresent: true, aborted: false,
            returned: false, failed: false, invalid: false });
    },
    async waitAborted() {
      await page.waitForFunction(() => window.__opsroveStage65PassageGate?.aborted === true);
      assert.equal(await page.evaluate(() => window.__opsroveStage65PassageGate.returned), false);
    },
    async releaseAndSettle() {
      await page.evaluate(() => window.__opsroveStage65PassageGate.release());
      await page.waitForFunction(() => {
        const gate = window.__opsroveStage65PassageGate;
        return gate?.returned || gate?.failed;
      });
      assert.deepEqual(await page.evaluate(() => {
        const { positive, aborted, returned, failed } = window.__opsroveStage65PassageGate;
        return { positive, aborted, returned, failed };
      }), { positive: true, aborted: true, returned: true, failed: false });
      await page.evaluate(() => new Promise(resolve =>
        requestAnimationFrame(() => requestAnimationFrame(resolve))));
    },
    async restore() {
      await page.evaluate(() => window.__opsroveStage65PassageGate?.restore());
    },
  };
}

// Hold the genuine positive literal response, explicitly change mode using
// the native selector, and submit a new keyword search with the keyboard.
// A delayed old result cannot displace the newer empty result.
export async function assertKeywordModeDropsLateLiteralResult(page, { docId, name, quote, literal }) {
  const form = page.getByRole("form", { name: "Passage search" });
  const mode = form.getByRole("combobox", { name: "Search mode" });
  const scope = form.getByRole("combobox", { name: "Search within" });
  const results = page.getByRole("heading", { name: "Matching passages" });
  const noMatches = page.getByText("No passages match this text.", { exact: true });
  assert.equal(await mode.inputValue(), "literal");
  await scope.selectOption(String(docId));
  const gate = await holdAuthorizedPassageResponse(page, {
    path: "/api/Cedar/passage-search", target: literal, docId, name, quote,
  });
  try {
    await form.getByRole("searchbox", { name: "Passage text" }).fill(literal);
    await form.getByRole("button", { name: "Find passages", exact: true }).click();
    await gate.waitPositive();
    await mode.focus();
    await mode.press("End");
    const keywords = form.getByRole("searchbox", { name: "Keywords" });
    await keywords.waitFor();
    assert.equal(await mode.inputValue(), "keywords");
    assert.equal(await scope.inputValue(), String(docId));
    await gate.waitAborted();
    await keywords.fill("nomatch65");
    await keywords.press("Enter");
    await noMatches.waitFor();
    await gate.releaseAndSettle();
    assert.equal(await page.getByRole("listitem").filter({ hasText: quote.trim() }).count(), 0);
    await noMatches.waitFor();
    await results.waitFor();
  } finally {
    await gate.restore();
  }
}
