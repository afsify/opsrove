import assert from "node:assert/strict";

function actions(page) {
  return {
    button: (name) => page.getByRole("button", { name, exact: true }),
    heading: (name) => page.getByRole("heading", { name, exact: true }),
    search: page.getByRole("searchbox", { name: "Search actions" }),
    filter: page.getByRole("combobox", { name: "Filter by status" }),
    status: page.getByRole("combobox", { name: "Action status" }),
    noMatches: page.getByRole("status").filter({ hasText: "No actions match your filters." }),
  };
}

// The CI adapter seeds only fictional actions via the authorized API.
// Tara must be signed in to Cedar as a member and Delta as a viewer.
export async function assertActionFiltersAndWorkspaceReset(page, open, done, delta) {
  const view = actions(page);
  await view.button("actions").click();
  await view.heading(open.title).waitFor();
  await view.heading(done.title).waitFor();
  await view.search.fill(`  ${done.description.toUpperCase()}  `);
  await view.heading(open.title).waitFor({ state: "hidden" });
  await view.heading(done.title).waitFor();
  await view.filter.selectOption("open");
  await view.noMatches.waitFor();
  await view.heading(done.title).waitFor({ state: "hidden" });
  await view.button("Clear action filters").click();
  assert.equal(await view.search.inputValue(), "");
  assert.equal(await view.filter.inputValue(), "all");
  await view.heading(open.title).waitFor();
  await view.heading(done.title).waitFor();

  await view.search.fill(open.title);
  await view.filter.selectOption("open");
  await page.getByLabel("Workspace").selectOption("Delta");
  await view.button("actions").click();
  await view.heading(delta.title).waitFor();
  assert.equal(await view.search.inputValue(), "");
  assert.equal(await view.filter.inputValue(), "all");
  await view.heading(open.title).waitFor({ state: "hidden" });
  await view.heading(done.title).waitFor({ state: "hidden" });
  assert.equal(await view.button(`Change status for ${delta.title}`).count(), 0);
  assert.equal(await view.button("Save action").count(), 0);
}

// Supply an existing open action in Cedar, preferably with a verified citation.
export async function assertActionStatusUsesExplicitSave(page, record) {
  const view = actions(page);
  let saves = 0;
  page.on("request", (request) => {
    if (new URL(request.url()).pathname === "/api/Cedar/save") saves++;
  });
  await view.button("actions").click();
  await view.heading(record.title).waitFor();
  const shortcut = view.button(`Change status for ${record.title}`);
  await shortcut.click();
  await view.heading("Edit action").waitFor();
  assert.equal(await view.status.inputValue(), "open");
  assert.ok(await view.status.evaluate((element) => document.activeElement === element));
  await view.status.selectOption("doing");
  await view.button("Cancel").click();
  await view.heading("New action").waitFor();
  assert.equal(saves, 0);

  await view.filter.selectOption("open");
  await shortcut.click();
  assert.equal(await view.status.inputValue(), "open");
  await view.status.selectOption("doing");
  assert.equal(saves, 0);
  const saved = page.waitForResponse((response) =>
    new URL(response.url()).pathname === "/api/Cedar/save",
  );
  await view.button("Save action").click();
  const response = await saved;
  assert.equal(response.status(), 200);
  const payload = response.request().postDataJSON();
  for (const field of ["id", "title", "description", "assignee", "citation"]) {
    assert.equal(payload[field], record[field]);
  }
  assert.equal(payload.status, "doing");
  await view.heading(record.title).waitFor({ state: "hidden" });
  await view.filter.selectOption("doing");
  await view.heading(record.title).waitFor();
  assert.equal(saves, 1);
}
