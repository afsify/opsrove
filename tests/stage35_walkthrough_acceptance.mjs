import assert from "node:assert/strict";

// Call after the original browser accounting checks, with the fictional Tara
// fixture (Cedar member, Delta viewer) and both Knowledge workspaces active.
export async function assertReviewerWalkthrough(page) {
  const summary = page.getByText("Review walkthrough", { exact: true });
  const guide = page.locator("details").filter({ has: summary });
  const button = (name) => guide.getByRole("button", { name, exact: true });
  const requests = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (request.method() === "POST" && path.startsWith("/api/")) requests.push(request);
  });
  await summary.focus();
  await summary.press("Enter");
  await guide.getByRole("heading", { name: "Try Knowledge with fictional procedures" }).waitFor();
  await guide.getByText(/You can upload a fictional UTF-8/).waitFor();
  await button("Open Q&A").click();
  await page.getByRole("heading", { name: "Ask your documents" }).waitFor();
  await button("Browse library").click();
  await page.getByRole("heading", { name: /Library ·/ }).waitFor();
  await button("Open actions").click();
  await page.getByRole("heading", { name: /Manual actions ·/ }).waitFor();

  await page.getByLabel("Workspace").selectOption("Delta");
  await page.getByRole("button", { name: "Delta.txt", exact: true }).waitFor();
  await summary.waitFor();
  assert.equal(await guide.getAttribute("open"), null);
  await summary.click();
  await guide.getByText(/Use an available citation number/).waitFor();
  assert.equal(await guide.getByText(/You can upload a fictional UTF-8/).count(), 0);
  assert.equal(await guide.getByText(/Enter the work yourself/).count(), 0);
  assert.ok(requests.some((request) => new URL(request.url()).pathname === "/api/Cedar/actions"));
  for (const request of requests) {
    assert.match(new URL(request.url()).pathname, /^\/api\/(Cedar|Delta)\/(state|documents|actions|people|suggestions)$/);
    assert.deepEqual(request.postDataJSON(), {});
  }
}

// Use an independent fictional session whose workspace has Knowledge inactive.
export async function assertInactiveWalkthroughAbsent(page) {
  await page.getByRole("heading", { name: "Team workspace" }).waitFor();
  await page.getByRole("heading", { name: "Knowledge · ₹0", exact: true }).waitFor();
  assert.equal(await page.getByText("Review walkthrough", { exact: true }).count(), 0);
}
