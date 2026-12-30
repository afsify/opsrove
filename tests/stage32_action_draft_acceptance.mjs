import assert from "node:assert/strict";

const title = "Fictional inspection follow-up";
const question = "What is the room inspection deadline?";

function controls(page) {
  return {
    button: (name) => page.getByRole("button", { name, exact: true }),
    heading: (name) => page.getByRole("heading", { name, exact: true }),
    panel: page.getByRole("region", { name: /Source evidence/ }),
    draftCitation: page.getByRole("spinbutton", { name: "Source citation" }),
  };
}

async function openCurrentEvidence(page) {
  const { button, panel } = controls(page);
  await button("Q&A").click();
  await page.getByRole("textbox", { name: "Question" }).fill(question);
  await button("Find evidence").click();
  const source = page.getByRole("button", { name: /Open source \[\d+\]/ });
  await source.waitFor();
  const citation = (await source.textContent()).match(/\d+/)[0];
  await source.click();
  await panel.getByRole("heading", { name: "Inspection Probe.md", exact: true }).waitFor();
  assert.equal(await panel.getByLabel("Exact quotation").textContent(), "1. **Room inspection deadline**: 17:00");
  return citation;
}

// Use separate signed-in fixture pages in Cedar after seeding Inspection Probe.md.
// Keep these assertions outside existing Stage 25 ask accounting.
export async function assertAuthorizedActionDraft(page) {
  const { button, heading, panel, draftCitation } = controls(page);
  let saves = 0;
  page.on("request", (request) => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/api/Cedar/save") saves++;
  });
  const citation = await openCurrentEvidence(page);
  await button("Create action draft").click();
  await heading("Action draft").waitFor();
  assert.equal(await draftCitation.inputValue(), citation);
  assert.equal(await page.getByPlaceholder("Title", { exact: true }).inputValue(), "");
  assert.equal(await page.getByPlaceholder("Describe the work").inputValue(), "");
  assert.equal(saves, 0);
  await button("Discard draft").click();
  await heading("New action").waitFor();
  assert.equal(await page.getByPlaceholder("Citation number (optional)").inputValue(), "");
  assert.equal(saves, 0);

  await button("Q&A").click();
  await page.getByPlaceholder("Citation number", { exact: true }).fill(citation);
  await button("View citation").click();
  await panel.getByRole("heading", { name: "Inspection Probe.md", exact: true }).waitFor();
  assert.equal(await button("Create action draft").count(), 0);

  const freshCitation = await openCurrentEvidence(page);
  await button("Create action draft").click();
  await heading("Action draft").waitFor();
  assert.equal(await draftCitation.inputValue(), freshCitation);
  await page.getByPlaceholder("Title", { exact: true }).fill(title);
  await page.getByPlaceholder("Describe the work").fill("Review the fictional handover checklist.");
  const saved = page.waitForResponse((response) =>
    new URL(response.url()).pathname === "/api/Cedar/save",
  );
  await button("Save action").click();
  const response = await saved;
  assert.equal(response.status(), 200);
  assert.equal(response.request().postDataJSON().citation, Number(freshCitation));
  await heading(title).waitFor();
  await heading("New action").waitFor();
  assert.equal(saves, 1);
}

// Run last or in a fresh isolated fixture; removing the source invalidates its citation.
export async function assertActionDraftDeletedSource(page, removeSource) {
  const { button, panel, heading } = controls(page);
  await openCurrentEvidence(page);
  await button("Create action draft").waitFor();
  await removeSource();
  await button("Create action draft").click();
  await panel.getByText("Could not verify access or source for an action draft.").waitFor();
  assert.equal(await heading("Action draft").count(), 0);
}

// Tara can create a draft in Cedar; switching to her independent Delta
// membership must discard it even when the same numeric citation might exist.
export async function assertActionDraftWorkspaceReset(page) {
  const { button, heading, draftCitation } = controls(page);
  await openCurrentEvidence(page);
  await button("Create action draft").click();
  await heading("Action draft").waitFor();
  await page.getByLabel("Workspace").selectOption("Delta");
  await button("Delta.txt").waitFor();
  await draftCitation.waitFor({ state: "hidden" });
  await button("actions").click();
  await page.getByRole("heading", { name: /Manual actions/ }).waitFor();
  await heading("Action draft").waitFor({ state: "hidden" });
  await draftCitation.waitFor({ state: "hidden" });
}

// The caller supplies an authenticated fictional member and uses the isolated
// owner's existing grant API to reduce and restore only that member's actions.
export async function assertActionDraftFreshGrant(page, reduceGrant, restoreGrant) {
  const { button, panel, heading } = controls(page);
  await openCurrentEvidence(page);
  await button("Create action draft").waitFor();
  await reduceGrant();
  try {
    await button("Create action draft").click();
    await panel.getByText("Could not verify access or source for an action draft.").waitFor();
    assert.equal(await heading("Action draft").count(), 0);
  } finally {
    await restoreGrant();
  }
}
