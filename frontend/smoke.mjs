import { readFileSync } from "node:fs";
import { chromium } from "playwright-core";
import assert from "node:assert/strict";
const browser = await chromium.launch({
  channel: "msedge",
  headless: true,
  args: ["--disable-background-networking"],
});
try {
  const page = await browser.newPage();
  page.setDefaultTimeout(6500);
  page.on("pageerror", (e) => console.log(e.message));
  page.on("response", (r) => {
    if (r.status() >= 400) console.log(r.status(), new URL(r.url()).pathname);
  });
  const button = (name) =>
    page.getByRole("button", { name, exact: true }).click();
  const visible = (text) =>
    page.getByText(text, { exact: false }).first().waitFor();
  await page.goto("http://127.0.0.1:8765");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByLabel("Local username").fill("Mira");
  await page.getByLabel("Password").fill(readFileSync(0, "utf8"));
  assert(
    await page.evaluate(() => document.documentElement.scrollWidth <= 390),
  );
  await button("Sign in");
  await visible("Team workspace");
  await page.reload();
  await visible("Team workspace");
  await button("Log out");
  await page.reload();
  await visible("Sign in to OpsRove");
  assert.equal(
    (await page.request.get("http://127.0.0.1:8765/api/session")).status(),
    401,
  );
  console.log("PASS Edge 390px login, Cedar workspace, refresh and logout");
} finally {
  await browser.close();
}
