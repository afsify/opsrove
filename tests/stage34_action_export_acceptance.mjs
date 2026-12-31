import assert from "node:assert/strict";

function downloadButton(page) {
  return page.getByRole("button", { name: "Download filtered actions CSV", exact: true });
}

async function collect(download) {
  assert.equal(download.suggestedFilename(), "opsrove-actions.csv");
  const chunks = [];
  for await (const chunk of await download.createReadStream()) chunks.push(chunk);
  return Buffer.concat(chunks).toString("utf8");
}

// Supply fictional fixture rows; expectedCsv is the literal expected file for the filter.
export async function assertFilteredActionDownload(page, query, expectedCsv, visibleTitle, deltaTitle) {
  await page.getByRole("button", { name: "actions", exact: true }).click();
  await page.getByRole("heading", { name: visibleTitle, exact: true }).waitFor();
  await page.getByRole("searchbox", { name: "Search actions" }).fill(query);
  await page.getByRole("combobox", { name: "Filter by status" }).selectOption("open");
  const requests = [];
  page.on("request", (request) => requests.push(new URL(request.url()).pathname));
  const file = page.waitForEvent("download");
  await downloadButton(page).click();
  assert.equal(await collect(await file), expectedCsv);
  assert.deepEqual(requests, ["/api/Cedar/actions"]);

  await page.getByLabel("Workspace").selectOption("Delta");
  await page.getByRole("button", { name: "actions", exact: true }).click();
  await page.getByRole("heading", { name: deltaTitle, exact: true }).waitFor();
  assert.equal(await page.getByRole("searchbox", { name: "Search actions" }).inputValue(), "");
  assert.equal(await page.getByRole("combobox", { name: "Filter by status" }).inputValue(), "all");
  await page.getByRole("heading", { name: visibleTitle, exact: true }).waitFor({ state: "hidden" });
}

// The callback changes a visible fictional row through the authenticated owner API.
export async function assertChangedActionStopsExport(page, originalTitle, updatedTitle, changeAction) {
  await page.getByRole("button", { name: "actions", exact: true }).click();
  await page.getByRole("heading", { name: originalTitle, exact: true }).waitFor();
  let downloads = 0;
  page.on("download", () => downloads++);
  await changeAction();
  await downloadButton(page).click();
  await page.getByRole("status").filter({ hasText: "Actions changed." }).waitFor();
  await page.getByRole("heading", { name: updatedTitle, exact: true }).waitFor();
  assert.equal(downloads, 0);
}

// Supply a separate fictional member and owner-side revoke/restore callbacks.
export async function assertRevokedActionExport(page, visibleTitle, revoke, restore) {
  await page.getByRole("button", { name: "actions", exact: true }).click();
  await page.getByRole("heading", { name: visibleTitle, exact: true }).waitFor();
  let downloads = 0;
  page.on("download", () => downloads++);
  await revoke();
  try {
    await downloadButton(page).click();
    await page.getByRole("alert").filter({ hasText: "No file was downloaded." }).waitFor();
    assert.ok(await downloadButton(page).isDisabled());
    await page.getByRole("heading", { name: visibleTitle, exact: true }).waitFor({ state: "hidden" });
    assert.equal(downloads, 0);
  } finally {
    await restore();
  }
}
