import assert from "node:assert/strict";

// Call with the existing signed-in fictional Tara browser page in Cedar.
// The prior smoke fixture supplies Inspection Probe.md and Delta.txt.
export async function assertLibraryDiscovery(page) {
  const button = (name) => page.getByRole("button", { name, exact: true });
  const heading = (name) => page.getByRole("heading", { name, exact: true });
  const filter = page.getByRole("searchbox", { name: "Filter documents by name" });
  const cedar = "Inspection Probe.md";
  const text = page.getByText("1. **Room inspection deadline**: 17:00", { exact: false });

  await button(cedar).click();
  await heading(cedar).waitFor();
  await filter.fill("  INSPECTION probe  ");
  await button(cedar).waitFor();
  await heading(cedar).waitFor();

  // The source text is present in the open preview but isn't a filename match.
  await filter.fill("Room inspection deadline");
  await page.getByRole("status").filter({ hasText: "No documents match this name." }).waitFor();
  await heading("Source preview").waitFor();
  await button(cedar).waitFor({ state: "hidden" });
  await text.waitFor({ state: "hidden" });
  await button("Clear filter").click();
  assert.equal(await filter.inputValue(), "");
  await button(cedar).waitFor();
  await heading("Source preview").waitFor();

  await filter.fill("Inspection");
  await button(cedar).click();
  await heading(cedar).waitFor();
  await page.getByLabel("Workspace").selectOption("Delta");
  await button("Delta.txt").waitFor();
  assert.equal(await filter.inputValue(), "");
  await button(cedar).waitFor({ state: "hidden" });
  await heading(cedar).waitFor({ state: "hidden" });
  await text.waitFor({ state: "hidden" });
  await button("Delta.txt").click();
  await heading("Delta.txt").waitFor();
}

// Call with the existing signed-in fictional Mira browser page in Cedar.
// Use a disposable document so prior fixture assertions remain independent.
export async function assertDeletedSelectionClears(page) {
  const name = "Fictional Library Removal.md";
  await page.getByLabel("Upload .txt or .md").setInputFiles({
    name, mimeType: "text/markdown", buffer: Buffer.from("# Fictional removal probe\n"),
  });
  const file = page.getByRole("button", { name, exact: true });
  await file.click();
  await page.getByRole("heading", { name, exact: true }).waitFor();
  const row = page.locator(".row").filter({ has: file });
  page.once("dialog", (dialog) => dialog.accept());
  await row.getByRole("button", { name: "Delete", exact: true }).click();
  await file.waitFor({ state: "hidden" });
  await page.getByRole("heading", { name: "Source preview", exact: true }).waitFor();
}
