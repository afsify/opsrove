import assert from "node:assert/strict";
import test from "node:test";
import { validatePassageSource } from "../frontend/src/features/knowledge/validatePassageSource.ts";

const org = "Fictional Cedar";
const match = { doc: 7, version: 2, name: "Fictional Tray.md", first_line: 2, last_line: 2, quote: "  Check tray. " };
const document = { org, id: 7, version: 2, name: match.name, body: "# Current\r\n  Check tray. \r\n" };

test("verifies exact source whitespace and lines without navigation", () => {
  assert.deepEqual(validatePassageSource(match, document, org),
    { firstLine: 2, lastLine: 2, quote: "  Check tray. " });
  assert.equal(validatePassageSource({ ...match, quote: match.quote.trim() }, document, org), null);
});

test("rejects mismatched identity, name, version or workspace", () => {
  for (const change of [{ id: 8 }, { name: "Renamed.md" }, { version: 3 },
    { org: "Fictional Delta" }, { org: undefined }]) {
    assert.equal(validatePassageSource(match, { ...document, ...change }, org), null);
  }
  assert.equal(validatePassageSource(match, null, org), null);
});

test("rejects invalid ranges and same-version text drift", () => {
  for (const change of [{ first_line: 0 }, { first_line: 3 }, { last_line: 3 },
    { last_line: Infinity }, { first_line: 1.5 }, { version: "2" }]) {
    assert.equal(validatePassageSource({ ...match, ...change }, document, org), null);
  }
  assert.equal(validatePassageSource(match, { ...document, body: "# Current\nChanged." }, org), null);
});

test("uses backend line boundaries and joins a range with LF", () => {
  assert.deepEqual(validatePassageSource(
    { ...match, last_line: 3, quote: "Line A\nLine B" },
    { ...document, body: "# Current\rLine A\u2028Line B\n" }, org,
  ), { firstLine: 2, lastLine: 3, quote: "Line A\nLine B" });
});
